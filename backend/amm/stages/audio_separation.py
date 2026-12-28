"""audio_separation: Demucs stems for the whole film, in bounded memory, resumable per chunk.

Reads the 44.1 kHz stereo mix (`audio` stage) in `chunk_s` pieces with `context_s` of extra audio
on each side, separates each piece, and joins the kept parts with a short crossfade
(`amm.ml.separation`). Writes 16-bit stereo FLAC to `audio/stems/`:

* `vocals`, `drums`, `bass`, `other`: the model's sources;
* `music`: drums + bass + other (everything that is not voice: score, songs' backing, effects).

`dialogue` (vocals outside sung regions) needs the audio classes, so `audio_segmentation` writes it.

Resume: each chunk's output goes to `audio/stems/.parts/<stem>.<chunk>.flac` and the crossfade
tail to `.parts/tail.<chunk>.npy`; the checkpoint names the next chunk. A restarted worker carries
on from there. When all chunks are done the parts are joined into the final files and removed.
"""

from __future__ import annotations

import shutil
import time
from collections import deque
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from typing import Any, ClassVar, Literal

import numpy as np

from amm.ml import audio_io
from amm.ml.separation import Crossfader, Separator, load_separator, plan_chunks
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext

STEMS_DIR = "audio/stems"
PARTS_DIR = f"{STEMS_DIR}/.parts"
DERIVED = {"music": ("drums", "bass", "other")}


def stem_rel(name: str) -> str:
    return f"{STEMS_DIR}/{name}.flac"


class AudioSeparationConfig(StageConfig):
    speed_only: ClassVar[frozenset[str]] = frozenset({"hpss_threads"})

    backend: Literal["demucs", "hpss"]
    model: str
    device: Literal["auto", "mps", "cpu"]
    shifts: int  # Demucs random-shift averaging; 0 keeps the output deterministic
    overlap: float
    chunk_s: float
    context_s: float
    crossfade_s: float
    hpss_threads: int  # chunks separated at once by the approximate split (same output)


def _separated(
    sep: Separator, src: Any, chunks: list[Any], threads: int
) -> Iterator[tuple[Any, np.ndarray]]:
    """(chunk, separated audio) in order; up to `threads` chunks are worked on at once."""

    def one(ch: Any) -> np.ndarray:
        x = audio_io.read(src, ch.read_start, ch.read_end - ch.read_start)
        if x.shape[1] == 1:
            x = np.repeat(x, 2, axis=1)
        return sep.separate(x[:, :2])

    if threads <= 1:
        for ch in chunks:
            yield ch, one(ch)
        return
    todo = iter(chunks)
    pool = ThreadPoolExecutor(threads)
    try:
        ahead = deque((ch, pool.submit(one, ch)) for ch in islice(todo, threads))
        while ahead:
            ch, fut = ahead.popleft()
            out = fut.result()
            ahead.extend((nxt, pool.submit(one, nxt)) for nxt in islice(todo, 1))
            yield ch, out
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


@register
class AudioSeparationStage(Stage):
    name = "audio_separation"
    version = "1"
    depends_on = ("audio",)
    resource = "gpu-heavy"
    config_model = AudioSeparationConfig
    label = "Stems"
    description = "Demucs stems: vocals / drums / bass / other + music (chunked, MPS)"

    def discard_partial(self, ctx: StageContext) -> None:
        shutil.rmtree(ctx.path(PARTS_DIR), ignore_errors=True)

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AudioSeparationConfig = ctx.config
        audio = ctx.upstream["audio"]
        if not audio.get("has_audio"):
            ctx.log("no audio stream; no stems", "warning")
            return {"files": [], "has_audio": False, "stems": {}}
        src = ctx.path(audio["stereo_44k"])
        inf = audio_io.info(src)
        if inf.frames == 0:
            raise NonRetryableError("the audio track is empty")
        sr = inf.sample_rate

        ctx.progress(0.01, f"loading {cfg.model if cfg.backend == 'demucs' else cfg.backend}")
        sep = self._load(ctx, cfg, sr)
        if sep.sample_rate != sr:
            raise NonRetryableError(f"{sep.name} needs {sep.sample_rate} Hz audio, got {sr} Hz")
        names = [*sep.sources, *DERIVED]
        chunks = plan_chunks(inf.frames, sr, cfg.chunk_s, cfg.context_s, cfg.crossfade_s)
        overlap = (chunks[0].keep_end - chunks[1].keep_start) if len(chunks) > 1 else 0

        state = ctx.checkpoint()
        # resume only the same job: same fingerprint (model, chunking, input) and chunk plan
        same = state.get("fp") == ctx.config_hash and state.get("chunks") == len(chunks)
        start = int(state.get("next", 0)) if same and state.get("model") == sep.name else 0
        parts_dir = ctx.path(PARTS_DIR)
        if start == 0 and parts_dir.exists():
            shutil.rmtree(parts_dir)
        parts_dir.mkdir(parents=True, exist_ok=True)
        fader = Crossfader(overlap)
        if start > 0:
            tail = ctx.path(f"{PARTS_DIR}/tail.{start - 1:05d}.npy")
            fader.tail = np.load(tail) if tail.is_file() else None
            ctx.log(f"resuming separation at chunk {start + 1}/{len(chunks)}")

        t0 = time.monotonic()
        try:
            threads = cfg.hpss_threads if sep.name.startswith("hpss") else 1
            for ch, out in _separated(sep, src, chunks[start:], threads):
                ctx.check_cancelled()
                kept = out[:, ch.offset : ch.offset + (ch.keep_end - ch.keep_start)]
                kept = np.concatenate(
                    [kept, kept[[sep.sources.index(s) for s in DERIVED["music"]]].sum(0)[None]]
                )
                # all stems share the crossfade: stack them along channels for one Crossfader
                stacked = np.concatenate(list(kept), axis=1)
                final = fader.push(stacked, first=ch.idx == 0, last=ch.idx == len(chunks) - 1)
                for k, name in enumerate(names):
                    part = f"{PARTS_DIR}/{name}.{ch.idx:05d}.flac"
                    with ctx.atomic(part) as tmp, audio_io.FlacWriter(tmp, sr, 2) as w:
                        w.write(final[:, 2 * k : 2 * k + 2])
                if fader.tail is not None:
                    with (
                        ctx.atomic(f"{PARTS_DIR}/tail.{ch.idx:05d}.npy") as tmp,
                        open(tmp, "wb") as fh,
                    ):
                        np.save(fh, fader.tail)
                ctx.save_checkpoint(
                    {
                        "next": ch.idx + 1,
                        "model": sep.name,
                        "fp": ctx.config_hash,
                        "chunks": len(chunks),
                    }
                )
                done_s = ch.keep_end / sr
                speed = (done_s - chunks[start].keep_start / sr) / max(time.monotonic() - t0, 1e-6)
                ctx.progress(
                    0.02 + 0.9 * ch.keep_end / inf.frames,
                    f"separating {done_s / 60:.1f}/{inf.duration_s / 60:.1f} min "
                    f"({speed:.1f}x realtime, {sep.device})",
                )
        finally:
            sep.close()
        seconds = time.monotonic() - t0

        ctx.progress(0.93, "joining stem parts")
        files = []
        for name in names:
            rel = stem_rel(name)
            with ctx.atomic(rel) as tmp, audio_io.FlacWriter(tmp, sr, 2) as w:
                for ch in chunks:
                    ctx.check_cancelled()
                    w.write(audio_io.read(ctx.path(f"{PARTS_DIR}/{name}.{ch.idx:05d}.flac")))
                if w.frames != inf.frames:  # raised before the rename: no bad file in place
                    raise RuntimeError(f"{name}: {w.frames} samples, expected {inf.frames}")
            files.append(rel)
        shutil.rmtree(parts_dir, ignore_errors=True)
        ctx.clear_checkpoint()

        levels = {n: self._rms_db(ctx.path(stem_rel(n))) for n in names}
        ctx.log(
            f"{len(names)} stems from {inf.duration_s / 60:.1f} min "
            f"with {sep.name} on {sep.device} "
            f"({len(chunks)} chunks, {inf.duration_s / max(seconds, 1e-6):.1f}x realtime); RMS "
            + ", ".join(f"{n} {v:.0f} dBFS" for n, v in levels.items())
        )
        return {
            "files": files,
            "has_audio": True,
            "stems": {n: stem_rel(n) for n in names},
            "sources": list(sep.sources),
            "sample_rate": sr,
            "model": sep.name,
            "device": sep.device,
            "approximate": cfg.backend == "hpss",
            "rms_dbfs": levels,
            "metrics": {
                "model": sep.name,
                "device": sep.device,
                "chunks": len(chunks),
                "realtime_x": round(inf.duration_s / max(seconds, 1e-6), 2),
            },
        }

    @staticmethod
    def _rms_db(path: Any) -> float:
        db = audio_io.block_db_file(path, 1.0)
        return (
            float(audio_io.to_db(np.asarray([np.mean(10 ** (db / 10))]))[0]) if db.size else -100.0
        )

    def _load(self, ctx: StageContext, cfg: AudioSeparationConfig, sr: int) -> Separator:
        from amm.ml.device import resolve_device

        if cfg.backend == "hpss":
            ctx.log("hpss backend: approximate stems (no model)", "warning")
            return load_separator("hpss", "", "cpu", sr, 0, 0.0)
        device = resolve_device(cfg.device)
        try:
            return load_separator("demucs", cfg.model, device, sr, cfg.shifts, cfg.overlap)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            ctx.log(
                f"Could not load Demucs {cfg.model} ({exc}); using the approximate hpss stems. "
                "Rerun this stage once the model is available.",
                "warning",
            )
            return load_separator("hpss", "", "cpu", sr, 0, 0.0)
