"""Emotion (P11): the fused expressed emotion over a time window (columnar, for the Emotion
panel), the film summary + per-scene readings, and helpers that the transcript, face-box and
segment endpoints use to attach emotion to lines, faces and scenes.

Everything here reads the `emotion_fusion` outputs; nothing is recomputed per request.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import RootModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie, latest_outputs
from amm.api.timeline import _cached_json, _etag
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Scene
from amm.services.emotion_fusion import FACES_PARQUET, STEP_SOURCES, STEPS_PARQUET, SUMMARY_JSON

router = APIRouter(tags=["emotion"])
MAX_WINDOW_S = 600.0


@lru_cache(maxsize=4)
def _steps(path: str, mtime: float) -> dict[str, np.ndarray]:
    import pyarrow.parquet as pq

    t = pq.read_table(path)
    return {c: t.column(c).to_numpy() for c in t.column_names}


def _r(x: np.ndarray, nd: int = 3) -> list[float | None]:
    v = np.asarray(x, np.float64)
    return [None if not np.isfinite(a) else round(float(a), nd) for a in v]


@router.get("/movies/{movie_id}/emotion")
def emotion_window(
    movie_id: int,
    request: Request,
    t_from: float = Query(0.0, alias="from", ge=0),
    t_to: float = Query(..., alias="to", gt=0),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """The fused expressed emotion per step in [from, to): family probabilities, top family and
    nuance, the nuance shares, intensity, valence, arousal and each source's share / top family /
    intensity. Columnar: `t[i]` with `probs[i][k]` in `families` order. Steps without evidence
    have `family = null`."""
    from amm.services.emotion_math import get_space

    _get_movie(session, movie_id)
    if t_to <= t_from or t_to - t_from > MAX_WINDOW_S:
        raise HTTPException(422, f"window must be 0 < to - from ≤ {MAX_WINDOW_S:g} s")
    out = latest_outputs(session, movie_id).get("emotion_fusion") or {}
    base = movie_dir(settings.amm_data_dir, movie_id)
    f = base / STEPS_PARQUET
    space = get_space()
    fams = space.family_ids()
    empty = {"from": t_from, "to": t_to, "status": "missing", "step_s": None, "families": fams,
             "nuances": list(space.nuances), "sources": list(STEP_SOURCES), "t": []}  # fmt: skip
    if not out or not f.is_file():
        return _cached_json(request, _etag("emotion-missing", movie_id), lambda: _Raw(empty))
    st = os.stat(f)
    tab = _steps(str(f), st.st_mtime)
    t = tab["t"]
    lo, hi = np.searchsorted(t, t_from, "left"), np.searchsorted(t, t_to, "left")
    sl = slice(int(lo), int(hi))
    probs = np.stack([tab[f"f_{k}"][sl] for k in fams], 1).astype(np.float64)
    nus = np.stack([tab[f"n_{n}"][sl] for n in space.nuances], 1).astype(np.float64)
    ok = np.isfinite(tab["intensity"][sl])
    top_f: list[int | None] = []
    top_n: list[int | None] = []
    from amm.services.emotion_math import top_family, top_nuance

    for i in range(len(probs)):
        if not ok[i]:
            top_f.append(None)
            top_n.append(None)
            continue
        fi = top_family(space, probs[i])
        top_f.append(fi)
        top_n.append(top_nuance(space, nus[i], fi))
    src: dict[str, Any] = {}
    for s in STEP_SOURCES:
        sf = np.stack([tab[f"{s}_{k}"][sl] for k in fams], 1).astype(np.float64)
        has = sf.sum(1) > 0
        src[s] = {
            "share": _r(np.where(ok, tab[f"share_{s}"][sl], np.nan)),
            "intensity": _r(tab[f"int_{s}"][sl], 1),
            "family": [top_family(space, sf[i]) if has[i] else None for i in range(len(sf))],
            "neutral": _r(np.where(has, sf[:, space.neutral], np.nan)),
        }
    payload = {
        "from": t_from, "to": t_to, "status": "ok", "step_s": out.get("step_s"),
        "mapping_version": out.get("mapping_version"),
        "families": fams, "nuances": list(space.nuances),
        "nuance_family": space.nuance_family.tolist(), "sources": list(STEP_SOURCES),
        "t": _r(t[sl], 3),
        "probs": [[round(float(x), 3) for x in row] for row in probs],
        "nuance_shares": [[round(float(x), 3) for x in row] for row in nus],
        "family": top_f, "nuance": top_n,
        "intensity": _r(tab["intensity"][sl], 1), "valence": _r(tab["valence"][sl]),
        "arousal": _r(tab["arousal"][sl]), "confidence": _r(tab["confidence"][sl]),
        "by_source": src,
    }  # fmt: skip
    return _cached_json(request, _etag("emotion", movie_id, st.st_mtime, t_from, t_to),
                        lambda: _Raw(payload))  # fmt: skip


@router.get("/movies/{movie_id}/emotion/summary")
def emotion_summary(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Film-level mix, calibration statistics and every scene's expressed emotion."""
    _get_movie(session, movie_id)
    base = movie_dir(settings.amm_data_dir, movie_id)
    f = base / SUMMARY_JSON
    summary = json.loads(f.read_text()) if f.is_file() else None
    scenes = [
        {"idx": r.idx, "start_s": r.start_s, "end_s": r.end_s,
         "emotion": compact(r.expressed_emotion or {}, with_sources=True)}
        for r in session.scalars(select(Scene).where(Scene.movie_id == movie_id)
                                 .order_by(Scene.idx))
    ]  # fmt: skip
    return {"status": "ok" if summary else "missing", "summary": summary, "scenes": scenes}


# --------------------------------------------------------------------------------------------
# helpers for the other endpoints
# --------------------------------------------------------------------------------------------
def compact(view: dict[str, Any], *, with_sources: bool = True) -> dict[str, Any] | None:
    """The stored fused view, trimmed for list payloads (transcript lines, scenes)."""
    if not view or "family" not in view:
        return None
    out = {k: view.get(k) for k in ("family", "nuance", "intensity", "neutral", "confidence",
                                    "valence", "arousal", "rationale")}  # fmt: skip
    out["families"] = dict(list((view.get("families") or {}).items())[:4])
    if with_sources:
        out["sources"] = {s: {k: v.get(k) for k in ("share", "family", "intensity", "neutral")}
                          for s, v in (view.get("sources") or {}).items()}  # fmt: skip
    if "peak" in view:
        out["peak"] = view["peak"]
    return out


@lru_cache(maxsize=4)
def _face_tab(path: str, mtime: float) -> dict[str, Any]:
    import pyarrow.parquet as pq

    t = pq.read_table(path)
    meta = t.schema.metadata or {}
    cols = {c: t.column(c).to_numpy() for c in t.column_names}
    by_track: dict[int, np.ndarray] = {}
    tr = cols["track"]
    order = np.lexsort((cols["t"], tr))
    for k, v in cols.items():
        cols[k] = v[order]
    tr = cols["track"]
    cuts = np.flatnonzero(np.diff(tr)) + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(tr)], strict=True):
        if b > a:
            by_track[int(tr[a])] = np.arange(a, b)
    return {
        "cols": cols, "by_track": by_track,
        "families": json.loads(meta.get(b"families", b"[]")),
        "nuances": json.loads(meta.get(b"nuances", b"[]")),
    }  # fmt: skip


def face_emotions(base: Path, t: np.ndarray, tracks: np.ndarray,
                  max_gap_s: float = 0.75) -> list[dict[str, Any] | None]:  # fmt: skip
    """Per face-box sample: the nearest emotion reading of the same track within `max_gap_s`
    as {family, nuance, intensity, neutral}, else None."""
    f = base / FACES_PARQUET
    out: list[dict[str, Any] | None] = [None] * len(t)
    if not f.is_file() or not len(t):
        return out
    ft = _face_tab(str(f), os.stat(f).st_mtime)
    c, fams, nus = ft["cols"], ft["families"], ft["nuances"]
    for tid in np.unique(tracks):
        rows = ft["by_track"].get(int(tid))
        if rows is None:
            continue
        rt = c["t"][rows]
        for i in np.flatnonzero(tracks == tid):
            j = int(np.clip(np.searchsorted(rt, t[i]), 0, len(rt) - 1))
            if j > 0 and abs(rt[j - 1] - t[i]) < abs(rt[j] - t[i]):
                j -= 1
            if abs(rt[j] - t[i]) > max_gap_s:
                continue
            r = rows[j]
            out[i] = {"family": fams[int(c["family"][r])], "nuance": nus[int(c["nuance"][r])],
                      "intensity": round(float(c["intensity"][r]), 1),
                      "neutral": round(float(c["neutral"][r]), 3)}  # fmt: skip
    return out


class _Raw(RootModel[dict[str, Any]]):
    """A plain JSON payload for `_cached_json` (ETag + gzip)."""
