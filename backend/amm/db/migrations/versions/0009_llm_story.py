"""LLM layer + story (P13): llm_calls accounting, per-movie budget, story and roles

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-19 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str) -> sa.Column:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("stage", sa.String(64), nullable=True))
    op.add_column(
        "llm_calls", sa.Column("images", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "llm_calls",
        sa.Column("cache_write_tokens", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_index("ix_llm_calls_created_at", "llm_calls", ["created_at"])
    op.add_column("movies", sa.Column("llm_budget_usd", sa.Float(), nullable=True))
    op.add_column("movies", _jsonb("story"))
    op.add_column("characters", sa.Column("story_role", sa.String(32), nullable=True))
    op.add_column("characters", _jsonb("story"))


def downgrade() -> None:
    op.drop_column("characters", "story")
    op.drop_column("characters", "story_role")
    op.drop_column("movies", "story")
    op.drop_column("movies", "llm_budget_usd")
    op.drop_index("ix_llm_calls_created_at", table_name="llm_calls")
    op.drop_column("llm_calls", "cache_write_tokens")
    op.drop_column("llm_calls", "images")
    op.drop_column("llm_calls", "stage")
