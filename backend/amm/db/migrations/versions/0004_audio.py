"""audio (P06): `audio_segments` (speech / singing / music / speech-over-music / effects / silence),
provenance + detail on `audio_events`, confidence + detail (drops, mood, rationale) on `bgm_cues`

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str, default: str = "{}") -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "audio_segments",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("movie_id", sa.BigInteger(), nullable=False),
        sa.Column("start_s", sa.Float(), nullable=False),
        sa.Column("end_s", sa.Float(), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        _jsonb("data"),
        sa.ForeignKeyConstraint(
            ["movie_id"],
            ["movies.id"],
            name=op.f("fk_audio_segments_movie_id_movies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audio_segments")),
    )
    op.create_index(op.f("ix_audio_segments_movie_id"), "audio_segments", ["movie_id"])
    op.create_index("ix_audio_segments_movie_start", "audio_segments", ["movie_id", "start_s"])

    # which signal found the event (mix / music stem / both) and its evidence
    op.add_column("audio_events", sa.Column("source", sa.String(length=16), nullable=True))
    op.add_column("audio_events", _jsonb("data"))

    op.add_column("bgm_cues", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("bgm_cues", _jsonb("data"))
    op.create_index("ix_bgm_cues_movie_start", "bgm_cues", ["movie_id", "start_s"])


def downgrade() -> None:
    op.drop_index("ix_bgm_cues_movie_start", table_name="bgm_cues")
    op.drop_column("bgm_cues", "data")
    op.drop_column("bgm_cues", "confidence")
    op.drop_column("audio_events", "data")
    op.drop_column("audio_events", "source")
    op.drop_index("ix_audio_segments_movie_start", table_name="audio_segments")
    op.drop_index(op.f("ix_audio_segments_movie_id"), table_name="audio_segments")
    op.drop_table("audio_segments")
