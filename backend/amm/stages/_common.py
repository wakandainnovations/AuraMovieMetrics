"""Helpers shared by media stages."""

from __future__ import annotations

from collections.abc import Sequence

from amm.pipeline.stage import StageContext
from amm.services.media import FfmpegRun, MediaCancelled


def run_ffmpeg(
    ctx: StageContext,
    args: Sequence[str],
    *,
    duration_s: float | None,
    span: tuple[float, float] = (0.0, 1.0),
    message: str | None = None,
) -> int:
    """Run ffmpeg with progress mapped into `span` of the stage, cancellable, pid tracked.
    → how many error lines it printed although it finished (damaged input)."""
    lo, hi = span
    ctx.progress(lo, message)

    def on_progress(f: float) -> None:
        ctx.progress(lo + (hi - lo) * f)

    run = FfmpegRun(
        args,
        duration_s=duration_s,
        on_progress=on_progress,
        should_stop=lambda: ctx.cancelled,
        on_pid=ctx.track_child,
    )
    try:
        run.run()
    except MediaCancelled:
        ctx.check_cancelled()
        raise
    return run.error_lines
