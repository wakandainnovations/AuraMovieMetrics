"""credits + TMDB (P08): movies.tmdb (poster, genres, keywords…), people.original_name/data
(aliases, photo, gender), credits.sources/status/department/data (evidence, conflicts) and an
index on (movie_id, role)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.add_column("movies", _jsonb("tmdb"))
    op.add_column("people", sa.Column("original_name", sa.Text(), nullable=True))
    op.add_column("people", _jsonb("data"))
    op.add_column(
        "credits",
        sa.Column(
            "sources", postgresql.ARRAY(sa.String(length=16)), server_default="{}", nullable=False
        ),
    )
    op.add_column(
        "credits", sa.Column("status", sa.String(length=16), server_default="auto", nullable=False)
    )
    op.add_column("credits", sa.Column("department", sa.String(length=32), nullable=True))
    op.add_column("credits", _jsonb("data"))
    op.create_index("ix_credits_movie_role", "credits", ["movie_id", "role"])


def downgrade() -> None:
    op.drop_index("ix_credits_movie_role", table_name="credits")
    for col in ("data", "department", "status", "sources"):
        op.drop_column("credits", col)
    op.drop_column("people", "data")
    op.drop_column("people", "original_name")
    op.drop_column("movies", "tmdb")
