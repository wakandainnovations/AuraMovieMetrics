"""AuraPredictor features (P19): provenance / validation / prediction on `predictor_features`,
scene- and song-level feature tables, the feature catalog, and the flattened view.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-21 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb(name: str, default: str = "{}") -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=default, nullable=False
    )


def _created() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _movie() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "movie_id", sa.BigInteger(), sa.ForeignKey("movies.id", ondelete="CASCADE"), nullable=False
    )


# One row per (movie, feature). value_num for numbers, value_text for strings, booleans and lists
# (lists as JSON text). Group, unit and availability come from the catalog.
FLAT_VIEW = """
CREATE VIEW predictor_features_flat AS
SELECT pf.movie_id,
       m.title,
       pf.schema_version,
       e.key AS feature,
       c.feature_group,
       c.availability,
       c.unit,
       jsonb_typeof(e.value) AS value_type,
       CASE WHEN jsonb_typeof(e.value) = 'number'
            THEN (e.value #>> '{}')::double precision END AS value_num,
       CASE WHEN jsonb_typeof(e.value) IN ('string', 'boolean') THEN e.value #>> '{}'
            WHEN jsonb_typeof(e.value) = 'array' THEN e.value::text END AS value_text,
       pf.created_at AS computed_at
FROM predictor_features pf
JOIN movies m ON m.id = pf.movie_id
CROSS JOIN LATERAL jsonb_each(pf.features) AS e(key, value)
LEFT JOIN predictor_feature_catalog c
       ON c.schema_version = pf.schema_version AND c.level = 'movie' AND c.key = e.key
"""


def upgrade() -> None:
    op.add_column("predictor_features", sa.Column("stage_version", sa.String(32), nullable=True))
    op.add_column("predictor_features", _jsonb("provenance"))
    op.add_column("predictor_features", _jsonb("validation"))
    op.add_column("predictor_features", _jsonb("prediction"))
    op.add_column(
        "predictor_features",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "predictor_scene_features",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _movie(),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("scene_idx", sa.Integer(), nullable=False),
        _jsonb("features"),
        _created(),
        sa.UniqueConstraint(
            "movie_id",
            "schema_version",
            "scene_idx",
            name=op.f("uq_predictor_scene_features_movie_id_schema_version_scene_idx"),
        ),
    )
    op.create_index(
        "ix_predictor_scene_features_movie_id", "predictor_scene_features", ["movie_id"]
    )
    op.create_table(
        "predictor_song_features",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        _movie(),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("song_idx", sa.Integer(), nullable=False),
        _jsonb("features"),
        _created(),
        sa.UniqueConstraint(
            "movie_id",
            "schema_version",
            "song_idx",
            name=op.f("uq_predictor_song_features_movie_id_schema_version_song_idx"),
        ),
    )
    op.create_index("ix_predictor_song_features_movie_id", "predictor_song_features", ["movie_id"])
    op.create_table(
        "predictor_feature_catalog",
        sa.Column("schema_version", sa.String(32), primary_key=True),
        sa.Column("level", sa.String(8), primary_key=True),
        sa.Column("key", sa.String(96), primary_key=True),
        sa.Column("feature_group", sa.String(32), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("unit", sa.Text(), nullable=True),
        sa.Column("range_min", sa.Float(), nullable=True),
        sa.Column("range_max", sa.Float(), nullable=True),
        sa.Column("availability", sa.String(8), nullable=False),
        sa.Column("source_stage", sa.String(48), nullable=False),
        sa.Column("aura_name", sa.String(96), nullable=True),
        sa.Column("definition", sa.Text(), nullable=False),
    )
    op.execute(FLAT_VIEW)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS predictor_features_flat")
    op.drop_table("predictor_feature_catalog")
    op.drop_table("predictor_song_features")
    op.drop_table("predictor_scene_features")
    for col in ("updated_at", "prediction", "validation", "provenance", "stage_version"):
        op.drop_column("predictor_features", col)
