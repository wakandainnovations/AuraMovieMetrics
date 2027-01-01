"""Restart a long-running worker when the code on disk changes.

`amm serve --reload` follows code changes but a worker is its own process. Modules it imported at
start stay as they were, while a stage's lazy imports read today's files: the mix fails with errors
such as "cannot import name …". So between jobs the worker compares the files and, when they
changed and load cleanly, replaces itself (same process id, same arguments).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parents[1]
SUFFIXES = {".py", ".yaml", ".md"}  # code, taxonomies and profiles, prompts
CHECK = (
    "from amm.pipeline import default_registry\n"
    "from amm.pipeline.profiles import get_pipeline_config\n"
    "from amm.pipeline import worker\n"
    "from amm.services import personas, watched_learning\n"
    "get_pipeline_config().validate(default_registry())\n"
)

Fingerprint = dict[str, tuple[int, int]]


def fingerprint(root: Path = PACKAGE_DIR) -> Fingerprint:
    """Modification time and size of every source file under `root`."""
    out: Fingerprint = {}
    for path in root.rglob("*"):
        if path.suffix not in SUFFIXES:
            continue
        try:
            st = path.stat()
        except FileNotFoundError:  # a merge or an editor is replacing it
            continue
        out[str(path)] = (st.st_mtime_ns, st.st_size)
    return out


def load_error() -> str | None:
    """Why a fresh process cannot load the code on disk; None when it can."""
    try:
        res = subprocess.run(
            [sys.executable, "-c", CHECK], capture_output=True, text=True, timeout=120
        )
    except subprocess.TimeoutExpired:
        return "loading the code took over 2 minutes"
    if res.returncode == 0:
        return None
    return (res.stderr.strip().splitlines() or [f"exit code {res.returncode}"])[-1]


def restart() -> None:
    """Replace this process with a fresh one."""
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])


class CodeWatch:
    """What the worker was started with, against what is on disk now."""

    def __init__(self, root: Path = PACKAGE_DIR) -> None:
        self.root = root
        self.started_with = fingerprint(root)
        self._rejected: Fingerprint | None = None

    def changed(self) -> bool:
        return fingerprint(self.root) != self.started_with

    def ready(self) -> bool:
        """The changed code loads, and did not change again while that was checked. Code that does
        not load is reported once, then checked again only after the next edit."""
        found = fingerprint(self.root)
        if found == self._rejected:
            return False
        error = load_error()
        if fingerprint(self.root) != found:
            return False  # still being written; look again at the next poll
        if error:
            self._rejected = found
            log.error("the code changed but does not load, so no job is started: %s", error)
            return False
        return True
