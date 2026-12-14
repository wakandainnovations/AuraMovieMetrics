"""Alembic env: everything lives in AMM_DB_SCHEMA (override with `-x schema=<name>`)."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import text

from amm.core.config import get_settings
from amm.core.db import make_engine
from amm.db import models  # noqa: F401  (registers tables)
from amm.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

settings = get_settings()
schema = context.get_x_argument(as_dictionary=True).get("schema", settings.amm_db_schema)
target_metadata = Base.metadata


def _only_ours(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """Safety net: never let autogenerate touch tables we don't own (the shared `aura` DB holds
    AuraSocialMediaService/AuraPredictor tables, which are read-only for us)."""
    if type_ == "table":
        return name in target_metadata.tables
    table = getattr(obj, "table", None)
    return table is None or table.name in target_metadata.tables


def run_migrations_online() -> None:
    # Create the schema with a throwaway engine first: a dialect caches current_schema() on its
    # first connect, and before the schema exists that would be `public` (shared, not ours).
    bootstrap = make_engine(settings, schema=schema)
    with bootstrap.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    bootstrap.dispose()

    engine = make_engine(settings, schema=schema)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=schema,
            include_schemas=False,
            compare_type=True,
            include_object=_only_ours,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported; run `amm db upgrade`.")
run_migrations_online()
