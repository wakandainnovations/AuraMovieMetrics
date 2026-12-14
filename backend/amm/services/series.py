"""Dense time series: parquet files in `AMM_DATA_DIR/<movie>/series/`, indexed by `metric_series`.

File format (one file per `series_key`):
  * column `t`: seconds from the start of the film (float64), ascending;
  * one or more numeric value columns (e.g. `value`, or one per emotion family for a stream).

Reading is downsampled on a **power-of-two ladder**: `bucket_s = native_dt * 2**level`, with
buckets aligned to absolute multiples of `bucket_s` (not to the request's `from`). The same window
at the same zoom always yields the same buckets, so clients can cache fixed tiles per level.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from amm.core.storage import atomic_output, safe_child
from amm.db.models import MetricSeries

TIME_COL = "t"
MAX_BUCKETS = 20_000
LADDER_EPS = 1e-9


class SeriesFormatError(ValueError):
    """A parquet file does not follow the series format."""


@dataclass(frozen=True)
class SeriesData:
    t: np.ndarray  # float64, ascending
    columns: dict[str, np.ndarray]  # float64, same length as t (NaN = missing)

    @property
    def native_dt(self) -> float:
        """Median sample spacing (0 for fewer than two samples)."""
        if self.t.size < 2:
            return 0.0
        d = np.diff(self.t)
        d = d[d > 0]
        return float(np.median(d)) if d.size else 0.0


@dataclass(frozen=True)
class Downsampled:
    bucket_s: float
    level: int
    t: list[float]  # bucket start times (only buckets that hold samples)
    count: list[int]
    values: dict[str, dict[str, list[float | None]]]  # column -> {min, max, mean}


# --------------------------------------------------------------------------------------------
# Reading (with a small in-process cache keyed on path + mtime + size)
# --------------------------------------------------------------------------------------------
_CACHE: OrderedDict[tuple[str, int, int], SeriesData] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 32


def file_signature(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    return (str(path), st.st_mtime_ns, st.st_size)


def read_series(path: Path) -> SeriesData:
    sig = file_signature(path)
    with _CACHE_LOCK:
        hit = _CACHE.get(sig)
        if hit is not None:
            _CACHE.move_to_end(sig)
            return hit
    data = _read(path)
    with _CACHE_LOCK:
        _CACHE[sig] = data
        _CACHE.move_to_end(sig)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return data


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _read(path: Path) -> SeriesData:
    table = pq.read_table(path)
    if TIME_COL not in table.column_names:
        raise SeriesFormatError(f"{path.name}: missing time column '{TIME_COL}'")
    t = _as_float(table.column(TIME_COL), TIME_COL, path)
    cols: dict[str, np.ndarray] = {}
    for name in table.column_names:
        if name == TIME_COL:
            continue
        col = table.column(name)
        if (
            pa.types.is_integer(col.type)
            or pa.types.is_floating(col.type)
            or pa.types.is_boolean(col.type)
        ):
            cols[name] = _as_float(col, name, path)
    if not cols:
        raise SeriesFormatError(f"{path.name}: no numeric value columns")
    if t.size > 1 and np.any(np.diff(t) < 0):
        order = np.argsort(t, kind="stable")
        t = t[order]
        cols = {k: v[order] for k, v in cols.items()}
    return SeriesData(t=t, columns=cols)


def _as_float(col: pa.ChunkedArray, name: str, path: Path) -> np.ndarray:
    try:
        arr = col.cast(pa.float64()).to_numpy(zero_copy_only=False)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
        raise SeriesFormatError(f"{path.name}: column '{name}' is not numeric") from exc
    return np.asarray(arr, dtype=np.float64)


# --------------------------------------------------------------------------------------------
# Downsampling
# --------------------------------------------------------------------------------------------
def ladder_level(span_s: float, max_buckets: int, native_dt: float) -> int:
    """Smallest level k ≥ 0 such that `span_s / (native_dt * 2**k) <= max_buckets`."""
    if native_dt <= 0 or span_s <= 0 or max_buckets <= 0:
        return 0
    ratio = span_s / (max_buckets * native_dt)
    if ratio <= 1:
        return 0
    return max(0, math.ceil(math.log2(ratio) - LADDER_EPS))


def downsample(
    data: SeriesData,
    t_from: float,
    t_to: float,
    max_buckets: int,
    native_dt: float | None = None,
    columns: list[str] | None = None,
) -> Downsampled:
    dt = native_dt if native_dt and native_dt > 0 else data.native_dt
    span = max(0.0, t_to - t_from)
    level = ladder_level(span, max_buckets, dt)
    bucket = dt * (2**level) if dt > 0 else max(span, 1.0)
    names = [c for c in (columns or list(data.columns)) if c in data.columns]

    lo = int(np.searchsorted(data.t, t_from, side="left"))
    hi = int(np.searchsorted(data.t, t_to, side="left"))
    t = data.t[lo:hi]
    if t.size == 0:
        empty: dict[str, dict[str, list[float | None]]] = {
            n: {"min": [], "max": [], "mean": []} for n in names
        }
        return Downsampled(bucket, level, [], [], empty)

    # tiny epsilon so samples sitting exactly on a bucket edge are not pushed down by float error
    idx = np.floor(t / bucket + 1e-9).astype(np.int64)
    starts = np.flatnonzero(np.r_[True, idx[1:] != idx[:-1]])
    counts = np.diff(np.r_[starts, idx.size])
    out_t = [round(float(i * bucket), 9) for i in idx[starts]]

    values: dict[str, dict[str, list[float | None]]] = {}
    for name in names:
        v = data.columns[name][lo:hi]
        finite = np.isfinite(v)
        n_ok = np.add.reduceat(finite.astype(np.int64), starts)
        vmin = np.minimum.reduceat(np.where(finite, v, np.inf), starts)
        vmax = np.maximum.reduceat(np.where(finite, v, -np.inf), starts)
        vsum = np.add.reduceat(np.where(finite, v, 0.0), starts)
        with np.errstate(invalid="ignore", divide="ignore"):
            vmean = vsum / n_ok
        values[name] = {
            "min": _json_floats(vmin, n_ok),
            "max": _json_floats(vmax, n_ok),
            "mean": _json_floats(vmean, n_ok),
        }
    return Downsampled(bucket, level, out_t, counts.astype(int).tolist(), values)


def _json_floats(arr: np.ndarray, ok: np.ndarray) -> list[float | None]:
    rounded = np.round(arr, 6)
    return [float(x) if n else None for x, n in zip(rounded.tolist(), ok.tolist(), strict=True)]


# --------------------------------------------------------------------------------------------
# Writing (for stages): parquet file + metric_series index row
# --------------------------------------------------------------------------------------------
def series_relpath(series_key: str) -> str:
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in series_key)
    return f"series/{safe}.parquet"


def summarize(t: np.ndarray, columns: dict[str, np.ndarray]) -> dict[str, Any]:
    col_stats: dict[str, dict[str, float | None]] = {}
    for name, v in columns.items():
        finite = v[np.isfinite(v)]
        col_stats[name] = (
            {
                "min": float(finite.min()),
                "max": float(finite.max()),
                "mean": float(finite.mean()),
            }
            if finite.size
            else {"min": None, "max": None, "mean": None}
        )
    return {
        "n": int(t.size),
        "t_start": float(t[0]) if t.size else None,
        "t_end": float(t[-1]) if t.size else None,
        "columns": list(columns),
        "stats": col_stats,
    }


def write_series(
    session: Session,
    movie_dir: Path,
    movie_id: int,
    series_key: str,
    t: np.ndarray,
    columns: dict[str, np.ndarray],
    resolution_hz: float,
    stage_version: str | None = None,
    extra_summary: dict[str, Any] | None = None,
) -> MetricSeries:
    """Write `series/<key>.parquet` atomically and upsert its `metric_series` row."""
    t = np.asarray(t, dtype=np.float64)
    cols = {k: np.asarray(v, dtype=np.float64) for k, v in columns.items()}
    if TIME_COL in cols:
        raise SeriesFormatError(f"'{TIME_COL}' is reserved for time")
    if any(v.shape != t.shape for v in cols.values()):
        raise SeriesFormatError("every column must have the same length as t")
    if t.size > 1 and np.any(np.diff(t) < 0):
        raise SeriesFormatError("t must be ascending")
    rel = series_relpath(series_key)
    target = safe_child(movie_dir, rel)
    table = pa.table({TIME_COL: t, **cols})
    with atomic_output(target) as tmp:
        pq.write_table(table, tmp, compression="zstd")
    summary = {**summarize(t, cols), **(extra_summary or {})}
    stmt = (
        insert(MetricSeries)
        .values(
            movie_id=movie_id,
            series_key=series_key,
            resolution_hz=resolution_hz,
            parquet_path=rel,
            stage_version=stage_version,
            summary=summary,
        )
        .on_conflict_do_update(
            index_elements=["movie_id", "series_key"],
            set_={
                "resolution_hz": resolution_hz,
                "parquet_path": rel,
                "stage_version": stage_version,
                "summary": summary,
            },
        )
    )
    session.execute(stmt)
    row = session.scalars(
        select(MetricSeries).where(
            MetricSeries.movie_id == movie_id, MetricSeries.series_key == series_key
        )
    ).one()
    return row
