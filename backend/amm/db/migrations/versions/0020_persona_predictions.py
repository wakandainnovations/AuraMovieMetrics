"""Forward predictions (P26): `persona_predictions` holds a persona's rating of a film made before
its release, `persona_prediction_scores` what the film's Whistle turned out to be. A trigger refuses
any UPDATE or DELETE of a prediction, and a CHECK refuses one made on or after the release day in
India, so a prediction can be neither edited nor made after the fact.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-23 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(name: str, default: str = "{}") -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def _at(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "persona_predictions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("persona_id", sa.String(32), nullable=False),
        sa.Column("persona_version_id", sa.BigInteger(), nullable=False),
        sa.Column("persona_version", sa.String(32), nullable=False),
        sa.Column("model_version", sa.String(48)),
        sa.Column("taxonomy_version", sa.String(16), nullable=False),
        sa.Column("film_key", sa.String(200), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text()),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("release_date", sa.Date(), nullable=False),
        sa.Column("movie_id", sa.BigInteger()),
        sa.Column("watched", sa.Boolean(), nullable=False),
        sa.Column("rating", sa.Float(), nullable=False),
        sa.Column("low", sa.Float(), nullable=False),
        sa.Column("high", sa.Float(), nullable=False),
        sa.Column("baseline", sa.Float()),
        _json("segments", "[]"),
        _json("terms", "[]"),
        _json("inputs"),
        sa.Column("inputs_hash", sa.String(64), nullable=False),
        sa.Column("predicted_at", sa.DateTime(timezone=True), nullable=False),
        _at("created_at"),
        sa.UniqueConstraint(
            "persona_id", "film_key", "inputs_hash", name="uq_persona_predictions_inputs"
        ),
        sa.CheckConstraint(
            "(predicted_at AT TIME ZONE 'Asia/Kolkata')::date < release_date",
            name="ck_persona_predictions_before_release",
        ),
    )
    op.create_index("ix_persona_predictions_persona_id", "persona_predictions", ["persona_id"])
    op.create_table(
        "persona_prediction_scores",
        sa.Column(
            "prediction_id",
            sa.BigInteger(),
            sa.ForeignKey("persona_predictions.id"),
            primary_key=True,
        ),
        sa.Column("slug", sa.String(160), nullable=False),
        sa.Column("release_date", sa.Date(), nullable=False),
        sa.Column("first_actual", sa.Float(), nullable=False),
        sa.Column("actual", sa.Float(), nullable=False),
        sa.Column("error", sa.Float(), nullable=False),
        sa.Column("covered", sa.Boolean(), nullable=False),
        _at("scored_at"),
        _at("updated_at"),
    )
    op.execute(
        """
        CREATE FUNCTION persona_predictions_frozen() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'persona_predictions % is frozen', OLD.id;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER persona_predictions_frozen BEFORE UPDATE OR DELETE ON persona_predictions "
        "FOR EACH ROW EXECUTE FUNCTION persona_predictions_frozen()"
    )


def downgrade() -> None:
    op.drop_table("persona_prediction_scores")
    op.drop_table("persona_predictions")
    op.execute("DROP FUNCTION IF EXISTS persona_predictions_frozen()")
