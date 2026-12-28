"""audio_segmentation: what the soundtrack is doing, frame by frame.

1. PANNs AudioSet tags on the mix (32 kHz mono, in chunks), saved to `audio/tags/mix.npz` at
   `tag_hz` for `audio_events` to reuse.
2. inaSpeechSegmenter (speech / music / noise / no-energy) on the 16 kHz mix, in a subprocess.
3. RMS levels of the mix and the vocals and music stems at `frame_hz`.
4. Fusion → Viterbi → min-duration cleanup (`amm.services.audio_classes`) → `audio_segments` rows,
   `audio/segments.json`, and the `audio.class` series (per-class posteriors).
5. Song-like regions (long singing, joined across short gaps and across instrumental breaks of
   music only) → the derived `dialogue` stem: vocals (the mix, when the stems are approximate)
   with sung stretches faded out,
   `audio/stems/dialogue.flac`.
"""

from __future__ import annotations

import json
import time
from typing import Any, ClassVar, Literal

import numpy as np
from pydantic import field_validator
from sqlalchemy import delete

from amm.core.config import get_settings
from amm.db.models import AudioSegment
from amm.ml import audio_io
from amm.ml.audioset import Tagger, columns, load_tagger, tag_long
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import audio_classes as ac
from amm.services.series import write_series
from amm.stages.audio_separation import stem_rel

TAGS_MIX = "audio/tags/mix.npz"
SEGMENTS_JSON = "audio/segments.json"
INA_JSON = "audio/ina.json"
DIALOGUE = stem_rel("dialogue")


def _check_labels(v: list[str]) -> list[str]:
    from amm.ml.audioset import audioset_labels

    bad = sorted(set(v) - set(audioset_labels()))
    if bad:
        raise ValueError(f"not AudioSet display names: {bad}")
    return v


class SongRegionConfig(StageConfig):
    merge_gap_s: float
    music_gap_s: float
    min_s: float
    pad_s: float
    ramp_s: float


class AudioSegmentationConfig(StageConfig):
    speed_only: ClassVar[frozenset[str]] = frozenset({"ina_max_s"})

    tagger: Literal["panns", "heuristic"]
    device: Literal["auto", "mps", "cpu"]
    tag_hz: float
    chunk_s: float
    context_s: float
    frame_hz: float
    ina: bool
    ina_batch: int
    ina_max_s: float
    speech_labels: list[str]
    singing_labels: list[str]
    music_labels: list[str]
    fusion: ac.FusionConfig
    smoothing: ac.SmoothingConfig
    song_regions: SongRegionConfig

    _labels = field_validator("speech_labels", "singing_labels", "music_labels")(_check_labels)


def load_tags(path: Any) -> tuple[np.ndarray, float, str]:
    with np.load(path, allow_pickle=False) as z:
        return z["probs"], float(z["hz"]), str(z["model"])


def save_tags(ctx: StageContext, rel: str, probs: np.ndarray, hz: float, model: str) -> None:
    ctx.path(rel).parent.mkdir(parents=True, exist_ok=True)
    with ctx.atomic(rel) as tmp, open(tmp, "wb") as fh:
        np.savez_compressed(
            fh, probs=probs.astype(np.float16), hz=np.asarray(hz), model=np.asarray(model)
        )


def run_tagger(
    ctx: StageContext, tagger: Tagger, src: Any, cfg: Any, span: tuple[float, float], what: str
) -> np.ndarray:
    inf = audio_io.info(src)
    sr = tagger.sample_rate
    total = round(inf.frames * sr / inf.sample_rate)
    lo, hi = span

    def chunks() -> Any:
        for item in audio_io.iter_chunks(src, cfg.chunk_s, cfg.context_s, mono=True, sr_out=sr):
            ctx.check_cancelled()
            yield item

    return tag_long(
        tagger,
        chunks(),
        total,
        cfg.tag_hz,
        round(cfg.context_s * sr),
        on_chunk=lambda f: ctx.progress(lo + (hi - lo) * f, f"tagging {what} ({tagger.device})"),
    )


def load_tagger_for(ctx: StageContext, backend: str, device_pref: str) -> Tagger:
    from amm.ml.device import resolve_device

    device = resolve_device(device_pref) if backend == "panns" else "cpu"  # type: ignore[arg-type]
    try:
        return load_tagger(backend, get_settings().amm_model_dir, device)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        ctx.log(
            f"Could not load PANNs ({exc}); using the heuristic tagger. "
            "Rerun once it is available.",
            "warning",
        )
        return load_tagger("heuristic", get_settings().amm_model_dir, "cpu")


def frames_at(probs: np.ndarray, hz: float, n: int, frame_hz: float) -> np.ndarray:
    """Resample tag rows to n frames at frame_hz (nearest earlier row)."""
    if not len(probs):
        return np.zeros((n, probs.shape[1] if probs.ndim == 2 else 0), np.float32)
    idx = np.clip((np.arange(n) / frame_hz * hz).astype(np.int64), 0, len(probs) - 1)
    return probs[idx].astype(np.float32)


@register
class AudioSegmentationStage(Stage):
    name = "audio_segmentation"
    version = "2"
    depends_on = ("audio", "audio_separation")
    resource = "gpu-heavy"
    config_model = AudioSegmentationConfig

    label = "Audio classes"
    description = "Speech / singing / music / speech-over-music / effects / silence (PANNs + ina)"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.loader import audio_taxonomy_hash

        return {"audio_taxonomy": audio_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AudioSegmentationConfig = ctx.config
        audio, sep = ctx.upstream["audio"], ctx.upstream["audio_separation"]
        if not audio.get("has_audio") or not sep.get("stems"):
            with ctx.db() as s:
                s.execute(delete(AudioSegment).where(AudioSegment.movie_id == ctx.movie.id))
            return {"files": [], "has_audio": False, "count": 0}
        mix44, mix16 = ctx.path(audio["stereo_44k"]), ctx.path(audio["mono_16k"])
        duration = audio_io.info(mix44).duration_s
        n = max(1, int(np.ceil(duration * cfg.frame_hz)))
        t0 = time.monotonic()

        # 1. tags on the mix
        tagger = load_tagger_for(ctx, cfg.tagger, cfg.device)
        try:
            probs = run_tagger(ctx, tagger, mix44, cfg, (0.02, 0.45), "the mix")
            tag_model = tagger.name
        finally:
            tagger.close()
        save_tags(ctx, TAGS_MIX, probs, cfg.tag_hz, tag_model)
        tags = frames_at(probs, cfg.tag_hz, n, cfg.frame_hz)
        names = [*cfg.speech_labels, *cfg.singing_labels, *cfg.music_labels]
        cols = columns(tags, names)
        a, b = len(cfg.speech_labels), len(cfg.speech_labels) + len(cfg.singing_labels)
        tag_speech, tag_singing, tag_music = (
            cols[:, :a].max(1),
            cols[:, a:b].max(1),
            cols[:, b:].max(1),
        )

        # 2. inaSpeechSegmenter
        ina_segs, ina_note = None, "disabled"
        if cfg.ina:
            from amm.ml import ina

            ctx.progress(0.5, "inaSpeechSegmenter (speech / music / noise)")
            try:
                ina_segs = ina.segment_long(
                    mix16,
                    cfg.ina_max_s,
                    ctx.path(INA_JSON).parent,
                    lambda f: ctx.progress(0.5 + 0.2 * f),
                    batch_size=cfg.ina_batch,
                    should_stop=lambda: ctx.cancelled,
                    on_pid=ctx.track_child,
                )
                ina_note = f"{len(ina_segs)} segments"
                with ctx.atomic(INA_JSON) as tmp:
                    tmp.write_text(
                        json.dumps([[lab, round(a, 3), round(b, 3)] for lab, a, b in ina_segs])
                    )
            except ina.InaUnavailable as exc:
                ctx.check_cancelled()
                ina_note = str(exc)
                ctx.log(
                    f"inaSpeechSegmenter unavailable ({exc}); classes use PANNs + stems only",
                    "warning",
                )

        # 3. levels
        ctx.progress(0.7, "stem levels")
        stems = sep["stems"]
        vocals_db = audio_io.block_db_file(ctx.path(stems["vocals"]), cfg.frame_hz)
        music_db = audio_io.block_db_file(ctx.path(stems["music"]), cfg.frame_hz)
        mix_db = audio_io.block_db_file(mix44, cfg.frame_hz)

        # 4. fusion + smoothing
        ctx.progress(0.75, "classifying frames")
        ev = ac.evidence(
            n,
            cfg.frame_hz,
            ina=ina_segs,
            tag_speech=tag_speech,
            tag_singing=tag_singing,
            tag_music=tag_music,
            vocals_db=vocals_db,
            music_db=music_db,
            mix_db=mix_db,
            cfg=cfg.fusion,
        )
        scores = ac.class_scores(ev, cfg.fusion, have_ina=ina_segs is not None)
        path, em = ac.decode(scores, cfg.smoothing, cfg.frame_hz)
        segs = ac.to_segments(path, em, ev, cfg.frame_hz, duration)
        sr = cfg.song_regions
        songs = ac.song_regions(segs, sr.merge_gap_s, sr.min_s, sr.pad_s, sr.music_gap_s)

        # 5. dialogue stem
        ctx.progress(0.82, "dialogue stem")
        # the approximate split muffles voices (Whisper then misses about a third of the words):
        # speech is read from the mix instead
        voices = audio["stereo_44k"] if sep.get("approximate") else stems["vocals"]
        self._dialogue(ctx, ctx.path(voices), songs, cfg.song_regions.ramp_s)

        # persist
        totals = {c: 0.0 for c in ac.CLASSES}
        for sg in segs:
            totals[sg.label] += sg.end_s - sg.start_s
        ctx.path("audio").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(SEGMENTS_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "frame_hz": cfg.frame_hz,
                        "classes": list(ac.CLASSES),
                        "tagger": tag_model,
                        "ina": ina_note,
                        "song_regions": [[round(x, 2), round(y, 2)] for x, y in songs],
                        "segments": [sg.to_json() for sg in segs],
                    },
                    separators=(",", ":"),
                )
            )
        t = (np.arange(n) + 0.5) / cfg.frame_hz
        with ctx.db() as s:
            s.execute(delete(AudioSegment).where(AudioSegment.movie_id == ctx.movie.id))
            s.add_all(
                AudioSegment(
                    movie_id=ctx.movie.id,
                    start_s=sg.start_s,
                    end_s=sg.end_s,
                    label=sg.label,
                    confidence=sg.confidence,
                    data={
                        "evidence": sg.evidence,
                        "scores": sg.scores,
                        "rationale": _rationale(sg),
                    },
                )
                for sg in segs
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                "audio.class",
                t,
                {c: em[:, i] for i, c in enumerate(ac.CLASSES)},
                cfg.frame_hz,
                self.version,
                {"label": "Audio class probabilities", "unit": "p"},
            )
        share = {c: round(v / max(duration, 1e-6), 3) for c, v in totals.items()}
        ctx.log(
            f"{len(segs)} audio segments in {time.monotonic() - t0:.0f} s "
            f"({tag_model}; ina: {ina_note}); "
            + ", ".join(f"{c} {100 * v:.0f}%" for c, v in share.items() if v)
            + f"; {len(songs)} song-like region(s)"
        )
        return {
            "files": [TAGS_MIX, SEGMENTS_JSON, DIALOGUE, "series/audio.class.parquet"]
            + ([INA_JSON] if ina_segs is not None else []),
            "has_audio": True,
            "count": len(segs),
            "segments_json": SEGMENTS_JSON,
            "tags_mix": TAGS_MIX,
            "tagger": tag_model,
            "ina": ina_note,
            "frame_hz": cfg.frame_hz,
            "share": share,
            "song_regions": [[round(x, 2), round(y, 2)] for x, y in songs],
            "stems": {"dialogue": DIALOGUE},
            "lyrics_audio": voices,
            "metrics": {"segments": len(segs), "tagger": tag_model, "ina": ina_note},
        }

    @staticmethod
    def _dialogue(
        ctx: StageContext, vocals: Any, songs: list[tuple[float, float]], ramp_s: float
    ) -> None:
        inf = audio_io.info(vocals)
        step = inf.sample_rate * 60
        with (
            ctx.atomic(DIALOGUE) as tmp,
            audio_io.FlacWriter(tmp, inf.sample_rate, inf.channels) as w,
        ):
            for s0 in range(0, inf.frames, step):
                ctx.check_cancelled()
                x = audio_io.read(vocals, s0, min(step, inf.frames - s0))
                w.write(x * ac.region_gain(songs, s0, len(x), inf.sample_rate, ramp_s)[:, None])


def _rationale(sg: ac.ClassSegment) -> str:
    e = sg.evidence
    bits = [
        f"ina speech {e.get('ina_speech', 0):.0%}, music {e.get('ina_music', 0):.0%}",
        f"tags speech {e.get('tag_speech', 0):.2f}, singing {e.get('tag_singing', 0):.2f}, "
        f"music {e.get('tag_music', 0):.2f}",
        f"activity vocals {e.get('vocal_act', 0):.0%}, music {e.get('music_act', 0):.0%}, "
        f"mix {e.get('mix_act', 0):.0%}",
    ]
    return f"{sg.label.replace('_', ' ')} ({sg.confidence:.0%}): " + "; ".join(bits)
