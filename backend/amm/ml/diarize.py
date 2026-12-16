"""Speaker diarization backends.

- `pyannote`: pyannote/speaker-diarization-3.1 (gated on the HF hub: needs `HF_TOKEN` and the
  model's terms accepted). Gives overlapping turns.
- `wespeaker`: the open WeSpeaker ResNet34 speaker-embedding model (pyannote's packaging, not
  gated), one embedding per **ASR line**: lines of at least `line_min_s` are clustered
  (average-linkage cosine), shorter ones join the nearest cluster. Long lines are also scanned
  with sliding windows for a speaker change inside them. No overlap detection; every turn keeps
  its similarity and margin (best - second centroid) as a confidence.
- `mfcc`: the same clustering on MFCC statistics (weight-free; tests and last-resort fallback).

Line-level units beat 1.5 s windows on film audio: on Tears of Steel, windows gave 15 clusters
with one catch-all; lines gave 8 coherent ones (each named character stays in one cluster).

All return `Turn`s with raw cluster labels; `amm.services.transcript` maps them onto words.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.ml import audio_io
from amm.services.transcript import Turn

SR = 16000
Backend = Literal["pyannote", "wespeaker", "mfcc"]


class DiarizationUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ClusterConfig:
    threshold: float  # cosine distance for average-linkage clustering
    line_min_s: float  # lines at least this long are clustered; shorter ones are assigned
    max_embed_s: float  # a long line is embedded from its central this-many seconds
    min_speaker_s: float  # a cluster with less talk time is folded into the nearest one
    max_speakers: int | None
    window_s: float  # intra-line change scan: windows of this length…
    hop_s: float  # …every this many seconds…
    split_check_s: float  # …in lines at least this long
    split_min_s: float  # a different speaker must hold this long…
    split_margin: float  # …with at least this mean margin


@dataclass
class DiarizationResult:
    turns: list[Turn]
    backend: str
    overlap_capable: bool
    info: dict[str, Any]


# --------------------------------------------------------------------------------------------
# pyannote
# --------------------------------------------------------------------------------------------
def pyannote_diarize(
    path: Path, token: str | None, model: str, device: str, num_speakers: int | None = None
) -> DiarizationResult:
    if not token:
        raise DiarizationUnavailable("HF_TOKEN not set (pyannote models are gated)")
    import torch
    from pyannote.audio import Pipeline

    try:
        pipe = Pipeline.from_pretrained(model, token=token)
    except Exception as exc:
        raise DiarizationUnavailable(f"cannot load {model}: {exc}") from exc
    if pipe is None:
        raise DiarizationUnavailable(f"cannot load {model} (terms not accepted?)")
    pipe.to(torch.device(device))
    x = audio_io.read(path, mono=True, sr_out=SR)
    wav = torch.from_numpy(np.ascontiguousarray(x))[None, :]
    kw = {"num_speakers": num_speakers} if num_speakers else {}
    run: Any = pipe
    out = run({"waveform": wav, "sample_rate": SR}, **kw)
    ann: Any = getattr(out, "speaker_diarization", out)  # pyannote 4 DiarizeOutput, 3.x Annotation
    turns = [
        Turn(round(seg.start, 3), round(seg.end, 3), str(label))
        for seg, _, label in ann.itertracks(yield_label=True)
    ]
    del pipe
    return DiarizationResult(turns, f"pyannote:{model}", True, {"speakers": len(ann.labels())})


# --------------------------------------------------------------------------------------------
# line embeddings + clustering
# --------------------------------------------------------------------------------------------
def _read_segments(path: Path, wins: list[tuple[float, float]], max_s: float) -> list[np.ndarray]:
    """16 kHz mono audio of each window (the central `max_s` of longer ones)."""
    inf = audio_io.info(path)
    out: list[np.ndarray] = [np.zeros(0, np.float32)] * len(wins)
    order = sorted(range(len(wins)), key=lambda k: wins[k][0])
    i = 0
    while i < len(order):  # read contiguous spans (≤ 120 s) to avoid thousands of seeks
        j = i
        while j + 1 < len(order) and wins[order[j + 1]][1] - wins[order[i]][0] < 120.0:
            j += 1
        group = order[i : j + 1]
        lo = wins[group[0]][0]
        hi = max(wins[k][1] for k in group)
        x = audio_io.read(
            path,
            round(lo * inf.sample_rate),
            round((hi - lo) * inf.sample_rate) + 1,
            mono=True,
            sr_out=SR,
        )
        for k in group:
            a, b = wins[k]
            if b - a > max_s:
                a += (b - a - max_s) / 2
                b = a + max_s
            out[k] = np.asarray(x[round((a - lo) * SR) : round((b - lo) * SR)], np.float32)
        i = j + 1
    return out


def _read_windows(path: Path, wins: list[tuple[float, float]], length_s: float) -> np.ndarray:
    """[n, samples]: each window centred, zero-padded/cut to `length_s`."""
    n_out = round(length_s * SR)
    out = np.zeros((len(wins), n_out), np.float32)
    for k, seg in enumerate(_read_segments(path, wins, length_s)):
        seg = seg[:n_out]
        pad = (n_out - len(seg)) // 2
        out[k, pad : pad + len(seg)] = seg
    return out


def embed_segments(emb_fn: Embedder, segs: list[np.ndarray], quantum_s: float = 0.25) -> np.ndarray:
    """Embed variable-length segments without padding: segments are cropped (centrally) to a
    multiple of `quantum_s` and batched by that length. Padding a short line with silence
    makes every short line look alike."""
    q = round(quantum_s * SR)
    lens = [max(q, (len(x) // q) * q) for x in segs]
    out: np.ndarray | None = None
    for n in sorted(set(lens)):
        idx = [k for k, m in enumerate(lens) if m == n]
        batch = np.zeros((len(idx), n), np.float32)
        for r, k in enumerate(idx):
            x = segs[k]
            off = max(0, (len(x) - n) // 2)
            x = x[off : off + n]
            batch[r, : len(x)] = x
        e = emb_fn(batch)
        if out is None:
            out = np.zeros((len(segs), e.shape[1]), np.float32)
        out[idx] = e
    return out if out is not None else np.zeros((0, 0), np.float32)


class Embedder:
    def __init__(self, backend: Literal["wespeaker", "mfcc"], device: str) -> None:
        self.backend = backend
        self.device = device
        self._model: Any = None
        if backend == "wespeaker":
            import torch
            from pyannote.audio import Model

            try:
                model = Model.from_pretrained("pyannote/wespeaker-voxceleb-resnet34-LM")
            except Exception as exc:
                raise DiarizationUnavailable(f"cannot load WeSpeaker: {exc}") from exc
            if model is None:
                raise DiarizationUnavailable("cannot load WeSpeaker")
            self._model = model.eval().to(torch.device(device))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """[n, samples] → [n, d] (not normalised)."""
        if not len(x):
            return np.zeros((0, 256 if self.backend == "wespeaker" else 38), np.float32)
        if self.backend == "mfcc":
            return _mfcc(x)
        import torch

        # level-normalise so loud and quiet lines of one voice embed alike
        x = x / np.maximum(np.sqrt((x**2).mean(1, keepdims=True)), 1e-4) * 0.05
        out = []
        with torch.inference_mode():
            for b in range(0, len(x), 32):
                t = torch.from_numpy(np.ascontiguousarray(x[b : b + 32]))[:, None, :]
                out.append(self._model(t.to(self._model.device)).float().cpu().numpy())
        return np.concatenate(out)

    def close(self) -> None:
        self._model = None


def _mfcc(x: np.ndarray) -> np.ndarray:
    import librosa

    feats = []
    for w in x:
        if not np.any(w):
            feats.append(np.zeros(38, np.float32))
            continue
        m = librosa.feature.mfcc(y=w, sr=SR, n_mfcc=20, n_fft=512, hop_length=160)[1:]
        e = librosa.feature.rms(y=w, frame_length=512, hop_length=160)[0]
        keep = e > np.percentile(e, 30)
        m = m[:, keep] if keep.any() else m
        feats.append(np.concatenate([m.mean(1), m.std(1)]).astype(np.float32))
    return np.stack(feats)


def _unit(e: np.ndarray) -> np.ndarray:
    out: np.ndarray = e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    return out


def cluster_lines(
    emb: np.ndarray, dur: np.ndarray, cfg: ClusterConfig
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(labels, centroids, similarity to own centroid, margin) for every line. Lines of at
    least `line_min_s` define the clusters; shorter ones (and folded clusters) are assigned to
    the nearest centroid."""
    n = len(emb)
    if n == 0:
        z = np.zeros(0)
        return z.astype(int), np.zeros((0, emb.shape[1] if emb.ndim == 2 else 0)), z, z
    e = _unit(emb)
    core = dur >= cfg.line_min_s
    if core.sum() < 2:
        core = dur >= np.median(dur) if n >= 2 else np.ones(n, bool)
    labels = np.full(n, -1)
    if core.sum() == 1:
        labels[core] = 0
    else:
        from sklearn.cluster import AgglomerativeClustering

        labels[core] = AgglomerativeClustering(
            n_clusters=None, distance_threshold=cfg.threshold, metric="cosine", linkage="average"
        ).fit_predict(e[core])

    def centroids(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        ids = np.unique(labels[mask])
        c = np.stack([e[mask & (labels == i)].mean(0) for i in ids])
        return ids, _unit(c)

    # fold clusters with little talk time (or beyond max_speakers) into the nearest big one
    for _ in range(256):
        ids, c = centroids(core)
        talk = np.array([dur[core & (labels == i)].sum() for i in ids])
        small = [k for k in range(len(ids)) if talk[k] < cfg.min_speaker_s]
        if cfg.max_speakers is not None and len(ids) > cfg.max_speakers:
            small = sorted(set(small) | set(np.argsort(-talk)[cfg.max_speakers :].tolist()))
        big = [k for k in range(len(ids)) if k not in small]
        if not small or not big:
            break
        k = min(small, key=lambda q: talk[q])  # one at a time: centroids move
        labels[core & (labels == ids[k])] = ids[big[int(np.argmax(c[big] @ c[k]))]]
    ids, c = centroids(core)
    sims = e @ c.T
    best = np.argmax(sims, 1)
    srt = np.sort(sims, 1)
    margin = srt[:, -1] - (srt[:, -2] if sims.shape[1] > 1 else 0.0)
    labels = np.where(core, labels, ids[best])
    own = sims[np.arange(n), np.searchsorted(ids, labels)]
    return labels, c, own, margin


def line_diarize(
    path: Path,
    lines: list[tuple[float, float]],
    cfg: ClusterConfig,
    backend: Literal["wespeaker", "mfcc"],
    device: str,
    should_stop: Callable[[], bool] = lambda: False,
) -> DiarizationResult:
    if not lines:
        return DiarizationResult([], backend, False, {"lines": 0, "speakers": 0})
    emb_fn = Embedder(backend, device)
    try:
        embs = []
        for k in range(0, len(lines), 512):
            if should_stop():
                raise InterruptedError
            embs.append(
                embed_segments(emb_fn, _read_segments(path, lines[k : k + 512], cfg.max_embed_s))
            )
        emb = np.concatenate(embs)
        dur = np.array([b - a for a, b in lines])
        labels, cents, own, margin = cluster_lines(emb, dur, cfg)
        ids = np.unique(labels)
        turns: list[Turn] = []
        splits = 0
        for i, (a, b) in enumerate(lines):
            if should_stop():
                raise InterruptedError
            spans = [(a, b, int(labels[i]), float(margin[i]))]
            if b - a >= cfg.split_check_s and len(ids) > 1:
                found = _split_line(emb_fn, path, a, b, int(labels[i]), ids, cents, cfg)
                if len(found) > 1:
                    spans, splits = found, splits + 1
            for lo, hi, lab, m in spans:
                turns.append(Turn(round(lo, 3), round(hi, 3), f"spk{lab}", round(m, 3)))
    finally:
        emb_fn.close()
    return DiarizationResult(
        turns,
        backend,
        False,
        {
            "lines": len(lines),
            "clustered": int((dur >= cfg.line_min_s).sum()),
            "speakers": len(ids),
            "intra_line_splits": splits,
            "median_margin": round(float(np.median(margin)), 3),
            "median_similarity": round(float(np.median(own)), 3),
        },
    )


def _split_line(
    emb_fn: Embedder,
    path: Path,
    a: float,
    b: float,
    own: int,
    ids: np.ndarray,
    cents: np.ndarray,
    cfg: ClusterConfig,
) -> list[tuple[float, float, int, float]]:
    """Sliding windows over a long line; a run of windows nearer another centroid for at least
    `split_min_s` with mean margin ≥ `split_margin` starts a new span."""
    n = max(2, math.floor((b - a - cfg.window_s) / cfg.hop_s) + 1)
    starts = [a + k * cfg.hop_s for k in range(n) if a + k * cfg.hop_s + cfg.window_s <= b + 1e-6]
    if len(starts) < 2:
        return [(a, b, own, 0.0)]
    wins = [(t, t + cfg.window_s) for t in starts]
    e = _unit(emb_fn(_read_windows(path, wins, cfg.window_s)))
    sims = e @ cents.T
    lab = ids[np.argmax(sims, 1)]
    srt = np.sort(sims, 1)
    mar = srt[:, -1] - srt[:, -2]
    # runs of one label
    runs: list[list[int]] = []
    for k in range(len(lab)):
        if runs and lab[runs[-1][0]] == lab[k]:
            runs[-1].append(k)
        else:
            runs.append([k])
    spans: list[tuple[float, float, int, float]] = []
    for r in runs:
        lo, hi = wins[r[0]][0], wins[r[-1]][1]
        lab_r, m = int(lab[r[0]]), float(np.mean(mar[r]))
        strong = hi - lo >= cfg.split_min_s and m >= cfg.split_margin
        if spans and (not strong or lab_r == spans[-1][2]):
            p = spans[-1]
            spans[-1] = (p[0], hi, p[2], min(p[3], m))
        else:
            spans.append((lo, hi, lab_r if strong else own, m))
    # spans overlap by window - hop: cut at midpoints, clamp to the line
    out = []
    for k, (lo, hi, lab_k, m) in enumerate(spans):
        lo = a if k == 0 else (lo + spans[k - 1][1]) / 2
        hi = b if k == len(spans) - 1 else (hi + spans[k + 1][0]) / 2
        out.append((lo, hi, lab_k, m))
    return out
