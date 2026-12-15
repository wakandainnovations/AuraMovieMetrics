"""Device selection for torch models: `auto` | `mps` | `cpu`.

Some torch/macOS pairs crash inside MPS with an uncaught Objective-C exception (torch 2.15 on
macOS 14.3: `-[MPSNDArray initWithBuffer:offset:descriptor:]`, a macOS 15 API). The exception kills
the whole process, which `try/except` cannot catch, and would take the worker down with it. So
before the first MPS use, `mps_usable()` runs the ops our models need (3-D Linear, conv2d,
layer norm, attention) in a **subprocess**, once per process. If that child dies, we use the CPU.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from functools import lru_cache
from typing import Literal

log = logging.getLogger(__name__)

DevicePref = Literal["auto", "mps", "cpu"]

_PROBE = """
import torch, torch.nn.functional as F
d = "mps"
x = torch.randn(2, 64, 96, device=d)
y = torch.nn.Linear(96, 192).to(d)(x)
y = F.layer_norm(y, (192,))
q = y.view(2, 4, 64, 48)
y = F.scaled_dot_product_attention(q, q, q)
z = F.conv2d(torch.randn(8, 3, 27, 48, device=d), torch.randn(16, 3, 3, 3, device=d), padding=1)
z = F.conv2d(z.view(2, 16, 4, 27 * 48), torch.randn(8, 16, 3, 1, device=d), padding=(2, 0),
             dilation=(2, 1))
torch.mps.synchronize()
print("ok", float(y.sum().cpu()) == float(y.sum().cpu()), z.shape[1])
"""


@lru_cache(maxsize=1)
def mps_usable() -> bool:
    try:
        import torch

        if not torch.backends.mps.is_available():
            return False
    except Exception:
        return False
    try:
        res = subprocess.run(
            [sys.executable, "-c", _PROBE], capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("MPS probe failed to run (%s); using the CPU", exc)
        return False
    ok = res.returncode == 0 and res.stdout.startswith("ok")
    if not ok:
        tail = (res.stderr or "").strip().splitlines()[:1]
        log.warning("MPS probe crashed (exit %s, %s); using the CPU", res.returncode, tail)
    return ok


def resolve_device(pref: DevicePref) -> str:
    """The device to load a model on. `mps` falls back to the CPU when the probe fails."""
    if pref == "cpu":
        return "cpu"
    return "mps" if mps_usable() else "cpu"


def free_device_memory() -> None:
    import gc

    gc.collect()
    try:
        import torch

        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # pragma: no cover - best effort
        pass
