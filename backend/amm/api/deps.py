"""FastAPI dependencies (overridable in tests)."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends
from sqlalchemy.orm import Session, sessionmaker

from amm.core import db
from amm.pipeline import Registry, default_registry
from amm.pipeline.profiles import PipelineConfig, get_pipeline_config


def get_sessionmaker() -> sessionmaker[Session]:
    return db._session_factory()


def get_session(sf: sessionmaker[Session] = Depends(get_sessionmaker)) -> Iterator[Session]:
    with sf() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def get_registry() -> Registry:
    return default_registry()


def get_pipeline() -> PipelineConfig:
    return get_pipeline_config()
