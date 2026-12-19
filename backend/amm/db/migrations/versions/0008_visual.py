"""visual & cinematography (P12): shots.cinematography and scenes.visual (JSONB)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table, col in (("shots", "cinematography"), ("scenes", "visual")):
        op.add_column(
            table,
            sa.Column(
                col, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
            ),
        )


def downgrade() -> None:
    op.drop_column("scenes", "visual")
    op.drop_column("shots", "cinematography")
