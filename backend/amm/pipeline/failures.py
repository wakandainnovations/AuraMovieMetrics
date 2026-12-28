"""Failures the runner treats specially: out of memory (retry smaller) and disk full (stop)."""

from __future__ import annotations

import errno
import shutil
from pathlib import Path

from amm.pipeline.stage import NonRetryableError

_OOM = (
    "out of memory",
    "outofmemory",  # Metal: kIOGPUCommandBufferCallbackErrorOutOfMemory
    "cannot allocate memory",
    "insufficient memory",
    "unable to allocate",  # numpy
)
_DISK = ("no space left on device", "disk quota exceeded")


def _chain(exc: BaseException | None) -> list[BaseException]:
    out: list[BaseException] = []
    while exc is not None and exc not in out:
        out.append(exc)
        exc = exc.__cause__ or exc.__context__
    return out


def is_oom(exc: BaseException) -> bool:
    return any(
        isinstance(e, MemoryError) or any(m in str(e).lower() for m in _OOM) for e in _chain(exc)
    )


def is_disk_full(exc: BaseException) -> bool:
    """ENOSPC from Python, or ffmpeg's own message (it reports the error, not the errno)."""
    return any(
        (isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT))
        or any(m in str(e).lower() for m in _DISK)
        for e in _chain(exc)
    )


class DiskFullError(NonRetryableError):
    """Retrying cannot help until space is freed; a later retry resumes from the last checkpoint."""

    @classmethod
    def from_error(cls, data_dir: Path, exc: BaseException) -> DiskFullError:
        err = cls(f"the disk with {data_dir} is full. Free some space, then retry: {exc}")
        err.__cause__ = exc
        return err


def free_gb(path: Path) -> float:
    """Free space on the disk that holds `path` (which may not exist yet)."""
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1024**3


def check_disk(data_dir: Path, min_free_gb: float) -> None:
    free = free_gb(data_dir)
    if free < min_free_gb:
        raise DiskFullError(
            f"only {free:.1f} GB free on the disk with {data_dir} (at least {min_free_gb:g} GB "
            "needed). Free some space, then retry: finished stages are kept"
        )
