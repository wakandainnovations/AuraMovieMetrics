"""Stage base class and the context a stage runs with.

A stage is a versioned, idempotent unit of work over one movie. It declares:

- `name`, `version` (bump it when the code's output changes), `depends_on` (upstream stage names),
- `config_model` (a pydantic model; values come from `profiles.yaml`, never from code),
- `resource`: "gpu-heavy" (at most one runs at a time across all workers), "cpu" or "io",
- `run(ctx)` → outputs dict (JSON; relative paths inside the movie dir + small metadata),
- `outputs_ok(ctx, outputs)` → whether a previous run's outputs are still on disk (for skipping).

Stages report progress with `ctx.progress(fraction, message)`, write log lines with `ctx.log(...)`,
call `ctx.check_cancelled()` at safe points, and may persist sub-step state with `ctx.checkpoint`.
Stages that store rows (shots, scenes…) write them in `with ctx.db() as s:` (one transaction).
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from amm.core.storage import atomic_output, ensure_not_source, safe_child

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

ResourceClass = Literal["gpu-heavy", "cpu", "io"]
LogLevel = Literal["debug", "info", "warning", "error"]


class StageError(RuntimeError):
    """A stage failed; retried with backoff up to the configured attempts."""


class NonRetryableError(StageError):
    """A failure retrying cannot fix (bad input file, missing dependency output…)."""


class StageCancelled(Exception):
    """The job was cancelled (or the worker is shutting down)."""

    def __init__(self, reason: str = "cancelled") -> None:
        super().__init__(reason)
        self.reason = reason


class StageConfig(BaseModel):
    """Base for stage config models. Unknown keys are errors (typos in profiles.yaml fail loud)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    # Fields that change how fast a stage runs but not what it produces: left out of the stage
    # fingerprint, so tuning them does not re-run finished films.
    speed_only: ClassVar[frozenset[str]] = frozenset()


class EmptyConfig(StageConfig):
    pass


@dataclass(frozen=True)
class MovieInfo:
    id: int
    title: str
    source_path: Path
    file_hash: str | None
    duration_s: float | None
    languages: tuple[str, ...]
    profile: str


@dataclass
class StageContext:
    movie: MovieInfo
    movie_dir: Path
    config: Any  # the stage's config_model instance
    upstream: dict[str, dict[str, Any]]  # outputs of dependency stages, by name
    stage_name: str
    config_hash: str
    forced: bool = False
    oom_retries: int = 0  # times this stage ran out of memory; see `batch`
    cancel_event: Event = field(default_factory=Event)
    _progress: Callable[[float, str | None], None] = lambda f, m: None
    _log: Callable[[str, LogLevel], None] = lambda m, lvl: None
    _update_movie: Callable[[dict[str, Any]], None] = lambda fields: None
    _stop_reason: Callable[[], str] = lambda: "cancelled"
    _sessions: sessionmaker[Session] | None = None

    # -- reporting ---------------------------------------------------------------------------
    def progress(self, fraction: float, message: str | None = None) -> None:
        self._progress(max(0.0, min(1.0, float(fraction))), message)

    def log(self, message: str, level: LogLevel = "info") -> None:
        self._log(message, level)

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise StageCancelled(self._stop_reason())

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def update_movie(self, **fields: Any) -> None:
        """Write columns of the `movies` row (e.g. duration_s after probing)."""
        self._update_movie(fields)

    @contextmanager
    def db(self) -> Iterator[Session]:
        """A session in one transaction (committed on success, rolled back on error)."""
        if self._sessions is None:
            raise RuntimeError("this stage context has no database")
        with self._sessions.begin() as s:
            yield s

    # -- paths -------------------------------------------------------------------------------
    def path(self, rel: str | Path) -> Path:
        """A path inside this movie's data dir (never outside, never the source file)."""
        target = safe_child(self.movie_dir, rel)
        ensure_not_source(target, self.movie.source_path)
        return target

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.movie_dir.resolve()).as_posix()

    def atomic(self, rel: str | Path) -> Any:
        """`with ctx.atomic("proxy.mp4") as tmp:` write tmp; it is renamed into place on success."""
        return atomic_output(self.path(rel))

    # -- checkpoints -------------------------------------------------------------------------
    @property
    def _checkpoint_file(self) -> Path:
        return self.path(f".checkpoints/{self.stage_name}.json")

    def checkpoint(self) -> dict[str, Any]:
        """Sub-step state saved by an earlier, interrupted attempt with the same config_hash."""
        f = self._checkpoint_file
        if self.forced or not f.is_file():
            return {}
        try:
            data = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
        if data.get("config_hash") != self.config_hash:
            return {}
        state: dict[str, Any] = data.get("state", {})
        return state

    def save_checkpoint(self, state: dict[str, Any]) -> None:
        f = self._checkpoint_file
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"config_hash": self.config_hash, "state": state}))
        os.replace(tmp, f)

    def clear_checkpoint(self) -> None:
        self._checkpoint_file.unlink(missing_ok=True)

    # -- child processes ---------------------------------------------------------------------
    @property
    def _pid_file(self) -> Path:
        return self.path(f".checkpoints/{self.stage_name}.pid")

    def track_child(self, pid: int | None) -> None:
        """Record the running child (ffmpeg) so a restarted worker can kill it if we die."""
        f = self._pid_file
        if pid is None:
            f.unlink(missing_ok=True)
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(pid))

    # -- memory ------------------------------------------------------------------------------
    def batch(self, size: int) -> int:
        """`size`, halved for each time this stage already ran out of memory (at least 1)."""
        return max(1, int(size) >> self.oom_retries)


def reap_movie_dir(movie_dir: Path) -> tuple[list[int], list[Path]]:
    """Clean up after a worker that died: kill the children it recorded (only our own ffmpeg),
    then delete half-written temp outputs. One job per movie, so before its first stage none are
    live. → (killed pids, removed files)."""
    from amm.core.storage import sweep_partials
    from amm.services.media import kill_orphans

    killed: list[int] = []
    for f in sorted((movie_dir / ".checkpoints").glob("*.pid")):
        pids = [int(x) for x in f.read_text().split() if x.isdigit()]
        f.unlink(missing_ok=True)
        killed += kill_orphans(pids, movie_dir)
    return killed, sweep_partials(movie_dir)


class Stage(ABC):
    name: ClassVar[str]
    version: ClassVar[str]
    depends_on: ClassVar[tuple[str, ...]] = ()
    config_model: ClassVar[type[StageConfig]] = EmptyConfig
    resource: ClassVar[ResourceClass] = "cpu"
    # May run beside the main lane. Only for stages that load no GPU model and declare everything
    # they read: the others rely on running in plan order.
    overlap: ClassVar[bool] = False
    label: ClassVar[str] = ""
    description: ClassVar[str] = ""

    @abstractmethod
    def run(self, ctx: StageContext) -> dict[str, Any]:
        """Do the work; return JSON-able outputs (relative paths + small metadata)."""

    def outputs_ok(self, ctx: StageContext, outputs: dict[str, Any]) -> bool:
        """Are a previous run's outputs still usable? Default: every `files` entry exists."""
        files = outputs.get("files", [])
        return all(ctx.path(f).exists() for f in files)

    def discard_partial(self, ctx: StageContext) -> None:
        """Delete leftovers of an interrupted run (part files etc.). Called when the stage is
        skipped because an earlier complete run is reused. Its checkpoint is cleared too."""
        return None

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        """Extra inputs that should re-run the stage when they change (e.g. a taxonomy file's
        hash). Part of the stage fingerprint, so downstream stages re-run too. Default: none."""
        return {}

    @classmethod
    def display_label(cls) -> str:
        return cls.label or cls.name.replace("_", " ").capitalize()
