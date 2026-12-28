"""text_emotion: GoEmotions (28 labels, multi-label) on every line's English text and on its
original-language text.

* English (`text_en`, or the original when the line is English): `en_model`
  (SamLowe/roberta-base-go_emotions by default).
* Original language: `multilingual_model` (AnasAlokla/multilingual_go_emotions, mBERT). It was
  fine-tuned on ar/en/fr/es/nl/tr only, so the mapping layer (`emotion_mapping.yaml`
  `sources.text.original_weight_*`) decides how much it counts per language.

Lyrics lines are scored too (the songs module, P15, uses them). Outputs: `emotion/text.json`
(per line: sigmoid scores for both models) and `utterances.text_emotion`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select, update

from amm.db.models import Utterance
from amm.ml.emotion import EmotionModelUnavailable, TextEmotionModel
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext

TEXT_JSON = "emotion/text.json"


class TextEmotionConfig(StageConfig):
    backend: Literal["goemotions", "none"]
    en_model: str
    multilingual_model: str
    device: Literal["auto", "cpu", "mps"]
    batch: int
    max_tokens: int


def _scores(labels: tuple[str, ...], row: Any) -> dict[str, float]:
    return {lab: round(float(p), 4) for lab, p in zip(labels, row, strict=True)}


@register
class TextEmotionStage(Stage):
    name = "text_emotion"
    version = "1"
    depends_on = ("diarization", "translate")
    resource = "gpu-heavy"
    config_model = TextEmotionConfig
    label = "Text emotion"
    description = "GoEmotions on the English and original text of every line"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: TextEmotionConfig = ctx.config
        with ctx.db() as s:
            lines = s.execute(
                select(Utterance.id, Utterance.idx, Utterance.start_s, Utterance.end_s,
                       Utterance.kind, Utterance.language, Utterance.text_original,
                       Utterance.text_en)
                .where(Utterance.movie_id == ctx.movie.id).order_by(Utterance.start_s)
            ).all()  # fmt: skip
        en_txt = [(ln.text_en or ln.text_original or "").strip() for ln in lines]
        is_en = [
            (ln.language or "").startswith("en")
            or not ln.text_en
            or ln.text_en.strip() == (ln.text_original or "").strip()
            for ln in lines
        ]
        orig_idx = [i for i, e in enumerate(is_en) if not e and (lines[i].text_original or "")]
        en_scores = orig_scores = None
        labels_en: tuple[str, ...] = ()
        labels_ml: tuple[str, ...] = ()
        t0 = time.monotonic()
        if cfg.backend != "none" and lines:
            from amm.core.config import get_settings
            from amm.ml.device import free_device_memory

            md = get_settings().amm_model_dir
            ctx.progress(0.05, f"loading {cfg.en_model}")
            m = self._model(md, cfg.en_model, cfg, ctx.batch(cfg.batch))
            try:
                labels_en = m.labels
                en_scores = m.predict(en_txt)
            finally:
                m.close()
                free_device_memory()
            ctx.check_cancelled()
            if orig_idx:
                ctx.progress(0.5, f"loading {cfg.multilingual_model}")
                m = self._model(md, cfg.multilingual_model, cfg, ctx.batch(cfg.batch))
                try:
                    labels_ml = m.labels
                    orig_scores = m.predict([lines[i].text_original for i in orig_idx])
                finally:
                    m.close()
                    free_device_memory()
        secs = time.monotonic() - t0
        orig_at = {i: k for k, i in enumerate(orig_idx)}
        recs: list[dict[str, Any]] = []
        for i, ln in enumerate(lines):
            recs.append({
                "id": int(ln.id), "idx": int(ln.idx), "start_s": float(ln.start_s),
                "end_s": float(ln.end_s), "kind": ln.kind, "language": ln.language,
                "en": None if en_scores is None or not en_txt[i] else _scores(labels_en,
                                                                            en_scores[i]),
                "original": None if orig_scores is None or i not in orig_at else _scores(
                    labels_ml, orig_scores[orig_at[i]]),
            })  # fmt: skip
        models = {"en": cfg.en_model, "original": cfg.multilingual_model} \
            if cfg.backend != "none" else {}  # fmt: skip
        with ctx.atomic(TEXT_JSON) as tmp:
            Path(tmp).write_text(json.dumps({"models": models, "lines": recs},
                                            separators=(",", ":")))  # fmt: skip
        with ctx.db() as s:
            for r in recs:
                s.execute(update(Utterance).where(Utterance.id == r["id"]).values(
                    text_emotion={} if not r["en"] else {"models": models, "en": r["en"],
                                                         "original": r["original"]}))  # fmt: skip
        tops = [max(r["en"], key=r["en"].get) for r in recs if r["en"]]
        common = sorted({t: tops.count(t) for t in tops}.items(), key=lambda kv: -kv[1])[:6]
        ctx.log(f"{len(tops)} lines (English), {len(orig_idx)} originals scored in {secs:.0f} s;"
                f" top labels {common}")  # fmt: skip
        return {
            "files": [TEXT_JSON],
            "text_json": TEXT_JSON,
            "models": models,
            "metrics": {
                "lines": len(recs),
                "english": len(tops),
                "original": len(orig_idx),
                "seconds": round(secs, 1),
                "top_labels": dict(common),
            },
        }

    @staticmethod
    def _model(md: Path, repo: str, cfg: TextEmotionConfig, batch: int) -> TextEmotionModel:
        try:
            from amm.ml.device import resolve_device

            return TextEmotionModel(md, repo, resolve_device(cfg.device), batch,
                                    cfg.max_tokens)  # fmt: skip
        except EmotionModelUnavailable as exc:
            raise NonRetryableError(str(exc)) from exc
