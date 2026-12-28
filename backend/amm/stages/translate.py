"""translate: English for every non-English utterance, batched by scene.

Providers: `whisper` (Whisper's translate task on the utterance audio), `claude` / `ollama`
(an LLM per scene through `amm.llm`), `passthrough` (English lines only; tests). `auto` picks
Claude when `ANTHROPIC_API_KEY` is set, else Whisper.

LLM responses are cached under `llm/` in the movie dir (content hash), so a rerun costs nothing.
Whisper results are checkpointed per window group. English lines keep their own text.
"""

from __future__ import annotations

import json
import time
from functools import partial
from typing import Any, Literal

from sqlalchemy import select

from amm.core.config import Settings, get_settings
from amm.db.models import Scene, Utterance
from amm.ml import audio_io
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import translation as tl
from amm.taxonomy.speech import load_speech, speech_taxonomy_hash

SUMMARY = "speech/translation.json"


class TranslateConfig(StageConfig):
    provider: Literal["auto", "whisper", "claude", "ollama", "passthrough"]
    model: str | None
    window_max_s: float
    gap_s: float
    context_lines: int
    max_lines_per_call: int


def resolve_provider(cfg: TranslateConfig) -> str:
    if cfg.provider != "auto":
        return cfg.provider
    return _chosen_llm(get_settings()) or "whisper"


def _chosen_llm(settings: Settings) -> str | None:
    """The language model the user set up. Not `auto_provider`: a small local model nobody chose
    translates worse than the speech model."""
    if settings.amm_llm_provider == "claude":
        return "claude" if settings.anthropic_api_key else None
    return settings.amm_llm_provider if settings.amm_llm_provider != "none" else None


def _window_progress(ctx: StageContext, lo: int, total: int, i: int) -> None:
    ctx.progress((lo + i + 1) / max(1, total), f"window {lo + i + 1}/{total}")


@register
class TranslateStage(Stage):
    name = "translate"
    version = "1"
    depends_on = ("audio_separation", "audio_segmentation", "asr", "diarization", "scenes")
    resource = "gpu-heavy"
    config_model = TranslateConfig
    label = "Translation"
    description = "English per utterance (Whisper translate or an LLM), batched by scene"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        # the provider `auto` resolves to depends on whether a key is set
        return {
            "speech_taxonomy": speech_taxonomy_hash(),
            "llm_key": "set" if get_settings().anthropic_api_key else "unset",
            "prompt": tl.PROMPT_VERSION,
        }

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: TranslateConfig = ctx.config
        provider = resolve_provider(cfg)
        tax = load_speech()
        t0 = time.monotonic()
        with ctx.db() as s:
            rows = list(
                s.scalars(
                    select(Utterance)
                    .where(Utterance.movie_id == ctx.movie.id)
                    .order_by(Utterance.start_s, Utterance.id)
                )
            )
            scenes = [
                (r.start_s, r.end_s)
                for r in s.scalars(
                    select(Scene).where(Scene.movie_id == ctx.movie.id).order_by(Scene.idx)
                )
            ]
        utts = [
            tl.Utt(
                r.id,
                r.start_s,
                r.end_s,
                r.kind,
                r.language,
                r.speaker_cluster,
                r.text_original,
                r.text_roman,
            )
            for r in rows
        ]
        groups = tl.group_by_scene(utts, scenes)
        need = [u for u in utts if tl.needs_translation(u)]
        ctx.log(
            f"{len(need)} of {len(utts)} utterances need English; {len(groups)} scene groups; "
            f"provider {provider}"
        )

        results: dict[int, tl.Result] = {}
        if need and provider == "whisper":
            results = self._whisper(ctx, cfg, groups)
        elif need and provider in ("claude", "ollama"):
            results = self._llm(ctx, cfg, provider, groups, tax)
        elif need:
            results = {u.id: tl.Result(None, {"source": "none"}) for u in need}

        # persist
        done = 0
        with ctx.db() as s:
            for r in s.scalars(select(Utterance).where(Utterance.movie_id == ctx.movie.id)):
                if r.language == "en":
                    r.text_en = r.text_original
                    r.data = {**r.data, "translation": {"source": "original"}}
                    continue
                res = results.get(r.id)
                r.text_en = res.en if res else None
                r.data = {**r.data, "translation": res.info if res else {}}
                done += bool(res and res.en)
        missing = len(need) - done
        summary = {
            "provider": provider,
            "utterances": len(utts),
            "translated": done,
            "missing": missing,
            "english_original": sum(u.language == "en" for u in utts),
            "seconds": round(time.monotonic() - t0, 1),
        }
        with ctx.atomic(SUMMARY) as tmp:
            tmp.write_text(json.dumps(summary))
        ctx.clear_checkpoint()
        ctx.log(
            f"translated {done}/{len(need)} via {provider} in {summary['seconds']} s"
            + (f"; {missing} without English" if missing else "")
        )
        return {
            "files": [SUMMARY],
            **summary,
            "metrics": {k: summary[k] for k in ("provider", "translated", "missing", "seconds")},
        }

    # ----------------------------------------------------------------------------------------
    def _whisper(
        self, ctx: StageContext, cfg: TranslateConfig, groups: list[list[tl.Utt]]
    ) -> dict[int, tl.Result]:
        from amm.ml.asr import SAMPLE_RATE, AsrUnavailable, load_asr

        wh = ctx.upstream["asr"].get("whisper") or {}
        pad = 0.1
        seg = ctx.upstream["audio_segmentation"]
        stems = {
            "dialogue": ctx.path(seg["stems"]["dialogue"]),
            "lyrics": ctx.path(
                seg.get("lyrics_audio") or ctx.upstream["audio_separation"]["stems"]["vocals"]
            ),
        }
        infos = {k: audio_io.info(v) for k, v in stems.items()}

        def read(u: tl.Utt, a: float, b: float) -> Any:
            k = "lyrics" if u.kind == "lyrics" else "dialogue"
            inf = infos[k]
            return audio_io.read(
                stems[k],
                round(a * inf.sample_rate),
                round((b - a) * inf.sample_rate),
                mono=True,
                sr_out=SAMPLE_RATE,
            )

        windows = [w for g in groups for w in tl.plan_windows(g, cfg.window_max_s, cfg.gap_s, pad)]
        state = ctx.checkpoint()
        done = int(state.get("windows_done", 0))
        results = {int(k): tl.Result(v[0], v[1]) for k, v in (state.get("results") or {}).items()}
        try:
            backend: Literal["auto", "mlx", "faster"] = (
                "mlx"
                if wh.get("backend") == "mlx"
                else "faster"
                if wh.get("backend") == "faster"
                else "auto"
            )
            model = load_asr(
                backend,
                wh.get("mlx_model", "mlx-community/whisper-large-v3-mlx"),
                wh.get("faster_model", "large-v3"),
                on_fallback=lambda m: ctx.log(f"ASR backend fallback: {m}", "warning"),
            )
        except AsrUnavailable as exc:
            raise NonRetryableError(f"no Whisper model for translation: {exc}") from exc
        try:
            step = 20
            for lo in range(done, len(windows), step):
                part = windows[lo : lo + step]
                got = tl.whisper_translate(
                    model,
                    part,
                    read,
                    gap_s=cfg.gap_s,
                    pad_s=pad,
                    temperatures=tuple(wh.get("temperatures", (0.0, 0.2, 0.4))),
                    should_stop=lambda: ctx.cancelled,
                    on_window=partial(_window_progress, ctx, lo, len(windows)),
                )
                results.update(got)
                ctx.save_checkpoint(
                    {
                        "windows_done": lo + len(part),
                        "results": {str(k): [v.en, v.info] for k, v in results.items()},
                    }
                )
        except InterruptedError:
            ctx.check_cancelled()
            raise
        finally:
            model.close()
        return results

    def _llm(
        self,
        ctx: StageContext,
        cfg: TranslateConfig,
        provider_name: str,
        groups: list[list[tl.Utt]],
        tax: Any,
    ) -> dict[int, tl.Result]:
        from amm.llm import LLMUnavailable, get_provider

        try:
            provider = get_provider(provider_name, get_settings(), model=cfg.model)
        except LLMUnavailable as exc:
            raise NonRetryableError(str(exc)) from exc
        names = {lang.code: lang.name for lang in tax.languages}
        try:
            return tl.llm_translate(
                provider,
                groups,
                language_names=names,
                context_lines=cfg.context_lines,
                max_lines=cfg.max_lines_per_call,
                cache_dir=ctx.path("llm/translate"),
                movie_id=ctx.movie.id,
                sessions=ctx._sessions,
                should_stop=lambda: ctx.cancelled,
                on_group=lambda i: ctx.progress((i + 1) / max(1, len(groups)), f"scene {i + 1}"),
            )
        except InterruptedError:
            ctx.check_cancelled()
            raise
        except LLMUnavailable as exc:
            raise NonRetryableError(str(exc)) from exc
