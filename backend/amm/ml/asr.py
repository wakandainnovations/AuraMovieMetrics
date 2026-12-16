"""Whisper backends behind one small interface.

- `mlx`: mlx-whisper (Apple Silicon GPU), default `mlx-community/whisper-large-v3-mlx`.
- `faster`: faster-whisper (CTranslate2, CPU int8) — the fallback off Apple Silicon or when mlx
  cannot load.

Both take 16 kHz mono float32 audio of at most ~30 s (the caller cuts VAD chunks), return
segments with word timestamps (cross-attention DTW) and expose the full language distribution
so the caller can restrict detection to the film's candidate languages.
"""

from __future__ import annotations

import gc
import platform
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import numpy as np

SAMPLE_RATE = 16000
Task = Literal["transcribe", "translate"]


@dataclass
class RawWord:
    start: float
    end: float
    text: str
    prob: float


@dataclass
class RawSegment:
    start: float
    end: float
    text: str
    avg_logprob: float
    no_speech_prob: float
    compression_ratio: float
    temperature: float
    words: list[RawWord] = field(default_factory=list)


@dataclass(frozen=True)
class DecodeOptions:
    temperatures: tuple[float, ...] = (0.0, 0.2, 0.4)
    compression_ratio_threshold: float | None = 2.4
    logprob_threshold: float | None = -1.0
    no_speech_threshold: float | None = 0.6
    word_timestamps: bool = True
    initial_prompt: str | None = None
    beam_size: int | None = None


class AsrModel(Protocol):
    name: str

    def detect_language(self, audio: np.ndarray) -> dict[str, float]: ...

    def transcribe(
        self, audio: np.ndarray, *, language: str, task: Task, opts: DecodeOptions
    ) -> list[RawSegment]: ...

    def close(self) -> None: ...


class AsrUnavailable(RuntimeError):
    pass


def _pad30(audio: np.ndarray) -> np.ndarray:
    n = 30 * SAMPLE_RATE
    a = audio[:n].astype(np.float32, copy=False)
    return np.pad(a, (0, n - len(a))) if len(a) < n else a


MLX_CACHE_LIMIT = 512 * 1024**2


# --------------------------------------------------------------------------------------------
# mlx-whisper
# --------------------------------------------------------------------------------------------
class MlxWhisper:
    def __init__(self, repo: str, lang_repo: str | None = None) -> None:
        try:
            import mlx.core as mx
            from mlx_whisper.transcribe import ModelHolder
        except ImportError as exc:  # not Apple Silicon / not installed
            raise AsrUnavailable(f"mlx-whisper not importable: {exc}") from exc
        self.repo = repo
        self.name = f"mlx:{repo.rsplit('/', 1)[-1]}"
        self._mx = mx
        # MLX keeps freed GPU buffers for reuse. Every chunk has its own length, so the
        # buffers rarely fit again and the cache only grows: a full film reached a 12 GB
        # footprint and swapped the machine to a halt. Cap it, and empty it after each chunk.
        mx.set_cache_limit(MLX_CACHE_LIMIT)
        try:
            self._model = ModelHolder.get_model(repo, mx.float16)
        except Exception as exc:  # download / weights errors
            raise AsrUnavailable(f"cannot load {repo}: {exc}") from exc
        # an optional separate (bigger) model for language ID only, e.g. turbo decodes while
        # large-v3 decides the language (turbo's language ID is weak on Indic languages)
        self._lang_model = self._model
        if lang_repo and lang_repo != repo:
            from mlx_whisper.load_models import load_model

            try:
                self._lang_model = load_model(lang_repo, mx.float16)
            except Exception as exc:
                raise AsrUnavailable(f"cannot load {lang_repo}: {exc}") from exc
            self.name += f"+lid:{lang_repo.rsplit('/', 1)[-1]}"

    def detect_language(self, audio: np.ndarray) -> dict[str, float]:
        from mlx_whisper.audio import log_mel_spectrogram

        mx = self._mx
        m = self._lang_model
        mel = log_mel_spectrogram(mx.array(_pad30(audio)), n_mels=m.dims.n_mels)
        _, probs = m.detect_language(mel.astype(mx.float16))
        return {str(k): float(v) for k, v in probs.items()}

    def transcribe(
        self, audio: np.ndarray, *, language: str, task: Task, opts: DecodeOptions
    ) -> list[RawSegment]:
        import mlx_whisper

        kw: dict[str, Any] = {}
        if opts.beam_size:
            kw["beam_size"] = opts.beam_size
        r = mlx_whisper.transcribe(
            audio.astype(np.float32, copy=False),
            path_or_hf_repo=self.repo,
            language=language,
            task=task,
            temperature=opts.temperatures,
            compression_ratio_threshold=opts.compression_ratio_threshold,
            logprob_threshold=opts.logprob_threshold,
            no_speech_threshold=opts.no_speech_threshold,
            condition_on_previous_text=False,
            initial_prompt=opts.initial_prompt,
            word_timestamps=opts.word_timestamps,
            verbose=None,
            **kw,
        )
        self._mx.clear_cache()
        return [_from_dict(s) for s in r.get("segments", [])]

    def memory(self) -> dict[str, float]:
        """GB in use / held in MLX's buffer cache / peak, for the stage log."""
        mx = self._mx
        g = 1024**3
        return {
            "active_gb": round(mx.get_active_memory() / g, 2),
            "cache_gb": round(mx.get_cache_memory() / g, 2),
            "peak_gb": round(mx.get_peak_memory() / g, 2),
        }

    def close(self) -> None:
        from mlx_whisper.transcribe import ModelHolder

        ModelHolder.model = None
        ModelHolder.model_path = None
        self._model = None
        self._lang_model = None
        gc.collect()
        self._mx.clear_cache()


def _from_dict(s: dict[str, Any]) -> RawSegment:
    return RawSegment(
        start=float(s["start"]),
        end=float(s["end"]),
        text=str(s["text"]).strip(),
        avg_logprob=float(s.get("avg_logprob", 0.0)),
        no_speech_prob=float(s.get("no_speech_prob", 0.0)),
        compression_ratio=float(s.get("compression_ratio", 0.0)),
        temperature=float(s.get("temperature", 0.0)),
        words=[
            RawWord(float(w["start"]), float(w["end"]), str(w["word"]), float(w["probability"]))
            for w in s.get("words") or []
        ],
    )


# --------------------------------------------------------------------------------------------
# faster-whisper
# --------------------------------------------------------------------------------------------
class FasterWhisper:
    def __init__(self, model: str, compute_type: str = "int8") -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise AsrUnavailable(f"faster-whisper not importable: {exc}") from exc
        self.name = f"faster:{model}"
        try:
            self._model = WhisperModel(model, device="cpu", compute_type=compute_type)
        except Exception as exc:
            raise AsrUnavailable(f"cannot load faster-whisper {model}: {exc}") from exc

    def detect_language(self, audio: np.ndarray) -> dict[str, float]:
        _, _, probs = self._model.detect_language(audio=_pad30(audio))
        return {str(k): float(v) for k, v in probs}

    def transcribe(
        self, audio: np.ndarray, *, language: str, task: Task, opts: DecodeOptions
    ) -> list[RawSegment]:
        segs, _ = self._model.transcribe(
            audio.astype(np.float32, copy=False),
            language=language,
            task=task,
            temperature=list(opts.temperatures),
            compression_ratio_threshold=opts.compression_ratio_threshold,
            log_prob_threshold=opts.logprob_threshold,
            no_speech_threshold=opts.no_speech_threshold,
            condition_on_previous_text=False,
            initial_prompt=opts.initial_prompt,
            word_timestamps=opts.word_timestamps,
            vad_filter=False,
            beam_size=opts.beam_size or 5,
        )
        return [
            RawSegment(
                start=float(s.start),
                end=float(s.end),
                text=s.text.strip(),
                avg_logprob=float(s.avg_logprob),
                no_speech_prob=float(s.no_speech_prob),
                compression_ratio=float(s.compression_ratio),
                temperature=float(s.temperature or 0.0),
                words=[
                    RawWord(float(w.start), float(w.end), w.word, float(w.probability))
                    for w in s.words or []
                ],
            )
            for s in segs
        ]

    def close(self) -> None:
        self._model = None
        gc.collect()


def apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def load_asr(
    backend: Literal["auto", "mlx", "faster"],
    mlx_repo: str,
    faster_model: str,
    on_fallback: Any = None,
    lang_repo: str | None = None,
) -> AsrModel:
    """`auto`: mlx on Apple Silicon, else faster-whisper; a failed mlx load falls back too."""
    order: Sequence[str] = (
        ("mlx", "faster")
        if backend == "mlx" or (backend == "auto" and apple_silicon())
        else ("faster",)
    )
    errors: list[str] = []
    for b in order:
        try:
            return MlxWhisper(mlx_repo, lang_repo) if b == "mlx" else FasterWhisper(faster_model)
        except AsrUnavailable as exc:
            errors.append(str(exc))
            if on_fallback:
                on_fallback(str(exc))
    raise AsrUnavailable("; ".join(errors))
