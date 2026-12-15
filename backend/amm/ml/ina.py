"""inaSpeechSegmenter (CNN speech / music / noise / no-energy segmentation, INA) in a subprocess.

It runs on TensorFlow, which never shares a worker process with torch: the child prints JSON and
exits, so TF's memory is returned to the OS. Version 0.7.6 predates numpy 2 and Keras 3, so the
child uses legacy Keras (`tf-keras`, `TF_USE_LEGACY_KERAS=1`) and restores two numpy APIs its
dependencies call (`numpy.lib.pad`, and `vstack`/`hstack` of a generator in pyannote's Viterbi).

Labels: `speech`, `music`, `noise`, `noEnergy` (the `smn` VAD engine), no gender detection.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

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
