"""Pipeline orchestrator: stages, DAG registry, profiles, Postgres queue, runner and worker."""

from amm.pipeline.registry import REGISTRY, Registry, register
from amm.pipeline.stage import (
    MovieInfo,
    NonRetryableError,
    Stage,
    StageCancelled,
    StageConfig,
    StageContext,
    StageError,
)


def default_registry() -> Registry:
    """The global registry with every built-in stage imported (registered on import)."""
    import amm.stages  # noqa: F401

    return REGISTRY


__all__ = [
    "REGISTRY",
    "MovieInfo",
    "NonRetryableError",
    "Registry",
    "Stage",
    "StageCancelled",
    "StageConfig",
    "StageContext",
    "StageError",
    "default_registry",
    "register",
]
