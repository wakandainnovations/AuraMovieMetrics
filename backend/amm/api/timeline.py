"""Timeline data for the Screening Room: downsampled time series and interval segments.

* `GET /api/movies/{id}/series/catalog`: which series exist (key, native rate, columns, summary).
* `GET /api/movies/{id}/series?keys=a,b,emotion.*&from=&to=&resolution=`: min/max/mean per bucket.
* `GET /api/movies/{id}/segments?kinds=scene,shot,subtitle&from=&to=`: intervals by kind.

Responses carry a strong ETag (`304` on `If-None-Match`), `Cache-Control: private, no-cache` (always
revalidate: a rerun stage may rewrite the data) and are gzip-compressed when the client accepts it.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie, latest_outputs
from amm.core.config import Settings, get_settings
from amm.core.storage import UnsafePathError, movie_dir, safe_child
from amm.db.models import MetricSeries
from amm.services import segments as segsvc
from amm.services import series as sersvc

router = APIRouter(tags=["timeline"])

GZIP_MIN_BYTES = 2048
MAX_KEYS = 32


# --------------------------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------------------------
class SeriesCatalogItem(BaseModel):
    key: str
    resolution_hz: float
    columns: list[str]
    stage_version: str | None
    summary: dict[str, Any]


class SeriesCatalog(BaseModel):
    movie_id: int
    items: list[SeriesCatalogItem]


class BucketStats(BaseModel):
    min: list[float | None]
    max: list[float | None]
    mean: list[float | None]


class SeriesWindow(BaseModel):
    key: str
    resolution_hz: float = Field(description="Native sample rate from metric_series")
    bucket_s: float = Field(description="native_dt * 2^level; buckets align to multiples of this")
    level: int
    columns: list[str]
    t: list[float] = Field(description="Bucket start times (only buckets that hold samples)")
    count: list[int] = Field(description="Samples per bucket")
    values: dict[str, BucketStats]


class SeriesResponse(BaseModel):
    movie_id: int
    from_s: float
    to_s: float
    resolution: int
    series: list[SeriesWindow]
    missing: list[str] = Field(description="Requested keys with no series (yet)")


class SegmentOut(BaseModel):
    id: str
    kind: str
    start_s: float
    end_s: float
    label: str | None
    group: str | None
    data: dict[str, Any]


class SegmentKind(BaseModel):
    count: int
    truncated: bool
    items: list[SegmentOut]
    meta: dict[str, Any] = Field(default_factory=dict)


class SegmentsResponse(BaseModel):
    movie_id: int
    from_s: float | None
    to_s: float | None
    kinds: dict[str, SegmentKind]


# --------------------------------------------------------------------------------------------
# Caching helpers
# --------------------------------------------------------------------------------------------
def _etag(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return '"' + hashlib.sha256(raw.encode()).hexdigest()[:32] + '"'


def _not_modified(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match")
    if not inm:
        return False
    tags = {t.strip().removeprefix("W/") for t in inm.split(",")}
    return etag in tags or "*" in tags


def _cached_json(request: Request, etag: str, build: Callable[[], BaseModel]) -> Response:
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    body = build().model_dump_json().encode()
    if len(body) >= GZIP_MIN_BYTES and "gzip" in request.headers.get("accept-encoding", ""):
        body = gzip.compress(body, compresslevel=5)
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


def _window(t_from: float | None, t_to: float | None) -> None:
    if t_from is not None and t_from < 0:
        raise HTTPException(422, detail="'from' must be ≥ 0")
    if t_from is not None and t_to is not None and t_to <= t_from:
        raise HTTPException(422, detail="'to' must be greater than 'from'")


def _split(csv: str) -> list[str]:
    return [x.strip() for x in csv.split(",") if x.strip()]


# --------------------------------------------------------------------------------------------
# Series
# --------------------------------------------------------------------------------------------
def _series_rows(session: Session, movie_id: int) -> list[MetricSeries]:
    return list(
        session.scalars(
            select(MetricSeries)
            .where(MetricSeries.movie_id == movie_id)
            .order_by(MetricSeries.series_key)
        )
    )


def _columns(row: MetricSeries) -> list[str]:
    cols = (row.summary or {}).get("columns")
    return [str(c) for c in cols] if isinstance(cols, list) else []


@router.get("/movies/{movie_id}/series/catalog", response_model=SeriesCatalog)
def series_catalog(
    movie_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> Response:
    _get_movie(session, movie_id)
    rows = _series_rows(session, movie_id)
    items = [
        SeriesCatalogItem(
            key=r.series_key,
            resolution_hz=r.resolution_hz,
            columns=_columns(r),
            stage_version=r.stage_version,
            summary=r.summary or {},
        )
        for r in rows
    ]
    payload = SeriesCatalog(movie_id=movie_id, items=items)
    return _cached_json(request, _etag("catalog", payload.model_dump()), lambda: payload)


def _match_keys(
    requested: list[str], rows: list[MetricSeries]
) -> tuple[list[MetricSeries], list[str]]:
    by_key = {r.series_key: r for r in rows}
    picked: dict[str, MetricSeries] = {}
    missing: list[str] = []
    for k in requested:
        if k.endswith("*"):
            hits = [r for key, r in by_key.items() if key.startswith(k[:-1])]
            if not hits:
                missing.append(k)
            for r in hits:
                picked.setdefault(r.series_key, r)
        elif k in by_key:
            picked.setdefault(k, by_key[k])
        else:
            missing.append(k)
    return list(picked.values()), missing


@router.get("/movies/{movie_id}/series", response_model=SeriesResponse)
def series(
    movie_id: int,
    request: Request,
    keys: str = Query(..., description="Comma-separated series keys; `prefix.*` matches a family"),
    t_from: float | None = Query(None, alias="from", description="Window start, seconds"),
    t_to: float | None = Query(None, alias="to", description="Window end, seconds"),
    resolution: int = Query(
        1000, ge=1, le=sersvc.MAX_BUCKETS, description="Maximum buckets per series"
    ),
    columns: str | None = Query(None, description="Only these value columns (comma-separated)"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    movie = _get_movie(session, movie_id)
    _window(t_from, t_to)
    requested = _split(keys)
    if not requested or len(requested) > MAX_KEYS:
        raise HTTPException(422, detail=f"give 1 to {MAX_KEYS} series keys")
    rows, missing = _match_keys(requested, _series_rows(session, movie_id))
    base = movie_dir(settings.amm_data_dir, movie_id)

    files: list[tuple[MetricSeries, Any]] = []
    for r in rows:
        try:
            path = safe_child(base, r.parquet_path)
        except UnsafePathError:
            path = None
        if path is None or not path.is_file():
            missing.append(r.series_key)
            continue
        files.append((r, path))

    start = t_from or 0.0
    end = t_to if t_to is not None else float(movie.duration_s or 0.0)
    if t_to is None and files:
        # no duration yet: cover the data
        end = max(end, *(float((r.summary or {}).get("t_end") or 0) for r, _ in files))
    end = max(end, start)
    col_filter = _split(columns) if columns else None
    etag = _etag(
        "series",
        movie_id,
        start,
        end,
        resolution,
        col_filter,
        sorted(missing),
        [(r.series_key, r.resolution_hz, sersvc.file_signature(p)) for r, p in files],
    )

    def build() -> SeriesResponse:
        out: list[SeriesWindow] = []
        for r, path in files:
            try:
                data = sersvc.read_series(path)
            except sersvc.SeriesFormatError as exc:
                raise HTTPException(500, detail=f"series '{r.series_key}': {exc}") from exc
            native = 1.0 / r.resolution_hz if r.resolution_hz > 0 else None
            # a bucket must hold at least one sample: if the window is tiny, still return points
            ds = sersvc.downsample(data, start, end if end > start else start + 1e-9, resolution,
                                   native, col_filter)  # fmt: skip
            out.append(
                SeriesWindow(
                    key=r.series_key,
                    resolution_hz=r.resolution_hz,
                    bucket_s=ds.bucket_s,
                    level=ds.level,
                    columns=list(ds.values),
                    t=ds.t,
                    count=ds.count,
                    values={k: BucketStats(**v) for k, v in ds.values.items()},
                )
            )
        return SeriesResponse(
            movie_id=movie_id,
            from_s=start,
            to_s=end,
            resolution=resolution,
            series=out,
            missing=missing,
        )

    return _cached_json(request, etag, build)


# --------------------------------------------------------------------------------------------
# Segments
# --------------------------------------------------------------------------------------------
@router.get("/movies/{movie_id}/segments", response_model=SegmentsResponse)
def segments(
    movie_id: int,
    request: Request,
    kinds: str = Query(..., description=f"Comma-separated: {', '.join(segsvc.KINDS)}"),
    t_from: float | None = Query(None, alias="from"),
    t_to: float | None = Query(None, alias="to"),
    subtitle_track: int | None = Query(
        None, ge=0, description="Index into media.subtitles (default: the default/first text track)"
    ),
    limit: int = Query(20_000, ge=1, le=100_000, description="Maximum items per kind"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    _get_movie(session, movie_id)
    _window(t_from, t_to)
    wanted = list(dict.fromkeys(_split(kinds)))
    unknown = [k for k in wanted if k not in segsvc.KINDS]
    if not wanted or unknown:
        raise HTTPException(
            422,
            detail=f"unknown kind(s): {', '.join(unknown) or '(none given)'}; "
            f"expected any of {', '.join(segsvc.KINDS)}",
        )
    ingest = (
        latest_outputs(session, movie_id).get("ingest", {})
        if any(k in ("chapter", "subtitle") for k in wanted)
        else {}
    )
    base = movie_dir(settings.amm_data_dir, movie_id)

    out: dict[str, SegmentKind] = {}
    for kind in wanted:
        meta: dict[str, Any] = {}
        truncated = False
        if kind in segsvc.DB_KINDS:
            items, truncated = segsvc.db_segments(session, movie_id, kind, t_from, t_to, limit)
        elif kind == "reaction":
            items = segsvc.in_window(segsvc.reaction_segments(base), t_from, t_to, points=True)
        elif kind == "chapter":
            items = segsvc.in_window(segsvc.chapter_segments(ingest.get("chapters", [])), t_from,
                                     t_to)  # fmt: skip
        else:  # subtitle
            subs = list(ingest.get("subtitles", []))
            track = segsvc.pick_subtitle_track(subs, subtitle_track)
            meta = {
                "track": track,
                "language": subs[track].get("language") if track is not None else None,
                "tracks": [
                    {"index": i, "language": s.get("language"), "title": s.get("title")}
                    for i, s in enumerate(subs)
                    if s.get("kind") == "text" and s.get("vtt")
                ],
            }
            items = (
                segsvc.in_window(segsvc.subtitle_segments(base, subs, track), t_from, t_to)
                if track is not None
                else []
            )
        if len(items) > limit:
            items, truncated = items[:limit], True
        out[kind] = SegmentKind(
            count=len(items),
            truncated=truncated,
            items=[SegmentOut(**vars(s)) for s in items],
            meta=meta,
        )
    payload = SegmentsResponse(movie_id=movie_id, from_s=t_from, to_s=t_to, kinds=out)
    return _cached_json(request, _etag("segments", payload.model_dump()), lambda: payload)
