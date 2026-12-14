"""Engine + session. Every connection uses `search_path = <schema>, public`, so our tables live in
`movie_metrics` while the read-only AuraSocialMediaService/AuraPredictor tables in `public` stay
reachable (always schema-qualify those as `public.<table>`)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings, get_settings


class DatabaseNotConfiguredError(RuntimeError):
    pass


def make_engine(settings: Settings, schema: str | None = None) -> Engine:
    url = settings.sqlalchemy_url
    if url is None:
        raise DatabaseNotConfiguredError(
            "AURA_DB_URL is not set (in .env, or aura.db.url in AuraPredictor's secrets.properties)"
        )
    target = schema or settings.amm_db_schema
    engine = create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "application_name": "amm"},
    )

    @event.listens_for(engine, "connect")
    def _set_search_path(dbapi_conn: Any, _rec: Any) -> None:
        with dbapi_conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{target}", public')
        dbapi_conn.commit()

    return engine


@lru_cache
def get_engine() -> Engine:
    return make_engine(get_settings())


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def db_status(settings: Settings) -> dict[str, Any]:
    """Connectivity, server version, our schema/migration state and pgvector availability."""
    if settings.sqlalchemy_url is None:
        return {"ok": False, "error": "AURA_DB_URL not configured"}
    try:
        engine = get_engine()
        with engine.connect() as conn:
            version = conn.execute(text("SHOW server_version")).scalar()
            schema_exists = bool(
                conn.execute(
                    text("SELECT 1 FROM pg_namespace WHERE nspname = :s"),
                    {"s": settings.amm_db_schema},
                ).scalar()
            )
            revision = None
            if schema_exists:
                has_table = conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = :s AND table_name = 'alembic_version'"
                    ),
                    {"s": settings.amm_db_schema},
                ).scalar()
                if has_table:
                    revision = conn.execute(
                        text(f'SELECT version_num FROM "{settings.amm_db_schema}".alembic_version')
                    ).scalar()
            embedding_type = conn.execute(
                text(
                    "SELECT udt_name FROM information_schema.columns WHERE table_schema = :s "
                    "AND table_name = 'face_tracks' AND column_name = 'embedding'"
                ),
                {"s": settings.amm_db_schema},
            ).scalar()
            vec = conn.execute(
                text(
                    "SELECT default_version, installed_version FROM pg_available_extensions "
                    "WHERE name = 'vector'"
                )
            ).first()
        return {
            "ok": True,
            "server_version": version,
            "schema": settings.amm_db_schema,
            "schema_exists": schema_exists,
            "migration_revision": revision,
            "pgvector": {
                "available": vec is not None,
                "installed": bool(vec and vec[1]),
                # vector when pgvector is in use, _float4 (real[]) for the numpy fallback
                "embedding_column": embedding_type,
            },
        }
    except Exception as exc:  # report, never raise, and never echo the URL
        return {"ok": False, "error": type(exc).__name__ + ": " + _scrub(str(exc), settings)}


def _scrub(msg: str, settings: Settings) -> str:
    if settings.aura_db_url is not None:
        msg = msg.replace(settings.aura_db_url.get_secret_value(), "***")
    return msg.splitlines()[0] if msg else msg
