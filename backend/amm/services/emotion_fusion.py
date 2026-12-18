"""Emotion fusion (P11, PLAN.md §4.2): source readings → expressed emotion per time step, per
line and per scene, each with its per-source contributions.

Sources (each mapped into the taxonomy by `emotion_math.map_labels`):
* face: HSEmotion per face; a frame's mix weights faces by size x centrality x speaking.
* voice: emotion2vec+ per line, arousal nudged by prosody.
* text: GoEmotions on the English line (+ the original, weighted by language support).
* music: the BGM cue's CLAP mood (P06), scaled by the cue's energy.
* events: audio events (P06: laughter, crying, screams, punches…).
* visual: scene-level mood from registered providers (P12 hook; none yet).

Per step (`step_s`) every present source is a Reading; `fuse` weights them by
reliability x confidence; the fused vectors are smoothed over time (weight-aware) and the
nuances derived with the step's music / events context.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.services import emotion_math as em

STEPS_PARQUET = "emotion/steps.parquet"
FACES_PARQUET = "emotion/faces.parquet"
SUMMARY_JSON = "emotion/summary.json"
SERIES_FAMILIES = "emotion.expressed"
SERIES_AFFECT = "emotion.affect"
STEP_SOURCES = ("face", "voice", "text", "music", "events")
SCENE_SOURCES = (*STEP_SOURCES, "visual")


# --------------------------------------------------------------------------------------------
# visual mood hook (P12 registers providers)
# --------------------------------------------------------------------------------------------
VisualMoodFn = Callable[[Any, Sequence[tuple[float, float]]], list[Mapping[str, float] | None]]
_VISUAL: dict[str, VisualMoodFn] = {}


def visual_mood(name: str) -> Callable[[VisualMoodFn], VisualMoodFn]:
    """Register a scene visual-mood provider: fn(stage ctx, [(start_s, end_s)]) → per scene a
    {family: probability} dict (taxonomy family ids, may include `neutral`) or None."""

    def deco(fn: VisualMoodFn) -> VisualMoodFn:
        _VISUAL[name] = fn
        return fn

    return deco


def visual_providers() -> dict[str, VisualMoodFn]:
    return dict(_VISUAL)


# --------------------------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------------------------
@dataclass
class Line:
    id: int
    start: float
    end: float
    speaker_key: str | None
    character_id: int | None
    voice: em.Reading | None = None
    text: em.Reading | None = None


@dataclass
class Cue:
    start: float
    end: float
    mood: dict[str, float]
    energy: float


@dataclass
class Event:
    start: float
    end: float
    label: str
    confidence: float


@dataclass(frozen=True)
class Params:
    step_s: float
    smooth_s: float
    weights: Mapping[str, float]
    line_weights: Mapping[str, float]
    scene_weights: Mapping[str, float]
    face: em.FaceWeightParams
    speaking_p: float
    speaker_bonus: float
    music_energy_floor: float
    event_conf_lo: float
    event_conf_hi: float
    min_step_weight: float = 0.05
    scene_intensity_floor: float = 0.25


# --------------------------------------------------------------------------------------------
# per-source readings
# --------------------------------------------------------------------------------------------
@dataclass
class FaceReadings:
    """Per face: family/hint vectors, the model's valence + arousal (0..1), calibrated
    intensity, confidence and the in-frame weight."""

    t: np.ndarray
    track: np.ndarray
    fam: np.ndarray
    hints: np.ndarray
    valence: np.ndarray
    arousal: np.ndarray
    intensity: np.ndarray
    conf: np.ndarray
    weight: np.ndarray
    speaking: np.ndarray


def face_readings(space: em.EmotionSpace, tab: Mapping[str, np.ndarray], labels: Sequence[str],
                  speaking: np.ndarray, p: Params,
                  group: Sequence[int] | None = None) -> FaceReadings:  # fmt: skip
    """`group`: per face, the character (-1 unnamed) for the baseline correction."""
    probs = np.stack([tab[f"p_{lab}"] for lab in labels], 1) if len(tab["t"]) else \
        np.zeros((0, len(labels)))  # fmt: skip
    src = space.mapping.sources["face"]
    if group is not None and len(probs):
        probs, _ = em.baseline_correct(probs, group, src.baseline_alpha, src.baseline_min_n)
    fam, hints = map_or_empty(space, "face", probs, labels)
    if src.valence_arousal == "model":
        val = np.clip(np.asarray(tab["valence"], np.float64), -1, 1)
        aro = em.model_arousal(tab["arousal"])
    else:
        val, aro = em.va_priors(space, fam)
    w = em.face_weights(tab["h"], tab["cx"], tab["cy"], speaking, p.face)
    return FaceReadings(
        t=np.asarray(tab["t"], np.float64), track=np.asarray(tab["track"], np.int64), fam=fam,
        hints=hints, valence=val, arousal=aro, intensity=em.intensity(space, "face", fam),
        conf=em.confidence(fam), weight=w, speaking=np.nan_to_num(speaking),
    )  # fmt: skip


def map_or_empty(space: em.EmotionSpace, source: str, probs: np.ndarray,
                 labels: Sequence[str]) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    if not len(probs):
        return np.zeros((0, space.K)), np.zeros((0, space.N))
    return em.map_labels(space, source, probs, labels)


def voice_baseline(
    space: em.EmotionSpace,
    probs: Sequence[Mapping[str, float]],
    speakers: Sequence[str | None],
) -> list[dict[str, float]]:
    """The per-speaker label-shift correction of the voice classes (see `baseline_correct`):
    a voice that the model hears as "happy" in every line (emotion2vec on Tamil speech) only
    reads as joy where it is happier than its own average. Speakers with fewer than
    `baseline_min_n` lines (and unknown ones) use the film's mean."""
    src = space.mapping.sources["voice"]
    if not probs or src.baseline_alpha <= 0:
        return [dict(p) for p in probs]
    labels = sorted({k for p in probs for k in p})
    m = np.asarray([[float(p.get(k, 0.0)) for k in labels] for p in probs])
    ids = {k: i for i, k in enumerate(sorted({s for s in speakers if s}))}
    groups = [ids[s] if s else -1 for s in speakers]
    out, _ = em.baseline_correct(m, groups, src.baseline_alpha, src.baseline_min_n)
    return [dict(zip(labels, (round(float(x), 5) for x in row), strict=True)) for row in out]


def voice_reading(
    space: em.EmotionSpace,
    probs: Mapping[str, float] | None,
    prosody: Mapping[str, Any] | None,
    weight: float,
    language: str | None = None,
) -> em.Reading | None:
    """One line's voice reading. `language` (the line's ISO code) scales its confidence by the
    mapping's `other_language_reliability` when the model was not trained on that language
    (confidence, not weight, so the steps and scene integration see it too)."""
    if not probs:
        return None
    vsrc = space.mapping.sources["voice"]
    lang = (language or "").split("-")[0].lower()
    trained = not vsrc.languages_trained or not lang or lang in vsrc.languages_trained
    labels = list(probs)
    fam, hints = em.map_labels(space, "voice", np.asarray([[probs[k] for k in labels]]), labels)
    v, a = em.va_priors(space, fam)
    aro = float(a[0])
    pa = (prosody or {}).get("arousal")
    k = space.mapping.sources["voice"].prosody_arousal_weight
    if isinstance(pa, int | float):
        aro = (1 - k) * aro + k * float(pa)
    unsure = sum(float(probs.get(lab, 0.0)) for lab in
                 space.mapping.sources["voice"].uncertain_labels)  # fmt: skip
    conf = float(em.confidence(fam)[0]) * max(0.0, 1.0 - unsure)
    conf *= 1.0 if trained else vsrc.other_language_reliability
    detail = {"top_label": max(probs, key=lambda x: probs[x]), "uncertain": round(unsure, 3),
              "language_trained": trained}  # fmt: skip
    return em.make_reading(space, "voice", fam[0], hints[0], valence=float(v[0]), arousal=aro,
                           weight=weight, conf=conf, detail=detail)  # fmt: skip


def text_reading(space: em.EmotionSpace, en: Mapping[str, float] | None,
                 original: Mapping[str, float] | None, language: str | None,
                 weight: float) -> em.Reading | None:  # fmt: skip
    if not en and not original:
        return None
    src = space.mapping.sources["text"]
    parts: list[tuple[float, np.ndarray, np.ndarray]] = []
    lang = (language or "").split("-")[0]
    w_orig = 0.0
    if original:
        w_orig = src.original_weight_trained if lang in src.languages_trained \
            else src.original_weight_other  # fmt: skip
    for scores, wt in ((en, 1.0 - w_orig if en else 0.0), (original, w_orig if en else 1.0)):
        if scores and wt > 0:
            labels = list(scores)
            f, h = em.map_labels(space, "text", np.asarray([[scores[k] for k in labels]]), labels)
            parts.append((wt, f[0], h[0]))
    if not parts:
        return None
    tot = sum(p[0] for p in parts)
    fam = sum(p[0] * p[1] for p in parts) / tot
    hints = sum(p[0] * p[2] for p in parts) / tot
    top = max(en or original or {}, key=lambda x: (en or original or {})[x])
    detail = {"top_label": top, "original_weight": round(w_orig, 2)}
    return em.make_reading(space, "text", np.asarray(fam), np.asarray(hints), weight=weight,
                           detail=detail)  # fmt: skip


def music_reading(space: em.EmotionSpace, cue: Cue, weight: float, p: Params) -> em.Reading | None:
    if not cue.mood:
        return None
    labels = list(cue.mood)
    fam, hints = em.map_labels(space, "music", np.asarray([[cue.mood[k] for k in labels]]), labels)
    conf = float(em.confidence(fam)[0]) * (
        p.music_energy_floor + (1 - p.music_energy_floor) * float(cue.energy)
    )
    top = max(cue.mood, key=lambda x: cue.mood[x])
    return em.make_reading(space, "music", fam[0], hints[0], weight=weight, conf=conf,
                           detail={"mood": top, "energy": round(float(cue.energy), 3)})  # fmt: skip


def events_reading(space: em.EmotionSpace, evs: Sequence[Event], weight: float,
                   p: Params) -> em.Reading | None:  # fmt: skip
    tab = space.sources["events"]
    evs = [e for e in evs if e.label in tab.labels]
    if not evs:
        return None
    probs = np.zeros(len(tab.labels))
    for e in evs:
        i = tab.labels.index(e.label)
        probs[i] = max(probs[i], e.confidence)
    fam, hints = em.map_labels(space, "events", probs[None, :], list(tab.labels))
    c = max(e.confidence for e in evs)
    conf = float(np.clip((c - p.event_conf_lo) / (p.event_conf_hi - p.event_conf_lo), 0, 1))
    return em.make_reading(space, "events", fam[0], hints[0], weight=weight, conf=conf,
                           detail={"events": sorted({e.label for e in evs})})  # fmt: skip


def aggregate(space: em.EmotionSpace, source: str, readings: Sequence[em.Reading],
              weights: Sequence[float], weight: float,
              intensity_floor: float = 1.0) -> em.Reading | None:  # fmt: skip
    """Time-integrate readings of one source: every field is the mean weighted by duration x
    confidence x (floor + intensity / 100), so the emotional moments of a scene count more
    than its flat stretches (floor 1 = plain duration x confidence)."""
    w = np.asarray([wi * r.confidence * (intensity_floor + (1 - intensity_floor) * r.intensity
                                         / 100.0)
                    for wi, r in zip(weights, readings, strict=True)])  # fmt: skip
    if not len(w) or w.sum() <= 0:
        return None
    s = w / w.sum()

    def wm(get: Callable[[em.Reading], Any]) -> Any:
        parts = [si * np.asarray(get(r), np.float64) for si, r in zip(s, readings, strict=True)]
        return np.sum(parts, axis=0)

    return em.Reading(source, wm(lambda r: r.fam), wm(lambda r: r.hints),
                      float(wm(lambda r: r.intensity)), float(wm(lambda r: r.valence)),
                      float(wm(lambda r: r.arousal)), float(wm(lambda r: r.confidence)),
                      weight, {"readings": len(readings)})  # fmt: skip


# --------------------------------------------------------------------------------------------
# per step (the time series)
# --------------------------------------------------------------------------------------------
@dataclass
class Steps:
    t: np.ndarray  # step start times
    fam: np.ndarray  # [T, K]
    nuances: np.ndarray  # [T, N]
    intensity: np.ndarray  # [T] (NaN: no evidence)
    valence: np.ndarray
    arousal: np.ndarray
    confidence: np.ndarray
    weight: np.ndarray  # [T] total evidence weight (after smoothing)
    shares: dict[str, np.ndarray]  # source → [T]
    src_fam: dict[str, np.ndarray]  # source → [T, K]
    src_intensity: dict[str, np.ndarray]  # source → [T] (NaN where absent)
    face_weight: np.ndarray = field(default_factory=lambda: np.zeros(0))


def _face_steps(space: em.EmotionSpace, fr: FaceReadings, n: int, dt: float
                ) -> tuple[np.ndarray, ...]:  # fmt: skip
    """Per step: the face source (weighted mix of the faces seen in the step)."""
    if not len(fr.t):
        z = np.zeros(n)
        return np.zeros((n, space.K)), np.zeros((n, space.N)), z, z, z, z, z
    keys = np.clip((fr.t / dt).astype(np.int64), 0, n - 1)
    vals = np.concatenate([fr.fam, fr.hints, fr.valence[:, None], fr.arousal[:, None],
                           fr.intensity[:, None], fr.conf[:, None]], 1)  # fmt: skip
    mean, tot = em.group_mean(keys, vals, fr.weight, n)
    k, nn = space.K, space.N
    return (mean[:, :k], mean[:, k : k + nn], mean[:, k + nn], mean[:, k + nn + 1],
            mean[:, k + nn + 2], mean[:, k + nn + 3], tot)  # fmt: skip


def _spans_to_steps(spans: Sequence[tuple[float, float]], n: int, dt: float) -> np.ndarray:
    """For each step, the index of the span covering most of it (-1 if none)."""
    best = np.full(n, -1, np.int64)
    cover = np.zeros(n)
    for i, (a, b) in enumerate(spans):
        k0, k1 = max(0, int(a // dt)), min(n - 1, int(b // dt))
        for k in range(k0, k1 + 1):
            ov = min(b, (k + 1) * dt) - max(a, k * dt)
            if ov > cover[k] and ov > 0:
                cover[k], best[k] = ov, i
    return best


def fuse_steps(
    space: em.EmotionSpace,
    duration: float,
    faces: FaceReadings,
    lines: Sequence[Line],
    cues: Sequence[Cue],
    events: Sequence[Event],
    p: Params,
) -> Steps:
    dt = p.step_s
    n = max(1, int(np.ceil(duration / dt)))
    k, nn = space.K, space.N
    S = len(STEP_SOURCES)
    fam = np.zeros((S, n, k))
    hints = np.zeros((S, n, nn))
    val, aro, inten, conf = (np.zeros((S, n)) for _ in range(4))
    present = np.zeros((S, n), bool)

    f_fam, f_h, f_v, f_a, f_i, f_c, f_w = _face_steps(space, faces, n, dt)
    s = STEP_SOURCES.index("face")
    present[s] = f_w > 0
    fam[s], hints[s], val[s], aro[s], inten[s], conf[s] = f_fam, f_h, f_v, f_a, f_i, f_c

    def put(src: str, at: np.ndarray, readings: Sequence[em.Reading | None]) -> None:
        j = STEP_SOURCES.index(src)
        for step in np.flatnonzero(at >= 0):
            r = readings[at[step]]
            if r is None:
                continue
            present[j, step] = True
            fam[j, step], hints[j, step] = r.fam, r.hints
            val[j, step], aro[j, step] = r.valence, r.arousal
            inten[j, step], conf[j, step] = r.intensity, r.confidence

    at_line = _spans_to_steps([(ln.start, ln.end) for ln in lines], n, dt)
    put("voice", at_line, [ln.voice for ln in lines])
    put("text", at_line, [ln.text for ln in lines])
    at_cue = _spans_to_steps([(c.start, c.end) for c in cues], n, dt)
    put("music", at_cue, [music_reading(space, c, 1.0, p) for c in cues])
    # events: every event overlapping the step
    ev_at: list[list[Event]] = [[] for _ in range(n)]
    for e in events:
        for step in range(max(0, int(e.start // dt)), min(n - 1, int(e.end // dt)) + 1):
            ev_at[step].append(e)
    ev_r = [events_reading(space, evs, 1.0, p) if evs else None for evs in ev_at]
    put("events", np.asarray([i if r is not None else -1 for i, r in enumerate(ev_r)]), ev_r)

    rel = np.asarray([p.weights.get(sname, 0.0) for sname in STEP_SOURCES])[:, None]
    w = rel * conf * present  # [S, T]
    tot = w.sum(0)
    share = np.where(tot > 0, w / np.where(tot > 0, tot, 1), 0.0)
    f_fam_all = np.einsum("st,stk->tk", share, fam)
    f_h_all = np.einsum("st,stn->tn", share, hints)
    stack = np.concatenate([f_fam_all, f_h_all, (share * val).sum(0)[:, None],
                            (share * aro).sum(0)[:, None], (share * inten).sum(0)[:, None],
                            (share * conf).sum(0)[:, None], share.T], 1)  # fmt: skip
    sm, ws = em.smooth(stack, tot, p.smooth_s / dt)
    ok = ws >= p.min_step_weight
    sm[~ok] = np.nan
    F, H = sm[:, :k], sm[:, k : k + nn]
    V, A, Iy, C = (sm[:, k + nn + i] for i in range(4))
    SH = sm[:, k + nn + 4 :]
    nuances = np.zeros((n, nn))
    music_ctx = [c.mood for c in cues]
    for si in np.flatnonzero(ok):
        i_ = int(si)
        ctx = em.Context(music=music_ctx[at_cue[i_]] if at_cue[i_] >= 0 else {},
                         events=frozenset(e.label for e in ev_at[i_]))  # fmt: skip
        nuances[i_], _ = em.derive_nuances(space, F[i_], H[i_], V[i_], A[i_], ctx)
    F = np.where(ok[:, None], F, 0.0)
    src_int = {sname: np.where(present[j], inten[j], np.nan)
               for j, sname in enumerate(STEP_SOURCES)}  # fmt: skip
    return Steps(
        t=np.arange(n) * dt, fam=F, nuances=nuances, intensity=Iy, valence=V, arousal=A,
        confidence=C, weight=np.where(ok, ws, 0.0),
        shares={sname: np.nan_to_num(SH[:, j]) for j, sname in enumerate(STEP_SOURCES)},
        src_fam={sname: np.where(present[j][:, None], fam[j], 0.0)
                 for j, sname in enumerate(STEP_SOURCES)},
        src_intensity=src_int, face_weight=f_w,
    )  # fmt: skip


# --------------------------------------------------------------------------------------------
# per line
# --------------------------------------------------------------------------------------------
def line_face(space: em.EmotionSpace, fr: FaceReadings, ln: Line,
              track_char: Mapping[int, int | None], p: Params) -> em.Reading | None:  # fmt: skip
    """The speaker's face during the line: faces of the attributed character's tracks, or faces
    seen speaking (P ≥ speaking_p). Weighted by face weight x (P(speaking) + speaker bonus)."""
    i0, i1 = np.searchsorted(fr.t, [ln.start, ln.end])
    if i1 <= i0:
        return None
    idx = np.arange(i0, i1)
    is_spk = np.asarray([ln.character_id is not None and track_char.get(int(t)) == ln.character_id
                         for t in fr.track[idx]])  # fmt: skip
    talking = fr.speaking[idx] >= p.speaking_p
    use = idx[is_spk | talking]
    if not len(use):
        return None
    w = fr.weight[use] * (fr.speaking[use] + p.speaker_bonus * is_spk[is_spk | talking])
    if w.sum() <= 0:
        return None
    s = w / w.sum()
    r = em.Reading("face", s @ fr.fam[use], s @ fr.hints[use], float(s @ fr.intensity[use]),
                   float(s @ fr.valence[use]), float(s @ fr.arousal[use]),
                   float(s @ fr.conf[use]), p.line_weights.get("face", 0.0),
                   {"faces": len(use), "speaker_face": bool(is_spk.any())})  # fmt: skip
    return r


def fuse_line(space: em.EmotionSpace, ln: Line, face: em.Reading | None,
              ctx: em.Context) -> em.Fused | None:  # fmt: skip
    return em.fuse(space, [r for r in (face, ln.voice, ln.text) if r is not None], ctx)


# --------------------------------------------------------------------------------------------
# per scene
# --------------------------------------------------------------------------------------------
def scene_sources(space: em.EmotionSpace, a: float, b: float, steps: Steps,
                  lines: Sequence[Line], cues: Sequence[Cue], events: Sequence[Event],
                  visual: Mapping[str, float] | None, p: Params
                  ) -> tuple[list[em.Reading], em.Context]:  # fmt: skip
    """Time-integrated readings of every source over [a, b) + the scene's music context."""
    W = p.scene_weights
    out: list[em.Reading] = []
    dt = p.step_s
    k0, k1 = int(a // dt), int(np.ceil(b / dt))
    sl = slice(max(0, k0), min(len(steps.t), k1))
    fw = steps.face_weight[sl]
    if fw.sum() > 0:
        f = steps.src_fam["face"][sl]
        ii = np.nan_to_num(steps.src_intensity["face"][sl])
        rs = [em.make_reading(space, "face", f[j], np.zeros(space.N)) for j in range(len(fw))]
        for r, x in zip(rs, ii, strict=True):
            r.intensity = float(x)
        agg = aggregate(space, "face", [r for r, w in zip(rs, fw, strict=True) if w > 0],
                        [float(w) for w in fw if w > 0], W.get("face", 0.0),
                        p.scene_intensity_floor)  # fmt: skip
        if agg:
            out.append(agg)
    inl = [(ln, min(b, ln.end) - max(a, ln.start)) for ln in lines if ln.end > a and ln.start < b]
    for src in ("voice", "text"):
        lrs = [(getattr(ln, src), d) for ln, d in inl if getattr(ln, src) is not None and d > 0]
        if lrs:
            lagg = aggregate(space, src, [r for r, _ in lrs], [d for _, d in lrs],
                             W.get(src, 0.0), p.scene_intensity_floor)  # fmt: skip
            if lagg:
                out.append(lagg)
    mood: dict[str, float] = {}
    cue_rs: list[tuple[em.Reading, float]] = []
    for c in cues:
        d = min(b, c.end) - max(a, c.start)
        mr = music_reading(space, c, 1.0, p) if d > 0 else None
        if mr is not None:
            cue_rs.append((mr, d))
            for m, v in c.mood.items():
                mood[m] = mood.get(m, 0.0) + v * d
    if cue_rs:
        agg = aggregate(space, "music", [r for r, _ in cue_rs], [d for _, d in cue_rs],
                        W.get("music", 0.0))  # fmt: skip
        if agg:
            # the music only covers part of the scene: its weight follows its coverage
            cover = min(1.0, sum(d for _, d in cue_rs) / max(1e-6, b - a))
            agg.weight *= cover
            agg.detail["coverage"] = round(cover, 3)
            out.append(agg)
        tot = sum(d for _, d in cue_rs)
        mood = {m: v / tot for m, v in mood.items()}
    evs = [e for e in events if e.end > a and e.start < b]
    ev_rs = [(events_reading(space, [e], 1.0, p), e.end - e.start) for e in evs]
    ev_ok = [(r, max(0.25, d)) for r, d in ev_rs if r is not None]
    if ev_ok:
        agg = aggregate(space, "events", [r for r, _ in ev_ok], [d for _, d in ev_ok],
                        W.get("events", 0.0), p.scene_intensity_floor)  # fmt: skip
        if agg:
            agg.detail["events"] = sorted({e.label for e in evs})
            out.append(agg)
    if visual:
        labels = [k for k in visual if k in space.sources["visual"].labels]
        if labels:
            fam, hints = em.map_labels(
                space, "visual", np.asarray([[float(visual[k]) for k in labels]]), labels
            )
            out.append(
                em.make_reading(
                    space,
                    "visual",
                    fam[0],
                    hints[0],
                    weight=W.get("visual", 0.0),
                    detail={"labels": labels},
                )
            )
    return out, em.Context(music=mood, events=frozenset(e.label for e in evs))


def scene_view(space: em.EmotionSpace, fu: em.Fused, a: float, b: float, steps: Steps,
               visual_status: str) -> dict[str, Any]:  # fmt: skip
    view = em.fused_view(space, fu)
    dt = steps.t[1] - steps.t[0] if len(steps.t) > 1 else 1.0
    sl = slice(max(0, int(a // dt)), min(len(steps.t), int(np.ceil(b / dt))))
    ii = steps.intensity[sl]
    if np.isfinite(ii).any():
        j = int(np.nanargmax(ii))
        fj = em.top_family(space, steps.fam[sl][j])
        view["peak"] = {
            "t": round(float(steps.t[sl][j]), 2),
            "intensity": round(float(ii[j]), 1),
            "family": space.families[fj],
            "nuance": space.nuances[em.top_nuance(space, steps.nuances[sl][j], fj)],
        }
        view["coverage"] = round(float(np.isfinite(ii).mean()), 3)
    view["dominant"] = view["family"]
    view["visual"] = visual_status
    return view


# --------------------------------------------------------------------------------------------
# the stored tables (the stage writes them; the API and tests read them)
# --------------------------------------------------------------------------------------------
def steps_columns(space: em.EmotionSpace, steps: Steps) -> dict[str, np.ndarray]:
    """`emotion/steps.parquet` columns: t; f_<family> probabilities (neutral included);
    n_<nuance> shares; intensity, valence, arousal, confidence, weight; and per step source
    share_<src>, int_<src> (its intensity) and <src>_<family> (its family vector)."""
    fams = space.family_ids()
    cols: dict[str, np.ndarray] = {"t": steps.t}
    for j, f in enumerate(fams):
        cols[f"f_{f}"] = steps.fam[:, j].astype(np.float32)
    for j, n in enumerate(space.nuances):
        cols[f"n_{n}"] = steps.nuances[:, j].astype(np.float32)
    for k in ("intensity", "valence", "arousal", "confidence", "weight"):
        cols[k] = getattr(steps, k).astype(np.float32)
    for src in STEP_SOURCES:
        cols[f"share_{src}"] = steps.shares[src].astype(np.float32)
        cols[f"int_{src}"] = steps.src_intensity[src].astype(np.float32)
        for j, f in enumerate(fams):
            cols[f"{src}_{f}"] = steps.src_fam[src][:, j].astype(np.float16)
    return cols


def faces_table(space: em.EmotionSpace, faces: FaceReadings) -> Any:
    """`emotion/faces.parquet`: one row per face reading (t, track, top family and nuance
    indices, intensity, neutral share, valence, arousal); the family and nuance id lists are
    in the schema metadata."""
    import pyarrow as pa

    n = len(faces.t)
    fam_i = np.zeros(n, np.int16)
    nu_i = np.zeros(n, np.int16)
    for i in range(n):
        f = em.top_family(space, faces.fam[i])
        nu, _ = em.derive_nuances(space, faces.fam[i], faces.hints[i],
                                  float(faces.valence[i]), float(faces.arousal[i]))  # fmt: skip
        fam_i[i], nu_i[i] = f, em.top_nuance(space, nu, f)
    cols = {"t": faces.t, "track": faces.track.astype(np.int32), "family": fam_i,
            "nuance": nu_i, "intensity": faces.intensity.astype(np.float32),
            "neutral": faces.fam[:, space.neutral].astype(np.float32),
            "valence": faces.valence.astype(np.float32),
            "arousal": faces.arousal.astype(np.float32)}  # fmt: skip
    return pa.table(cols).replace_schema_metadata(
        {"families": json.dumps(list(space.families)), "nuances": json.dumps(list(space.nuances))}
    )
