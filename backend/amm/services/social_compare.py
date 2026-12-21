"""Predicted vs observed (P18, PLAN.md §7.4). Pure.

`predictions(film)` evaluates the predictor registry (`@predictor("scene_emotion")` …) over one
film's model outputs; `compare_level` pairs each target's predicted score with its observed
reception (`social_reception.aggregate`) and reports Spearman rho and Kendall tau (with p-values
and a bootstrap interval for rho), Pearson r, calibration bins, MAE where both sides are 0-100,
and the biggest misses by rank. `cross_movie` does the same across films from their stored
movie-level rows. What is compared at each level is `social.yaml` `compare.levels`.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.taxonomy.social import SocialTaxonomy

# --------------------------------------------------------------------------------------------
# What the model predicted
# --------------------------------------------------------------------------------------------


@dataclass
class TargetInfo:
    type: str
    key: str
    id: int | None
    label: str
    start_s: float | None = None
    end_s: float | None = None
    scene_idx: int | None = None


@dataclass
class FilmPredictions:
    scenes: list[dict[str, Any]]  # {id, idx, start, end, scores, engagement, region}
    songs: list[dict[str, Any]]  # {id, idx, start, end, title, scores}
    characters: list[dict[str, Any]]  # {id, label, screen_s, intensity, families}
    scorecard: dict[str, Any]  # movie_scorecard metrics JSON
    segments: dict[str, dict[str, Any]]  # key → {label, start, end, scene_ids}
    targets: dict[tuple[str, str], TargetInfo] = field(default_factory=dict)


Predictor = Callable[[FilmPredictions], dict[tuple[str, str], float]]
PREDICTORS: dict[str, Predictor] = {}


def predictor(name: str) -> Callable[[Predictor], Predictor]:
    def deco(fn: Predictor) -> Predictor:
        PREDICTORS[name] = fn
        return fn

    return deco


def _v(d: Any, *path: str) -> float | None:
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    if isinstance(d, (int, float)) and math.isfinite(float(d)):
        return float(d)
    return None


@predictor("scene_emotion")
def _scene_emotion(f: FilmPredictions) -> dict[tuple[str, str], float]:
    return {
        ("scene", str(s["id"])): v
        for s in f.scenes
        if (v := _v(s.get("scores"), "emotion", "value")) is not None
    }


@predictor("scene_memorability")
def _scene_mem(f: FilmPredictions) -> dict[tuple[str, str], float]:
    return {
        ("scene", str(s["id"])): v
        for s in f.scenes
        if (v := _v(s.get("scores"), "memorability", "value")) is not None
    }


@predictor("song_overall")
def _song_overall(f: FilmPredictions) -> dict[tuple[str, str], float]:
    return {
        ("song", str(s["id"])): v
        for s in f.songs
        if (v := _v(s.get("scores"), "overall", "value")) is not None
    }


@predictor("song_virality")
def _song_viral(f: FilmPredictions) -> dict[tuple[str, str], float]:
    return {
        ("song", str(s["id"])): v
        for s in f.songs
        if (v := _v(s.get("scores"), "virality", "value")) is not None
    }


@predictor("character_performance")
def _char_perf(f: FilmPredictions) -> dict[tuple[str, str], float]:
    """Mean face + voice intensity of the character (P11 via the scorecard profile), 0-100."""
    return {
        ("character", str(c["id"])): float(c["intensity"])
        for c in f.characters
        if isinstance(c.get("intensity"), (int, float))
    }


@predictor("character_presence")
def _char_presence(f: FilmPredictions) -> dict[tuple[str, str], float]:
    tot = sum(float(c.get("screen_s") or 0) for c in f.characters)
    if tot <= 0:
        return {}
    return {
        ("character", str(c["id"])): 100.0 * float(c.get("screen_s") or 0) / tot
        for c in f.characters
    }


def _half_engagement(f: FilmPredictions, key: str) -> float | None:
    seg = f.segments.get(key)
    if not seg:
        return None
    ids = set(seg.get("scene_ids") or [])
    acc = w = 0.0
    for s in f.scenes:
        m = _v(s.get("engagement"), "mean")
        if s["id"] in ids and m is not None:
            d = max(1.0, float(s["end"]) - float(s["start"]))
            acc += m * d
            w += d
    return acc / w if w > 0 else None


SEGMENT_FNS: dict[str, Callable[[FilmPredictions], float | None]] = {
    "first_half_engagement": lambda f: _half_engagement(f, "first_half"),
    "second_half_engagement": lambda f: _half_engagement(f, "second_half"),
    "interval_hook": lambda f: _v(f.scorecard, "metrics", "interval_hook", "score"),
    "climax_payoff": lambda f: _v(f.scorecard, "metrics", "climax_payoff", "score"),
    "songs_block": lambda f: _v(f.scorecard, "metrics", "songs", "score"),
    "craft_sound": lambda f: _v(f.scorecard, "metrics", "craft", "parts", "sound", "value"),
    "craft_performance": lambda f: _v(
        f.scorecard, "metrics", "craft", "parts", "performance", "value"
    ),
    "craft_dialogue": lambda f: _v(f.scorecard, "metrics", "craft", "parts", "dialogue", "value"),
    "craft_pacing": lambda f: _v(f.scorecard, "metrics", "craft", "parts", "pacing", "value"),
    "movie_rating": lambda f: (
        r * 10.0 if (r := _v(f.scorecard, "rating", "value")) is not None else None
    ),
}


def segment_predictions(
    f: FilmPredictions, tax: SocialTaxonomy
) -> dict[tuple[str, str], tuple[float, str]]:
    out: dict[tuple[str, str], tuple[float, str]] = {}
    for key, fn_name in tax.compare.segment_predictors.items():
        fn = SEGMENT_FNS.get(fn_name)
        v = fn(f) if fn else None
        if v is None:
            continue
        ttype, tkey = (
            ("aspect", key.split(":", 1)[1]) if key.startswith("aspect:") else ("segment", key)
        )
        out[(ttype, tkey)] = (float(v), fn_name)
    return out


@predictor("segment_score")
def _segment_score(f: FilmPredictions) -> dict[tuple[str, str], float]:
    from amm.taxonomy.social import load_social

    return {k: v for k, (v, _) in segment_predictions(f, load_social()).items()}


@predictor("movie_rating")
def _movie_rating(f: FilmPredictions) -> dict[tuple[str, str], float]:
    v = SEGMENT_FNS["movie_rating"](f)
    return {("movie", "film"): v} if v is not None else {}


# --------------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------------


def _finite(x: float | None) -> float | None:
    return None if x is None or not math.isfinite(x) else float(x)


def rank_stats(
    pred: Sequence[float], obs: Sequence[float], *, boot: int = 400, seed: int = 0
) -> dict[str, Any]:
    """Spearman rho, Kendall tau (with p-values), Pearson r and a 90% bootstrap interval for rho."""
    from scipy import stats

    x = np.asarray(pred, float)
    y = np.asarray(obs, float)
    n = len(x)
    out: dict[str, Any] = {"n": n}
    if n < 3 or np.ptp(x) == 0 or np.ptp(y) == 0:
        return out | {
            "spearman": None,
            "kendall": None,
            "pearson": None,
            "note": "too few or constant values",
        }
    rho, p_rho = stats.spearmanr(x, y)
    tau, p_tau = stats.kendalltau(x, y)
    r, p_r = stats.pearsonr(x, y)
    rng = np.random.default_rng(seed)
    bs = []
    for _ in range(boot):
        i = rng.integers(0, n, n)
        if np.ptp(x[i]) > 0 and np.ptp(y[i]) > 0:
            bs.append(stats.spearmanr(x[i], y[i])[0])
    ci = (
        [round(float(np.nanpercentile(bs, 5)), 3), round(float(np.nanpercentile(bs, 95)), 3)]
        if len(bs) >= 20
        else None
    )
    return out | {
        "spearman": _round(rho),
        "spearman_p": _round(p_rho, 4),
        "spearman_ci90": ci,
        "kendall": _round(tau),
        "kendall_p": _round(p_tau, 4),
        "pearson": _round(r),
        "pearson_p": _round(p_r, 4),
    }


def calibration(pred: Sequence[float], obs: Sequence[float], bins: int) -> dict[str, Any]:
    """Mean observed per predicted-quantile bin, the least-squares line obs ≈ a + b·pred, MAE."""
    x = np.asarray(pred, float)
    y = np.asarray(obs, float)
    if len(x) < 2:
        return {"bins": [], "slope": None, "intercept": None, "mae": None}
    order = np.argsort(x)
    parts = [p for p in np.array_split(order, min(bins, len(x))) if len(p)]
    rows = [
        {
            "pred": round(float(x[p].mean()), 1),
            "obs": round(float(y[p].mean()), 1),
            "n": len(p),
            "pred_range": [round(float(x[p].min()), 1), round(float(x[p].max()), 1)],
        }
        for p in parts
    ]
    slope = intercept = None
    if np.ptp(x) > 0:
        b, a = np.polyfit(x, y, 1)
        slope, intercept = round(float(b), 3), round(float(a), 2)
    return {
        "bins": rows,
        "slope": slope,
        "intercept": intercept,
        "mae": round(float(np.mean(np.abs(x - y))), 1),
    }


def pct_ranks(v: Sequence[float]) -> list[float]:
    from scipy.stats import rankdata

    a = np.asarray(v, float)
    if len(a) < 2:
        return [50.0] * len(a)
    r = rankdata(a, method="average")
    return [round(float(100.0 * (x - 1) / (len(a) - 1)), 1) for x in r]


def _round(x: Any, nd: int = 3) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return round(f, nd) if math.isfinite(f) else None


# --------------------------------------------------------------------------------------------
# One level of one film
# --------------------------------------------------------------------------------------------


def observed_value(rec: dict[str, Any], kind: str) -> float | None:
    if kind == "buzz":
        return _finite(rec["volume"].get("buzz"))
    if kind == "readme_score":
        return _finite(rec["sentiment"].get("readme_score"))
    return _finite(rec["sentiment"].get("approval"))


def compare_level(
    level: str,
    metric: str,
    observed_kind: str,
    predicted: dict[tuple[str, str], float],
    reception: dict[str, dict[str, Any]],
    targets: dict[tuple[str, str], TargetInfo],
    tax: SocialTaxonomy,
) -> dict[str, Any]:
    """Pairs and statistics for one (level, metric). Approval needs `min_posts` weighted labelled
    posts; buzz counts every predicted target (a target nobody posted about has buzz 0)."""
    c = tax.compare
    rows: list[dict[str, Any]] = []
    linked = 0
    for tgt, pv in predicted.items():
        if tgt[0] != level:
            continue
        rec = reception.get(f"{tgt[0]}:{tgt[1]}")
        if observed_kind == "buzz":
            ov = observed_value(rec, "buzz") if rec else 0.0
            ov = 0.0 if ov is None else ov
            n_posts = int(rec["volume"]["posts"]) if rec else 0
        else:
            if rec is None or rec["volume"].get("labelled_n", 0) < c.min_posts:
                continue
            ov = observed_value(rec, observed_kind)
            n_posts = int(rec["volume"]["posts"])
            if ov is None:
                continue
        linked += int(n_posts > 0)
        info = targets.get(tgt) or TargetInfo(tgt[0], tgt[1], None, tgt[1])
        rows.append(
            {
                "type": tgt[0],
                "key": tgt[1],
                "id": info.id,
                "label": info.label,
                "start_s": info.start_s,
                "scene_idx": info.scene_idx,
                "predicted": round(float(pv), 2),
                "observed": round(float(ov), 2),
                "n_posts": n_posts,
            }
        )
    res: dict[str, Any] = {
        "level": level,
        "metric": metric,
        "observed": observed_kind,
        "points": rows,
        "linked_targets": linked,
    }
    enough = len(rows) >= c.min_targets and (observed_kind != "buzz" or linked >= c.min_targets)
    if not enough:
        res |= {
            "stats": {
                "n": len(rows),
                "spearman": None,
                "kendall": None,
                "note": f"needs ≥ {c.min_targets} targets with posts",
            },
            "calibration": None,
            "misses": [],
        }
        return res
    p_vals = [float(r["predicted"]) for r in rows]
    o_vals = [float(r["observed"]) for r in rows]
    res["stats"] = rank_stats(p_vals, o_vals)
    res["calibration"] = (
        calibration(p_vals, o_vals, c.calibration_bins) if observed_kind != "buzz" else None
    )
    rp, ro = pct_ranks(p_vals), pct_ranks(o_vals)
    for r, a, b in zip(rows, rp, ro, strict=True):
        r["rank_pred"], r["rank_obs"], r["miss"] = a, b, round(a - b, 1)
    misses = sorted(rows, key=lambda r: -abs(r["miss"]))[: c.misses]
    res["misses"] = [
        {**r, "direction": "over-predicted" if r["miss"] > 0 else "under-predicted"}
        for r in misses
        if abs(r["miss"]) >= 25
    ]
    return res


def cross_movie(rows: Sequence[dict[str, Any]], tax: SocialTaxonomy) -> dict[str, Any]:
    """Movie level across films: `rows` = [{movie_id, title, predicted, observed, n_posts}]."""
    pts = [r for r in rows if r.get("predicted") is not None and r.get("observed") is not None]
    out: dict[str, Any] = {"points": pts}
    if len(pts) < tax.compare.min_targets:
        out["stats"] = {
            "n": len(pts),
            "spearman": None,
            "kendall": None,
            "note": f"needs ≥ {tax.compare.min_targets} analysed films with social data",
        }
        out["calibration"] = None
        return out
    pv = [float(r["predicted"]) for r in pts]
    ov = [float(r["observed"]) for r in pts]
    out["stats"] = rank_stats(pv, ov)
    out["calibration"] = calibration(pv, ov, tax.compare.calibration_bins)
    return out
