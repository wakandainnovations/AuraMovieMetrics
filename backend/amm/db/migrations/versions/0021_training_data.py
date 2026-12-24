"""Training data (P26d): `outcome_observations` keeps what audiences said day by day (the feeds only
hold the latest), `training_samples` a frozen copy of everything measured on a film. Neither
references `movies`: removing a film from the library must not remove what was learned from it. A
trigger refuses any UPDATE or DELETE of a sample.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-24 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "outcome_observations",
        sa.Column("source", sa.String(16), primary_key=True),
        sa.Column("film_ref", sa.String(160), primary_key=True),
        sa.Column("metric", sa.String(48), primary_key=True),
        sa.Column("observed_on", sa.Date(), primary_key=True),
        sa.Column("title", sa.Text()),
        sa.Column("value", sa.Float()),
        sa.Column("n", sa.Integer()),
        _json("data"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "training_samples",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("movie_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("tmdb_id", sa.Integer()),
        sa.Column("file_hash", sa.String(128)),
        sa.Column("language", sa.String(32)),
        sa.Column("release_date", sa.Date()),
        sa.Column("version", sa.String(16), nullable=False),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        _json("inputs"),
        _json("lineage"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_training_samples_movie_id", "training_samples", ["movie_id"])
    op.execute(
        """
        CREATE FUNCTION training_samples_frozen() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'training_samples % is frozen', OLD.id;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER training_samples_frozen BEFORE UPDATE OR DELETE ON training_samples "
        "FOR EACH ROW EXECUTE FUNCTION training_samples_frozen()"
    )


def downgrade() -> None:
    op.drop_table("training_samples")
    op.drop_table("outcome_observations")
    op.execute("DROP FUNCTION IF EXISTS training_samples_frozen()")
