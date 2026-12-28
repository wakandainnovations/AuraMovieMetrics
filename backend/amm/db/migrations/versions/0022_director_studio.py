"""Director Studio (P27): `movies.kind` separates library films from clips (a clip reuses every
per-movie table and stage, but must never show up as a film), `studio_projects` are in-production
movies with their cast list, `studio_clips` the takes, songs and cues filed under them.

A film's source file stays unique in the library. A clip's does not: the same take can be tried in
two projects.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-28 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _stamp(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.add_column("movies", sa.Column("kind", sa.String(8), server_default="film", nullable=False))
    op.create_index("ix_movies_kind", "movies", ["kind"])
    op.drop_index("uq_movies_file_hash", table_name="movies")
    op.create_index(
        "uq_movies_file_hash",
        "movies",
        ["file_hash"],
        unique=True,
        postgresql_where=sa.text("file_hash IS NOT NULL AND kind = 'film'"),
    )
    op.create_table(
        "studio_projects",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("language", sa.String(16)),
        sa.Column("notes", sa.Text()),
        sa.Column("cast_list", JSONB, server_default="[]", nullable=False),
        _stamp("created_at"),
        _stamp("updated_at"),
    )
    op.create_table(
        "studio_clips",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "project_id",
            sa.BigInteger(),
            sa.ForeignKey("studio_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "movie_id",
            sa.BigInteger(),
            sa.ForeignKey("movies.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("media", sa.String(8), nullable=False),
        sa.Column("content", sa.String(8), nullable=False),
        sa.Column("scene_name", sa.Text(), nullable=False),
        sa.Column("take", sa.Integer(), nullable=False),
        sa.Column("scene_type", sa.String(32), nullable=False),
        sa.Column("intended_emotion", sa.String(32)),
        sa.Column("notes", sa.Text()),
        sa.Column("review", JSONB, server_default="{}", nullable=False),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.UniqueConstraint("project_id", "scene_name", "take"),
    )
    op.create_index("ix_studio_clips_project_id", "studio_clips", ["project_id"])


def downgrade() -> None:
    op.drop_table("studio_clips")
    op.drop_table("studio_projects")
    op.execute("DELETE FROM movies WHERE kind = 'clip'")
    op.drop_index("uq_movies_file_hash", table_name="movies")
    op.create_index(
        "uq_movies_file_hash",
        "movies",
        ["file_hash"],
        unique=True,
        postgresql_where=sa.text("file_hash IS NOT NULL"),
    )
    op.drop_index("ix_movies_kind", table_name="movies")
    op.drop_column("movies", "kind")
