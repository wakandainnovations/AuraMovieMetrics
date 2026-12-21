"""Social validation (P18): post snapshots, richer links, validation rows, model versions

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-21 06:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str, default: str = "{}") -> sa.Column:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=None if nullable else sa.text("now()"),
        nullable=nullable,
    )


def upgrade() -> None:
    # the tracked_releases / managed_entities match: ids, method, confidence, candidates
    op.add_column("movies", _jsonb("social"))

    # A snapshot of each read-only AuraSocialMediaService post we use (text excerpt, engagement,
    # sentiment, emotion mix), so a validation run is reproducible and the UI never reads the
    # foreign tables live.
    op.create_table(
        "social_posts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "movie_id",
            sa.BigInteger(),
            sa.ForeignKey("movies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_table", sa.String(48), nullable=False),
        sa.Column("source_post_id", sa.String(160), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),  # post | comment | video | feedback
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("permalink", sa.Text(), nullable=True),
        sa.Column("language", sa.String(16), nullable=True),
        sa.Column("intent", sa.String(32), nullable=True),
        sa.Column("aspect", sa.String(32), nullable=True),
        sa.Column("weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("eng_weight", sa.Float(), server_default="1", nullable=False),
        _jsonb("engagement"),
        _jsonb("sentiment"),
        _jsonb("emotions"),
        _jsonb("data"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint(
            "movie_id",
            "source_table",
            "source_post_id",
            name="uq_social_posts_movie_id_source_table_source_post_id",
        ),
    )
    op.create_index("ix_social_posts_movie_posted", "social_posts", ["movie_id", "posted_at"])

    op.drop_constraint(
        "uq_social_links_source_table_source_post_id_target_type_0a02", "social_links"
    )
    op.add_column(
        "social_links",
        sa.Column(
            "post_id",
            sa.BigInteger(),
            sa.ForeignKey("social_posts.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    # the target's id as text (scene / song / character / utterance) or a segment key
    # (first_half, climax, songs…), so every target is addressable the same way
    op.add_column("social_links", sa.Column("target_key", sa.String(64), nullable=True))
    op.add_column("social_links", _jsonb("evidence"))
    op.alter_column("social_links", "source_post_id", type_=sa.String(160))
    op.create_unique_constraint(
        "uq_social_links_post_target",
        "social_links",
        ["movie_id", "source_table", "source_post_id", "target_type", "target_key"],
    )
    op.create_index("ix_social_links_post", "social_links", ["post_id"])

    op.add_column("validation_results", sa.Column("target_key", sa.String(64), nullable=True))
    op.add_column("validation_results", sa.Column("label", sa.Text(), nullable=True))
    op.create_index(
        "ix_validation_results_movie_target",
        "validation_results",
        ["movie_id", "target_type", "metric"],
    )

    # Versions of the tuned weights (P18 tuner): proposed → active → retired. `baseline` is the
    # YAML values at fit time; `report` the before/after metrics.
    op.create_table(
        "model_versions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("version", sa.String(48), nullable=False),
        sa.Column("status", sa.String(16), server_default="proposed", nullable=False),
        _jsonb("weights"),
        _jsonb("baseline"),
        _jsonb("report"),
        sa.Column("n_samples", sa.Integer(), server_default="0", nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("activated_at", nullable=True),
        sa.UniqueConstraint("version", name="uq_model_versions_version"),
    )


def downgrade() -> None:
    op.drop_table("model_versions")
    op.drop_index("ix_validation_results_movie_target", table_name="validation_results")
    op.drop_column("validation_results", "label")
    op.drop_column("validation_results", "target_key")
    op.drop_index("ix_social_links_post", table_name="social_links")
    op.drop_constraint("uq_social_links_post_target", "social_links")
    op.drop_column("social_links", "evidence")
    op.drop_column("social_links", "target_key")
    op.drop_column("social_links", "post_id")
    op.alter_column("social_links", "source_post_id", type_=sa.String(128))
    op.create_unique_constraint(
        "uq_social_links_source_table_source_post_id_target_type_0a02",
        "social_links",
        ["source_table", "source_post_id", "target_type", "target_id"],
    )
    op.drop_index("ix_social_posts_movie_posted", table_name="social_posts")
    op.drop_table("social_posts")
    op.drop_column("movies", "social")
