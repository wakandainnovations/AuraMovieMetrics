"""Scene scores (P14): the headline emotion score, craft scores, rubric score(s) for the scene's
type(s), memorability, drag flag, skippable probability and novelty, each as

    {"value": 0..100 | None, "inputs": {...}, "rationale": "...", ...}

so the UI can show *why* (CLAUDE.md: every score stores its inputs and a rationale). A value is
None when its inputs are missing (e.g. BGM fit in a scene without music), never a made-up 0.
Weights and targets: taxonomy/audience.yaml (`scores`, `pacing_norms`) and taxonomy/rubrics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from amm.services.scene_signals import SceneCtx, evaluate
from amm.taxonomy.music_moods import load_music_moods

# scene types that make a scene structurally important (hard to skip)
KEY_TYPES = (
    "hero_intro",
    "villain_intro",
    "heroine_intro",
    "interval_block",
    "pre_interval_bang",
    "climax",
    "twist_reveal",
)


def _r(x: float | None, nd: int = 1) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), nd)


def ramp(x: float, lo: float, hi: float) -> float:
    return float(min(1.0, max(0.0, (x - lo) / max(hi - lo, 1e-9))))


def range_score(x: float, lo: float, hi: float, tol_lo: float, tol_hi: float) -> float:
    if x < lo:
        return max(0.0, 1.0 - (lo - x) / max(tol_lo, 1e-9))
    if x > hi:
        return max(0.0, 1.0 - (x - hi) / max(tol_hi, 1e-9))
    return 1.0


def _wmean(parts: dict[str, tuple[float | None, float]]) -> tuple[float | None, dict[str, float]]:
    """Weighted mean of the available (value 0..1, weight) parts; returns (0..100, used weights)."""
    used: dict[str, float] = {}
    acc = 0.0
    for k, (v, w) in parts.items():
        if v is not None and w > 0:
            used[k] = w
            acc += float(v) * w
    if not used:
        return None, {}
    tot = sum(used.values())
    return 100.0 * acc / tot, {k: round(w / tot, 3) for k, w in used.items()}


def _score(
    value: float | None, inputs: dict[str, Any], rationale: str, **extra: Any
) -> dict[str, Any]:
    return {"value": _r(value), "inputs": inputs, "rationale": rationale, **extra}


@dataclass
class Film:
    median_engagement: float
    min_type_confidence: float


@dataclass
class NoveltyRef:
    """What novelty compares a scene with: the benchmark library, else the rest of the film."""

    basis: str  # library | film | none
    embs: np.ndarray | None  # (n, d) unit vectors
    meta: list[dict[str, Any]]  # {movie_id, title, label, idx, type}


def top_type(ctx: SceneCtx) -> str | None:
    return max(ctx.types, key=lambda k: ctx.types[k]) if ctx.types else None


# --------------------------------------------------------------------------------------------
# headline + craft
# --------------------------------------------------------------------------------------------
PEAK_REACTIONS = ("laugh", "whistle", "applause", "gasp", "tears")


def emotion_score(ctx: SceneCtx, w: dict[str, float]) -> dict[str, Any]:
    aud, eng = ctx.audience or {}, ctx.engagement or {}
    rx = eng.get("reactions") or {}
    inten = aud.get("intensity")
    p90 = eng.get("p90")
    best = max(PEAK_REACTIONS, key=lambda k: (rx.get(k) or {}).get("max", 0.0)) if rx else None
    rpk = (rx.get(best) or {}).get("max") if best else None
    v, used = _wmean(
        {
            "induced_intensity": (None if inten is None else inten / 100.0, w["induced_intensity"]),
            "engagement_p90": (None if p90 is None else p90 / 100.0, w["engagement_p90"]),
            "reaction_peak": (rpk, w["reaction_peak"]),
        }
    )
    fam = aud.get("family")
    bits = []
    if fam:
        nu = aud.get("nuance")
        bits.append(f"audience feels {fam}{f' ({nu})' if nu else ''} at intensity {inten:.0f}")
    if p90 is not None:
        bits.append(f"engagement p90 {p90:.0f}")
    if best and rpk is not None:
        bits.append(f"strongest reaction {best} {rpk:.2f}")
    return _score(
        v,
        {
            "induced_intensity": inten,
            "family": fam,
            "nuance": aud.get("nuance"),
            "engagement_p90": p90,
            "reaction": best,
            "reaction_peak": rpk,
            "weights": used,
        },
        "; ".join(bits) or "no audience model",
    )


def pacing(ctx: SceneCtx, tax: Any) -> dict[str, Any]:
    t = top_type(ctx)
    tname, nm = tax.norm(t)
    lo, hi = nm.duration_s
    d_score = range_score(ctx.dur, lo, hi, lo * 0.6, hi * 0.6)
    cr, _ = evaluate("cut_rate", ctx)
    c_lo, c_hi = nm.cut_rate
    c_score = None if cr is None else range_score(cr, c_lo, c_hi, c_lo * 0.6, c_hi * 0.6)
    w = tax.scores.craft.pacing
    v, used = _wmean({"duration": (d_score, w["duration"]), "cut_rate": (c_score, w["cut_rate"])})
    lbl = tname.replace("_", " ")
    why = [f"{ctx.dur:.0f} s vs {lo:.0f}-{hi:.0f} s for {lbl}"]
    if cr is not None:
        why.append(f"{cr:.0f} cuts/min vs {c_lo:.0f}-{c_hi:.0f}")
    return _score(
        v,
        {
            "duration_s": _r(ctx.dur),
            "norm_type": tname,
            "norm_duration_s": [lo, hi],
            "duration_fit": _r(d_score, 3),
            "cut_rate": _r(cr),
            "norm_cut_rate": [c_lo, c_hi],
            "cut_rate_fit": _r(c_score, 3),
            "weights": used,
        },
        "; ".join(why),
    )


def cinematography(ctx: SceneCtx, tax: Any) -> dict[str, Any]:
    c = tax.scores.craft
    vis = ctx.visual or {}
    aest, _ = evaluate("aesthetic", ctx)
    grading = (vis.get("grading") or {}).get("score")
    mix = vis.get("scale_mix") or {}
    variety = None
    if mix:
        p = np.asarray([v for v in mix.values() if v > 0], dtype=np.float64)
        p = p / p.sum()
        variety = float(-(p * np.log(p)).sum() / math.log(7))
    hero = None
    if top_type(ctx) in c.action_types:
        n, _ = evaluate("hero_shot_count", ctx)
        la, _ = evaluate("low_angle_share", ctx)
        if n is not None:
            hero = max(min(1.0, n / 2.0), ramp(la or 0.0, 0.0, 0.15))
    w = c.cinematography
    v, used = _wmean(
        {
            "aesthetic": (None if aest is None else ramp(aest, *c.aesthetic_ramp), w["aesthetic"]),
            "grading": (grading, w["grading"]),
            "variety": (variety, w["variety"]),
            "hero_framing": (hero, w["hero_framing"]),
        }
    )
    why = []
    if aest is not None:
        why.append(f"aesthetic {aest:.1f}/10")
    if grading is not None:
        why.append(f"grading consistency {grading:.2f}")
    if variety is not None:
        why.append(f"shot-scale variety {variety:.2f}")
    if hero is not None:
        why.append(f"hero framing {hero:.2f}")
    return _score(
        v,
        {
            "aesthetic": _r(aest, 2),
            "grading": _r(grading, 3),
            "scale_variety": _r(variety, 3),
            "hero_framing": _r(hero, 3),
            "weights": used,
        },
        "; ".join(why) or "no cinematography (P12)",
    )


def bgm_fit(ctx: SceneCtx) -> dict[str, Any]:
    """How well the music's moods go with what the audience feels: a cosine in which related moods
    count in part (taxonomy/music_moods.yaml)."""
    tax = load_music_moods()
    music = ((ctx.expressed or {}).get("sources") or {}).get("music") or {}
    mfam = music.get("families") or {}
    afam = (ctx.audience or {}).get("families") or {}
    share = float(music.get("share") or 0.0)
    cover = float((music.get("detail") or {}).get("coverage") or 0.0)
    if not mfam or not afam or (share < 0.02 and cover < 0.15):
        return _score(None, {"music_share": _r(share, 3)}, "no score under this scene")
    ks = sorted((set(mfam) | set(afam)) - set(tax.not_in_music))
    a = np.asarray([float(mfam.get(k, 0.0)) for k in ks])
    b = np.asarray([float(afam.get(k, 0.0)) for k in ks])
    if a.sum() <= 0 or b.sum() <= 0:
        return _score(None, {}, "no music mood")
    rel = tax.matrix(ks)
    cos = float(np.clip(a @ rel @ b / np.sqrt((a @ rel @ a) * (b @ rel @ b)), 0.0, 1.0))
    mtop = ks[int(np.argmax(a))]
    atop = ks[int(np.argmax(b))]
    return _score(
        100.0 * cos,
        {
            "music_mood": mtop,
            "audience": atop,
            "cosine": _r(cos, 3),
            "music_coverage": _r(cover, 3),
        },
        f"music reads {mtop}, audience feels {atop} (agreement {cos:.2f})",
    )


def sound(ctx: SceneCtx, tax: Any) -> dict[str, Any]:
    c = tax.scores.craft
    snr = ctx.slice("audio.intelligibility", "snr_db")
    snr_m = float(np.median(snr)) if snr is not None else None
    dyn = ctx.slice("audio.dynamics", "dynamic_range")
    dyn_m = float(np.mean(dyn)) if dyn is not None else None
    impact = None
    if top_type(ctx) in c.action_types:
        n, _ = evaluate("action_events_per_min", ctx)
        impact = None if n is None else ramp(n, 1.0, 8.0)
    talk = bool(ctx.lines)
    w = c.sound
    v, used = _wmean(
        {
            "intelligibility": (
                ramp(snr_m, *c.snr_ramp_db) if snr_m is not None and talk else None,
                w["intelligibility"],
            ),
            "dynamics": (
                None if dyn_m is None else ramp(dyn_m, *c.dynamics_ramp_db),
                w["dynamics"],
            ),
            "impact": (impact, w["impact"]),
        }
    )
    why = []
    if snr_m is not None and talk:
        why.append(f"dialogue SNR {snr_m:.0f} dB")
    if dyn_m is not None:
        why.append(f"dynamic range {dyn_m:.0f} dB")
    if impact is not None:
        why.append(f"impacts {impact:.2f}")
    return _score(
        v,
        {
            "dialogue_snr_db": _r(snr_m),
            "dynamic_range_db": _r(dyn_m),
            "impact": _r(impact, 3),
            "weights": used,
        },
        "; ".join(why) or "no audio features (P06)",
    )


def performance(ctx: SceneCtx, tax: Any) -> dict[str, Any]:
    src = (ctx.expressed or {}).get("sources") or {}
    parts = [
        (float(src[k].get("intensity") or 0.0), float(src[k].get("share") or 0.0))
        for k in ("face", "voice")
        if k in src
    ]
    if not parts or sum(s for _, s in parts) <= 0:
        return _score(None, {}, "no faces or voices read (P11)")
    inten = sum(i * s for i, s in parts) / sum(s for _, s in parts)
    ar, _ = evaluate("arousal_peak", ctx)
    lead, _ = evaluate("lead_presence", ctx)
    lo, hi = tax.scores.craft.performance_ramp
    base = ramp(inten, lo, hi)
    v = 100.0 * (0.75 * base + 0.25 * (ramp(ar, 0.35, 0.75) if ar is not None else base))
    return _score(
        v,
        {"face_voice_intensity": _r(inten), "arousal_p95": _r(ar, 3), "lead_presence": _r(lead, 3)},
        f"faces + voices read at intensity {inten:.0f}"
        + (f", arousal p95 {ar:.2f}" if ar is not None else ""),
    )


def dialogue(ctx: SceneCtx, tax: Any) -> dict[str, Any]:
    if not ctx.lines:
        return _score(None, {"lines": 0}, "no dialogue")
    kinds = ("punch", "humor", "quotable", "emotional_weight", "threat")
    best = max((max(ln["kinds"].get(k, 0.0) for ln in ctx.lines), k) for k in kinds)
    snr = ctx.slice("audio.intelligibility", "snr_db")
    c = tax.scores.craft
    clarity = ramp(float(np.median(snr)), *c.snr_ramp_db) if snr is not None else None
    expo, _ = evaluate("line_impact", ctx, {"kind": "exposition", "stat": "per_min"})
    wpm, _ = evaluate("dialogue_wpm", ctx)
    w = c.dialogue
    v, used = _wmean(
        {
            "impact": (best[0], w["impact"]),
            "clarity": (clarity, w["clarity"]),
            "exposition": (1.0 - min(1.0, (expo or 0.0) / 3.0), w["exposition"]),
        }
    )
    why = [f"best line: {best[1].replace('_', ' ')} {best[0]:.2f}", f"{wpm:.0f} words/min"]
    if expo:
        why.append(f"{expo:.1f} exposition lines/min")
    if clarity is not None:
        why.append(f"clarity {clarity:.2f}")
    return _score(
        v,
        {
            "lines": len(ctx.lines),
            "best_kind": best[1],
            "best_impact": _r(best[0], 3),
            "words_per_min": _r(wpm),
            "exposition_per_min": _r(expo, 2),
            "clarity": _r(clarity, 3),
            "weights": used,
        },
        "; ".join(why),
    )


# --------------------------------------------------------------------------------------------
# rubrics
# --------------------------------------------------------------------------------------------
def rubric_scores(ctx: SceneCtx, rubrics: Any, min_conf: float) -> list[dict[str, Any]]:
    out = []
    seen: set[str] = set()
    for t, conf in sorted(ctx.types.items(), key=lambda kv: -kv[1]):
        if conf < min_conf:
            continue
        rb = rubrics.for_type(t)
        if rb is None or rb.id in seen:
            continue
        seen.add(rb.id)
        crit = []
        tot = got = acc = 0.0
        for c in rb.criteria:
            tot += c.weight
            val, detail = evaluate(c.signal, ctx, dict(c.params))
            sc = None if val is None else c.score(val)
            if sc is not None:
                got += c.weight
                acc += c.weight * sc
            crit.append(
                {
                    "id": c.id,
                    "label": c.label,
                    "signal": c.signal,
                    "params": dict(c.params),
                    "value": _r(val, 3),
                    "target": list(c.target),
                    "mode": c.mode,
                    "score": _r(None if sc is None else 100 * sc),
                    "weight": c.weight,
                    "detail": detail,
                    "why": c.why,
                }
            )
        value = 100.0 * acc / got if got else None
        cov = got / tot if tot else 0.0
        hits = sorted((x for x in crit if x["score"] is not None), key=lambda x: -x["score"])
        strong = [x["label"] for x in hits if x["score"] >= 80][:3]
        weak = [x["label"] for x in reversed(hits) if x["score"] < 40][:3]
        why = []
        if strong:
            why.append("strong: " + ", ".join(strong))
        if weak:
            why.append("weak: " + ", ".join(weak))
        if cov < 1:
            why.append(f"{cov:.0%} of the rubric measurable")
        out.append(
            {
                "id": rb.id,
                "label": rb.label,
                "version": rb.version,
                "type": t,
                "type_confidence": round(conf, 3),
                "value": _r(value),
                "coverage": round(cov, 3),
                "benchmark": rb.benchmark.model_dump(),
                "criteria": crit,
                "rationale": "; ".join(why) or "no criteria measurable",
            }
        )
    return out


# --------------------------------------------------------------------------------------------
# memorability, drag, skippable, novelty
# --------------------------------------------------------------------------------------------
def novelty(
    emb: np.ndarray | None, own_type: str | None, idx: int, ref: NoveltyRef, cfg: Any
) -> dict[str, Any]:
    if emb is None or ref.embs is None or not len(ref.meta):
        return _score(None, {"basis": ref.basis}, "no scene embeddings", basis=ref.basis)
    keep = [
        i
        for i, m in enumerate(ref.meta)
        if not (ref.basis == "film" and abs(int(m["idx"]) - idx) <= 1)
    ]
    same = [i for i in keep if own_type and ref.meta[i].get("type") == own_type]
    pool = same if len(same) >= cfg.min_refs else keep
    if not pool:
        return _score(None, {"basis": ref.basis}, "nothing to compare with", basis=ref.basis)
    # centre on the pooled mean first: raw SigLIP means of scenes are all > 0.95 alike, what
    # tells scenes apart is the direction away from the average scene
    centre = ref.embs.mean(0)
    r = ref.embs[pool] - centre
    r /= np.maximum(np.linalg.norm(r, axis=1, keepdims=True), 1e-9)
    q = emb - centre
    q /= max(float(np.linalg.norm(q)), 1e-9)
    sims = r @ q
    order = np.argsort(-sims)[:3]
    best = float(sims[order[0]])
    v = 100.0 * (1.0 - ramp(best, cfg.sim_lo, cfg.sim_hi))
    near = [{**ref.meta[pool[int(j)]], "similarity": round(float(sims[j]), 3)} for j in order]
    scope = f"{len(pool)} {(own_type or '').replace('_', ' ') + ' ' if pool is same else ''}scenes"
    where = "of the benchmark library" if ref.basis == "library" else "elsewhere in this film"
    return _score(
        v,
        {
            "basis": ref.basis,
            "compared": len(pool),
            "same_type": pool is same,
            "max_similarity": round(best, 3),
        },
        f"closest of {scope} {where}: similarity {best:.2f}"
        + (" (no benchmark library yet)" if ref.basis == "film" else ""),
        basis=ref.basis,
        nearest=near,
    )


def memorability(ctx: SceneCtx, tax: Any, nov: float | None) -> dict[str, Any]:
    eng = ctx.engagement or {}
    rx = eng.get("reactions") or {}
    rpk = max(((rx.get(k) or {}).get("max", 0.0) for k in PEAK_REACTIONS), default=None)
    q = max(
        (max(ln["kinds"].get("quotable", 0.0), ln["kinds"].get("punch", 0.0)) for ln in ctx.lines),
        default=0.0,
    )
    hs, _ = evaluate("hero_shot_count", ctx)
    w = tax.scores.memorability
    mx = eng.get("max")
    v, used = _wmean(
        {
            "engagement_peak": (None if mx is None else mx / 100.0, w["engagement_peak"]),
            "reaction_peak": (rpk if rx else None, w["reaction_peak"]),
            "quotable": (q, w["quotable"]),
            "novelty": (None if nov is None else nov / 100.0, w["novelty"]),
            "hero_shots": (None if hs is None else min(1.0, hs / 3.0), w["hero_shots"]),
        }
    )
    why = []
    if mx is not None:
        why.append(f"peak engagement {mx:.0f}")
    if rpk:
        why.append(f"reaction peak {rpk:.2f}")
    if q:
        why.append(f"quotable/punch line {q:.2f}")
    if nov is not None:
        why.append(f"novelty {nov:.0f}")
    return _score(
        v,
        {
            "engagement_peak": mx,
            "reaction_peak": _r(rpk, 3),
            "quotable": _r(q, 3),
            "novelty": nov,
            "hero_shots": hs,
            "weights": used,
        },
        "; ".join(why) or "no inputs",
    )


def drag(ctx: SceneCtx, tax: Any, film: Film) -> dict[str, Any]:
    eng = ctx.engagement or {}
    tname, nm = tax.norm(top_type(ctx))
    hi = float(nm.duration_s[1])
    over = ctx.dur / hi - 1.0
    slope = eng.get("slope_per_min")
    mean = eng.get("mean")
    cfg = tax.scores.drag
    falling = slope is not None and slope <= cfg.max_slope
    below = cfg.below_median and mean is not None and mean < film.median_engagement
    risky = float(eng.get("drop_risk_share") or 0.0)
    sagging = risky >= cfg.risk_share and below
    # a long scene that holds better than most of the film is a set piece, not a drag
    flag = (over > cfg.overrun and (below if mean is not None else falling)) or sagging
    lbl = tname.replace("_", " ")
    if over > 0:
        why = f"{over:.0%} longer than the {lbl} norm (≤ {hi / 60:.1f} min)"
        if slope is not None:
            why += f", engagement {'falling' if falling else 'holding'} ({slope:+.1f}/min)"
        if below:
            why += f", mean {mean:.0f} below the film median {film.median_engagement:.0f}"
    else:
        why = f"within the {lbl} norm (≤ {hi / 60:.1f} min)"
    if sagging:
        why += f"; attention-drop risk in {risky:.0%} of it, mean {mean:.0f} below the median"
    return _score(
        100.0 * ramp(over, 0.0, 1.0),
        {
            "duration_s": _r(ctx.dur),
            "norm_type": tname,
            "norm_max_s": hi,
            "overrun": round(over, 3),
            "slope_per_min": slope,
            "mean": mean,
            "film_median": round(film.median_engagement, 1),
            "drop_risk_share": round(risky, 3),
        },
        why,
        flag=bool(flag),
    )


def skippable(ctx: SceneCtx, tax: Any, film: Film) -> dict[str, Any]:
    sc = tax.scores
    eng = ctx.engagement or {}
    mean = eng.get("mean")
    if mean is None:
        return _score(None, {}, "no audience model")
    lead, _ = evaluate("lead_presence", ctx)
    _, nm = tax.norm(top_type(ctx))
    over = max(0.0, ctx.dur / float(nm.duration_s[1]) - 1.0)
    fn = (ctx.llm or {}).get("narrative_function") or {}
    important = fn.get("primary") in sc.important_functions or any(
        ctx.types.get(t, 0) >= film.min_type_confidence for t in KEY_TYPES
    )
    filler = max(
        [ctx.types.get(t, 0.0) for t in sc.filler_types]
        + [0.8 if fn.get("primary") == "transition" else 0.0]
    )
    x = {
        "low_engagement": ramp(film.median_engagement - mean, -5.0, 15.0),
        "drop_risk": float(eng.get("drop_risk") or 0.0),
        "filler": filler,
        "no_lead": 1.0 - (lead if lead is not None else 0.5),
        "overrun": min(1.0, over),
        "importance": 1.0 if important else 0.0,
    }
    z = sc.skippable.bias + sum(sc.skippable.weights[k] * v for k, v in x.items())
    p = 1.0 / (1.0 + math.exp(-z))
    top = sorted(((sc.skippable.weights[k] * v, k) for k, v in x.items()), reverse=True)
    pushes = [k.replace("_", " ") for c, k in top if c > 0.3][:3]
    why = ("pushed by " + ", ".join(pushes)) if pushes else "nothing suggests skipping"
    if important:
        why += "; structurally important" + (f" ({fn.get('primary')})" if fn.get("primary") else "")
    return _score(100.0 * p, {k: round(v, 3) for k, v in x.items()}, why)


# --------------------------------------------------------------------------------------------
# all of it
# --------------------------------------------------------------------------------------------
def score_scene(
    ctx: SceneCtx, tax: Any, rubrics: Any, film: Film, emb: np.ndarray | None, ref: NoveltyRef
) -> dict[str, Any]:
    craft = {
        "pacing": pacing(ctx, tax),
        "cinematography": cinematography(ctx, tax),
        "bgm_fit": bgm_fit(ctx),
        "sound": sound(ctx, tax),
        "performance": performance(ctx, tax),
        "dialogue": dialogue(ctx, tax),
    }
    vals = [c["value"] for c in craft.values() if c["value"] is not None]
    craft_overall = _score(
        float(np.mean(vals)) if vals else None,
        {k: c["value"] for k, c in craft.items()},
        f"mean of {len(vals)} craft scores",
    )
    rbs = rubric_scores(ctx, rubrics, film.min_type_confidence)
    nov = novelty(emb, top_type(ctx), ctx.idx, ref, tax.scores.novelty)
    primary = rbs[0] if rbs else None
    return {
        "emotion": emotion_score(ctx, tax.scores.emotion),
        "craft": craft,
        "craft_overall": craft_overall,
        "rubrics": rbs,
        "rubric": (
            {
                "id": primary["id"],
                "label": primary["label"],
                "value": primary["value"],
                "type": primary["type"],
                "coverage": primary["coverage"],
                "rationale": primary["rationale"],
            }
            if primary
            else None
        ),
        "memorability": memorability(ctx, tax, nov["value"]),
        "drag": drag(ctx, tax, film),
        "skippable": skippable(ctx, tax, film),
        "novelty": nov,
    }
