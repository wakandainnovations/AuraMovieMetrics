"""shots & scenes (P05): transition + keyframe detail on shots, confidence/provenance on scenes,
and a `regions` table for credits / title cards

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str, default: str = "{}") -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def upgrade() -> None:
    # shots: how the shot begins, the detector's confidence, keyframe images and basic stats
    op.add_column("shots", sa.Column("transition_in", sa.String(length=16), nullable=True))
    op.add_column("shots", sa.Column("transition_s", sa.Float(), nullable=True))
    op.add_column("shots", sa.Column("boundary_confidence", sa.Float(), nullable=True))
    op.add_column("shots", sa.Column("sharpness", sa.Float(), nullable=True))
    op.add_column("shots", _jsonb("keyframe_files", "[]"))
    op.add_column("shots", _jsonb("stats"))

    # scenes: confidence of the boundary that starts the scene, the signals behind it, who made
    # it (auto | refined | human) and the region it belongs to (opening_credits, end_credits…)
    op.add_column("scenes", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("scenes", _jsonb("boundary"))
    op.add_column(
        "scenes", sa.Column("source", sa.String(length=16), server_default="auto", nullable=False)
    )
    op.add_column("scenes", sa.Column("region", sa.String(length=32), nullable=True))

    op.create_table(
        "regions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("movie_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("start_s", sa.Float(), nullable=False),
        sa.Column("end_s", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=16), server_default="auto", nullable=False),
        _jsonb("data"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["movie_id"], ["movies.id"], name=op.f("fk_regions_movie_id_movies"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_regions")),
    )
    op.create_index(op.f("ix_regions_movie_id"), "regions", ["movie_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_regions_movie_id"), table_name="regions")
    op.drop_table("regions")
    for col in ("region", "source", "boundary", "confidence"):
        op.drop_column("scenes", col)
    for col in (
        "stats",
        "keyframe_files",
        "sharpness",
        "boundary_confidence",
        "transition_s",
        "transition_in",
    ):
        op.drop_column("shots", col)
