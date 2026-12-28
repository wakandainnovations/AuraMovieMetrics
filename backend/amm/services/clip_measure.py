"""Measuring one stretch of film as if it were a clip on its own (P27).

The Virtual Audience (P14) reads much of a film relative to the rest of that film, so a scene
measured inside its film and a clip measured alone are not comparable. Everything the Director
Studio compares therefore goes through `measure_scene` / `measure_cue`: the clip, and every
reference scene cut out of its film. Both see the same model, the same normalisation over their own
length, and the same criteria.

`load_bundle` reads a film's (or clip's) stored measurements once; the measure functions slice it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from amm.services import audience_model as am
from amm.services import scene_scores as ss
from amm.services.scene_signals import SIGNALS, SceneCtx, Value, _overlap

MEASURE_VERSION = "1"  # bump when a measurement changes: cached reference scenes are redone
IMPACTFUL = ("punch", "humor", "quotable", "threat", "emotional_weight")


@dataclass
class Bundle:
    """One movie's stored measurements (times in movie seconds)."""

    movie_id: int
    title: str
    duration: float
    series: dict[str, dict[str, np.ndarray]]
    scenes: list[Any]  # Scene rows
    shots: list[dict[str, Any]]  # {start, end, cin, emb}
    lines: list[dict[str, Any]]  # {start, end, kinds, words, text, en, character}
    events: list[tuple[float, str, float]]
    cues: list[dict[str, Any]]  # {start, end, role, mood, energy, drops: [t], rises: [r]}
    roles_on: dict[str, list[tuple[float, float]]]
    emb_model: str = ""


@dataclass
class Measured:
    """A stretch measured alone (times relative to its start)."""

    ctx: SceneCtx
    lines: list[dict[str, Any]]
    drops: list[dict[str, Any]]  # sustained attention-drop windows
    markers: list[dict[str, Any]]
    curve: list[float]  # engagement per second
    risk: np.ndarray
    missing: dict[str, str]
    emb: np.ndarray | None = None
    findings: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------------------------
def load_bundle(s: Any, base: Path, movie_id: int) -> Bundle:
    from sqlalchemy import select

    from amm.db.models import AudioEvent, BgmCue, Movie, Scene, Shot, Utterance
    from amm.services.benchmarks import load_shot_means
    from amm.services.series import read_series, series_relpath
    from amm.stages.audience_model import INPUT_SERIES, load_roles_on
    from amm.stages.scene_scores import SERIES

    m = s.get(Movie, movie_id)
    series: dict[str, dict[str, np.ndarray]] = {}
    for key in dict.fromkeys((*INPUT_SERIES, *SERIES)):
        path = base / series_relpath(key)
        if path.is_file():
            sd = read_series(path)
            series[key] = {"t": sd.t, **sd.columns}
    scenes = list(s.scalars(select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx)))
    rows = list(s.scalars(select(Shot).where(Shot.movie_id == movie_id).order_by(Shot.idx)))
    emb = load_shot_means(base)
    shots = [
        {
            "start": float(r.start_s),
            "end": float(r.end_s),
            "cin": r.cinematography or {},
            "emb": emb[1][i] if emb and len(emb[1]) == len(rows) else None,
        }
        for i, r in enumerate(rows)
    ]
    lines = [
        {
            "start": float(u.start_s),
            "end": float(u.end_s),
            "kinds": {str(k): float(v) for k, v in ((u.impact or {}).get("kinds") or {}).items()},
            "words": len((u.text_en or u.text_original or "").split()),
            "text": u.text_original or "",
            "en": u.text_en,
            "character": u.character,
        }
        for u in s.scalars(
            select(Utterance)
            .where(Utterance.movie_id == movie_id, Utterance.kind == "dialogue")
            .order_by(Utterance.start_s)
        )
    ]
    events = [
        (float(a), str(lab), float(c))
        for a, lab, c in s.execute(
            select(AudioEvent.start_s, AudioEvent.label, AudioEvent.confidence)
            .where(AudioEvent.movie_id == movie_id)
            .order_by(AudioEvent.start_s)
        )
    ]
    cues = []
    for c in s.scalars(select(BgmCue).where(BgmCue.movie_id == movie_id).order_by(BgmCue.start_s)):
        dr = [d for d in (c.data or {}).get("drops") or [] if "t" in d]
        cues.append(
            {
                "start": float(c.start_s),
                "end": float(c.end_s),
                "role": c.theme_role,
                "mood": {str(k): float(v) for k, v in (c.mood or {}).items()},
                "energy": c.energy,
                "drops": [float(d["t"]) for d in dr],
                "rises": [float(d.get("rise") or 0.4) for d in dr],
            }
        )
    duration = max(
        [
            float(m.duration_s or 0.0),
            *(float(sc.end_s) for sc in scenes),
            *(float(v["t"][-1]) for v in series.values() if v["t"].size),
        ]
    )
    return Bundle(
        movie_id,
        m.title,
        duration,
        series,
        scenes,
        shots,
        lines,
        events,
        cues,
        load_roles_on(s, movie_id),
        emb[0] if emb else "",
    )


def slice_series(
    series: dict[str, dict[str, np.ndarray]], a: float, b: float
) -> dict[str, dict[str, np.ndarray]]:
    out = {}
    for key, cols in series.items():
        m = (cols["t"] >= a) & (cols["t"] < b)
        if m.any():
            out[key] = {k: (v[m] - a if k == "t" else v[m]) for k, v in cols.items()}
    return out


def _cut_cues(cues: list[dict[str, Any]], a: float, b: float) -> list[dict[str, Any]]:
    out = []
    for c in cues:
        if c["end"] <= a or c["start"] >= b:
            continue
        keep = [(t - a, r) for t, r in zip(c["drops"], c["rises"], strict=True) if a <= t < b]
        out.append(
            {
                **c,
                "start": max(c["start"], a) - a,
                "end": min(c["end"], b) - a,
                "drops": [t for t, _ in keep],
                "rises": [r for _, r in keep],
            }
        )
    return out


# --------------------------------------------------------------------------------------------
# measuring
# --------------------------------------------------------------------------------------------
def measure_scene(
    bd: Bundle, sc: Any, scene_type: str, params: am.Params, novelty_window_s: float
) -> Measured:
    """The Virtual Audience on scene `sc` alone, declared to be a `scene_type`."""
    from amm.stages.audience_model import AudienceModelStage
    from amm.taxonomy.audience import load_audience
    from amm.taxonomy.loader import load_emotions

    a, b = float(sc.start_s), float(sc.end_s)
    tax = load_audience()
    shots = [
        {**x, "start": max(x["start"], a) - a, "end": min(x["end"], b) - a}
        for x in bd.shots
        if x["end"] > a and x["start"] < b
    ]
    lines = [
        {**ln, "start": max(ln["start"], a) - a, "end": min(ln["end"], b) - a}
        for ln in bd.lines
        if a <= (ln["start"] + ln["end"]) / 2 < b
    ]
    cues = _cut_cues(bd.cues, a, b)
    roles = {
        r: [(x - a, y - a) for x, y in _overlap(spans, a, b)] for r, spans in bd.roles_on.items()
    }
    embs = [x["emb"] for x in shots]
    has_emb = bool(embs) and all(e is not None for e in embs)
    nov = None
    if has_emb and "color" not in bd.emb_model:
        nov = am.shot_novelty(
            np.stack(embs), [(x["start"], x["end"]) for x in shots], novelty_window_s
        )
    scene = AudienceModelStage.scene_in(sc)
    # only the declared type: what else the scene might be must not tell clip and reference apart
    scene.types = {scene_type: 1.0}
    scene.idx, scene.start, scene.end, scene.region = 0, 0.0, b - a, None
    inp = am.Inputs(
        b - a,
        slice_series(bd.series, a, b),
        [scene],
        [am.LineIn(ln["start"], ln["end"], ln["kinds"]) for ln in lines],
        [
            am.CueIn(
                c["start"], c["end"], c["role"], c["mood"],
                list(zip(c["drops"], c["rises"], strict=True)),
            )
            for c in cues
        ],
        roles,
        nov,
    )  # fmt: skip
    g = am.make_grid(inp, params.step_s)
    fams = [f.id for f in load_emotions().families]
    sim = am.simulate(inp, g, params, tax, fams)
    d = sim.dynamics
    median = float(np.median(d.engagement)) if g.n else 50.0
    steps = {"t": g.t, **{f"f_{k}": v for k, v in sim.features.items()}}
    ctx = SceneCtx(
        idx=0,
        start=0.0,
        end=b - a,
        film_duration=b - a,
        types={scene_type: 1.0},
        visual=sc.visual or {},
        expressed=sc.expressed_emotion or {},
        llm=sc.llm_analysis or {},
        engagement=am.scene_engagement(
            0, scene, g, d, sim.reactions, sim.markers, tax.norm, median
        ),
        audience=am.scene_audience(0, scene, g, sim.induced, d, sim.reactions),
        shots=shots,
        lines=lines,
        events=[(t - a, lab, c) for t, lab, c in bd.events if a <= t < b],
        roles_on=roles,
        theme_cues=cues,
        series=inp.series,
        steps=steps,
    )
    emb = None
    if has_emb:
        v = np.stack(embs).mean(0)
        emb = v / max(float(np.linalg.norm(v)), 1e-9)
    per_s = max(1, round(1.0 / params.step_s))
    curve = [round(float(x), 1) for x in d.engagement[::per_s]]
    return Measured(ctx, lines, d.drops, sim.markers, curve, d.risk, sim.missing, emb)


def cue_span(bd: Bundle, a: float, b: float) -> tuple[float, float] | None:
    """The longest stretch of background score inside [a, b): cues joined across short gaps."""
    spans = [(c["start"] - 1.0, c["end"] + 1.0) for c in bd.cues]
    got = _overlap(spans, a, b)
    if not got:
        return None
    s, e = max(got, key=lambda x: x[1] - x[0])
    return s, e


def measure_cue(bd: Bundle, a: float, b: float, scene_type: str) -> Measured:
    """A background-score cue alone: sound only, no audience model."""
    ctx = SceneCtx(
        idx=0,
        start=0.0,
        end=b - a,
        film_duration=b - a,
        types={scene_type: 1.0},
        visual={},
        expressed={},
        llm={},
        engagement={},
        audience={},
        shots=[],
        lines=[],
        events=[],
        roles_on={},
        theme_cues=_cut_cues(bd.cues, a, b),
        series=slice_series(bd.series, a, b),
    )
    return Measured(ctx, [], [], [], [], np.zeros(0), {})


# --------------------------------------------------------------------------------------------
# signals only clips use (studio.yaml `timing` and `bgm`)
# --------------------------------------------------------------------------------------------
def reveal(ctx: SceneCtx, role: str | None) -> float | None:
    """When the key role is first seen; None when never, or when on screen from the start."""
    from amm.taxonomy.studio import load_studio

    spans = _overlap(ctx.roles_on.get(role or "", []), ctx.start, ctx.end)
    if not spans or spans[0][0] - ctx.start < load_studio().findings.min_reveal_s:
        return None
    return spans[0][0]


def all_drops(ctx: SceneCtx) -> list[tuple[float, float]]:
    """(t, rise) of every BGM drop, in order."""
    return sorted(
        (float(t), float(r))
        for c in ctx.theme_cues
        for t, r in zip(c["drops"], c.get("rises") or [0.4] * len(c["drops"]), strict=True)
    )


def drop_offset(ctx: SceneCtx, role: str | None, window_s: float) -> tuple[float, float] | None:
    """(reveal, drop - reveal) for the drop nearest the reveal, if one is within the window."""
    t0 = reveal(ctx, role)
    near = [t for t, _ in all_drops(ctx) if t0 is not None and abs(t - t0) <= window_s]
    if t0 is None or not near:
        return None
    t = min(near, key=lambda x: abs(x - t0))
    return t0, t - t0


def _drop_sync(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    role = tax.key_role.get(ss.top_type(ctx) or "")
    if reveal(ctx, role) is None:
        seen = bool(ctx.roles_on.get(role or ""))
        who = f"the {role}" if role else "the key role"
        return None, f"{who} is on screen from the start" if seen else f"{who} is not identified"
    got = drop_offset(ctx, role, tax.findings.sync_window_s)
    if got is None:
        return None, f"no BGM drop within {tax.findings.sync_window_s:.0f} s of the reveal"
    off = got[1]
    side = "after" if off >= 0 else "before"
    return abs(off), f"the drop lands {abs(off):.1f} s {side} the reveal"


def clarity(ctx: SceneCtx, start: float, end: float) -> float | None:
    """0..1 intelligibility of a line: the dialogue-over-music level through the craft ramp."""
    from amm.taxonomy.audience import load_audience

    s = ctx.series.get("audio.intelligibility")
    if not s:
        return None
    m = (s["t"] >= np.floor(start)) & (s["t"] < max(end, np.floor(start) + 1))
    v = s["snr_db"][m]
    v = v[np.isfinite(v)]
    lo, hi = load_audience().scores.craft.snr_ramp_db
    return ss.ramp(float(np.mean(v)), lo, hi) if v.size else None


def key_lines(ctx: SceneCtx, min_impact: float) -> list[dict[str, Any]]:
    """The lines that matter, strongest first: {line, kind, impact, clarity}."""
    out = []
    for ln in ctx.lines:
        kinds = {k: ln["kinds"].get(k, 0.0) for k in IMPACTFUL}
        k = max(kinds, key=lambda x: kinds[x])
        if kinds[k] >= min_impact:
            c = clarity(ctx, ln["start"], ln["end"])
            out.append({"line": ln, "kind": k, "impact": kinds[k], "clarity": c})
    return sorted(out, key=lambda x: -x["impact"])


def _line_clarity(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    from amm.taxonomy.studio import load_studio

    rows = key_lines(ctx, load_studio().findings.key_line_impact)
    got = [r for r in rows if r["clarity"] is not None]
    if not got:
        return None, "no key line to judge"
    w = min(got, key=lambda r: r["clarity"])
    n = len(got)
    return w["clarity"], f"least clear of {n} key line{'s' if n > 1 else ''}: {w['clarity']:.2f}"


def _first_drop(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    d = all_drops(ctx)
    return (d[0][0], f"first drop at {d[0][0]:.0f} s") if d else (None, "no drop in this cue")


def _drop_rise(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    d = all_drops(ctx)
    if not d:
        return 0.0, "no drop in this cue"
    t, r = max(d, key=lambda x: x[1])
    return r, f"energy jumps by {r:.2f} at {t:.0f} s"


def _build(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = ctx.slice("audio.loudness", "short_term")
    if v is None or v.size < 30:
        return None, "no loudness"
    head = v[: max(1, v.size // 4)]
    x = float(np.percentile(v, 95) - np.median(head))
    return x, f"the peak is {x:.1f} dB over the opening"


def _peak_energy(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = ctx.slice("audio.music_energy", "value")
    if v is None:
        return None, "no music energy"
    x = float(np.percentile(v, 90))
    return x, f"energy p90 {x:.2f}"


def _mood_fit(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    from amm.taxonomy.studio import load_studio

    want = load_studio().bgm_moods.get(ss.top_type(ctx) or "")
    rows = [(c["end"] - c["start"], c["mood"]) for c in ctx.theme_cues if c.get("mood")]
    tot = sum(w for w, _ in rows)
    if not want or tot <= 0:
        return None, "no mood reading"
    x = sum(w * sum(m.get(k, 0.0) for k in want) for w, m in rows) / tot
    return x, f"{' / '.join(want)} {x:.0%} of the mood"


CLIP_SIGNALS: dict[str, Callable[[SceneCtx, dict[str, Any]], Value]] = {
    "drop_sync_s": _drop_sync,
    "line_clarity": _line_clarity,
    "cue_first_drop_s": _first_drop,
    "cue_drop_rise": _drop_rise,
    "cue_build_db": _build,
    "cue_peak_energy": _peak_energy,
    "cue_mood_fit": _mood_fit,
}


def evaluate(signal: str, ctx: SceneCtx, params: dict[str, Any]) -> Value:
    fn = CLIP_SIGNALS.get(signal) or SIGNALS[signal].fn
    return fn(ctx, params)


# --------------------------------------------------------------------------------------------
# criteria
# --------------------------------------------------------------------------------------------
def criteria_for(scene_type: str, group: str) -> list[Any]:
    """The criteria a `scene` or `bgm` group is scored on, for this declared type."""
    from amm.taxonomy.audience import load_rubrics
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    if group == "bgm":
        return list(tax.bgm)
    rb = load_rubrics().for_type(scene_type)
    base = [c for c in rb.criteria if c.signal not in tax.skip_signals] if rb else tax.generic
    return [*base, *(c for c in tax.timing if not c.types or scene_type in c.types)]


def score_criteria(ctx: SceneCtx, criteria: list[Any]) -> list[dict[str, Any]]:
    from amm.taxonomy.studio import load_studio

    relabel = load_studio().relabel
    out = []
    for c in criteria:
        val, detail = evaluate(c.signal, ctx, dict(c.params))
        out.append(
            {
                "id": c.id,
                "label": relabel.get(c.id, c.label),
                "signal": c.signal,
                "params": dict(c.params),
                "value": ss._r(val, 3),
                "score": None if val is None else round(100 * c.score(val), 1),
                "weight": c.weight,
                "mode": c.mode,
                "target": list(c.target),
                "detail": detail,
                "why": c.why,
            }
        )
    return out


def total(rows: list[dict[str, Any]]) -> tuple[float | None, float]:
    """(weighted mean of the scored criteria 0..100, share of the weight that was measurable)."""
    got = [(r["weight"], r["score"]) for r in rows if r["score"] is not None]
    w = sum(x for x, _ in got)
    all_w = sum(r["weight"] for r in rows)
    if not w:
        return None, 0.0
    return round(sum(x * y for x, y in got) / w, 1), round(w / all_w, 3)
