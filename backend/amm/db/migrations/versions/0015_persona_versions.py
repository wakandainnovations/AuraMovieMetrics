"""Audience persona versions (P23): one immutable row per persona build (traits, coverage, input
hashes, the diff from the previous version). A trigger refuses any UPDATE or DELETE of a row
whose status is `ready`, so a rebuild can only add a version.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-22 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "persona_versions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("persona_id", sa.String(32), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("taxonomy_version", sa.String(16), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=False),
        sa.Column("window_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), server_default="building", nullable=False),
        _json("traits"),
        _json("coverage"),
        _json("input_hashes"),
        _json("diff"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("persona_id", "version", name="uq_persona_versions_persona_id"),
    )
    op.create_index("ix_persona_versions_persona_id", "persona_versions", ["persona_id"])
    # Immutability: a ready version is never edited or deleted. The function is created in the
    # migration's schema (search_path), so test schemas get their own copy.
    op.execute(
        """
        CREATE FUNCTION persona_versions_immutable() RETURNS trigger AS $$
        BEGIN
          IF OLD.status = 'ready' THEN
            RAISE EXCEPTION 'persona_versions % is ready and immutable', OLD.id;
          END IF;
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER persona_versions_immutable BEFORE UPDATE OR DELETE ON persona_versions "
        "FOR EACH ROW EXECUTE FUNCTION persona_versions_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS persona_versions_immutable ON persona_versions")
    op.execute("DROP FUNCTION IF EXISTS persona_versions_immutable()")
    op.drop_index("ix_persona_versions_persona_id", table_name="persona_versions")
    op.drop_table("persona_versions")
