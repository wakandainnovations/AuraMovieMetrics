"""Host checks shared by /api/health and `amm doctor`: ffmpeg, compute device, disk."""

from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

FFMPEG_INSTALL_HINT = "brew install ffmpeg"


def ffmpeg_status() -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True, "install_hint": None}
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        version = None
        if path:
            try:
                first = subprocess.run(
                    [path, "-version"], capture_output=True, text=True, timeout=5, check=False
                ).stdout.splitlines()
                version = first[0].split(" ")[2] if first else None
            except (OSError, subprocess.SubprocessError, IndexError):
                version = None
        else:
            out["ok"] = False
            out["install_hint"] = FFMPEG_INSTALL_HINT
        out[tool] = {"path": path, "version": version}
    return out


def device_status() -> dict[str, Any]:
    """Torch is not a P01 dependency; without it report whether the host is MPS-capable."""
    apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
    try:
        import torch

        mps = bool(torch.backends.mps.is_available())
        return {
            "device": "mps" if mps else "cpu",
            "torch": str(torch.__version__),
            "mps_capable": apple_silicon,
        }
    except ImportError:
        return {"device": "cpu", "torch": None, "mps_capable": apple_silicon}


def disk_status(data_dir: Path, warn_below_gb: float = 50.0) -> dict[str, Any]:
    probe = data_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    free_gb = round(usage.free / 1024**3, 1)
    return {
        "path": str(data_dir),
        "exists": data_dir.exists(),
        "free_gb": free_gb,
        "total_gb": round(usage.total / 1024**3, 1),
        "ok": free_gb >= warn_below_gb,
        "warn_below_gb": warn_below_gb,
    }
