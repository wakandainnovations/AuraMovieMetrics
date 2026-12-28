"""ingest: validate the source, fast-hash it, probe every stream, keep embedded subtitles/chapters.

The source is opened read-only; everything is written under the movie's data dir.
"""

from __future__ import annotations

import json
import re
from contextlib import ExitStack
from typing import Any

from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import formats
from amm.services.media import (
    BITMAP_SUBTITLE_CODECS,
    TEXT_SUBTITLE_CODECS,
    NotAVideoError,
    SourcePathError,
    assert_video,
    fast_hash,
    ffprobe,
    parse_rate,
    pick_audio_stream,
    probe_duration,
    subtitle_streams,
    summarize_probe,
    validate_source_path,
)
from amm.stages._common import run_ffmpeg


class IngestConfig(StageConfig):
    hash_chunk_bytes: int
    hash_chunks: int
    extract_subtitles: bool


_ORIGINAL_EXT = {"subrip": "srt", "srt": "srt", "ass": "ass", "ssa": "ass", "webvtt": "vtt"}
_MUXER = {"srt": "srt", "ass": "ass"}


@register
class IngestStage(Stage):
    name = "ingest"
    version = "1"
    resource = "io"
    config_model = IngestConfig
    label = "Ingest"
    description = "Validate, fast-hash and probe the file; keep subtitles and chapters"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: IngestConfig = ctx.config
        try:
            src = validate_source_path(str(ctx.movie.source_path))
        except SourcePathError as exc:
            raise NonRetryableError(f"{ctx.movie.source_path}: {exc}") from exc

        ctx.progress(0.01, "hashing")
        digest = fast_hash(src, cfg.hash_chunk_bytes, cfg.hash_chunks)
        if ctx.movie.file_hash and digest != ctx.movie.file_hash:
            raise NonRetryableError(
                "the source file changed since it was added (hash mismatch); add it again"
            )
        ctx.check_cancelled()

        ctx.progress(0.05, "probing streams")
        try:
            probe = ffprobe(src)
            video = self.video_stream(probe)
        except NotAVideoError as exc:
            raise NonRetryableError(f"not a playable video: {exc}") from exc
        duration = probe_duration(probe)
        with ctx.atomic("probe.json") as tmp:
            tmp.write_text(json.dumps(probe, indent=1))

        summary = summarize_probe(probe)
        hint = ctx.movie.languages[0] if ctx.movie.languages else None
        chosen = self._chosen_audio(ctx)
        audio = pick_audio_stream(probe, hint, chosen)
        if chosen is not None:
            summary["audio_choice"] = chosen
        fps = parse_rate(video.get("avg_frame_rate")) or parse_rate(video.get("r_frame_rate"))
        if fps and formats.is_vfr(video):
            fps = formats.snap_rate(fps)
        field_order = video.get("field_order")
        if video and not formats.flagged_interlaced(video) and duration:
            ctx.progress(0.07, "checking for interlacing")
            if formats.measure_interlaced(src, int(video["index"]), duration):
                field_order = "unmarked"
                ctx.log("The picture is interlaced although the file does not say so")
        for note in formats.notes(probe, video):
            ctx.log(note)
        if audio is not None and len(summary["audio"]) > 1:
            ctx.log(f"Audio track {audio['index']} of {len(summary['audio'])}: "
                    f"{formats.audio_label(audio) or 'no label'}")  # fmt: skip
        ctx.update_movie(
            file_hash=digest,
            file_size_bytes=src.stat().st_size,
            duration_s=duration,
            fps=fps,
            width=video.get("width"),
            height=video.get("height"),
            codec_info=summary,
        )
        ctx.log(
            f"{summary['container']}: {video.get('codec_name')} {video.get('width')}x"
            f"{video.get('height')} @ {fps or 0:.3f} fps, {len(summary['audio'])} audio, "
            f"{len(summary['subtitles'])} subtitle stream(s), {summary['chapters']} chapter(s), "
            f"{(duration or 0) / 60:.1f} min"
        )

        files = ["probe.json"]
        subtitles: list[dict[str, Any]] = []
        if cfg.extract_subtitles and subtitle_streams(probe):
            subtitles = self._extract_subtitles(ctx, probe, duration)
            for sub in subtitles:
                files += [f for f in (sub.get("vtt"), sub.get("original")) if f]

        chapters = [
            {
                "start_s": float(c.get("start_time", 0)),
                "end_s": float(c.get("end_time", 0)),
                "title": c.get("tags", {}).get("title"),
            }
            for c in probe.get("chapters", [])
        ]
        return {
            "files": files,
            "probe": "probe.json",
            "file_hash": digest,
            "duration_s": duration,
            "video_stream_index": video.get("index"),
            "audio_stream_index": audio.get("index") if audio else None,
            "has_audio": audio is not None,
            "width": video.get("width"),
            "height": video.get("height"),
            "fps": fps,
            "field_order": field_order,
            "subtitles": subtitles,
            "chapters": chapters,
            "metrics": {"source_bytes": src.stat().st_size},
        }

    @staticmethod
    def _chosen_audio(ctx: StageContext) -> int | None:
        """The track picked in the Analyze dialog (kept in `movies.codec_info.audio_choice`)."""
        from amm.db.models import Movie

        if ctx._sessions is None:
            return None
        with ctx.db() as s:
            m = s.get(Movie, ctx.movie.id)
            v = (m.codec_info or {}).get("audio_choice") if m else None
        return int(v) if v is not None else None

    def video_stream(self, probe: dict[str, Any]) -> dict[str, Any]:
        """The primary video stream (an audio-only clip has none, see stages/clips.py)."""
        return assert_video(probe)

    def _extract_subtitles(
        self, ctx: StageContext, probe: dict[str, Any], duration: float | None
    ) -> list[dict[str, Any]]:
        """Each text track → WebVTT (browser) + its original format; bitmap tracks → .mks (for
        OCR later). One ffmpeg pass with one output per file."""
        outputs: list[tuple[str, int, list[str]]] = []  # (rel path, stream index, codec opts)
        tracks: list[dict[str, Any]] = []
        for n, s in enumerate(subtitle_streams(probe)):
            idx = int(s["index"])
            codec = str(s.get("codec_name") or "")
            lang = str(s.get("tags", {}).get("language") or "und")
            slug = f"{n:02d}_{_safe(lang)}"
            entry: dict[str, Any] = {
                "index": idx,
                "codec": codec,
                "language": lang,
                "title": s.get("tags", {}).get("title"),
                "default": bool(s.get("disposition", {}).get("default")),
                "forced": bool(s.get("disposition", {}).get("forced")),
            }
            if codec in TEXT_SUBTITLE_CODECS:
                entry["kind"] = "text"
                entry["vtt"] = f"subtitles/{slug}.vtt"
                outputs.append((entry["vtt"], idx, ["-c:s", "webvtt", "-f", "webvtt"]))
                ext = _ORIGINAL_EXT.get(codec, "srt")
                if ext != "vtt":
                    entry["original"] = f"subtitles/{slug}.{ext}"
                    keep = ["-c:s", "copy"] if codec != "mov_text" else ["-c:s", "srt"]
                    outputs.append((entry["original"], idx, [*keep, "-f", _MUXER[ext]]))
            elif codec in BITMAP_SUBTITLE_CODECS:
                entry["kind"] = "bitmap"
                entry["original"] = f"subtitles/{slug}.mks"
                outputs.append((entry["original"], idx, ["-c:s", "copy", "-f", "matroska"]))
            else:
                entry["kind"] = "unsupported"
                ctx.log(f"subtitle stream {idx} ({codec}) not extracted", "warning")
            tracks.append(entry)
        if not outputs:
            return tracks

        with ExitStack() as stack:
            args = ["-i", str(ctx.movie.source_path)]
            for rel, idx, opts in outputs:
                tmp = stack.enter_context(ctx.atomic(rel))
                args += ["-map", f"0:{idx}", *opts, str(tmp)]
            run_ffmpeg(
                ctx, args, duration_s=duration, span=(0.1, 0.98), message="extracting subtitles"
            )
        texts = sum(1 for e in tracks if e.get("kind") == "text")
        ctx.log(f"kept {len(tracks)} subtitle track(s) ({texts} text → WebVTT)")
        return tracks


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s)[:16] or "und"
