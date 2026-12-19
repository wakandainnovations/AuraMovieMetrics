"""Scene signals: named measurements of one scene that rubrics (taxonomy/rubrics/*.yaml) and the
craft scores read. Each returns `(value, detail)`; `value` is None when the input is missing
(the criterion is then skipped and the rubric's coverage drops), never a silent 0.

Register a signal with `@signal(name, params={...})`; the rubric loader rejects unknown names
and bad parameters.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

Value = tuple[float | None, str]


@dataclass
class SceneCtx:
    idx: int
    start: float
    end: float
    film_duration: float
    types: dict[str, float]
    visual: dict[str, Any]
    expressed: dict[str, Any]
    llm: dict[str, Any]
    engagement: dict[str, Any]
    audience: dict[str, Any]
    shots: list[dict[str, Any]]  # {start, end, cin}
    lines: list[dict[str, Any]]  # {start, end, kinds, words}
    events: list[tuple[float, str, float]]  # (t, label, confidence)
    roles_on: dict[str, list[tuple[float, float]]]
    theme_cues: list[dict[str, Any]]  # {start, end, role, drops: [t]}
    series: dict[str, dict[str, np.ndarray]]  # whole-film series
    steps: dict[str, np.ndarray] = field(default_factory=dict)  # audience steps in the scene

    @property
    def dur(self) -> float:
        return max(1e-6, self.end - self.start)

    @property
    def minutes(self) -> float:
        return self.dur / 60.0

    def slice(self, key: str, col: str) -> np.ndarray | None:
        s = self.series.get(key)
        if not s or col not in s:
            return None
        t = s["t"]
        m = (t >= self.start) & (t < self.end)
        v = s[col][m]
        v = v[np.isfinite(v)]
        return v if v.size else None


@dataclass(frozen=True)
class SignalSpec:
    name: str
    fn: Callable[[SceneCtx, dict[str, Any]], Value]
    params: dict[str, tuple[str, ...] | None]  # param -> allowed values (None = families/any)
    description: str

    def check(self, params: dict[str, Any], families: set[str]) -> None:
        extra = set(params) - set(self.params)
        if extra:
            raise ValueError(f"signal {self.name}: unknown params {sorted(extra)}")
        for k, allowed in self.params.items():
            if k not in params:
                raise ValueError(f"signal {self.name}: missing param {k!r}")
            vals = params[k] if isinstance(params[k], list) else [params[k]]
            pool = families if allowed is None else set(allowed)
            bad = [v for v in vals if v not in pool]
            if bad:
                raise ValueError(f"signal {self.name}: bad {k} {bad}")


SIGNALS: dict[str, SignalSpec] = {}
ROLES = ("hero", "villain", "heroine")
THEME_ROLES = ("hero", "villain", "romance", "sad", "comedy", "tension")
IMPACT_KINDS = ("punch", "humor", "quotable", "threat", "emotional_weight", "exposition")
REACTION_KINDS = ("laugh", "whistle", "applause", "gasp", "tears", "cringe", "boredom")
ENG_STATS = (
    "mean",
    "median",
    "min",
    "max",
    "p10",
    "p90",
    "start",
    "end",
    "end_lift",
    "slope_per_min",
)
ACTION_LABELS = ("explosion", "gunshot", "punch", "sword", "glass_break")


SignalFn = Callable[[SceneCtx, dict[str, Any]], Value]


def signal(
    name: str, description: str, **params: tuple[str, ...] | None
) -> Callable[[SignalFn], SignalFn]:
    def deco(fn: SignalFn) -> SignalFn:
        SIGNALS[name] = SignalSpec(name, fn, params, description)
        return fn

    return deco


def evaluate(name: str, ctx: SceneCtx, params: dict[str, Any] | None = None) -> Value:
    return SIGNALS[name].fn(ctx, params or {})


# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------
def _overlap(spans: list[tuple[float, float]], a: float, b: float) -> list[tuple[float, float]]:
    out = sorted((max(s, a), min(e, b)) for s, e in spans if e > a and s < b)
    merged: list[tuple[float, float]] = []
    for s, e in out:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _mask(ctx: SceneCtx, spans: list[tuple[float, float]]) -> np.ndarray:
    n = max(1, int(np.ceil(ctx.dur)))
    m = np.zeros(n, dtype=bool)
    for s, e in _overlap(spans, ctx.start, ctx.end):
        m[int(s - ctx.start) : max(int(s - ctx.start) + 1, int(np.ceil(e - ctx.start)))] = True
    return m


def _shot_share(ctx: SceneCtx, pred: Callable[[dict[str, Any]], bool]) -> Value:
    if not ctx.shots or not any(s["cin"] for s in ctx.shots):
        return None, "no cinematography (P12)"
    tot = yes = 0.0
    for s in ctx.shots:
        d = min(s["end"], ctx.end) - max(s["start"], ctx.start)
        if d <= 0 or not s["cin"]:
            continue
        tot += d
        yes += d if pred(s["cin"]) else 0.0
    if tot <= 0:
        return None, "no shots"
    return yes / tot, f"{yes:.0f} of {tot:.0f} s of shots"


def _mean(v: np.ndarray | None) -> float | None:
    return None if v is None else float(np.mean(v))


# --------------------------------------------------------------------------------------------
# signals
# --------------------------------------------------------------------------------------------
@signal("duration_s", "scene length in seconds")
def _duration(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return ctx.dur, f"{ctx.dur:.0f} s"


@signal("position", "scene midpoint as a share of the film (0 start … 1 end)")
def _position(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    if ctx.film_duration <= 0:
        return None, "unknown film length"
    v = (ctx.start + ctx.end) / 2 / ctx.film_duration
    return v, f"{v:.0%} into the film"


@signal("reveal_delay_s", "seconds from the scene start to the role's first face", role=ROLES)
def _reveal(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    spans = ctx.roles_on.get(p["role"])
    if not spans:
        return None, f"no {p['role']} identified (P13 roles)"
    ov = _overlap(spans, ctx.start, ctx.end)
    if not ov:
        return None, f"{p['role']} not seen in this scene"
    d = ov[0][0] - ctx.start
    return d, f"{p['role']} first seen {d:.0f} s in"


@signal("role_screen_share", "share of the scene the role's face is on screen", role=ROLES)
def _role_share(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    spans = ctx.roles_on.get(p["role"])
    if spans is None:
        return None, f"no {p['role']} identified"
    m = _mask(ctx, spans)
    return float(m.mean()), f"{p['role']} on screen {m.sum():.0f} s"


@signal(
    "role_together_share", "share of the scene all the roles are on screen together", roles=ROLES
)
def _together(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    roles = p["roles"] if isinstance(p["roles"], list) else [p["roles"]]
    if any(not ctx.roles_on.get(r) for r in roles):
        return None, "a role is not identified"
    m = np.logical_and.reduce([_mask(ctx, ctx.roles_on[r]) for r in roles])
    return float(m.mean()), f"{' + '.join(roles)} together {m.sum():.0f} s"


@signal("lead_presence", "share of the scene a lead is on screen")
def _lead(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    spans = ctx.roles_on.get("lead")
    if spans is None:
        return None, "no leads"
    m = _mask(ctx, spans)
    return float(m.mean()), f"a lead on screen {m.sum():.0f} s"


@signal("low_angle_share", "share of shot time framed from a low angle (P12)")
def _low(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return _shot_share(ctx, lambda c: (c.get("angle") or {}).get("label") == "low")


@signal("slow_motion_share", "share of shot time in slow motion (P12)")
def _slow(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return _shot_share(ctx, lambda c: bool((c.get("slow_motion") or {}).get("on")))


@signal("hero_shot_count", "shots framed as hero shots (P12)")
def _hero_shots(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    if not ctx.shots or not any(s["cin"] for s in ctx.shots):
        return None, "no cinematography (P12)"
    n = sum(1 for s in ctx.shots if ((s["cin"] or {}).get("hero") or {}).get("on"))
    return float(n), f"{n} hero shot{'s' if n != 1 else ''}"


@signal(
    "theme_cue", "1 = the role's BGM theme drops here, 0.6 = it plays, 0 = absent", role=THEME_ROLES
)
def _theme(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    role = p["role"]
    if not any(c["role"] for c in ctx.theme_cues):
        return None, "no BGM themes linked to roles (P13)"
    mine = [
        c
        for c in ctx.theme_cues
        if c["role"] == role and c["end"] > ctx.start and c["start"] < ctx.end
    ]
    if not mine:
        return 0.0, f"no {role} theme"
    drops = [t for c in mine for t in c["drops"] if ctx.start <= t < ctx.end]
    if drops:
        return 1.0, f"{role} theme drops at {drops[0]:.0f} s"
    return 0.6, f"{role} theme plays ({len(mine)} cue{'s' if len(mine) > 1 else ''})"


@signal("bgm_drop", "BGM drops in the scene")
def _drops(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    n = sum(1 for c in ctx.theme_cues for t in c["drops"] if ctx.start <= t < ctx.end)
    return float(n), f"{n} drop{'s' if n != 1 else ''}"


@signal("crowd_reaction", "share of the scene with cheering / applause heard")
def _crowd(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    a, b = ctx.steps.get("f_cheering_event"), ctx.steps.get("f_applause_event")
    if a is None or not a.size:
        return None, "no audio events"
    m = np.maximum(a, b if b is not None else 0) >= 0.3
    return float(m.mean()), f"crowd heard {m.sum():.0f} s"


@signal(
    "line_impact",
    "line impact from the LLM: max score or lines (≥ 0.5) per minute",
    kind=IMPACT_KINDS,
    stat=("max", "per_min"),
)
def _impact(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    if not ctx.lines:
        return 0.0, "no dialogue"
    if not any(ln["kinds"] for ln in ctx.lines) and not ctx.llm:
        return None, "no line impact (P13)"
    k = p["kind"]
    vals = [ln["kinds"].get(k, 0.0) for ln in ctx.lines]
    if p["stat"] == "max":
        v = max(vals)
        return v, f"best {k} line {v:.2f}"
    n = sum(1 for x in vals if x >= 0.5)
    return n / ctx.minutes, f"{n} {k} line{'s' if n != 1 else ''} in {ctx.minutes:.1f} min"


@signal(
    "reaction",
    "virtual-audience reaction: max probability or markers per minute",
    kind=REACTION_KINDS,
    stat=("max", "per_min"),
)
def _reaction(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    rx = (ctx.engagement or {}).get("reactions") or {}
    if not rx:
        return None, "no audience model"
    kinds = p["kind"] if isinstance(p["kind"], list) else [p["kind"]]
    if p["stat"] == "max":
        best = max(kinds, key=lambda k: rx.get(k, {}).get("max", 0.0))
        v = float(rx.get(best, {}).get("max", 0.0))
        return v, f"{best} peaks at {v:.2f}"
    n = sum(int(rx.get(k, {}).get("markers", 0)) for k in kinds)
    return n / ctx.minutes, f"{n} {'/'.join(kinds)} marker{'s' if n != 1 else ''}"


@signal("engagement", "virtual-audience engagement statistic over the scene", stat=ENG_STATS)
def _eng(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = (ctx.engagement or {}).get(p["stat"])
    if v is None:
        return None, "no audience model"
    return float(v), f"engagement {p['stat'].replace('_', ' ')} {float(v):.1f}"


@signal("drop_risk_share", "share of the scene with attention-drop risk ≥ 0.5")
def _risk(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = (ctx.engagement or {}).get("drop_risk_share")
    if v is None:
        return None, "no audience model"
    return float(v), f"risky {float(v):.0%} of the scene"


@signal("arousal_peak", "p95 of the expressed arousal (P11)")
def _arousal(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = ctx.slice("emotion.affect", "arousal")
    if v is None:
        return None, "no expressed emotion (P11)"
    x = float(np.percentile(v, 95))
    return x, f"arousal p95 {x:.2f}"


@signal("induced_share", "share of the audience emotion mix in these families", families=None)
def _induced_share(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    fams = (ctx.audience or {}).get("families")
    if not fams:
        return None, "no audience emotion"
    want = p["families"] if isinstance(p["families"], list) else [p["families"]]
    v = sum(float(fams.get(f, 0.0)) for f in want)
    return v, f"{'/'.join(want)} {v:.0%} of the audience mix"


@signal("induced_intensity", "intensity of the induced (audience) emotion, 0..100")
def _induced_int(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = (ctx.audience or {}).get("intensity")
    if v is None:
        return None, "no audience emotion"
    return float(v), f"audience intensity {float(v):.0f}"


@signal("valence_swing", "range of the expressed valence (5 s smoothed)")
def _swing(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = ctx.slice("emotion.affect", "valence")
    if v is None or v.size < 4:
        return None, "no valence (P11)"
    k = max(1, min(v.size, 10))
    sm = np.convolve(v, np.ones(k) / k, mode="valid")
    x = float(sm.max() - sm.min())
    return x, f"valence swings {x:.2f}"


@signal("loudness_jump_db", "largest 1 s rise of short-term loudness over the last 3 s (dB)")
def _jump(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    s = ctx.series.get("audio.loudness")
    if not s:
        return None, "no loudness (P06)"
    t, v = s["t"], s["short_term"]
    m = (t >= ctx.start) & (t < ctx.end) & np.isfinite(v)
    if m.sum() < 40:
        return None, "too short"
    tt, vv = t[m], v[m]
    sec = np.floor(tt - ctx.start).astype(int)
    mx = np.full(sec.max() + 1, -np.inf)
    np.maximum.at(mx, sec, vv)
    mx[~np.isfinite(mx)] = np.nanmin(vv)
    if mx.size < 5:
        return None, "too short"
    base = np.convolve(mx, np.ones(3) / 3, mode="valid")[:-1]
    d = mx[3:] - base
    x = float(d.max()) if d.size else 0.0
    return x, f"loudest jump {x:.1f} dB"


@signal("cut_rate", "cuts per minute")
def _cuts(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = (ctx.visual or {}).get("cut_rate")
    if v is None:
        v = _mean(ctx.slice("visual.cut_rate", "cuts_per_min"))
    if v is None:
        if len(ctx.shots) >= 2:
            v = (len(ctx.shots) - 1) / ctx.minutes
        else:
            return None, "no shots"
    return float(v), f"{float(v):.0f} cuts/min"


@signal("motion_energy", "mean motion energy (P12, 0..1)")
def _motion(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = _mean(ctx.slice("visual.motion", "energy"))
    return (None, "no motion (P12)") if v is None else (v, f"motion {v:.2f}")


@signal("action_events_per_min", "explosions, shots, punches, swords, glass per minute (P06)")
def _action(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    if "audio.events" not in ctx.series and not ctx.events:
        return None, "no audio events (P06)"
    n = sum(1 for t, lab, _ in ctx.events if lab in ACTION_LABELS and ctx.start <= t < ctx.end)
    return n / ctx.minutes, f"{n} impacts"


def _class_share(ctx: SceneCtx, cols: tuple[str, ...], what: str) -> Value:
    parts = [ctx.slice("audio.class", c) for c in cols]
    if any(x is None for x in parts):
        return None, "no audio classes (P06)"
    v = float(np.mean(np.sum(parts, axis=0)))  # type: ignore[arg-type]
    return v, f"{what} {v:.0%}"


@signal("music_share", "share of music or singing (P06)")
def _music_share(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return _class_share(ctx, ("music", "singing"), "music")


@signal("singing_share", "share of singing (P06)")
def _singing(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return _class_share(ctx, ("singing",), "singing")


@signal("silence_share", "share of silence (P06)")
def _silence(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    return _class_share(ctx, ("silence",), "silence")


@signal("music_energy", "mean music energy (P06)")
def _music_energy(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = _mean(ctx.slice("audio.music_energy", "value"))
    return (None, "no music energy") if v is None else (v, f"music energy {v:.2f}")


@signal("dialogue_wpm", "spoken words per minute")
def _wpm(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    w = sum(int(ln.get("words") or 0) for ln in ctx.lines)
    v = w / ctx.minutes
    return v, f"{w} words, {v:.0f}/min"


@signal("aesthetic", "mean LAION aesthetic score of the scene's shots (1..10, P12)")
def _aesthetic(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = (ctx.visual or {}).get("aesthetic")
    if v is None:
        v = _mean(ctx.slice("visual.aesthetic", "aesthetic"))
    return (None, "no aesthetic (P12)") if v is None else (float(v), f"aesthetic {float(v):.1f}")


@signal("pose_sync", "dancers' synchronisation where two or more are posed (P12)")
def _sync(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    s, ppl = ctx.slice("visual.pose", "sync"), ctx.slice("visual.pose", "people")
    if s is None or ppl is None or s.size != ppl.size:
        return None, "no pose (P12 runs it in songs and fights)"
    v = s[ppl >= 2]
    if not v.size:
        return None, "fewer than two dancers"
    return float(v.mean()), f"sync {float(v.mean()):.2f}"


@signal("pose_energy", "mean body-pose energy (P12)")
def _pose(ctx: SceneCtx, p: dict[str, Any]) -> Value:
    v = _mean(ctx.slice("visual.pose", "energy"))
    return (None, "no pose") if v is None else (v, f"pose energy {v:.2f}")
