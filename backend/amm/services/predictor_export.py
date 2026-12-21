"""Feature exports (P19): JSON, CSV and parquet for the movie, scene and song levels, with column
types taken from the schema so files from different films concatenate cleanly. Used by the
`predictor_export` stage (files in `<movie>/predictor/`) and by the features API (rendered from
the DB rows on request)."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from amm.taxonomy.predictor import Feature, PredictorSchema

FORMATS = ("json", "csv", "parquet")
MEDIA_TYPES = {
    "json": "application/json",
    "csv": "text/csv; charset=utf-8",
    "parquet": "application/vnd.apache.parquet",
}


def _arrow_type(f: Feature) -> Any:
    import pyarrow as pa

    return {
        "number": pa.float64(),
        "integer": pa.int64(),
        "string": pa.string(),
        "category": pa.string(),
        "boolean": pa.bool_(),
        "string_list": pa.list_(pa.string()),
    }[f.type]


def columns(schema: PredictorSchema, level: str, lead: tuple[str, ...] = ()) -> list[str]:
    return [*lead, *schema.keys(level)]


def to_parquet(
    schema: PredictorSchema,
    level: str,
    rows: list[dict[str, Any]],
    lead: dict[str, Any] | None = None,
) -> bytes:
    """Rows of one level as parquet. `lead` columns (movie_id, title…) come first, constant."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    lead = lead or {}
    fields = [
        pa.field(k, pa.int64() if isinstance(v, int) else pa.string()) for k, v in lead.items()
    ]
    fields += [pa.field(f.key, _arrow_type(f)) for f in schema.features(level)]
    data: dict[str, list[Any]] = {k: [v] * len(rows) for k, v in lead.items()}
    for f in schema.features(level):
        if f.type == "number":
            data[f.key] = [None if r.get(f.key) is None else float(r[f.key]) for r in rows]
        else:
            data[f.key] = [r.get(f.key) for r in rows]
    tab = pa.table(data, schema=pa.schema(fields)).replace_schema_metadata(
        {"amm_schema_version": schema.version, "amm_level": level}
    )
    buf = io.BytesIO()
    pq.write_table(tab, buf)
    return buf.getvalue()


def _csv_value(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return json.dumps(v, ensure_ascii=False)
    return v


def to_csv(
    schema: PredictorSchema,
    level: str,
    rows: list[dict[str, Any]],
    lead: dict[str, Any] | None = None,
) -> bytes:
    lead = lead or {}
    cols = columns(schema, level, tuple(lead))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        merged = {**lead, **r}
        w.writerow([_csv_value(merged.get(c)) for c in cols])
    return buf.getvalue().encode("utf-8")


def document(
    schema: PredictorSchema,
    *,
    movie_id: int,
    title: str,
    features: dict[str, Any],
    provenance: dict[str, Any],
    validation: dict[str, Any],
    scenes: list[dict[str, Any]],
    songs: list[dict[str, Any]],
    computed_at: str | None,
    pre_release_only: bool = False,
) -> dict[str, Any]:
    """The JSON export: the movie record with its groups and flags, then scenes and songs."""
    feats = schema.pre_release(features) if pre_release_only else features
    return {
        "schema_version": schema.version,
        "schema_hash": schema.hash,
        "movie_id": movie_id,
        "title": title,
        "computed_at": computed_at,
        "pre_release_only": pre_release_only,
        "post_release_keys": [f.key for f in schema.features("movie") if f.avail == "post"],
        "features": feats,
        "provenance": {k: v for k, v in provenance.items() if k in feats},
        "validation": validation,
        "scenes": scenes,
        "songs": songs,
    }


def to_json(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def render(
    schema: PredictorSchema,
    fmt: str,
    level: str,
    *,
    movie_id: int,
    title: str,
    movie_row: dict[str, Any],
    scenes: list[dict[str, Any]],
    songs: list[dict[str, Any]],
    doc: dict[str, Any],
) -> bytes:
    """One export file. JSON is the whole document; CSV and parquet are one level."""
    if fmt == "json":
        if level == "movie":
            return to_json(doc)
        return to_json(
            {
                "schema_version": schema.version,
                "movie_id": movie_id,
                level + "s": scenes if level == "scene" else songs,
            }
        )
    rows = {"movie": [movie_row], "scene": scenes, "song": songs}[level]
    lead = {"movie_id": movie_id, "movie_title": title, "schema_version": schema.version}
    if fmt == "csv":
        return to_csv(schema, level, rows, lead)
    if fmt == "parquet":
        return to_parquet(schema, level, rows, lead)
    raise ValueError(f"unknown format {fmt!r}")
