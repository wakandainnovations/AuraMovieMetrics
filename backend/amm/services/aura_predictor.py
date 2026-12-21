"""Send a movie to AuraPredictor's `POST /v1/predict/upcoming` (P19, PLAN.md §8).

The contract is AuraPredictor's `aurapredictor/api/README.md` / `api/app.py`
(`UpcomingMovieRequest`, `UpcomingMovieResponse`):

* Request (camelCase): `movieName`, `releaseDate` (YYYY-MM-DD), `language`, `budget` (> 0) and
  `runtime` (> 0, minutes) are required; `genre`, `cbfcRating`, `productionCompany`, `leadActor`,
  `supportingActors` (at most 4), `director`, `musicDirector` and `ratings` are optional.
* Response: `{movieName, releaseDate, language, modelVersion, predictions: [{rating, revenue, low,
  high}], notes}`, one prediction per assumed audience rating. Money is in the units of
  `india_movies_data_collection` (US dollars).
* 422 for a bad request, 503 while its model is untrained.

`inputs()` maps our features to those inputs (names in AuraPredictor's spelling where its data
has the person) and merges what the user enters. `predict()` sends our own virtual-audience
rating among the `ratings`, so the band for it is computed by AuraPredictor rather than looked up.
It never raises for a network or HTTP failure: the outcome is a `status`.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx

from amm.taxonomy.predictor import AuraPredictorMap

INPUT_KEYS = (
    "title",
    "release_date",
    "language",
    "budget",
    "runtime_min",
    "genre",
    "cbfc_rating",
    "production_company",
    "lead_actor",
    "supporting_actors",
    "director",
    "music_director",
)
USER_KEYS = ("release_date", "budget")


def base_url(cfg: AuraPredictorMap, override: str | None) -> str:
    return (override or cfg.base_url).rstrip("/")


def _name(features: dict[str, Any], prefix: str) -> tuple[str | None, str]:
    credited, aura = features.get(f"{prefix}_name"), features.get(f"{prefix}_aura_name")
    if aura:
        how = "" if aura == credited else f" (credited as {credited!r})"
        return str(aura), f"AuraPredictor's spelling{how}"
    if credited:
        return str(credited), "credited name; not in AuraPredictor's data, so it is unknown there"
    return None, ""


def inputs(
    features: dict[str, Any],
    *,
    title: str,
    tmdb: dict[str, Any],
    cfg: AuraPredictorMap,
    user: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """(inputs, where each came from). User values win over everything we derived."""
    src: dict[str, str] = {}
    out: dict[str, Any] = dict.fromkeys(INPUT_KEYS)
    out["title"] = title
    src["title"] = "movie title"
    genres = features.get("genres")
    if genres:
        out["genre"] = ", ".join(genres)
        src["genre"] = "TMDB genres"
    elif features.get("primary_genre"):
        out["genre"] = str(features["primary_genre"]).title()
        src["genre"] = "LLM synthesis primary genre"
    for key, prefix in (
        ("lead_actor", "lead_actor"),
        ("director", "director"),
        ("music_director", "music_director"),
    ):
        out[key], how = _name(features, prefix)
        if out[key]:
            src[key] = how
    sup = features.get("supporting_actors_aura") or features.get("supporting_actors")
    if sup:
        out["supporting_actors"] = list(sup)[: cfg.max_supporting]
        known = features.get("supporting_actors_known")
        src["supporting_actors"] = f"billing slots 2-{len(out['supporting_actors']) + 1}" + (
            "" if known is None else f"; {known} in AuraPredictor's data"
        )
    if features.get("runtime_min") is not None:
        out["runtime_min"] = round(float(features["runtime_min"]))
        src["runtime_min"] = "media runtime (rounded)"
    lang = features.get("language")
    if lang:
        out["language"] = cfg.languages.get(str(lang), str(lang))
        src["language"] = f"analysis language ({lang})"
    band = features.get("certification_band")
    if band and band in cfg.cbfc:
        out["cbfc_rating"] = cfg.cbfc[band]
        src["cbfc_rating"] = f"our indicative band {band}, not a real certificate"
    pcs = features.get("production_companies")
    if pcs:
        out["production_company"] = ", ".join(pcs)
        src["production_company"] = "TMDB production companies"
    if tmdb.get("release_date"):
        out["release_date"] = str(tmdb["release_date"])[:10]
        src["release_date"] = "TMDB release date"
    for k, v in (user or {}).items():
        if k in out and v not in (None, "", []):
            out[k] = v
            src[k] = "entered"
    return out, src


def missing(inp: dict[str, Any], cfg: AuraPredictorMap) -> list[str]:
    """Required inputs that are still empty (AuraPredictor answers 422 without them)."""
    gaps = [k for k in cfg.required if inp.get(k) in (None, "", [])]
    for k in ("budget", "runtime_min"):  # both must be > 0
        v = inp.get(k)
        if k not in gaps and isinstance(v, (int, float)) and v <= 0:
            gaps.append(k)
    return gaps


def ratings(rating: float | None, cfg: AuraPredictorMap) -> list[float]:
    """The assumed ratings to score: the defaults plus ours (0-10, one decimal)."""
    rs = {float(r) for r in cfg.default_ratings}
    if rating is not None:
        rs.add(round(min(10.0, max(0.0, rating * cfg.rating_scale)), 1))
    return sorted(rs)


def request_body(
    inp: dict[str, Any], cfg: AuraPredictorMap, rating: float | None
) -> dict[str, Any]:
    vals = {**inp, "ratings": ratings(rating, cfg)}
    if vals.get("supporting_actors"):
        vals["supporting_actors"] = list(vals["supporting_actors"])[: cfg.max_supporting]
    return {
        field: vals[key]
        for field, key in cfg.request.items()
        if vals.get(key) not in (None, "", [])
    }


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def parse_predictions(
    payload: Any, rating: float | None, cfg: AuraPredictorMap
) -> tuple[list[dict[str, Any]], int | None, str]:
    """(bands sorted by rating, index of ours, why) from an UpcomingMovieResponse."""
    items = payload.get("predictions") if isinstance(payload, dict) else None
    bands: list[dict[str, Any]] = [
        {
            "rating": _num(p.get("rating")),
            "revenue": _num(p.get("revenue")),
            "low": _num(p.get("low")),
            "high": _num(p.get("high")),
            "currency": cfg.budget_unit,
        }
        for p in (items if isinstance(items, list) else [])
        if isinstance(p, dict) and _num(p.get("rating")) is not None
    ]
    bands.sort(key=lambda b: b["rating"])
    if not bands:
        return [], None, "AuraPredictor returned no prediction"
    if rating is None:
        return bands, None, "no virtual-audience rating yet (run the analysis): default scenarios"
    ours = round(rating * cfg.rating_scale, 1)
    idx = next((i for i, b in enumerate(bands) if abs(b["rating"] - ours) < 0.05), None)
    if idx is None:
        return bands, None, f"our rating {ours:.1f} is not among the predictions"
    why = f"AuraPredictor scored our virtual-audience rating {ours:.1f} itself"
    if ours > cfg.rating_ceiling:
        why += f"; it scores every rating above about {cfg.rating_ceiling:g} the same"
    return bands, idx, why


def _detail(res: httpx.Response) -> str:
    try:
        body = res.json()
    except ValueError:
        return res.text[:400]
    d = body.get("detail") if isinstance(body, dict) else body
    if isinstance(d, list):  # pydantic field errors
        return "; ".join(
            f"{'.'.join(str(x) for x in (e.get('loc') or [])[1:])}: {e.get('msg')}"
            for e in d
            if isinstance(e, dict)
        )[:400]
    return str(d)[:400]


def predict(
    inp: dict[str, Any],
    *,
    rating: float | None,
    cfg: AuraPredictorMap,
    url: str,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """POST the inputs; the outcome as a record that is safe to store and show."""
    body = request_body(inp, cfg, rating)
    endpoint = url + cfg.path
    out: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "url": endpoint,
        "request": body,
        "rating": rating,
        "bands": [],
        "chosen": None,
        "why": None,
        "notes": [],
        "model_version": None,
        "currency": cfg.budget_unit,
    }
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=cfg.timeout_s, transport=transport) as c:
            res = c.post(endpoint, json=body)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        return out | {
            "status": "unavailable",
            "message": f"AuraPredictor is not reachable at {url} ({type(e).__name__}). "
            "Start its server (python scripts/serve_api.py) and try again.",
        }
    except httpx.TimeoutException:
        return out | {
            "status": "unavailable",
            "message": f"AuraPredictor did not answer within {cfg.timeout_s:g} s.",
        }
    except httpx.HTTPError as e:
        return out | {
            "status": "unavailable",
            "message": f"AuraPredictor request failed: {type(e).__name__}",
        }
    out["elapsed_ms"] = round((time.monotonic() - t0) * 1000)
    out["http_status"] = res.status_code
    if res.status_code == 503:
        return out | {
            "status": "unavailable",
            "message": "AuraPredictor is running but has no trained revenue model "
            f"({_detail(res)}).",
        }
    if res.status_code >= 400:
        return out | {
            "status": "error",
            "message": f"AuraPredictor answered {res.status_code}: {_detail(res)}",
        }
    try:
        payload = res.json()
    except ValueError:
        return out | {
            "status": "error",
            "message": "AuraPredictor answered with something that is not JSON",
        }
    bands, idx, why = parse_predictions(payload, rating, cfg)
    notes = payload.get("notes") if isinstance(payload, dict) else None
    return out | {
        "status": "ok" if bands else "error",
        "message": None if bands else "the response has no predictions",
        "bands": bands,
        "chosen": idx,
        "why": why,
        "notes": [str(n) for n in notes] if isinstance(notes, list) else [],
        "model_version": payload.get("modelVersion") if isinstance(payload, dict) else None,
        "response": payload if len(str(payload)) <= 20000 else {"truncated": True},
    }


def health(
    cfg: AuraPredictorMap, url: str, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=3.0, transport=transport) as c:
            res = c.get(url + cfg.health_path)
    except httpx.HTTPError as e:
        return {"reachable": False, "error": type(e).__name__, "url": url}
    try:
        body = res.json()
    except ValueError:
        body = {}
    return {
        "reachable": True,
        "status": res.status_code,
        "url": url,
        "model_loaded": body.get("modelLoaded") if isinstance(body, dict) else None,
    }
