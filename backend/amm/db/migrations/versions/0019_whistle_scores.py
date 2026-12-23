"""Whistle scores: `whistle_scores` keeps the latest audience score of each film on whistle-site,
the target every rating is judged against. The hit chance is no longer predicted, so
`persona_ratings.p_hit` goes (older results keep it inside `result`).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-23 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whistle_scores",
        sa.Column("slug", sa.String(160), primary_key=True),
        sa.Column("aura_id", sa.BigInteger()),
        sa.Column("aura_name", sa.Text()),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "aka", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("release_date", sa.Date()),
        sa.Column("score", sa.Float()),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_whistle_scores_aura_id", "whistle_scores", ["aura_id"])
    op.drop_column("persona_ratings", "p_hit")


def downgrade() -> None:
    op.add_column(
        "persona_ratings", sa.Column("p_hit", sa.Float(), server_default="0", nullable=False)
    )
    op.drop_table("whistle_scores")
