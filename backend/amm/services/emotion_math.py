"""Emotion mapping + fusion math (P11, PLAN.md §4). Pure numpy over the taxonomy, no models,
so every step is unit-tested.

Vectors live in a fixed space built from emotions.yaml + emotion_mapping.yaml:

* families: the taxonomy's 12 families plus `neutral` last (K = 13). A source's *family vector*
  sums to 1 (the neutral share is "no emotion").
* nuances: every nuance of every family (N ≈ 70). A *hint vector* is direct evidence per nuance
  (label probability x hint weight); a *nuance vector* holds shares that sum to 1 within each
  family.

Steps: `map_labels` (model labels → family + hint vectors), `intensity` (per-source calibrated
0-100), `va_priors` (valence/arousal from family priors), `derive_nuances` (hints + rules), and
`fuse` (late fusion of sources by weight x confidence, keeping each source's contribution).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np

from amm.taxonomy.emotion_map import NEUTRAL, EmotionMapping, NuanceRule, load_mapping
from amm.taxonomy.loader import EmotionTaxonomy, load_emotions


@dataclass(frozen=True)
class SourceTables:
    labels: tuple[str, ...]  # model labels that are mapped
    spread: np.ndarray  # [L, K] label → family weights
    hints: np.ndarray  # [L, N] label → nuance evidence


@dataclass(frozen=True)
class _Rule:
    nuance: int
    family: int
    weight: float
    arousal_min: float
    arousal_max: float
    valence_min: float
    valence_max: float
    family_min: tuple[tuple[int, float], ...]
    music_any: tuple[str, ...]
    events_any: frozenset[str]


@dataclass(frozen=True)
class EmotionSpace:
    mapping: EmotionMapping
    families: tuple[str, ...]  # K - 1 taxonomy families (neutral excluded)
    expressed: np.ndarray  # [K] bool: families that can be *expressed* (not boredom)
    nuances: tuple[str, ...]  # N
    nuance_family: np.ndarray  # [N] family index of each nuance
    valence: np.ndarray  # [K] priors (neutral last)
    arousal: np.ndarray  # [K]
    sources: dict[str, SourceTables] = field(default_factory=dict)
    rules: tuple[_Rule, ...] = ()

    @property
    def K(self) -> int:
        return len(self.families) + 1

    @property
    def N(self) -> int:
        return len(self.nuances)

    @property
    def neutral(self) -> int:
        return len(self.families)

    def fam_index(self, fid: str) -> int:
        return self.neutral if fid == NEUTRAL else self.families.index(fid)

    def family_ids(self) -> list[str]:
        return [*self.families, NEUTRAL]


def build_space(tax: EmotionTaxonomy, mapping: EmotionMapping) -> EmotionSpace:
    fams = tuple(tax.family_ids)
    k = len(fams) + 1
    nuances = tuple(n for f in tax.families for n in f.nuances)
    nfam = np.asarray([fams.index(tax.family_of(n)) for n in nuances], np.int32)
    val = np.asarray([*(f.valence for f in tax.families), mapping.neutral.valence], np.float64)
    aro = np.asarray([*(f.arousal for f in tax.families), mapping.neutral.arousal], np.float64)
    expressed = np.asarray([*(f.scope == "both" for f in tax.families), True])
    sources: dict[str, SourceTables] = {}
    for sid, src in mapping.sources.items():
        labels = tuple(src.labels)
        spread = np.zeros((len(labels), k))
        hints = np.zeros((len(labels), len(nuances)))
        for i, lab in enumerate(labels):
            for fid, w in src.labels[lab].items():
                spread[i, len(fams) if fid == NEUTRAL else fams.index(fid)] = w
            for n, w in src.hints.get(lab, {}).items():
                hints[i, nuances.index(n)] = w
        sources[sid] = SourceTables(labels, spread, hints)
    rules = tuple(_compile(r, fams, nuances, nfam) for r in mapping.rules)
    return EmotionSpace(mapping, fams, expressed, nuances, nfam, val, aro, sources, rules)


def _compile(r: NuanceRule, fams: tuple[str, ...], nuances: tuple[str, ...],
             nfam: np.ndarray) -> _Rule:  # fmt: skip
    w = r.when
    n = nuances.index(r.nuance)
    return _Rule(
        nuance=n, family=int(nfam[n]), weight=r.weight,
        arousal_min=-np.inf if w.arousal_min is None else w.arousal_min,
        arousal_max=np.inf if w.arousal_max is None else w.arousal_max,
        valence_min=-np.inf if w.valence_min is None else w.valence_min,
        valence_max=np.inf if w.valence_max is None else w.valence_max,
        family_min=tuple((fams.index(f), p) for f, p in w.family_min.items()),
        music_any=tuple(w.music_any), events_any=frozenset(w.events_any),
    )  # fmt: skip


@lru_cache(maxsize=2)
def _space_for(version_key: str) -> EmotionSpace:
    return build_space(load_emotions(), load_mapping())


def get_space() -> EmotionSpace:
    from amm.taxonomy.emotion_map import mapping_hash

    return _space_for(mapping_hash())


# --------------------------------------------------------------------------------------------
# 1. labels → families
# --------------------------------------------------------------------------------------------
def map_labels(
    space: EmotionSpace, source: str, probs: np.ndarray, labels: Sequence[str]
) -> tuple[np.ndarray, np.ndarray]:
    """Model outputs `probs` [n, len(labels)] → (family vectors [n, K], hint vectors [n, N]).

    Labels the mapping does not list are dropped; each row is renormalised over the mapped
    labels (softmax heads: drops other/unk; sigmoid multi-label heads: divides by the sum).
    A row with no mass at all becomes fully neutral."""
    tab = space.sources[source]
    p = np.atleast_2d(np.asarray(probs, np.float64))
    cols = [list(labels).index(lab) if lab in labels else -1 for lab in tab.labels]
    sub = np.stack([p[:, c] if c >= 0 else np.zeros(len(p)) for c in cols], axis=1)
    sub = np.clip(sub, 0.0, None)
    tot = sub.sum(axis=1, keepdims=True)
    empty = tot[:, 0] <= 1e-12
    sub = np.where(tot > 1e-12, sub / np.where(tot > 1e-12, tot, 1.0), 0.0)
    fam = sub @ tab.spread
    fam[empty, space.neutral] = 1.0
    return fam, sub @ tab.hints


def baseline_correct(probs: np.ndarray, groups: Sequence[int], alpha: float,
                     min_n: int) -> tuple[np.ndarray, dict[int, np.ndarray]]:  # fmt: skip
    """Label-shift prior per group (a character's faces): p'(c) ∝ p(c) / mean_g(c) ** alpha.

    Groups with fewer than `min_n` rows (and group -1) use the mean of all rows. alpha = 0
    leaves the probabilities unchanged. Returns the corrected rows and the baselines used."""
    p = np.asarray(probs, np.float64)
    if alpha <= 0 or not len(p):
        return p, {}
    g = np.asarray(groups, np.int64)
    film = p.mean(0)
    base = {-1: film}
    for k in np.unique(g):
        rows = g == k
        if k >= 0 and rows.sum() >= min_n:
            base[int(k)] = p[rows].mean(0)
    b = np.stack([base.get(int(k), film) for k in g])
    out = p / np.maximum(b, 1e-4) ** alpha
    out /= out.sum(1, keepdims=True)
    return out, base


# --------------------------------------------------------------------------------------------
# 2. intensity, confidence, valence / arousal
# --------------------------------------------------------------------------------------------
def peak(space: EmotionSpace, fam: np.ndarray) -> np.ndarray:
    """The top emotion family's probability (neutral excluded)."""
    f = np.atleast_2d(fam)
    out: np.ndarray = f[:, : space.neutral].max(axis=1)
    return out


def intensity(space: EmotionSpace, source: str, fam: np.ndarray) -> np.ndarray:
    """0-100, calibrated per source: ramp(top family probability, floor, ceil) ** gamma."""
    c = space.mapping.sources[source].intensity
    x = np.clip((peak(space, fam) - c.floor) / (c.ceil - c.floor), 0.0, 1.0)
    out: np.ndarray = 100.0 * x**c.gamma
    return out


def confidence(fam: np.ndarray) -> np.ndarray:
    """How decided the reading is, 0-1: its largest share (neutral included), rescaled so a
    uniform vector is 0. A confident "neutral" is a confident reading too."""
    f = np.atleast_2d(fam)
    k = f.shape[1]
    out: np.ndarray = np.clip((f.max(axis=1) - 1.0 / k) / (1.0 - 1.0 / k), 0.0, 1.0)
    return out


def va_priors(space: EmotionSpace, fam: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Valence (-1..1) and arousal (0..1) as the probability-weighted family priors."""
    f = np.atleast_2d(fam)
    return f @ space.valence, f @ space.arousal


def model_arousal(a: np.ndarray) -> np.ndarray:
    """A model's arousal on -1..1 (HSEmotion, AffectNet's circumplex) → 0..1."""
    out: np.ndarray = np.clip((np.asarray(a, np.float64) + 1.0) / 2.0, 0.0, 1.0)
    return out


PROSODY_FEATURES = ("pitch_median_st", "pitch_range_st", "energy_db", "rate_wps")


def prosody_arousal(rows: Sequence[Mapping[str, Any]], groups: Sequence[str | None],
                    min_group: int = 5, gain: float = 1.2) -> list[float | None]:  # fmt: skip
    """Arousal from prosody, 0..1: the mean z-score of pitch level, pitch range, energy and rate
    against the speaker's own lines (the film's when a speaker has fewer than `min_group`),
    through a logistic. Loud, high, wide, fast = aroused. None where no feature is measured."""
    n = len(rows)
    feats = np.full((n, len(PROSODY_FEATURES)), np.nan)
    for i, r in enumerate(rows):
        for j, k in enumerate(PROSODY_FEATURES):
            v = r.get(k)
            if isinstance(v, int | float) and np.isfinite(v):
                feats[i, j] = float(v)
    keys = [g or "" for g in groups]
    counts: dict[str, int] = {}
    for k in keys:
        counts[k] = counts.get(k, 0) + 1

    def stats(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        x = feats[mask]
        with np.errstate(all="ignore"):
            mu = np.nanmean(x, axis=0) if len(x) else np.full(feats.shape[1], np.nan)
            sd = np.nanstd(x, axis=0) if len(x) else np.full(feats.shape[1], np.nan)
        return mu, np.where(sd > 1e-6, sd, np.nan)

    film = stats(np.ones(n, bool))
    per = {k: stats(np.asarray([x == k for x in keys])) for k, c in counts.items()
           if c >= min_group and k}  # fmt: skip
    out: list[float | None] = []
    for i in range(n):
        mu, sd = per.get(keys[i], film)
        with np.errstate(all="ignore"):
            z = (feats[i] - mu) / sd
        z = z[np.isfinite(z)]
        out.append(
            None if not len(z) else float(1.0 / (1.0 + np.exp(-gain * np.clip(z, -3, 3).mean())))
        )
    return out


# --------------------------------------------------------------------------------------------
# 3. nuances
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Context:
    """What the nuance rules may look at besides the reading itself."""

    music: Mapping[str, float] = field(default_factory=dict)  # BGM mood → probability
    events: frozenset[str] = frozenset()  # audio events overlapping


def rule_applies(rule: _Rule, fam: np.ndarray, valence: float, arousal: float,
                 ctx: Context, music_min: float) -> bool:  # fmt: skip
    if not (rule.arousal_min <= arousal <= rule.arousal_max):
        return False
    if not (rule.valence_min <= valence <= rule.valence_max):
        return False
    if any(fam[f] < p for f, p in rule.family_min):
        return False
    if rule.music_any and not any(ctx.music.get(m, 0.0) >= music_min for m in rule.music_any):
        return False
    return not (rule.events_any and not (rule.events_any & ctx.events))


def derive_nuances(
    space: EmotionSpace,
    fam: np.ndarray,
    hints: np.ndarray,
    valence: float,
    arousal: float,
    ctx: Context | None = None,
) -> tuple[np.ndarray, list[int]]:
    """Nuance shares [N] (summing to 1 within each family) and the rules that fired.

    evidence(n) = p(family) · (prior + Σ fired rule weights) + hint(n); a family with no
    evidence gets uniform shares."""
    ctx = ctx or Context()
    fam = np.asarray(fam, np.float64)
    pf = fam[space.nuance_family]
    boost = np.zeros(space.N)
    fired: list[int] = []
    for i, r in enumerate(space.rules):
        if rule_applies(r, fam, valence, arousal, ctx, space.mapping.music_min):
            boost[r.nuance] += r.weight
            fired.append(i)
    ev = pf * (space.mapping.nuance_prior + boost) + np.asarray(hints, np.float64)
    out = np.zeros(space.N)
    for f in range(len(space.families)):
        idx = np.flatnonzero(space.nuance_family == f)
        s = ev[idx].sum()
        out[idx] = ev[idx] / s if s > 1e-12 else 1.0 / len(idx)
    return out, fired


# --------------------------------------------------------------------------------------------
# 4. readings and fusion
# --------------------------------------------------------------------------------------------
@dataclass
class Reading:
    """One source's (or the fused) emotion at a moment, a line or a scene."""

    source: str
    fam: np.ndarray  # [K]
    hints: np.ndarray  # [N]
    intensity: float  # 0-100
    valence: float
    arousal: float
    confidence: float
    weight: float = 1.0  # the source's reliability weight in this fusion
    detail: dict[str, Any] = field(default_factory=dict)


def make_reading(space: EmotionSpace, source: str, fam: np.ndarray, hints: np.ndarray, *,
                 valence: float | None = None, arousal: float | None = None,
                 weight: float = 1.0, conf: float | None = None,
                 detail: dict[str, Any] | None = None) -> Reading:  # fmt: skip
    """A Reading from family + hint vectors, with the source's calibrated intensity and
    (unless given) prior valence / arousal."""
    v, a = va_priors(space, fam)
    return Reading(
        source=source, fam=np.asarray(fam, np.float64), hints=np.asarray(hints, np.float64),
        intensity=float(intensity(space, source, fam)[0]),
        valence=float(v[0] if valence is None else valence),
        arousal=float(a[0] if arousal is None else arousal),
        confidence=float(confidence(fam)[0] if conf is None else conf),
        weight=weight, detail=detail or {},
    )  # fmt: skip


@dataclass
class Fused:
    fam: np.ndarray
    hints: np.ndarray
    nuances: np.ndarray
    intensity: float
    valence: float
    arousal: float
    confidence: float
    shares: dict[str, float]  # source → share of the fused value
    readings: list[Reading]
    fired: list[int]


def fuse(
    space: EmotionSpace, readings: Sequence[Reading], ctx: Context | None = None
) -> Fused | None:
    """Late fusion: every source counts by weight x confidence (its *share*). Families, hints,
    intensity, valence and arousal are share-weighted means; nuances are derived from the
    fused vectors and the context. None when no source has any weight."""
    rs = [r for r in readings if r.weight * r.confidence > 0]
    if not rs:
        return None
    w = np.asarray([r.weight * r.confidence for r in rs])
    s = w / w.sum()
    fam = np.sum([si * r.fam for si, r in zip(s, rs, strict=True)], axis=0)
    hints = np.sum([si * r.hints for si, r in zip(s, rs, strict=True)], axis=0)
    val = float(np.dot(s, [r.valence for r in rs]))
    aro = float(np.dot(s, [r.arousal for r in rs]))
    inten = float(np.dot(s, [r.intensity for r in rs]))
    conf = float(np.dot(s, [r.confidence for r in rs]))
    nuances, fired = derive_nuances(space, fam, hints, val, aro, ctx)
    shares: dict[str, float] = {}
    for si, r in zip(s, rs, strict=True):
        shares[r.source] = shares.get(r.source, 0.0) + float(si)
    return Fused(fam, hints, nuances, inten, val, aro, conf, shares, list(rs), fired)


def top_family(space: EmotionSpace, fam: np.ndarray, *, expressed_only: bool = True) -> int:
    """The strongest emotion family (never neutral; boredom only for audience readings)."""
    f = np.asarray(fam, np.float64)[: space.neutral].copy()
    if expressed_only:
        f[~space.expressed[: space.neutral]] = -1.0
    return int(np.argmax(f))


def top_nuance(space: EmotionSpace, nuances: np.ndarray, family: int) -> int:
    idx = np.flatnonzero(space.nuance_family == family)
    return int(idx[np.argmax(nuances[idx])])


# --------------------------------------------------------------------------------------------
# 5. JSON views (stored on utterances / scenes, served by the API)
# --------------------------------------------------------------------------------------------
def _round_map(d: Mapping[str, float], nd: int = 3, min_v: float = 0.005) -> dict[str, float]:
    return {k: round(float(v), nd) for k, v in sorted(d.items(), key=lambda kv: -kv[1])
            if v >= min_v}  # fmt: skip


def families_dict(space: EmotionSpace, fam: np.ndarray, min_v: float = 0.005) -> dict[str, float]:
    return _round_map(dict(zip(space.family_ids(), np.asarray(fam).tolist(), strict=True)),
                      min_v=min_v)  # fmt: skip


def nuances_dict(space: EmotionSpace, nuances: np.ndarray, family: int) -> dict[str, float]:
    idx = np.flatnonzero(space.nuance_family == family)
    return _round_map({space.nuances[i]: nuances[i] for i in idx}, min_v=0.0)


def reading_view(space: EmotionSpace, r: Reading) -> dict[str, Any]:
    f = top_family(space, r.fam)
    return {
        "family": space.families[f],
        "intensity": round(r.intensity, 1),
        "neutral": round(float(r.fam[space.neutral]), 3),
        "confidence": round(r.confidence, 3),
        "valence": round(r.valence, 3),
        "arousal": round(r.arousal, 3),
        "families": families_dict(space, r.fam),
        **({"detail": r.detail} if r.detail else {}),
    }


SOURCE_LABELS = {"face": "Face", "voice": "Voice", "text": "Text", "music": "Music",
                 "events": "Sound events", "visual": "Visual"}  # fmt: skip


def fused_view(space: EmotionSpace, fu: Fused, n_families: int = 3) -> dict[str, Any]:
    """The explainable JSON of a fused value: top family / nuance, intensity, valence, arousal,
    families, nuances of the top families, each source's share + own reading, the rules that
    fired and a one-line rationale."""
    f = top_family(space, fu.fam)
    n = top_nuance(space, fu.nuances, f)
    order = [int(i) for i in np.argsort(-fu.fam[: space.neutral]) if fu.fam[i] > 0.01]
    order = [i for i in order if space.expressed[i]][:n_families] or [f]
    sources = {}
    for r in fu.readings:
        sources[r.source] = {
            "share": round(fu.shares.get(r.source, 0.0), 3),
            "weight": round(r.weight, 3),
            **reading_view(space, r),
        }
    parts = [f"{SOURCE_LABELS.get(k, k)} {v['share']:.0%} ({v['family']} {v['intensity']:.0f})"
             for k, v in sorted(sources.items(), key=lambda kv: -kv[1]["share"])]  # fmt: skip
    rules = [space.mapping.rules[i] for i in fu.fired if space.rules[i].family == f]
    why = "; ".join(parts) + (
        f" → {space.families[f]} / {space.nuances[n]} {fu.intensity:.0f}"
        f" (valence {fu.valence:+.2f}, arousal {fu.arousal:.2f})"
    )
    if rules:
        why += "; nuance rules: " + ", ".join(sorted({r.nuance for r in rules}))
    return {
        "family": space.families[f],
        "nuance": space.nuances[n],
        "intensity": round(fu.intensity, 1),
        "neutral": round(float(fu.fam[space.neutral]), 3),
        "confidence": round(fu.confidence, 3),
        "valence": round(fu.valence, 3),
        "arousal": round(fu.arousal, 3),
        "families": families_dict(space, fu.fam),
        "nuances": {space.families[i]: nuances_dict(space, fu.nuances, i) for i in order},
        "sources": sources,
        "rationale": why,
    }


# --------------------------------------------------------------------------------------------
# 6. faces in a frame, time series helpers
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FaceWeightParams:
    size_lo: float = 0.05  # face height as a share of the frame: weight ramps from here…
    size_hi: float = 0.35  # …to here
    size_floor: float = 0.2  # the smallest face still counts this much
    center_falloff: float = 0.6  # an edge face counts (1 - this) as much as a centred one
    speaking_boost: float = 1.0  # weight x (1 + boost · P(speaking))


def face_weights(height: np.ndarray, cx: np.ndarray, cy: np.ndarray,
                 speaking: np.ndarray, p: FaceWeightParams) -> np.ndarray:  # fmt: skip
    """Weight of each face in its frame's mix: size x centrality x speaking (PLAN §4.2).
    `height` is a share of the frame height, `cx, cy` the box centre in frame fractions,
    `speaking` P(speaking) (0 where not scored)."""
    h = np.asarray(height, np.float64)
    size = p.size_floor + (1 - p.size_floor) * np.clip((h - p.size_lo) / (p.size_hi - p.size_lo),
                                                       0, 1)  # fmt: skip
    d = np.hypot(np.asarray(cx) - 0.5, np.asarray(cy) - 0.5) / np.hypot(0.5, 0.5)
    central = 1.0 - p.center_falloff * np.clip(d, 0, 1)
    spk = 1.0 + p.speaking_boost * np.clip(np.nan_to_num(np.asarray(speaking, np.float64)), 0, 1)
    out: np.ndarray = size * central * spk
    return out


def group_mean(keys: np.ndarray, values: np.ndarray, weights: np.ndarray,
               n_groups: int) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """Weighted mean of `values` [n, d] per integer key in [0, n_groups) → (means [G, d],
    weight sums [G]); groups without rows are 0 with weight 0."""
    keys = np.asarray(keys, np.int64)
    w = np.asarray(weights, np.float64)
    v = np.asarray(values, np.float64).reshape(len(keys), -1)
    tot = np.bincount(keys, weights=w, minlength=n_groups)[:n_groups]
    out = np.zeros((n_groups, v.shape[1]))
    for j in range(v.shape[1]):
        out[:, j] = np.bincount(keys, weights=w * v[:, j], minlength=n_groups)[:n_groups]
    out = np.where(tot[:, None] > 0, out / np.where(tot > 0, tot, 1)[:, None], 0.0)
    return out, tot


def smooth(x: np.ndarray, w: np.ndarray, sigma_steps: float) -> tuple[np.ndarray, np.ndarray]:
    """Weight-aware Gaussian smoothing along axis 0: steps without evidence (w = 0) take their
    neighbours' values without dragging them towards zero. Returns (smoothed x, smoothed w)."""
    x = np.asarray(x, np.float64)
    w = np.asarray(w, np.float64)
    if sigma_steps <= 0 or len(w) < 3:
        return x, w
    r = int(np.ceil(3 * sigma_steps))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_steps) ** 2)
    k /= k.sum()

    def conv(a: np.ndarray) -> np.ndarray:
        pad = np.pad(a, (r, r), mode="constant")
        out: np.ndarray = np.convolve(pad, k, mode="valid")
        return out

    ws = conv(w)
    x2 = x.reshape(len(w), -1)
    out = np.empty_like(x2)
    for j in range(x2.shape[1]):
        num = conv(np.nan_to_num(x2[:, j]) * w)
        out[:, j] = np.where(ws > 1e-9, num / np.where(ws > 1e-9, ws, 1), np.nan)
    return out.reshape(x.shape), ws
