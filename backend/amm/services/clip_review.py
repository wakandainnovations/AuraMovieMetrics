"""The Director Studio's review of one clip (P27).

1. **Groups.** `scene` (the scene rubric + timing), `song` (the P15 criteria without placement) and
   `bgm` (a score cue alone). Each criterion gets the clip's value, a 0..100 score, the references'
   median and a percentile; each group a score, a percentile and its closest references.
2. **Findings.** Measured facts tied to a timecode: the BGM drop against the reveal, key lines
   masked by music, weak and strong criteria, stretches where attention drops, and whether the
   intended emotion is the one that lands. A finding never comes from the LLM.
3. **Feedback.** The LLM picks, orders and words the findings (`studio_feedback` prompt). It may
   only cite finding ids, and an observation quoting a number the finding does not hold is
   replaced by the rule-based text. Without an LLM the rule-based text is the feedback.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from amm.services import clip_benchmark as cb
from amm.services import clip_measure as cm

REVIEW_VERSION = "1"
PURPOSE = "studio_feedback"


# --------------------------------------------------------------------------------------------
# groups
# --------------------------------------------------------------------------------------------
def build_group(kind: str, rows: list[dict[str, Any]], pool: cb.Pool) -> dict[str, Any]:
    from amm.taxonomy.studio import load_studio

    cfg = load_studio().benchmark
    rated = cb.rate(rows, pool, cfg.min_refs)
    value, coverage = cm.total(rows)
    ref_vals = [v for r in pool.refs if (v := r.value) is not None]
    enough = len(ref_vals) >= cfg.min_refs
    return {
        "kind": kind,
        "score": value,
        "coverage": coverage,
        "percentile": cb.percentile(value, ref_vals) if enough and value is not None else None,
        "ref_median": round(float(np.median(ref_vals)), 1) if enough else None,
        "refs": pool.view(cfg.thin_refs),
        "criteria": rated,
        "closest": cb.closest(rows, pool, cfg),
    }


def overall(groups: list[dict[str, Any]]) -> dict[str, Any]:
    from amm.taxonomy.studio import load_studio

    w = load_studio().group_weights
    got = [(w[g["kind"]], g) for g in groups if g["score"] is not None]
    if not got:
        return {"score": None, "percentile": None, "rationale": "nothing could be measured"}
    tot = sum(x for x, _ in got)
    pct = [(x, g["percentile"]) for x, g in got if g["percentile"] is not None]
    return {
        "score": round(sum(x * g["score"] for x, g in got) / tot, 1),
        "percentile": round(sum(x * p for x, p in pct) / sum(x for x, _ in pct), 1)
        if pct
        else None,
        "rationale": "; ".join(
            f"{g['kind']} {g['score']:.0f} ({g['coverage']:.0%} measurable)" for _, g in got
        ),
    }


# --------------------------------------------------------------------------------------------
# where in the clip a criterion is decided
# --------------------------------------------------------------------------------------------
def _worst_window(m: cm.Measured, width: float = 10.0) -> tuple[float, float]:
    e = np.asarray(m.curve, dtype=np.float64)
    k = max(1, min(e.size, int(width)))
    if not e.size:
        return 0.0, m.ctx.dur
    means = np.convolve(e, np.ones(k) / k, mode="valid")
    i = int(np.argmin(means))
    return float(i), min(m.ctx.dur, float(i + k))


def key_moment(m: cm.Measured, role: str | None) -> dict[str, Any]:
    """The moment the clip turns on: the key role's reveal, else its biggest drop, else the peak of
    the engagement curve."""
    t = cm.reveal(m.ctx, role)
    if t is not None:
        return {"t": round(t, 2), "what": f"{role} reveal"}
    if drops := cm.all_drops(m.ctx):
        return {"t": round(max(drops, key=lambda x: x[1])[0], 2), "what": "biggest BGM drop"}
    if m.curve:
        return {"t": float(np.argmax(m.curve)), "what": "engagement peak"}
    return {"t": 0.0, "what": "start"}


def anchor(m: cm.Measured, row: dict[str, Any], role: str | None) -> tuple[float, float]:
    """(start, end) of the moment that decides this criterion; the whole clip when none does."""
    ctx, sig, p = m.ctx, row["signal"], row["params"]
    whole = (0.0, ctx.dur)
    # something that is missing altogether belongs at the moment that needs it
    key = key_moment(m, role)["t"]
    at_key = (key, min(ctx.dur, key + 3))
    if sig in ("reveal_delay_s", "role_screen_share"):
        t = cm.reveal(ctx, role)
        return (0.0, t) if t else whole
    if sig == "drop_sync_s":
        t = cm.reveal(ctx, role)
        return whole if t is None else (t, min(ctx.dur, t + 3))
    if sig in ("low_angle_share", "slow_motion_share", "hero_shot_count"):
        sh = next((x for x in ctx.shots if x["end"] > key + 0.5), None)
        return (sh["start"], sh["end"]) if sh else at_key
    if sig == "engagement":
        if p.get("stat") in ("p90", "max") and m.curve:
            t = float(np.argmax(m.curve))
            return t, min(ctx.dur, t + 3)
        return _worst_window(m)
    if sig == "drop_risk_share":
        if m.drops:
            d = max(m.drops, key=lambda x: x["end_s"] - x["start_s"])
            return d["start_s"], d["end_s"]
        return _worst_window(m)
    if sig == "reaction":
        kinds = p["kind"] if isinstance(p["kind"], list) else [p["kind"]]
        rx = (ctx.engagement or {}).get("reactions") or {}
        best = max(kinds, key=lambda k: (rx.get(k) or {}).get("max", 0.0))
        t = float((rx.get(best) or {}).get("t") or key)
        return t, min(ctx.dur, t + 3)
    if sig == "line_impact" and ctx.lines:
        ln = max(ctx.lines, key=lambda x: x["kinds"].get(p["kind"], 0.0))
        return (ln["start"], ln["end"]) if ln["kinds"].get(p["kind"]) else at_key
    if sig == "cut_rate" and ctx.shots:
        sh = max(ctx.shots, key=lambda x: x["end"] - x["start"])
        return sh["start"], sh["end"]
    drops = cm.all_drops(ctx)
    if sig in ("bgm_drop", "theme_cue", "cue_first_drop_s", "cue_drop_rise") and drops:
        t = max(drops, key=lambda x: x[1])[0] if sig == "cue_drop_rise" else drops[0][0]
        return t, min(ctx.dur, t + 3)
    if sig in ("bgm_drop", "theme_cue", "crowd_reaction", "line_impact"):
        return at_key
    return whole


# --------------------------------------------------------------------------------------------
# findings
# --------------------------------------------------------------------------------------------
def _finding(fid: str, kind: str, title: str, text: str, span: tuple[float, float],
             weight: float, fix: str | None = None, **data: Any) -> dict[str, Any]:  # fmt: skip
    return {
        "id": fid,
        "kind": kind,  # fix | strength | note
        "title": title,
        "text": text,
        "fix": fix,
        "t": round(span[0], 1),
        "end_s": round(span[1], 1),
        "weight": round(weight, 3),
        "data": data,
    }


def _fmt(x: float) -> str:
    return f"{x:.0f}" if abs(x) >= 100 else f"{x:.3g}"


def _ref_text(r: dict[str, Any], who: str) -> str:
    if r.get("ref_median") is None:
        return ""
    return f"; {who} sit at {_fmt(r['ref_median'])}"


def _quote(ln: dict[str, Any], n: int = 80) -> str:
    t = (ln.get("en") or ln.get("text") or "").strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def findings(
    m: cm.Measured,
    groups: list[dict[str, Any]],
    pools: dict[str, cb.Pool],
    scene_type: str,
    intended: str | None,
    song_hook: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Everything worth telling the director, strongest first."""
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    fc, role = tax.findings, tax.key_role.get(scene_type)
    out: list[dict[str, Any]] = []
    special: set[str] = set()

    # the drop against the reveal
    got = cm.drop_offset(m.ctx, role, fc.sync_window_s)
    if got is not None:
        special.add("drop_sync")
        t0, off = got
        refs = [
            abs(r.extra["drop_offset_s"])
            for r in (pools["scene"].refs if "scene" in pools else [])
            if r.extra.get("drop_offset_s") is not None
        ]
        med = round(float(np.median(refs)), 1) if len(refs) >= tax.benchmark.min_refs else None
        tail = f"; reference scenes land within {med:.1f} s" if med is not None else ""
        ok = abs(off) <= fc.sync_ok_s
        side = "after" if off >= 0 else "before"
        out.append(
            _finding(
                "drop_sync",
                "strength" if ok else "fix",
                "The drop is on the reveal" if ok else "The drop misses the reveal",
                f"The BGM drop lands {abs(off):.1f} s {side} the {role}'s reveal{tail}.",
                (min(t0, t0 + off), max(t0, t0 + off) + 1.0),
                1.5 if not ok else 1.0,
                None if ok else tax.advice["drop_sync"],
                offset_s=round(off, 2),
                reveal_s=round(t0, 2),
                ref_median=med,
                n_refs=len(refs),
            )
        )

    # key lines under the music
    for i, k in enumerate(cm.key_lines(m.ctx, fc.key_line_impact)):
        if k["clarity"] is None or k["clarity"] >= fc.masked_below:
            continue
        special.add("line_clarity")
        ln, name = k["line"], k["kind"].replace("_", " ")
        out.append(
            _finding(
                f"masked_{i}",
                "fix",
                f"A key {name} line is masked",
                f"“{_quote(ln)}” is masked by the music (intelligibility {k['clarity']:.2f}).",
                (ln["start"], ln["end"]),
                0.8 + 0.6 * k["impact"],
                tax.advice["line_clarity"],
                clarity=round(k["clarity"], 2),
                impact=round(k["impact"], 2),
                line=_quote(ln, 200),
                original=ln.get("text"),
            )
        )

    # criteria
    for g in groups:
        who = "reference songs" if g["kind"] == "song" else "reference scenes"
        for r in g["criteria"]:
            if r["score"] is None or r["id"] in special:
                continue
            pct, thin = r["percentile"], g["refs"]["thin"]
            # No worse than the references is not a fix, however far from the rubric's target. An
            # unlabelled library proves less than hits do, so there a tie still counts.
            tie_ok = g["refs"].get("basis") == "library"
            behind = pct is None or pct < 50 or (tie_ok and pct == 50)
            weak = (r["score"] <= fc.weak_score and behind) or (
                pct is not None and not thin and pct <= fc.weak_percentile and r["score"] < 90
            )
            strong = r["score"] >= fc.strong_score and (pct is None or pct >= fc.strong_percentile)
            if not weak and not strong:
                continue
            rel = f" ({_ordinal(pct)} percentile)" if pct is not None else ""
            text = f"{r['label']}: {r['detail']}{_ref_text(r, who)}{rel}."
            span = anchor(m, r, role) if g["kind"] != "song" else (0.0, m.ctx.dur)
            if g["kind"] == "song" and song_hook and "hook" in r["id"]:
                t = float(song_hook.get("start_s") or 0.0)
                span = (t, min(m.ctx.dur, t + 6))
            gap = (100 - r["score"]) / 100 if weak else r["score"] / 100
            out.append(
                _finding(
                    f"{g['kind']}_{r['id']}",
                    "fix" if weak else "strength",
                    r["label"],
                    text,
                    span,
                    r["weight"] * gap * (1.0 if g["kind"] != "song" else 3.0),
                    (tax.advice.get(r["id"]) or r["why"]) if weak else None,
                    criterion=r["id"],
                    value=r["value"],
                    score=r["score"],
                    percentile=pct,
                    ref_median=r["ref_median"],
                    why=r["why"],
                )
            )

    # attention
    for i, d in enumerate(sorted(m.drops, key=lambda d: d["start_s"] - d["end_s"])[:2]):
        out.append(
            _finding(
                f"attention_{i}",
                "fix",
                "Attention drops here",
                f"The virtual audience drifts for {d['end_s'] - d['start_s']:.0f} s "
                f"(risk {d['risk']:.2f}).",
                (d["start_s"], d["end_s"]),
                0.9,
                tax.advice["drop_risk"],
                risk=d["risk"],
            )
        )

    # intent
    fams = (m.ctx.audience or {}).get("families") or {}
    if intended and fams:
        share, top = float(fams.get(intended, 0.0)), max(fams, key=lambda k: fams[k])
        ok = top == intended or share >= fc.intent_min_share
        out.append(
            _finding(
                "intent",
                "strength" if ok else "fix",
                "The intended emotion lands" if ok else "The intended emotion does not land",
                f"You aimed for {intended}: it is {share:.0%} of what the audience feels"
                + ("." if top == intended else f"; {top} is {fams[top]:.0%}."),
                (0.0, m.ctx.dur),
                0.8 if ok else 1.4,
                None if ok else f"Strengthen the beats that carry {intended}, or cut the {top}.",
                share=round(share, 3),
                lands=top,
            )
        )

    out.sort(key=lambda f: (f["kind"] != "fix", -f["weight"]))
    return out


def _ordinal(x: float) -> str:
    n = round(x)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


# --------------------------------------------------------------------------------------------
# feedback
# --------------------------------------------------------------------------------------------
def shortlist(fs: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    """The strongest findings, with room for what works (about a third)."""
    fixes = [f for f in fs if f["kind"] == "fix"]
    good = [f for f in fs if f["kind"] != "fix"]
    keep = min(len(good), max(1, n // 3))
    fixes = fixes[: n - keep]
    return [*fixes, *good[: n - len(fixes)]]


def rule_feedback(fs: list[dict[str, Any]], n: int) -> dict[str, Any]:
    items = [
        {
            **{k: f[k] for k in ("kind", "title", "fix", "t", "end_s", "data")},
            "finding": f["id"],
            "text": f["text"],
            "source": "rules",
        }
        for f in shortlist(fs, n)
    ]
    fixes = [i["title"] for i in items if i["kind"] == "fix"]
    good = [i["title"] for i in items if i["kind"] != "fix"]
    bits = []
    if good:
        bits.append("What works: " + ", ".join(x.lower() for x in good[:2]) + ".")
    if fixes:
        bits.append("Fix first: " + ", ".join(x.lower() for x in fixes[:2]) + ".")
    return {
        "source": "rules",
        "summary": " ".join(bits) or "Nothing stands out against the references.",
        "items": items,
    }


class _A(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FeedbackItem(_A):
    finding: str = Field(description="The id of the finding this is about")
    title: str = Field(description="At most 8 words")
    observation: str = Field(description="One sentence: what happens, with the finding's numbers")
    fix: str = Field(description="One concrete change to make; empty for something that works")


class FeedbackAnswer(_A):
    summary: str = Field(description="Two sentences: what works and what to fix first")
    items: list[FeedbackItem]


def feedback_schema() -> dict[str, Any]:
    from amm.llm.schema import strict_schema

    return strict_schema(FeedbackAnswer)


_NUM = re.compile(r"\d+(?:[.,:]\d+)*")


def _numbers(text: str) -> set[str]:
    return {x.replace(",", "").rstrip(".") for x in _NUM.findall(text)}


def quotes_only(text: str, allowed: str) -> bool:
    """Every number in `text` appears in `allowed`."""
    return _numbers(text) <= _numbers(allowed)


def evidence_text(fs: list[dict[str, Any]]) -> str:
    from amm.services.story_evidence import tc

    return "\n".join(
        f"[{f['id']}] {f['kind']} · {tc(f['t'])}-{tc(f['end_s'])} · {f['title']} · {f['text']}"
        + (f" · Why it matters: {f['data']['why']}" if f["data"].get("why") else "")
        + (f" · Usual fix: {f['fix']}" if f["fix"] else "")
        for f in fs
    )


def merge_feedback(ans: FeedbackAnswer, fs: list[dict[str, Any]], n: int) -> dict[str, Any]:
    """The LLM's wording on our findings: kind, timecode and numbers stay the finding's own."""
    from amm.services.story_evidence import tc

    by_id = {f["id"]: f for f in fs}
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for it in ans.items:
        f = by_id.get(it.finding.strip("[]"))
        if f is None or f["id"] in seen or len(items) >= n:
            continue
        seen.add(f["id"])
        allowed = f"{f['text']} {tc(f['t'])} {tc(f['end_s'])} {f['data'].get('line', '')}"
        ok = bool(it.observation.strip()) and quotes_only(it.observation, allowed)
        items.append(
            {
                "kind": f["kind"],
                "finding": f["id"],
                "title": it.title.strip() or f["title"],
                "text": it.observation.strip() if ok else f["text"],
                "fix": (it.fix.strip() or f["fix"]) if f["kind"] == "fix" else None,
                "t": f["t"],
                "end_s": f["end_s"],
                "data": f["data"],
                "source": "llm" if ok else "rules",
            }
        )
    if not items:
        return rule_feedback(fs, n)
    base = rule_feedback(fs, n)["summary"]
    ok = quotes_only(ans.summary, evidence_text(fs))
    return {"source": "llm", "summary": ans.summary.strip() if ok else base, "items": items}


# --------------------------------------------------------------------------------------------
# the whole review
# --------------------------------------------------------------------------------------------
def assemble(
    clip: Any,
    m: cm.Measured,
    groups: list[dict[str, Any]],
    pools: dict[str, cb.Pool],
    *,
    song: dict[str, Any] | None = None,
    assumptions: list[str] | None = None,
) -> dict[str, Any]:
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    role = tax.key_role.get(clip.scene_type)
    drops = cm.all_drops(m.ctx)
    key = key_moment(m, role)
    hook = (song or {}).get("hook")
    fs = findings(m, groups, pools, clip.scene_type, clip.intended_emotion, hook)
    return {
        "version": REVIEW_VERSION,
        "taxonomy": tax.version,
        "scene_type": clip.scene_type,
        "intended_emotion": clip.intended_emotion,
        "duration_s": round(m.ctx.dur, 2),
        "overall": overall(groups),
        "groups": groups,
        "findings": fs,
        "key_moment": key,
        "curve": m.curve,
        "drops": [{"t": round(a, 2), "rise": round(b, 2)} for a, b in drops],
        "audience": {
            k: (m.ctx.audience or {}).get(k) for k in ("family", "nuance", "intensity", "families")
        },
        "reads_as": [
            {"type": x["type"], "confidence": x["confidence"], "why": x.get("why")}
            for x in ((m.ctx.llm or {}).get("scene_types") or [])[:3]
        ],
        "song": song,
        "assumptions": assumptions or [],
        "missing": m.missing,
    }


Progress = Callable[[float], None]
Media = Literal["video", "audio"]
