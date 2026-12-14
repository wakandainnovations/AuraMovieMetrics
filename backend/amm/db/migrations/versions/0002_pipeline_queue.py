"""pipeline queue: job events, cancel flag, stage attempts/message, file-hash dedup

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("cancel_requested", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("stage_runs", sa.Column("message", sa.Text(), nullable=True))
    op.add_column(
        "stage_runs", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False)
    )
    op.create_unique_constraint(
        op.f("uq_stage_runs_job_id_stage"), "stage_runs", ["job_id", "stage"]
    )

    op.drop_index(op.f("ix_movies_file_hash"), table_name="movies")
    op.create_index(
        "uq_movies_file_hash",
        "movies",
        ["file_hash"],
        unique=True,
        postgresql_where=sa.text("file_hash IS NOT NULL"),
    )

    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("level", sa.String(length=8), server_default="info", nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_job_events_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_events")),
    )
    op.create_index("ix_job_events_job_id_id", "job_events", ["job_id", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_job_events_job_id_id", table_name="job_events")
    op.drop_table("job_events")
    op.drop_index("uq_movies_file_hash", table_name="movies")
    op.create_index(op.f("ix_movies_file_hash"), "movies", ["file_hash"], unique=False)
    op.drop_constraint(op.f("uq_stage_runs_job_id_stage"), "stage_runs", type_="unique")
    op.drop_column("stage_runs", "attempts")
    op.drop_column("stage_runs", "message")
    op.drop_column("jobs", "cancel_requested")
