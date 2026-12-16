"""faces + characters (P09): face_tracks.shot_idx, n_dets and data (thumb, best face, quality
detail), with indexes on (movie_id, start_s) and (movie_id, character_id)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("face_tracks", sa.Column("shot_idx", sa.Integer(), nullable=True))
    op.add_column(
        "face_tracks", sa.Column("n_dets", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "face_tracks",
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.create_index("ix_face_tracks_movie_start", "face_tracks", ["movie_id", "start_s"])
    op.create_index("ix_face_tracks_movie_character", "face_tracks", ["movie_id", "character_id"])


def downgrade() -> None:
    op.drop_index("ix_face_tracks_movie_character", table_name="face_tracks")
    op.drop_index("ix_face_tracks_movie_start", table_name="face_tracks")
    op.drop_column("face_tracks", "data")
    op.drop_column("face_tracks", "n_dets")
    op.drop_column("face_tracks", "shot_idx")
