"""Film archetypes (P24): `film_archetypes` caches each film's archetypes per taxonomy version
(historical films keyed by AuraPredictor's film id, our analysed films as `movie:<id>`), and
`archetype_overrides` holds manual corrections, which win over both and survive a re-tag.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-23 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str, default: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def _movie() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("movie_id", sa.BigInteger(), sa.ForeignKey("movies.id", ondelete="CASCADE"))


def upgrade() -> None:
    op.create_table(
        "film_archetypes",
        sa.Column("film_key", sa.String(200), primary_key=True),
        sa.Column("taxonomy_version", sa.String(16), primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        _movie(),
        sa.Column("tmdb_id", sa.Integer()),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("release_date", sa.Date()),
        sa.Column("language", sa.String(32)),
        _json("archetypes", "[]"),
        _json("evidence", "{}"),
        sa.Column("model", sa.String(64)),
        sa.Column("cost_usd", sa.Float(), server_default="0", nullable=False),
        sa.Column(
            "tagged_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_film_archetypes_tmdb_id", "film_archetypes", ["tmdb_id"])
    op.create_index("ix_film_archetypes_movie_id", "film_archetypes", ["movie_id"])
    op.create_table(
        "archetype_overrides",
        sa.Column("film_key", sa.String(200), primary_key=True),
        _movie(),
        _json("archetypes", "[]"),
        sa.Column("note", sa.Text()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("archetype_overrides")
    op.drop_index("ix_film_archetypes_movie_id", table_name="film_archetypes")
    op.drop_index("ix_film_archetypes_tmdb_id", table_name="film_archetypes")
    op.drop_table("film_archetypes")
