"""Per-movie artifact directories and path safety.

Every file we write or serve lives under `AMM_DATA_DIR/<movie_id>/`. Paths coming from requests or
stage code are resolved and must stay inside that tree; the user's source movie is never a target.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class UnsafePathError(ValueError):
    """A path escaped the data directory (or pointed at a source file)."""


def movie_dir(data_dir: Path, movie_id: int) -> Path:
    return data_dir.resolve() / str(int(movie_id))


def safe_child(base: Path, rel: str | Path) -> Path:
    """Resolve `rel` under `base`, refusing anything that escapes it (`..`, absolute, symlinks)."""
    base_r = base.resolve()
    rel_p = Path(rel)
    if rel_p.is_absolute():
        raise UnsafePathError(f"absolute path not allowed: {rel}")
    target = (base_r / rel_p).resolve()
    if target != base_r and not target.is_relative_to(base_r):
        raise UnsafePathError(f"path escapes {base_r}: {rel}")
    return target


def ensure_not_source(target: Path, source: Path) -> None:
    """Belt and braces: an output must never be the user's source file."""
    try:
        same = target.resolve() == source.resolve() or (
            target.exists() and source.exists() and os.path.samefile(target, source)
        )
    except OSError:
        same = False
    if same:
        raise UnsafePathError("refusing to write to the source movie file")


@contextmanager
def atomic_output(target: Path) -> Iterator[Path]:
    """Yield a temp path next to `target`; rename it into place only if the block succeeds.

    A killed or failed writer therefore never leaves a half-written file under the final name.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=f".partial{target.suffix}", dir=target.parent
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        yield tmp
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def sweep_partials(movie_dir: Path) -> list[Path]:
    """Delete temp files `atomic_output` left behind when its writer was killed (SIGKILL/crash).

    Only safe while nothing else writes to this movie dir: one job per movie at a time.
    """
    removed: list[Path] = []
    if not movie_dir.is_dir():
        return removed
    for p in movie_dir.rglob(".*.partial*"):
        if p.is_file() and not p.is_symlink():
            p.unlink(missing_ok=True)
            removed.append(p)
    return removed
