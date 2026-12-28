"""inaSpeechSegmenter (CNN speech / music / noise / no-energy segmentation, INA) in a subprocess.

It runs on TensorFlow, which never shares a worker process with torch: the child prints JSON and
exits, so TF's memory is returned to the OS. Version 0.7.6 predates numpy 2 and Keras 3, so the
child uses legacy Keras (`tf-keras`, `TF_USE_LEGACY_KERAS=1`) and restores two numpy APIs its
dependencies call (`numpy.lib.pad`, and `vstack`/`hstack` of a generator in pyannote's Viterbi).

Labels: `speech`, `music`, `noise`, `noEnergy` (the `smn` VAD engine), no gender detection.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

INA_LABELS = ("speech", "music", "noise", "noEnergy")

_SCRIPT = r"""
import json, sys
import numpy as np
np.lib.pad = np.pad
def _seq(f):
    def g(tup, *a, **k):
        return f(tup if isinstance(tup, (list, tuple)) else list(tup), *a, **k)
    return g
np.vstack, np.hstack = _seq(np.vstack), _seq(np.hstack)
from inaSpeechSegmenter import Segmenter
seg = Segmenter(
    vad_engine="smn", detect_gender=False, ffmpeg=sys.argv[2], batch_size=int(sys.argv[3])
)
out = [[str(l), float(s), float(e)] for l, s, e in seg(sys.argv[1])]
sys.stdout.write("AMM-INA:" + json.dumps(out))
"""


class InaUnavailable(RuntimeError):
    """inaSpeechSegmenter could not run (not installed, or the child failed)."""


def available() -> bool:
    import importlib.util

    return all(importlib.util.find_spec(m) is not None for m in ("inaSpeechSegmenter", "tf_keras"))


def segment_long(
    wav: Path, max_s: float, work_dir: Path, on_progress: Callable[[float], None], **kw: Any
) -> list[tuple[str, float, float]]:
    """`segment`, in equal pieces when the file is longer than `max_s`: the child holds features
    for all of its input (about 0.45 GB per 1000 s on top of 3.5 GB)."""
    import soundfile as sf

    info = sf.info(str(wav))
    n = max(1, math.ceil(info.duration / max_s))
    if n == 1:
        return segment(wav, **kw)
    out: list[tuple[str, float, float]] = []
    step = math.ceil(info.frames / n)
    work_dir.mkdir(parents=True, exist_ok=True)
    piece = work_dir / "ina_piece.wav"
    try:
        for i in range(n):
            x, sr = sf.read(str(wav), start=i * step, frames=step, dtype="int16")
            sf.write(str(piece), x, sr, subtype="PCM_16")
            t0 = i * step / sr
            for lab, a, b in segment(piece, **kw):
                if out and out[-1][0] == lab and abs(out[-1][2] - (a + t0)) < 0.05:
                    out[-1] = (lab, out[-1][1], b + t0)  # the same segment across the cut
                else:
                    out.append((lab, a + t0, b + t0))
            on_progress((i + 1) / n)
    finally:
        piece.unlink(missing_ok=True)
    return out


def segment(
    wav: Path,
    *,
    ffmpeg: str = "ffmpeg",
    batch_size: int = 64,
    timeout_s: float = 3600,
    should_stop: Callable[[], bool] = lambda: False,
    on_pid: Callable[[int | None], None] = lambda pid: None,
) -> list[tuple[str, float, float]]:
    """[(label, start_s, end_s)] for the whole file."""
    if not available():
        raise InaUnavailable("inaSpeechSegmenter / tf-keras are not installed")
    env = {
        **os.environ,
        "TF_USE_LEGACY_KERAS": "1",
        "TF_CPP_MIN_LOG_LEVEL": "3",
        "CUDA_VISIBLE_DEVICES": "",
    }
    proc = subprocess.Popen(
        [sys.executable, "-c", _SCRIPT, str(wav), ffmpeg, str(batch_size)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    on_pid(proc.pid)
    t0 = time.monotonic()
    try:
        while True:
            try:  # keeps draining both pipes between polls, so a long output never blocks
                out, err = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if should_stop() or time.monotonic() - t0 > timeout_s:
                    proc.kill()
                    proc.communicate()
                    raise InaUnavailable("stopped" if should_stop() else "timed out") from None
    finally:
        on_pid(None)
    marker = out.rfind("AMM-INA:")
    if proc.returncode != 0 or marker < 0:
        tail = " ".join((err or "").strip().splitlines()[-2:])[:300]
        raise InaUnavailable(f"inaSpeechSegmenter failed (exit {proc.returncode}): {tail}")
    rows = json.loads(out[marker + len("AMM-INA:") :])
    return [(str(lab), float(s), float(e)) for lab, s, e in rows]
