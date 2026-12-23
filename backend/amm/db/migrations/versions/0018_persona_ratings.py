"""Persona ratings (P25): `persona_ratings` stores each film and persona result with its inputs, one
row per set of inputs (persona version, model version, scorecard, taxonomies).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-23 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "persona_ratings",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "movie_id",
            sa.BigInteger(),
            sa.ForeignKey("movies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("persona_id", sa.String(32), nullable=False),
        sa.Column(
            "persona_version_id",
            sa.BigInteger(),
            sa.ForeignKey("persona_versions.id", ondelete="SET NULL"),
        ),
        sa.Column("model_version", sa.String(48)),
        sa.Column("taxonomy_version", sa.String(16), nullable=False),
        sa.Column("before", sa.Date()),
        sa.Column("inputs_hash", sa.String(64), nullable=False),
        sa.Column("rating", sa.Float(), nullable=False),
        sa.Column("low", sa.Float(), nullable=False),
        sa.Column("high", sa.Float(), nullable=False),
        sa.Column("p_hit", sa.Float(), nullable=False),
        _json("result"),
        _json("inputs"),
        sa.Column(
            "computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "movie_id", "persona_id", "inputs_hash", name="uq_persona_ratings_inputs"
        ),
    )


def downgrade() -> None:
    op.drop_table("persona_ratings")
