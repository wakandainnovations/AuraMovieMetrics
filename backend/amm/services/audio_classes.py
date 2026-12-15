"""Per-frame audio classes → smoothed segments (the `audio_segmentation` stage's core; pure numpy).

Classes (taxonomy/audio.yaml): speech, speech_over_music, singing, music, effects, silence.

Evidence per frame (at `frame_hz`, 10 Hz by default), each in [0, 1]:

* `ina_*`: inaSpeechSegmenter's label (speech / music / noise / noEnergy), rasterised;
* `tag_speech`, `tag_singing`, `tag_music`: PANNs AudioSet probabilities (max over a few classes);
* `vocal_act`, `music_act`, `mix_act`: stem activity from RMS level, `clip((dB - floor) / range)`;
  the vocals stem is also compared with the mix (`vocal_share`), so loud music with vocal bleed
  does not count as a voice.

Class scores combine them (weights in profiles.yaml, `audio_segmentation.fusion`):

    voice    = vocal gate · max(ina_speech, tag_speech / speech_norm)
    sing     = vocal gate · max(tag_singing / singing_norm,
                               w · ina_music · ramp(tag_music) · (1 - ramp(tag_speech)))
    musical  = music_act · max(ina_music, tag_music / music_norm)
    speech            = voice · (1 - musical) · (1 - sing)
    speech_over_music = voice · musical · (1 - sing)
    singing           = sing
    music             = musical · (1 - voice) · (1 - sing)
    effects           = mix_act · (1 - voice) · (1 - musical) · (1 - sing) · effects_gain
    silence           = (1 - mix_act) (+ ina noEnergy)

Scores are normalised into emission probabilities and decoded with a Viterbi pass whose
self-transition probability comes from `switch_cost` (a sticky HMM: the class changes only when the
evidence stays different for a while). Segments shorter than the class's `min_s` are then merged
into the neighbour that explains them best. Every segment keeps its mean evidence (rationale).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict

from amm.taxonomy.loader import AUDIO_CLASS_IDS

CLASSES: tuple[str, ...] = AUDIO_CLASS_IDS
CI = {c: i for i, c in enumerate(CLASSES)}
EVIDENCE = (
    "ina_speech",
    "ina_music",
    "ina_noise",
    "ina_noenergy",
    "tag_speech",
    "tag_singing",
    "tag_music",
    "vocal_act",
    "music_act",
    "mix_act",
    "vocal_share",
)


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FusionConfig(_M):
    # Level activity is relative to the film's own loud level (mixes differ by 20 dB+):
    # 0 at `ref - floor_below_ref_db` (never below floor_min_db), 1 at range_db above that.
    level_ref_percentile: float = 95.0  # of the mix's 100 ms RMS levels
    level_floor_below_ref_db: float = 40.0
    level_floor_min_db: float = -70.0
    level_range_db: float = 20.0
    vocal_share_db: float = -14.0  # vocals this far below the mix count as bleed
    speech_norm: float = 0.5  # tag prob that counts as full evidence
    singing_norm: float = 0.35
    music_norm: float = 0.5
    effects_gain: float = 0.8
    noenergy_weight: float = 0.5
    ina_active_weight: float = 0.7  # ina heard speech/music/noise here: quiet, not silent
    # ina calls sung voice "music" (spoken voice "speech"): ina music + a strong vocal stem is
    # singing evidence at this weight (the vocal gate keeps instrumental cues out)
    ina_music_singing_weight: float = 0.8
    # ...but only where the tagger hears music and not speech: ina calls shouting crowds and
    # fights "music" too. Ramps over raw AudioSet probabilities: music support rises lo→hi,
    # the speech veto falls lo→hi
    ina_singing_music_tag: tuple[float, float] = (0.1, 0.25)
    ina_singing_speech_veto: tuple[float, float] = (0.1, 0.25)


class SmoothingConfig(_M):
    switch_cost: float = 6.0  # -log transition probability for any class change
    floor: float = 0.02  # emission floor (no class is ever impossible)
    min_s: dict[str, float] = {}  # per class; others use default_min_s
    default_min_s: float = 0.5


@dataclass
class ClassSegment:
    label: str
    start_s: float
    end_s: float
    confidence: float
    evidence: dict[str, float] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "confidence": round(self.confidence, 3),
            "evidence": self.evidence,
            "scores": self.scores,
        }


def rasterize(
    segments: Sequence[tuple[str, float, float]], labels: Sequence[str], n: int, hz: float
) -> np.ndarray:
    """[n, len(labels)] one-hot (fractional at edges) from (label, start, end) segments."""
    out = np.zeros((n, len(labels)), np.float32)
    li = {lab: i for i, lab in enumerate(labels)}
    for lab, s, e in segments:
        j = li.get(lab)
        if j is None or e <= s:
            continue
        a, b = s * hz, e * hz
        i0, i1 = max(0, int(np.floor(a))), min(n, int(np.ceil(b)))
        for i in range(i0, i1):
            out[i, j] += max(0.0, min(b, i + 1) - max(a, i))
    return np.clip(out, 0, 1)


def level_floor(mix_db: np.ndarray, cfg: FusionConfig) -> float:
    """The level (dBFS) that counts as no activity for this film."""
    audible = mix_db[mix_db > -90]
    ref = float(np.percentile(audible, cfg.level_ref_percentile)) if audible.size else -20.0
    return max(cfg.level_floor_min_db, ref - cfg.level_floor_below_ref_db)


def activity(db: np.ndarray, floor_db: float, cfg: FusionConfig) -> np.ndarray:
    return np.asarray(np.clip((db - floor_db) / cfg.level_range_db, 0, 1), np.float32)


def evidence(
    n: int,
    hz: float,
    *,
    ina: Sequence[tuple[str, float, float]] | None,
    tag_speech: np.ndarray,
    tag_singing: np.ndarray,
    tag_music: np.ndarray,
    vocals_db: np.ndarray,
    music_db: np.ndarray,
    mix_db: np.ndarray,
    cfg: FusionConfig,
) -> dict[str, np.ndarray]:
    def fit(x: np.ndarray, fill: float = 0.0) -> np.ndarray:
        x = np.asarray(x, np.float32)[:n]
        return np.pad(x, (0, n - len(x)), constant_values=fill) if len(x) < n else x

    ev: dict[str, np.ndarray] = {}
    if ina is not None:
        r = rasterize(ina, ("speech", "music", "noise", "noEnergy"), n, hz)
        ev["ina_speech"], ev["ina_music"], ev["ina_noise"], ev["ina_noenergy"] = r.T
    else:
        for k in ("ina_speech", "ina_music", "ina_noise", "ina_noenergy"):
            ev[k] = np.zeros(n, np.float32)
    ev["tag_speech"], ev["tag_singing"], ev["tag_music"] = (
        fit(tag_speech),
        fit(tag_singing),
        fit(tag_music),
    )
    vdb, mdb, xdb = fit(vocals_db, -100), fit(music_db, -100), fit(mix_db, -100)
    floor = level_floor(xdb, cfg)
    ev["vocal_act"], ev["music_act"], ev["mix_act"] = (
        activity(vdb, floor, cfg),
        activity(mdb, floor, cfg),
        activity(xdb, floor, cfg),
    )
    ev["vocal_share"] = np.clip((vdb - xdb - cfg.vocal_share_db) / 8.0, 0, 1).astype(np.float32)
    return ev


def _ramp(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return np.asarray(np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1))


def class_scores(ev: dict[str, np.ndarray], cfg: FusionConfig, have_ina: bool) -> np.ndarray:
    """[n, 6] unnormalised class scores in CLASSES order."""
    gate = np.sqrt(ev["vocal_act"]) * ev["vocal_share"]  # quiet but clear voices still count
    tag_voice = np.clip(ev["tag_speech"] / cfg.speech_norm, 0, 1)
    voice = gate * (np.maximum(ev["ina_speech"], tag_voice) if have_ina else tag_voice)
    sing_tag = np.clip(ev["tag_singing"] / cfg.singing_norm, 0, 1)
    if have_ina:
        support = _ramp(ev["tag_music"], *cfg.ina_singing_music_tag) * (
            1 - _ramp(ev["tag_speech"], *cfg.ina_singing_speech_veto)
        )
        sing_tag = np.maximum(sing_tag, cfg.ina_music_singing_weight * ev["ina_music"] * support)
    sing = gate * sing_tag
    tag_mus = np.clip(ev["tag_music"] / cfg.music_norm, 0, 1)
    musical = ev["music_act"] * (np.maximum(ev["ina_music"], tag_mus) if have_ina else tag_mus)
    nv, nm, ns = 1 - voice, 1 - musical, 1 - sing
    s = np.zeros((len(voice), len(CLASSES)), np.float32)
    s[:, CI["speech"]] = voice * nm * ns
    s[:, CI["speech_over_music"]] = voice * musical * ns
    s[:, CI["singing"]] = sing
    s[:, CI["music"]] = musical * nv * ns
    s[:, CI["effects"]] = ev["mix_act"] * nv * nm * ns * cfg.effects_gain
    quiet = 1 - ev["mix_act"]
    heard = np.clip(ev["ina_speech"] + ev["ina_music"] + ev["ina_noise"], 0, 1)
    s[:, CI["silence"]] = np.clip(
        quiet * (1 - cfg.ina_active_weight * heard)
        + cfg.noenergy_weight * ev["ina_noenergy"] * quiet,
        0,
        1,
    )
    return s


def viterbi(emissions: np.ndarray, switch_cost: float) -> np.ndarray:
    """Most likely class path; `emissions` [n, k] probabilities (rows sum to 1); every change of
    class costs `switch_cost` in log space."""
    n, k = emissions.shape
    if n == 0:
        return np.zeros(0, np.int64)
    logp = np.log(np.maximum(emissions, 1e-12))
    back = np.zeros((n, k), np.int32)
    score = logp[0].copy()
    for t in range(1, n):
        best = int(np.argmax(score))
        stay = score
        switch = score[best] - switch_cost
        use_switch = switch > stay
        back[t] = np.where(use_switch, best, np.arange(k))
        score = np.where(use_switch, switch, stay) + logp[t]
    path = np.zeros(n, np.int64)
    path[-1] = int(np.argmax(score))
    for t in range(n - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    return path


def runs(path: np.ndarray) -> list[tuple[int, int, int]]:
    """(class, start frame, end frame) runs."""
    if not len(path):
        return []
    edges = np.flatnonzero(np.diff(path)) + 1
    starts = np.r_[0, edges]
    ends = np.r_[edges, len(path)]
    return [(int(path[a]), int(a), int(b)) for a, b in zip(starts, ends, strict=True)]


def enforce_min_durations(
    path: np.ndarray, post: np.ndarray, hz: float, cfg: SmoothingConfig
) -> np.ndarray:
    """Merge runs shorter than their class's min duration into the neighbour whose class has the
    higher mean posterior over the run (shortest runs first, until none is left). Each pass merges
    every short run whose neighbours are untouched in that pass, so long films need few passes."""
    path = path.copy()
    for _ in range(1000):
        rs = runs(path)
        if len(rs) < 2:
            break
        short = sorted(
            (b - a, i)
            for i, (c, a, b) in enumerate(rs)
            if (b - a) / hz < cfg.min_s.get(CLASSES[c], cfg.default_min_s)
        )
        if not short:
            break
        touched: set[int] = set()
        for _, i in short:
            if touched & {i - 1, i, i + 1}:
                continue
            _, a, b = rs[i]
            cands = [rs[j][0] for j in (i - 1, i + 1) if 0 <= j < len(rs)]
            path[a:b] = max(cands, key=lambda k: float(post[a:b, k].mean()))
            touched |= {i - 1, i, i + 1}
    return path


def decode(scores: np.ndarray, cfg: SmoothingConfig, hz: float) -> tuple[np.ndarray, np.ndarray]:
    """(class path, posterior-like normalised emissions)."""
    em = np.maximum(scores, 0) + cfg.floor
    em = em / em.sum(axis=1, keepdims=True)
    path = viterbi(em, cfg.switch_cost)
    return enforce_min_durations(path, em, hz, cfg), em


def to_segments(
    path: np.ndarray, em: np.ndarray, ev: dict[str, np.ndarray], hz: float, duration: float
) -> list[ClassSegment]:
    out = []
    for c, a, b in runs(path):
        out.append(
            ClassSegment(
                CLASSES[c],
                a / hz,
                min(duration, b / hz),
                float(em[a:b, c].mean()),
                {k: round(float(v[a:b].mean()), 3) for k, v in ev.items()},
                {k: round(float(em[a:b, i].mean()), 3) for i, k in enumerate(CLASSES)},
            )
        )
    if out:
        out[-1].end_s = max(out[-1].end_s, duration)
    return out


def song_regions(
    segments: Sequence[ClassSegment],
    merge_gap_s: float,
    min_s: float,
    pad_s: float,
    music_gap_s: float = 0.0,
) -> list[tuple[float, float]]:
    """Long singing stretches (songs), from singing segments joined across gaps. A gap up to
    `merge_gap_s` always joins; one up to `music_gap_s` joins when nothing in it is speech,
    effects or silence, i.e. an instrumental break inside the song. P15 does real song
    detection; these regions only decide what the `dialogue` stem leaves out."""
    sung = [(s.start_s, s.end_s) for s in segments if s.label == "singing"]

    def instrumental(a: float, b: float) -> bool:
        return all(
            s.label in ("music", "singing") for s in segments if s.end_s > a and s.start_s < b
        )

    merged: list[list[float]] = []
    for a, b in sung:
        gap = a - merged[-1][1] if merged else math.inf
        if gap <= merge_gap_s or (gap <= music_gap_s and instrumental(merged[-1][1], a)):
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(max(0.0, a - pad_s), b + pad_s) for a, b in merged if b - a >= min_s]


def region_gain(
    regions: Sequence[tuple[float, float]], start: int, n: int, sr: int, ramp_s: float
) -> np.ndarray:
    """Per-sample gain for samples [start, start+n): 0 inside regions, 1 outside, linear ramps."""
    g = np.ones(n, np.float32)
    ramp = max(1, round(ramp_s * sr))
    t = np.arange(start, start + n)
    for a, b in regions:
        sa, sb = round(a * sr), round(b * sr)
        if sb + ramp < start or sa - ramp > start + n:
            continue
        down = np.clip((sa - t) / ramp, 0, 1)
        up = np.clip((t - sb) / ramp, 0, 1)
        g = np.minimum(g, np.maximum(down, up).astype(np.float32))
    return g
