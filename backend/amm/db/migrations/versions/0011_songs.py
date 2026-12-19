"""Songs module (P15): song order, detection provenance and evidence, placement, embeddings path

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-19 23:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("songs", sa.Column("idx", sa.Integer(), nullable=True))
    # performance (sung on screen), background (under the scene) or mixed
    op.add_column("songs", sa.Column("presentation", sa.String(16), nullable=True))
    op.add_column("songs", sa.Column("confidence", sa.Float(), nullable=True))
    # where title / singers / lyricist came from: credits | tmdb | llm | manual
    op.add_column(
        "songs",
        sa.Column(
            "sources", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.add_column(
        "songs",
        sa.Column(
            "placement",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    # detection evidence, parts, interruptions, rationale
    op.add_column(
        "songs",
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.create_index("ix_songs_movie_start", "songs", ["movie_id", "start_s"])


def downgrade() -> None:
    op.drop_index("ix_songs_movie_start", table_name="songs")
    for c in ("data", "placement", "sources", "confidence", "presentation", "idx"):
        op.drop_column("songs", c)
