"""proxy: a browser-safe H.264/AAC MP4 for the Screening Room.

720p (1080p on the deep profile), never upscaled, square pixels, yuv420p, a keyframe every
second (precise seeking, and cheap thumbnail extraction), +faststart. VideoToolbox hardware encoding
when it works on this machine, libx264 CRF otherwise (and as the fallback if VT fails mid-run).
"""

from __future__ import annotations

import json
from typing import Any, Literal

from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import formats
from amm.services.media import MediaError, ffprobe, has_encoder, probe_duration
from amm.stages._common import run_ffmpeg


class ProxyConfig(StageConfig):
    height: int
    max_fps: float
    keyframe_interval_s: float
    encoder: Literal["auto", "videotoolbox", "libx264"]
    x264_crf: int
    x264_preset: str
    videotoolbox_quality: int
    audio_bitrate: str
    audio_channels: int


@register
class ProxyStage(Stage):
    name = "proxy"
    version = "1"
    depends_on = ("ingest",)
    resource = "cpu"
    overlap = True
    config_model = ProxyConfig
    label = "Proxy"
    description = "Browser-safe H.264/AAC MP4 with a keyframe every second"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: ProxyConfig = ctx.config
        ing = ctx.upstream["ingest"]
        duration = ing.get("duration_s") or ctx.movie.duration_s
        src_h = int(ing.get("height") or cfg.height)
        out_h = min(cfg.height, src_h) // 2 * 2
        fps_in = float(ing.get("fps") or 25.0)
        fps_out = min(fps_in, cfg.max_fps)
        gop = max(1, round(fps_out * cfg.keyframe_interval_s))

        probe = self._source_probe(ctx, ing)
        src_v: dict[str, Any] = next(
            (s for s in probe.get("streams", []) if s.get("index") == ing["video_stream_index"]), {}
        )
        hdr = formats.hdr_kind(src_v)
        if hdr and not formats.can_tone_map():
            ctx.log(f"{hdr}: this ffmpeg cannot tone-map (7.1 or later can); colours stay flat",
                    "warning")  # fmt: skip
        late = formats.start_offset(probe, src_v) > 0.1
        vfr = formats.is_vfr(src_v)
        if vfr:
            fps_out = min(formats.snap_rate(fps_in), cfg.max_fps)
            gop = max(1, round(fps_out * cfg.keyframe_interval_s))
        order = ing.get("field_order")
        vf = formats.video_filters(
            out_h=out_h,
            fps_out=fps_out if vfr or late or fps_in > cfg.max_fps + 0.01 else None,
            deinterlace="flagged" if order in formats.INTERLACED
            else "all" if order == "unmarked" else None,
            tone_map=bool(hdr) and formats.can_tone_map(),
            hold_first_frame=late,
        )  # fmt: skip

        encoders = self._encoders(cfg)
        last_error: MediaError | None = None
        errors = 0
        for i, encoder in enumerate(encoders):
            args = ["-i", str(ctx.movie.source_path), "-map", f"0:{ing['video_stream_index']}"]
            if ing.get("has_audio"):
                args += ["-map", f"0:{ing['audio_stream_index']}"]
            args += ["-vf", vf, *self._video_args(cfg, encoder, gop)]
            args += ["-force_key_frames", f"expr:gte(t,n_forced*{cfg.keyframe_interval_s:g})"]
            if ing.get("has_audio"):
                args += ["-af", "aresample=async=1:first_pts=0"]  # same clock as the audio stage
                args += ["-c:a", "aac", "-b:a", cfg.audio_bitrate, "-ac", str(cfg.audio_channels)]
            args += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
            args += ["-movflags", "+faststart", "-f", "mp4"]
            try:
                with ctx.atomic("proxy.mp4") as tmp:
                    errors = run_ffmpeg(
                        ctx,
                        [*args, str(tmp)],
                        duration_s=duration,
                        span=(0.0, 0.97),
                        message=f"encoding {out_h}p ({encoder})",
                    )
                break
            except MediaError as exc:
                last_error = exc
                if i + 1 < len(encoders):
                    ctx.log(
                        f"{encoder} failed ({exc}); falling back to {encoders[i + 1]}", "warning"
                    )
        else:
            assert last_error is not None
            raise last_error

        ctx.progress(0.98, "verifying")
        probe = ffprobe(ctx.path("proxy.mp4"))
        vstreams = [s for s in probe.get("streams", []) if s.get("codec_type") == "video"]
        if not vstreams:
            raise NonRetryableError("proxy has no video stream")
        v = vstreams[0]
        got = probe_duration(probe) or 0.0
        if duration and abs(got - duration) > max(2.0, 0.01 * duration):
            ctx.log(f"proxy duration {got:.2f}s differs from source {duration:.2f}s", "warning")
            if 0 < got < duration:  # cut off or badly damaged: measure what can be watched
                ctx.log(f"The file ends early: analysing its first {got / 60:.1f} min", "warning")
                ctx.update_movie(duration_s=got)
        if errors:
            ctx.log(f"{errors} decode error(s): damaged parts show a frozen or broken picture",
                    "warning")  # fmt: skip
        size = ctx.path("proxy.mp4").stat().st_size
        ctx.log(f"proxy {v.get('width')}x{v.get('height')} {encoder}, {size / 1024**2:.1f} MB")
        return {
            "files": ["proxy.mp4"],
            "proxy": "proxy.mp4",
            "width": v.get("width"),
            "height": v.get("height"),
            "fps": fps_out,
            "duration_s": got,
            "encoder": encoder,
            "bytes": size,
            "has_audio": bool(ing.get("has_audio")),
            "keyframe_interval_s": cfg.keyframe_interval_s,
            "decode_errors": errors,
            "tone_mapped": hdr if formats.can_tone_map() else None,
            "metrics": {"encoder": encoder, "proxy_mb": round(size / 1024**2, 1)},
        }

    @staticmethod
    def _source_probe(ctx: StageContext, ing: dict[str, Any]) -> dict[str, Any]:
        rel = ing.get("probe")
        if rel and ctx.path(rel).is_file():
            data: dict[str, Any] = json.loads(ctx.path(rel).read_text())
            return data
        return ffprobe(ctx.movie.source_path)

    @staticmethod
    def _encoders(cfg: ProxyConfig) -> list[str]:
        if cfg.encoder == "libx264":
            return ["libx264"]
        if cfg.encoder == "videotoolbox":
            return ["h264_videotoolbox", "libx264"]
        return ["h264_videotoolbox", "libx264"] if has_encoder("h264_videotoolbox") else ["libx264"]

    @staticmethod
    def _video_args(cfg: ProxyConfig, encoder: str, gop: int) -> list[str]:
        if encoder == "h264_videotoolbox":
            return [
                "-c:v", "h264_videotoolbox", "-q:v", str(cfg.videotoolbox_quality),
                "-profile:v", "high", "-g", str(gop), "-allow_sw", "1",
            ]  # fmt: skip
        return [
            "-c:v", "libx264", "-crf", str(cfg.x264_crf), "-preset", cfg.x264_preset,
            "-profile:v", "high", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        ]  # fmt: skip
