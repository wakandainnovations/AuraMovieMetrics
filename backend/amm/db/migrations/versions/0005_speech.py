"""speech (P07): utterances gain an order, a kind (dialogue / lyrics), romanized text, a source
(asr / subtitle), confidence, an overlap flag and a JSONB of evidence (ASR scores, language
probabilities, code-mixing, translation provenance, diarization margins)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("utterances", sa.Column("idx", sa.Integer(), server_default="0", nullable=False))
    op.add_column(
        "utterances",
        sa.Column("kind", sa.String(length=16), server_default="dialogue", nullable=False),
    )
    op.add_column("utterances", sa.Column("text_roman", sa.Text(), nullable=True))
    op.add_column(
        "utterances",
        sa.Column("source", sa.String(length=16), server_default="asr", nullable=False),
    )
    op.add_column("utterances", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column(
        "utterances", sa.Column("overlap", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column(
        "utterances",
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.create_index("ix_utterances_movie_kind_start", "utterances", ["movie_id", "kind", "start_s"])


def downgrade() -> None:
    op.drop_index("ix_utterances_movie_kind_start", table_name="utterances")
    for col in ("data", "overlap", "confidence", "source", "text_roman", "kind", "idx"):
        op.drop_column("utterances", col)
