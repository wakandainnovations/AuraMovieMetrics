"""Persona post signals (P23b): what a persona build derived from a post's text (names linked,
keyword themes / emotions / sub-audience rule hits, LLM tags, word count, lexicon polarity,
burst membership), captured while the text exists. AuraSocialMediaService deletes post text
after 28 days and keeps its labels and metadata; this keeps the derived signals. The text
itself is never stored.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-22 23:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "persona_post_signals",
        sa.Column("uid", sa.String(200), primary_key=True),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=False)),
        sa.Column("entity", sa.Text()),
        sa.Column("extractor", sa.String(32), nullable=False),
        sa.Column("words", sa.Integer(), server_default="0", nullable=False),
        sa.Column("text_polarity", sa.Float()),
        _json("people"),
        _json("kw"),
        _json("tags"),
        sa.Column("burst", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column(
            "captured_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_persona_post_signals_posted_at", "persona_post_signals", ["posted_at"])


def downgrade() -> None:
    op.drop_index("ix_persona_post_signals_posted_at", table_name="persona_post_signals")
    op.drop_table("persona_post_signals")
