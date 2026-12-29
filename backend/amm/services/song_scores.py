"""Song scores (P15 `song_scores`): audio / lyrics / video / placement sub-scores, overall,
"why it works / what to fix" and predicted virality.

Each sub-score is a weighted mean of criteria (taxonomy/songs.yaml, P14 rubric semantics) over
named **signals** read from the song's features (`SIGNALS` below: one function each, so the
YAML can only name signals that exist). A missing signal makes its criterion n/a and lowers
`coverage`. Every number keeps its inputs and a rationale.

Feature shapes (written by the earlier stages):

* `audio` (song_audio): energy, danceability, valence, tempo_bpm, key, hook{strength,
  repetitions, time_to_hook_s}, melodic_memorability{value}, vocal_clarity_db, loudness_lufs,
  similarity{originality, hit_similarity}.
* `lyrics` (song_lyrics): coverage, rhyme_density, repetition, analysis{singability{score},
  chantability{score}, quotable_lines[], imagery{score}, cultural_resonance{score},
  narrative_fit{score}}.
* `video` (song_video): aesthetic, location_diversity, colourfulness, choreo_energy,
  dancer_sync, beat_cut{alignment}, lead_presence, scale.
* `placement` (this module, `placement()`): engagement before / during / after, speed-breaker
  risk, drop-risk share, spacing to the nearest other song.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

import numpy as np

Features = dict[str, Any]


def _get(d: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def _num(x: Any) -> float | None:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _f(*path: str) -> Callable[[Features], float | None]:
    return lambda f: _num(_get(f, *path))


def _quotable(f: Features) -> float | None:
    q = _get(f, "lyrics", "analysis", "quotable_lines")
    return float(len(q)) if isinstance(q, list) else None


# name → (sub-score family, getter, label)
SIGNALS: dict[str, tuple[str, Callable[[Features], float | None], str]] = {
    "hook_strength": ("audio", _f("audio", "hook", "strength"), "hook strength"),
    "time_to_hook_s": ("audio", _f("audio", "hook", "time_to_hook_s"), "seconds to the hook"),
    "hook_repetitions": ("audio", _f("audio", "hook", "repetitions"), "hook repetitions"),
    "melodic_memorability": (
        "audio",
        _f("audio", "melodic_memorability", "value"),
        "melodic memorability",
    ),
    "energy": ("audio", _f("audio", "energy"), "energy"),
    "danceability": ("audio", _f("audio", "danceability"), "danceability"),
    "vocal_clarity_db": ("audio", _f("audio", "vocal_clarity_db"), "vocal over music (dB)"),
    "loudness_lufs": ("audio", _f("audio", "loudness_lufs"), "loudness (LUFS)"),
    "originality": ("audio", _f("audio", "similarity", "originality"), "originality"),
    "singability": ("lyrics", _f("lyrics", "analysis", "singability", "score"), "singability"),
    "chantability": (
        "lyrics",
        _f("lyrics", "analysis", "chantability", "score"),
        "chant-ability",
    ),
    "quotable_lines": ("lyrics", _quotable, "quotable lines"),
    "rhyme_density": ("lyrics", _f("lyrics", "rhyme_density"), "rhyme density"),
    "lyric_repetition": ("lyrics", _f("lyrics", "repetition"), "repeated lines share"),
    "imagery": ("lyrics", _f("lyrics", "analysis", "imagery", "score"), "imagery"),
    "cultural_resonance": (
        "lyrics",
        _f("lyrics", "analysis", "cultural_resonance", "score"),
        "cultural resonance",
    ),
    "lyric_coverage": ("lyrics", _f("lyrics", "coverage"), "share of the song with lyrics"),
    "aesthetic": ("video", _f("video", "aesthetic"), "aesthetic (LAION 1-10)"),
    "location_diversity": ("video", _f("video", "location_diversity"), "location diversity"),
    "colourfulness": ("video", _f("video", "colourfulness"), "colourfulness"),
    "choreo_energy": ("video", _f("video", "choreo_energy"), "choreography energy"),
    "dancer_sync": ("video", _f("video", "dancer_sync"), "dancer sync"),
    "beat_cut_alignment": ("video", _f("video", "beat_cut", "alignment"), "cuts on the beat"),
    "lead_presence": ("video", _f("video", "lead_presence"), "lead on screen"),
    "scale": ("video", _f("video", "scale"), "scale"),
    "narrative_fit": (
        "placement",
        _f("lyrics", "analysis", "narrative_fit", "score"),
        "narrative fit",
    ),
    "speed_breaker_risk": (
        "placement",
        _f("placement", "speed_breaker_risk"),
        "speed-breaker risk",
    ),
    "engagement_during": ("placement", _f("placement", "engagement_during"), "engagement"),
    "drop_risk_share": ("placement", _f("placement", "drop_risk_share"), "drop-risk share"),
    "spacing_min": ("placement", _f("placement", "spacing_min"), "minutes to the nearest song"),
}


def _ramp(x: float | None, lo: float, hi: float) -> float | None:
    if x is None:
        return None
    return float(np.clip((x - lo) / (hi - lo), 0.0, 1.0))


# virality features: name → getter of a 0..1 value
VIRALITY_FEATURES: dict[str, Callable[[Features], float | None]] = {
    "hook_strength": _f("audio", "hook", "strength"),
    "time_to_hook_fast": lambda f: (
        None
        if (v := _ramp(_num(_get(f, "audio", "hook", "time_to_hook_s")), 15, 75)) is None
        else 1 - v
    ),
    "melodic_memorability": _f("audio", "melodic_memorability", "value"),
    "singability": _f("lyrics", "analysis", "singability", "score"),
    "chantability": _f("lyrics", "analysis", "chantability", "score"),
    "quotable": lambda f: _ramp(_quotable(f), 0, 3),
    "hit_similarity": lambda f: _ramp(
        _num(_get(f, "audio", "similarity", "hit_similarity")), 0.5, 0.9
    ),
    "energy": _f("audio", "energy"),
    "danceability": _f("audio", "danceability"),
    "choreo_energy": lambda f: _ramp(_num(_get(f, "video", "choreo_energy")), 0.05, 0.45),
    "dancer_sync": _f("video", "dancer_sync"),
    "colourfulness": lambda f: _ramp(_num(_get(f, "video", "colourfulness")), 0.2, 0.6),
    "lead_star": lambda f: _ramp(_num(_get(f, "video", "lead_presence")), 0.05, 0.6),
}


# --------------------------------------------------------------------------------------------
# placement
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class EngagementSeries:
    t: np.ndarray
    engagement: np.ndarray
    risk: np.ndarray | None = None


def _window_mean(x: np.ndarray, t: np.ndarray, a: float, b: float) -> float | None:
    sel = (t >= a) & (t < b) & np.isfinite(x)
    return float(x[sel].mean()) if sel.any() else None


def placement(
    start: float,
    end: float,
    eng: EngagementSeries | None,
    others: list[tuple[float, float]],
    duration: float,
    cfg: Any,
    drop_risk_at: float = 0.55,
) -> dict[str, Any]:
    """Engagement before / during / after, the speed-breaker risk and spacing.

    risk = w_drop · drop-risk share during + w_fall · ramp(before - during, 0, fall_scale)
         + w_len · ramp(length, long_song_s, 1.6 · long_song_s)."""
    out: dict[str, Any] = {
        "position": round(start / max(duration, 1e-6), 3),
        "duration_s": round(end - start, 1),
    }
    gaps = [
        min(abs(start - b), abs(a - end)) / 60.0 for a, b in others if not (a == start and b == end)
    ]
    out["spacing_min"] = round(min(gaps), 2) if gaps else None
    if eng is None:
        out["rationale"] = "no engagement curve (audience_model not run)"
        return out
    before = _window_mean(eng.engagement, eng.t, start - cfg.before_s, start)
    during = _window_mean(eng.engagement, eng.t, start, end)
    after = _window_mean(eng.engagement, eng.t, end, end + cfg.after_s)
    drop = None
    if eng.risk is not None:
        sel = (eng.t >= start) & (eng.t < end) & np.isfinite(eng.risk)
        drop = float(np.mean(eng.risk[sel] >= drop_risk_at)) if sel.any() else None
    fall = None if before is None or during is None else max(0.0, before - during)
    w = cfg.risk_weights
    parts = {
        "drop": drop,
        "fall": None if fall is None else min(1.0, fall / cfg.fall_scale),
        "length": _ramp(end - start, cfg.long_song_s, 1.6 * cfg.long_song_s),
    }
    num = sum(w[k] * v for k, v in parts.items() if v is not None)
    den = sum(w[k] for k, v in parts.items() if v is not None)
    risk = num / den if den else None
    out.update(
        {
            "engagement_before": _r(before),
            "engagement_during": _r(during),
            "engagement_after": _r(after),
            "drop_risk_share": _r(drop, 3),
            "speed_breaker_risk": _r(risk, 3),
            "risk_parts": {k: _r(v, 3) for k, v in parts.items()},
        }
    )
    bits = []
    if before is not None and during is not None:
        bits.append(f"engagement {before:.0f} before → {during:.0f} during")
    if after is not None:
        bits.append(f"{after:.0f} after")
    if drop is not None:
        bits.append(f"drop risk {drop:.0%} of the song")
    if risk is not None:
        bits.append(f"speed-breaker risk {risk:.2f}")
    out["rationale"] = "; ".join(bits)
    return out


def _r(x: float | None, nd: int = 1) -> float | None:
    return None if x is None else round(float(x), nd)


# --------------------------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------------------------
def subscore(name: str, sub: Any, feats: Features, skip: Collection[str] = ()) -> dict[str, Any]:
    """`skip`: criteria that do not apply to this song; they lower neither value nor coverage."""
    rows = []
    num = den = total = 0.0
    for c in sub.criteria:
        _fam, getter, label = SIGNALS[c.signal]
        v = getter(feats)
        if c.id in skip:
            rows.append(
                {"id": c.id, "label": c.label, "value": _r(v, 3), "score": None,
                 "weight": c.weight, "target": list(c.target), "mode": c.mode,
                 "why": "Not counted: the song plays in the background of a scene.",
                 "signal": label}
            )  # fmt: skip
            continue
        total += c.weight
        if v is None:
            rows.append(
                {"id": c.id, "label": c.label, "value": None, "score": None, "weight": c.weight,
                 "target": list(c.target), "mode": c.mode, "why": c.why, "signal": label}
            )  # fmt: skip
            continue
        s = float(c.score(v))
        num += c.weight * s
        den += c.weight
        rows.append(
            {"id": c.id, "label": c.label, "value": round(v, 3), "score": round(100 * s, 1),
             "weight": c.weight, "target": list(c.target), "mode": c.mode, "why": c.why,
             "signal": label}
        )  # fmt: skip
    value = 100.0 * num / den if den else None
    coverage = den / total if total else 0.0
    scored = [r for r in rows if r["score"] is not None]
    n_skip = sum(r["id"] in skip for r in rows)
    best = sorted(scored, key=lambda r: -r["score"] * r["weight"])[:2]
    worst = sorted(scored, key=lambda r: r["score"] - 10 * r["weight"])[:1]
    rat = (
        f"{sub.label} {value:.0f} from {len(scored)}/{len(rows) - n_skip} criteria"
        + (": best " + ", ".join(f"{r['label'].lower()} {r['score']:.0f}" for r in best))
        + (f"; weakest {worst[0]['label'].lower()} {worst[0]['score']:.0f}" if worst else "")
        if value is not None
        else f"{sub.label}: no inputs"
    )
    return {
        "value": _r(value),
        "coverage": round(coverage, 2),
        "criteria": rows,
        "rationale": rat,
    }


def explain(
    subs: dict[str, dict[str, Any]], tax: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ex = tax.explain
    works, fix = [], []
    for name, sub in subs.items():
        for r in sub["criteria"]:
            if r["score"] is None:
                continue
            s = r["score"] / 100
            item = {"subscore": name, "criterion": r["id"], "label": r["label"],
                    "score": r["score"], "weight": r["weight"]}  # fmt: skip
            if s >= ex.works_at:
                works.append({**item, "text": f"{r['label']}: {r['why']}"})
            elif s <= ex.fix_at:
                fix.append({**item, "text": ex.fix.get(r["id"]) or r["why"]})
    works.sort(key=lambda x: -x["weight"] * x["score"])
    fix.sort(key=lambda x: -x["weight"] * (100 - x["score"]))
    return works[: ex.max_points], fix[: ex.max_points]


def virality(feats: Features, tax: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for ch in ("streaming", "reels"):
        weights: dict[str, float] = getattr(tax.virality, ch)
        num = den = 0.0
        inputs: dict[str, float | None] = {}
        for k, w in weights.items():
            v = VIRALITY_FEATURES[k](feats)
            inputs[k] = _r(v, 3)
            if v is not None:
                num += w * v
                den += w
        val = 100 * num / den if den else None
        cov = den / sum(weights.values())
        out[ch] = {"value": _r(val), "coverage": round(cov, 2), "inputs": inputs}
    b = tax.virality.blend
    parts = [
        (b[ch], out[ch]["value"]) for ch in ("streaming", "reels") if out[ch]["value"] is not None
    ]
    val = sum(w * v for w, v in parts) / sum(w for w, _ in parts) if parts else None
    top = sorted(
        (
            (k, v)
            for ch in ("streaming", "reels")
            for k, v in out[ch]["inputs"].items()
            if v is not None
        ),
        key=lambda kv: -kv[1],
    )
    seen: list[str] = []
    for k, _ in top:
        if k not in seen:
            seen.append(k)
    out["value"] = _r(val)
    out["rationale"] = (
        (
            f"streaming {out['streaming']['value']:.0f}, reels {out['reels']['value']:.0f}"
            if out["streaming"]["value"] is not None and out["reels"]["value"] is not None
            else "partial inputs"
        )
        + (f"; carried by {', '.join(k.replace('_', ' ') for k in seen[:3])}" if seen else "")
        + "; heuristic weights (taxonomy/songs.yaml), not yet fit to streaming data"
    )
    return out


def score_song(feats: Features, tax: Any, presentation: str | None = None) -> dict[str, Any]:
    """`presentation`: performance | mixed | background (a song under a scene, which is not judged
    as a staged number)."""
    skip = tax.background_skips if presentation == "background" else ()
    subs = {name: subscore(name, sub, feats, skip) for name, sub in tax.subscores.items()}
    w = dict(tax.overall_weights)
    heard = _ramp(_num(_get(feats, "lyrics", "coverage")), *tax.lyrics_heard)
    if heard is not None:
        w["lyrics"] = round(w["lyrics"] * heard, 3)
    avail = [(w[k], v["value"], v["coverage"]) for k, v in subs.items() if v["value"] is not None]
    num = sum(wk * cov * val for wk, val, cov in avail)
    den = sum(wk * cov for wk, _val, cov in avail)
    overall = num / den if den else None
    works, fix = explain(subs, tax)
    vir = virality(feats, tax)
    best = max(((k, v["value"]) for k, v in subs.items() if v["value"] is not None),
               key=lambda kv: kv[1], default=None)  # fmt: skip
    worst = min(((k, v["value"]) for k, v in subs.items() if v["value"] is not None),
                key=lambda kv: kv[1], default=None)  # fmt: skip
    rat = (
        f"overall {overall:.0f}"
        + (f"; strongest {best[0]} {best[1]:.0f}" if best else "")
        + (f", weakest {worst[0]} {worst[1]:.0f}" if worst and worst != best else "")
        if overall is not None
        else "not enough inputs to score"
    )
    return {
        **subs,
        "overall": {
            "value": _r(overall),
            "weights": w,
            "coverage": round(den / sum(w.values()), 2) if den else 0.0,
            "rationale": rat,
        },
        "why_it_works": works,
        "what_to_fix": fix,
        "virality": vir,
        "taxonomy": tax.version,
        "benchmark": dict(tax.benchmark),
    }
