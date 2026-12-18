"""speech_emotion: emotion2vec+ large per dialogue line on the dialogue stem, plus prosody (Praat
via parselmouth: pitch level/range, energy, voiced share, pauses, speech rate, jitter, shimmer,
HNR) and a prosodic arousal (z-scored against the speaker's own lines).

Lines longer than `max_clip_s` are read from their centre. Sung lines (`kind = lyrics`) are left
to the songs module (P15).

Outputs: `emotion/voice.json` (per line: time, emotion2vec probabilities, prosody, prosodic
arousal) and the `utterances.speech_emotion` (model + probabilities) and `utterances.prosody`
columns.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select, update

from amm.db.models import Utterance
from amm.ml import audio_io
from amm.ml.emotion import E2V_LABELS, EmotionModelUnavailable, ProsodyParams, SpeechEmotionModel
from amm.ml.emotion import prosody as measure_prosody
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services.emotion_math import prosody_arousal

VOICE_JSON = "emotion/voice.json"
SR = 16000


class ProsodyConfig(StageConfig):
    pitch_floor_hz: float
    pitch_ceiling_hz: float
    pause_db: float
    min_pause_s: float
    min_speaker_lines: int
    arousal_gain: float


class SpeechEmotionConfig(StageConfig):
    backend: Literal["emotion2vec", "none"]
    model: str
    device: Literal["auto", "cpu", "mps"]
    max_clip_s: float
    min_clip_s: float
    pad_s: float
    prosody: ProsodyConfig


@register
class SpeechEmotionStage(Stage):
    name = "speech_emotion"
    version = "1"
    depends_on = ("audio_segmentation", "diarization")
    resource = "gpu-heavy"
    config_model = SpeechEmotionConfig
    label = "Speech emotion"
    description = "emotion2vec+ per dialogue line + prosody (pitch, energy, rate, jitter)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: SpeechEmotionConfig = ctx.config
        with ctx.db() as s:
            lines = s.execute(
                select(Utterance.id, Utterance.idx, Utterance.start_s, Utterance.end_s,
                       Utterance.speaker_cluster, Utterance.words)
                .where(Utterance.movie_id == ctx.movie.id, Utterance.kind == "dialogue")
                .order_by(Utterance.start_s)
            ).all()  # fmt: skip
        stem = ctx.path(ctx.upstream["audio_segmentation"]["stems"]["dialogue"])
        info = audio_io.info(stem)
        model = self._load(ctx, cfg) if lines and cfg.backend != "none" else None
        pp = ProsodyParams(cfg.prosody.pitch_floor_hz, cfg.prosody.pitch_ceiling_hz,
                           cfg.prosody.pause_db, cfg.prosody.min_pause_s)  # fmt: skip
        t0 = time.monotonic()
        recs: list[dict[str, Any]] = []
        try:
            for i, ln in enumerate(lines):
                if i % 20 == 0:
                    ctx.check_cancelled()
                    ctx.progress(0.05 + 0.9 * i / max(1, len(lines)),
                                 f"line {i}/{len(lines)}")  # fmt: skip
                a, b = self._clip_span(float(ln.start_s), float(ln.end_s), cfg)
                wave = audio_io.read(stem, max(0, round(a * info.sample_rate)),
                                     max(1, round((b - a) * info.sample_rate)), mono=True,
                                     sr_out=SR)  # fmt: skip
                n_words = len(ln.words or [])
                pros = measure_prosody(wave, SR, n_words, pp)
                probs = None
                if model is not None and (b - a) >= cfg.min_clip_s:
                    probs = model.predict([wave])[0]
                recs.append({
                    "id": int(ln.id), "idx": int(ln.idx), "start_s": float(ln.start_s),
                    "end_s": float(ln.end_s), "speaker": ln.speaker_cluster,
                    "clip": [round(a, 3), round(b, 3)],
                    "probs": None if probs is None else {
                        lab: round(float(p), 4) for lab, p in zip(E2V_LABELS, probs, strict=True)
                    },
                    "prosody": pros,
                })  # fmt: skip
        finally:
            if model is not None:
                model.close()
        secs = time.monotonic() - t0
        arousal = prosody_arousal([r["prosody"] for r in recs], [r["speaker"] for r in recs],
                                  cfg.prosody.min_speaker_lines,
                                  cfg.prosody.arousal_gain)  # fmt: skip
        for r, ar in zip(recs, arousal, strict=True):
            r["prosody"]["arousal"] = None if ar is None else round(ar, 3)

        model_name = cfg.model if model is not None or cfg.backend != "none" else None
        with ctx.atomic(VOICE_JSON) as tmp:
            Path(tmp).write_text(json.dumps({"model": model_name, "labels": list(E2V_LABELS),
                                             "lines": recs}, separators=(",", ":")))  # fmt: skip
        with ctx.db() as s:
            for r in recs:
                s.execute(update(Utterance).where(Utterance.id == r["id"]).values(
                    speech_emotion={} if r["probs"] is None else {"model": model_name,
                                                                  "probs": r["probs"]},
                    prosody=r["prosody"]))  # fmt: skip
        scored = [r for r in recs if r["probs"]]
        top = [max(r["probs"], key=r["probs"].get) for r in scored]
        mix = {lab: round(top.count(lab) / len(top), 3) for lab in E2V_LABELS if lab in top}
        ctx.log(
            f"{len(scored)}/{len(recs)} dialogue lines scored in {secs:.0f} s "
            f"({len(recs) / max(secs, 1e-6):.1f} lines/s); top class share {json.dumps(mix)}"
        )
        return {
            "files": [VOICE_JSON],
            "voice_json": VOICE_JSON,
            "model": model_name,
            "metrics": {
                "lines": len(recs),
                "scored": len(scored),
                "voiced": sum(1 for r in recs if r["prosody"].get("voiced")),
                "lines_per_s": round(len(recs) / max(secs, 1e-6), 2),
                "top_class_share": mix,
            },
        }

    @staticmethod
    def _clip_span(a: float, b: float, cfg: SpeechEmotionConfig) -> tuple[float, float]:
        a, b = max(0.0, a - cfg.pad_s), b + cfg.pad_s
        if b - a > cfg.max_clip_s:
            mid = (a + b) / 2
            a, b = mid - cfg.max_clip_s / 2, mid + cfg.max_clip_s / 2
        return a, b

    def _load(self, ctx: StageContext, cfg: SpeechEmotionConfig) -> SpeechEmotionModel:
        from amm.core.config import get_settings

        ctx.progress(0.01, f"loading {cfg.model}")
        try:
            from amm.ml.device import resolve_device

            return SpeechEmotionModel(get_settings().amm_model_dir, cfg.model,
                                      resolve_device(cfg.device))  # fmt: skip
        except EmotionModelUnavailable as exc:
            raise NonRetryableError(str(exc)) from exc


def load_voice(path: Path) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(path.read_text())
    return doc
