"""Send a movie to AuraPredictor's `/v1/predict/upcoming` (P19, PLAN.md §8).

* `inputs()` maps our features to the endpoint's inputs (genre, lead actor, supporting actors,
  director, music director, runtime, language) and merges what the user enters (release date,
  budget) or overrides.
* `predict()` POSTs them. It never raises for a network or HTTP failure: a server that is down
  gives `status: "unavailable"`, an HTTP error `status: "error"` with AuraPredictor's reason.
* `parse_bands()` reads the revenue band per assumed rating from the response, whichever of the
  shapes listed in predictor.yaml `aura_predictor.response` it uses; `choose_band()` picks the
  band for our virtual-audience rating and says why.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from amm.taxonomy.predictor import AuraPredictorMap

INPUT_KEYS = (
    "title",
    "genre",
    "lead_actor",
    "supporting_actors",
    "director",
    "music_director",
    "runtime_min",
    "language",
    "release_date",
    "budget",
)
USER_KEYS = ("release_date", "budget")
_RANGE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|\u2013|to)\s*(-?\d+(?:\.\d+)?)\s*$")


def base_url(cfg: AuraPredictorMap, override: str | None) -> str:
    return (override or cfg.base_url).rstrip("/")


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
    out: dict[str, Any] = {k: None for k in INPUT_KEYS}
    out["title"] = title
    src["title"] = "movie title"
    genres = features.get("genres")
    if genres:
        out["genre"] = ", ".join(genres)
        src["genre"] = "TMDB genres"
    elif features.get("primary_genre"):
        out["genre"] = str(features["primary_genre"]).title()
        src["genre"] = "LLM synthesis primary genre"
    for key, feat in (
        ("lead_actor", "lead_actor_name"),
        ("director", "director_name"),
        ("music_director", "music_director_name"),
    ):
        if features.get(feat):
            out[key] = features[feat]
            src[key] = f"feature {feat}"
    if features.get("supporting_actors"):
        out["supporting_actors"] = list(features["supporting_actors"])
        src["supporting_actors"] = "feature supporting_actors"
    if features.get("runtime_min") is not None:
        out["runtime_min"] = round(float(features["runtime_min"]))
        src["runtime_min"] = "feature runtime_min (rounded)"
    lang = features.get("language")
    if lang:
        out["language"] = cfg.languages.get(str(lang), str(lang))
        src["language"] = f"feature language ({lang})"
    if tmdb.get("release_date"):
        out["release_date"] = str(tmdb["release_date"])[:10]
        src["release_date"] = "TMDB release date"
    for k, v in (user or {}).items():
        if k in out and v not in (None, ""):
            out[k] = v
            src[k] = "entered"
    return out, src


def missing(inp: dict[str, Any]) -> list[str]:
    """Inputs AuraPredictor needs that are still empty."""
    need = ("genre", "lead_actor", "director", "runtime_min", "language", "release_date")
    return [k for k in need if inp.get(k) in (None, "", [])]


def request_body(inp: dict[str, Any], cfg: AuraPredictorMap) -> dict[str, Any]:
    return {field: inp.get(key) for field, key in cfg.request.items() if inp.get(key) is not None}


def _first(d: dict[str, Any], names: tuple[str, ...]) -> Any:
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return None


def _num(x: Any) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.replace(",", ""))
        except ValueError:
            return None
    return None


def _rating_span(x: Any) -> tuple[float, float] | None:
    """A rating as (lo, hi): 7 → (7, 7); "6-7" / [6, 7] / {"min": 6, "max": 7} → (6, 7)."""
    if isinstance(x, (list, tuple)) and len(x) == 2:
        lo, hi = _num(x[0]), _num(x[1])
        return (lo, hi) if lo is not None and hi is not None else None
    if isinstance(x, dict):
        lo, hi = _num(x.get("min", x.get("lo"))), _num(x.get("max", x.get("hi")))
        return (lo, hi) if lo is not None and hi is not None else None
    if isinstance(x, str):
        m = _RANGE.match(x)
        if m:
            return float(m.group(1)), float(m.group(2))
    n = _num(x)
    return (n, n) if n is not None else None


def _band(
    item: dict[str, Any], cfg: AuraPredictorMap, rating_key: Any = None
) -> dict[str, Any] | None:
    r = cfg.response
    span = _rating_span(rating_key if rating_key is not None else _first(item, r.rating))
    revenue = _num(_first(item, r.revenue))
    if revenue is None and span is None:
        return None
    return {
        "rating": None if span is None else (span[0] if span[0] == span[1] else list(span)),
        "rating_lo": None if span is None else span[0],
        "rating_hi": None if span is None else span[1],
        "revenue": revenue,
        "low": _num(_first(item, r.low)),
        "high": _num(_first(item, r.high)),
        "tier": _first(item, r.tier),
        "currency": _first(item, r.currency),
    }


def parse_bands(resp: Any, cfg: AuraPredictorMap) -> list[dict[str, Any]]:
    """The per-rating revenue bands in a response, sorted by rating."""
    found: Any = None
    if isinstance(resp, list):
        found = resp
    elif isinstance(resp, dict):
        for scope in (resp, *(v for v in resp.values() if isinstance(v, dict))):
            found = _first(scope, cfg.response.bands)
            if found is not None:
                break
    bands: list[dict[str, Any]] = []
    if isinstance(found, list):
        bands = [b for b in (_band(x, cfg) for x in found if isinstance(x, dict)) if b]
    elif isinstance(found, dict):  # {"6": {...}, "7": {...}} or {"6": 120.5}
        for k, x in found.items():
            item = x if isinstance(x, dict) else {cfg.response.revenue[0]: x}
            b = _band(item, cfg, rating_key=k)
            if b:
                bands.append(b)
    elif isinstance(resp, dict):  # one prediction, no per-rating breakdown
        b = _band(resp, cfg)
        if b:
            bands = [b]
    bands.sort(key=lambda b: (b["rating_lo"] is None, b["rating_lo"] or 0.0))
    return bands


def choose_band(
    bands: list[dict[str, Any]], rating: float | None, scale: float = 1.0
) -> tuple[int | None, str]:
    """(index of the band for our rating, why). Our 0-10 rating times `scale` is looked up: the band
    whose range holds it, else the nearest rating."""
    if not bands:
        return None, "AuraPredictor returned no revenue band"
    if rating is None:
        return None, "no virtual-audience rating yet (run the analysis), so no band is picked"
    r = rating * scale
    rated = [(i, b) for i, b in enumerate(bands) if b["rating_lo"] is not None]
    if not rated:
        return 0, f"one band without a rating; our rating {r:.1f} does not change it"
    for i, b in rated:
        if b["rating_lo"] <= r <= b["rating_hi"]:
            lo, hi = b["rating_lo"], b["rating_hi"]
            where = f"{lo:g}" if lo == hi else f"{lo:g}\u2013{hi:g}"
            return i, f"our virtual-audience rating {r:.1f} falls in the {where} band"
    i, b = min(rated, key=lambda ib: abs((ib[1]["rating_lo"] + ib[1]["rating_hi"]) / 2 - r))
    mid = (b["rating_lo"] + b["rating_hi"]) / 2
    return i, f"our virtual-audience rating {r:.1f} is closest to the {mid:g} band"


def _detail(res: httpx.Response) -> str:
    try:
        body = res.json()
        d = body.get("detail") if isinstance(body, dict) else None
        return str(d if d is not None else body)[:400]
    except ValueError:
        return res.text[:400]


def predict(
    inp: dict[str, Any],
    *,
    rating: float | None,
    cfg: AuraPredictorMap,
    url: str,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """POST the inputs; the outcome as a record that is safe to store and show."""
    body = request_body(inp, cfg)
    endpoint = url + cfg.path
    out: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "url": endpoint,
        "request": body,
        "rating": rating,
        "bands": [],
        "chosen": None,
        "why": None,
    }
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=cfg.timeout_s, transport=transport) as c:
            res = c.post(endpoint, json=body)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        out |= {
            "status": "unavailable",
            "message": f"AuraPredictor is not reachable at {url} ({type(e).__name__}). "
            "Start its server and try again.",
        }
        return out
    except httpx.TimeoutException:
        out |= {
            "status": "unavailable",
            "message": f"AuraPredictor did not answer within {cfg.timeout_s:g} s.",
        }
        return out
    except httpx.HTTPError as e:
        out |= {
            "status": "unavailable",
            "message": f"AuraPredictor request failed: {type(e).__name__}",
        }
        return out
    out["elapsed_ms"] = round((time.monotonic() - t0) * 1000)
    out["http_status"] = res.status_code
    if res.status_code >= 400:
        out |= {
            "status": "error",
            "message": f"AuraPredictor answered {res.status_code}: {_detail(res)}",
        }
        return out
    try:
        payload = res.json()
    except ValueError:
        out |= {
            "status": "error",
            "message": "AuraPredictor answered with something that is not JSON",
        }
        return out
    bands = parse_bands(payload, cfg)
    idx, why = choose_band(bands, rating, cfg.rating_scale)
    out |= {
        "status": "ok" if bands else "error",
        "message": None
        if bands
        else "no revenue band found in the response (see predictor.yaml aura_predictor.response)",
        "bands": bands,
        "chosen": idx,
        "why": why,
        "response": payload if len(str(payload)) <= 20000 else {"truncated": True},
    }
    return out


def health(
    cfg: AuraPredictorMap, url: str, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=3.0, transport=transport) as c:
            res = c.get(url + cfg.health_path)
        return {"reachable": True, "status": res.status_code, "url": url}
    except httpx.HTTPError as e:
        return {"reachable": False, "error": type(e).__name__, "url": url}
