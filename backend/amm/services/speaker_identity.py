"""Who said what: diarization clusters (S1…SN) → people, from active-speaker evidence.

**Evidence.** For every dialogue line and every face track on screen during it, the track's mean
P(speaking) `m` over the line's frames (active_speaker). Tracks map to character keys
(`person:<id>` or `cluster:<id>`, the same keys as the characters stage). For a cluster S and a
key K, summed over S's lines:

* `speak_s` = Σ m · seen_s (K's face seen speaking while S talks), `silent_s` = Σ (1 - m) · seen_s
* `rate` = speak_s / (speak_s + silent_s): when K is on screen during S's lines, how much K talks
* `share` = speak_s / talk_s(S): how much of S's talk is covered by K seen speaking
* `score` = √(rate · share)

**Assignment.**

1. Hungarian (one cluster per person) on the score matrix; a pair is kept if speak_s ≥
   `min_speak_s`, rate ≥ `min_rate` and score ≥ `min_score`.
2. Diarization over-splits voices, so a left-over cluster may join a person already assigned
   when its own visual score passes `extra_score` **and** its voice is close to that person's
   assigned lines (cosine ≥ `voice_merge_sim`).
3. Off-screen voices (voice-over, narration, a voice on the phone): a cluster without enough
   visual evidence takes the person whose assigned lines its voice matches (centroid cosine ≥
   `voice_sim` with margin `voice_margin`), source `voice`. Only voices named on solid visual
   evidence (confidence ≥ `voice_anchor_conf`) are matched against, so one weak guess does not
   spread to a whole other cluster.
4. Everything else is **unresolved** ("Unknown voice S7"); `offscreen` marks clusters whose
   lines rarely have any face on screen (narration).

**Lines.** A line inherits its cluster's person unless the picture clearly disagrees: another
face is seen speaking (m ≥ `line_p`, covering ≥ `line_coverage` of the line, ahead of the
runner-up by `line_margin`) while the cluster's person is not (m < `line_other_max`). The short
interjections the voice clustering gets wrong are fixed this way.

**Edits** (annotations `speaker`): reassign a line or its whole cluster to a character, a cast
member, a new name, or nobody. Anchored by the line's time, so they survive a re-diarization.
Applied last, later edits win.

**Per person:** dialogue time, lines, words, words per minute, the longest monologue (consecutive
lines of one person, gaps ≤ `monologue_gap_s`, nobody else in between).
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.services.active_speaker import TrackScores, window_mean

SPEAKERS_JSON = "speaker/speakers.json"
SPEAKER_PLAN = "speaker/identity_plan.json"
VOICES_NPZ = "speaker/voices.npz"
FPS = 25.0


@dataclass(frozen=True)
class SpeakerParams:
    min_line_frames: int = 3
    min_speak_s: float = 1.5
    min_rate: float = 0.5
    min_score: float = 0.25
    full_score: float = 0.7
    extra_score: float = 0.4
    voice_merge_sim: float = 0.5
    voice_sim: float = 0.55
    voice_margin: float = 0.05
    voice_anchor_conf: float = 0.7
    min_voice_lines: int = 2
    line_p: float = 0.8
    line_coverage: float = 0.5
    line_margin: float = 0.3
    line_other_max: float = 0.3
    offscreen_coverage: float = 0.3
    monologue_gap_s: float = 2.0
    min_character_s: float = 5.0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SpeakerParams:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Candidate:
    key: str
    label: str
    character: str | None
    person_id: int | None
    actor: str | None = None


@dataclass
class Line:
    id: int
    idx: int
    start: float
    end: float
    cluster: str | None
    words: int
    # evidence: key → (mean p, seen frames)
    seen: dict[str, tuple[float, int]] = field(default_factory=dict)
    coverage: float = 0.0  # share of the line with any face on screen
    key: str | None = None
    confidence: float | None = None
    source: str = "none"  # visual | voice | line | manual | none
    rationale: str = ""

    @property
    def dur(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class ClusterResult:
    id: str
    talk_s: float
    lines: int
    key: str | None = None
    confidence: float | None = None
    source: str = "none"
    rationale: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)
    voice: dict[str, Any] = field(default_factory=dict)
    coverage: float = 0.0
    offscreen: bool = False


@dataclass
class EditOutcome:
    id: int
    scope: str
    applied: bool
    cluster: str | None = None
    lines: int = 0
    reason: str | None = None


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "speaker"


def ramp(x: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 1.0 if x >= hi else 0.0
    return min(1.0, max(0.0, (x - lo) / (hi - lo)))


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


# --------------------------------------------------------------------------------------------
# evidence
# --------------------------------------------------------------------------------------------
def gather_evidence(
    lines: list[Line],
    track_key: dict[int, str],
    scores: dict[int, TrackScores],
    p: SpeakerParams,
) -> None:
    """Fill `line.seen` (best track per key) and `line.coverage`."""
    spans = sorted(((float(ts.t[0]), float(ts.t[-1]) + 1 / FPS, tid)
                    for tid, ts in scores.items() if len(ts.t)))  # fmt: skip
    starts = [a for a, _, _ in spans]
    import bisect

    longest = max((b - a for a, b, _ in spans), default=0.0)
    for ln in lines:
        lo = bisect.bisect_left(starts, ln.start - longest)
        frames_any = 0
        for a, b, tid in spans[lo:]:
            if a >= ln.end:
                break
            if b <= ln.start:
                continue
            m, n = window_mean(scores[tid], ln.start, ln.end)
            if n < p.min_line_frames:
                continue
            frames_any = max(frames_any, n)
            key = track_key.get(tid)
            if key is None:
                continue
            old = ln.seen.get(key)
            if old is None or m > old[0]:
                ln.seen[key] = (m, n)
        ln.coverage = min(1.0, frames_any / max(ln.dur * FPS, 1.0))


def cluster_matrix(
    lines: list[Line],
) -> tuple[dict[str, float], dict[str, dict[str, list[float]]], dict[str, float]]:
    """talk_s per cluster; [cluster][key] = [speak_s, silent_s]; seen-coverage per cluster."""
    talk: dict[str, float] = defaultdict(float)
    cov: dict[str, float] = defaultdict(float)
    mat: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for ln in lines:
        if ln.cluster is None:
            continue
        talk[ln.cluster] += ln.dur
        cov[ln.cluster] += ln.coverage * ln.dur
        for key, (m, n) in ln.seen.items():
            seen_s = n / FPS
            mat[ln.cluster][key][0] += m * seen_s
            mat[ln.cluster][key][1] += (1 - m) * seen_s
    return dict(talk), mat, {c: cov[c] / max(talk[c], 1e-6) for c in talk}


def pair_stats(speak: float, silent: float, talk: float) -> dict[str, float]:
    rate = speak / max(speak + silent, 1e-6)
    share = min(1.0, speak / max(talk, 1e-6))
    return {"speak_s": speak, "silent_s": silent, "rate": rate, "share": share,
            "score": math.sqrt(rate * share)}  # fmt: skip


# --------------------------------------------------------------------------------------------
# voices
# --------------------------------------------------------------------------------------------
def voice_centroids(
    lines: list[Line], voices: np.ndarray | None, group: dict[int, str]
) -> dict[str, np.ndarray]:
    """Duration-weighted unit centroid of the voice embeddings of lines grouped by `group`
    (line position → group key)."""
    if voices is None or not len(voices):
        return {}
    acc: dict[str, np.ndarray] = {}
    for i, g in group.items():
        v = voices[i]
        if not np.any(v):
            continue
        w = min(lines[i].dur, 10.0)
        acc[g] = acc.get(g, np.zeros_like(v)) + w * _unit(v)
    return {g: _unit(v) for g, v in acc.items()}


# --------------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------------
def identify_speakers(
    lines: list[Line],
    candidates: dict[str, Candidate],
    track_key: dict[int, str],
    scores: dict[int, TrackScores],
    voices: np.ndarray | None,
    edits: list[tuple[int, dict[str, Any]]],
    people: dict[int, str],
    p: SpeakerParams,
) -> tuple[list[ClusterResult], list[EditOutcome], dict[str, Candidate]]:
    """Fills each line's key/confidence/source/rationale. Returns the clusters, the edit outcomes
    and the candidates (edits can add new names)."""
    from scipy.optimize import linear_sum_assignment

    cands = dict(candidates)
    gather_evidence(lines, track_key, scores, p)
    talk, mat, cov = cluster_matrix(lines)
    clusters = {c: ClusterResult(c, talk[c], sum(1 for ln in lines if ln.cluster == c),
                                 coverage=round(cov.get(c, 0.0), 3))
                for c in sorted(talk, key=lambda c: -talk[c])}  # fmt: skip
    stats: dict[str, dict[str, dict[str, float]]] = {
        c: {k: pair_stats(v[0], v[1], talk[c]) for k, v in mat.get(c, {}).items() if k in cands}
        for c in clusters
    }
    for c, res in clusters.items():
        top = sorted(stats[c].items(), key=lambda kv: -kv[1]["score"])[:4]
        res.candidates = [{"key": k, "label": cands[k].label, **{x: round(y, 3)
                           for x, y in s.items()}} for k, s in top]  # fmt: skip

    def ok(s: dict[str, float], score_min: float) -> bool:
        return (s["speak_s"] >= p.min_speak_s and s["rate"] >= p.min_rate
                and s["score"] >= score_min)  # fmt: skip

    def conf(c: str, k: str) -> float:
        s = stats[c][k]["score"]
        others = [v["score"] for kk, v in stats[c].items() if kk != k]
        margin = s - max(others, default=0.0)
        return round(0.5 + 0.5 * ramp(s, p.min_score, p.full_score) * ramp(margin, 0.0, 0.3), 3)

    # 1. Hungarian, one cluster per person
    cl = list(clusters)
    keys = sorted({k for c in cl for k in stats[c]})
    if cl and keys:
        m = np.zeros((len(cl), len(keys)))
        for i, c in enumerate(cl):
            for j, k in enumerate(keys):
                s = stats[c].get(k)
                m[i, j] = s["score"] if s and ok(s, p.min_score) else 0.0
        rows, cols = linear_sum_assignment(-m)
        for i, j in zip(rows, cols, strict=True):
            if m[i, j] <= 0:
                continue
            c, k = cl[i], keys[j]
            s = stats[c][k]
            res = clusters[c]
            res.key, res.source, res.confidence = k, "visual", conf(c, k)
            res.rationale = (f"{cands[k].label} is seen speaking during {s['share']:.0%} of "
                             f"{c}'s talk ({s['speak_s']:.1f} s) and talks {s['rate']:.0%} of "
                             f"the time they are on screen while {c} speaks")  # fmt: skip

    line_pos = {id(ln): i for i, ln in enumerate(lines)}

    def by_key() -> dict[int, str]:
        return {line_pos[id(ln)]: clusters[ln.cluster].key  # type: ignore[misc]
                for ln in lines if ln.cluster and clusters[ln.cluster].key}  # fmt: skip

    def by_cluster() -> dict[int, str]:
        return {line_pos[id(ln)]: ln.cluster for ln in lines if ln.cluster}

    # 2. extra clusters of an assigned person: visual + voice agree
    key_c = voice_centroids(lines, voices, by_key())
    clu_c = voice_centroids(lines, voices, by_cluster())
    for c, res in clusters.items():
        if res.key is not None:
            continue
        good = [(k, s) for k, s in stats[c].items() if ok(s, p.extra_score)]
        if not good:
            continue
        k, s = max(good, key=lambda kv: kv[1]["score"])
        sim = float(clu_c[c] @ key_c[k]) if c in clu_c and k in key_c else None
        if key_c and sim is not None and sim < p.voice_merge_sim:
            res.voice = {"key": k, "sim": round(sim, 3), "rejected": "voice differs"}
            continue
        res.key, res.source = k, "visual"
        res.confidence = round(conf(c, k) * (0.9 if sim is None else 1.0), 3)
        res.rationale = (f"{cands[k].label} is seen speaking during {s['share']:.0%} of {c}'s "
                         f"talk ({s['speak_s']:.1f} s)"
                         + (f"; voice matches their other lines ({sim:.2f})" if sim is not None
                            else "") + "; a second voice cluster for the same person")  # fmt: skip

    # 3. off-screen voices: nearest named voice, among the confidently named ones
    anchors = {c for c, r in clusters.items()
               if r.key is not None and (r.confidence or 0) >= p.voice_anchor_conf}  # fmt: skip
    key_c = voice_centroids(lines, voices, {i: k for i, k in by_key().items()
                                            if lines[i].cluster in anchors})  # fmt: skip
    for c, res in clusters.items():
        if (res.key is not None or c not in clu_c or res.lines < p.min_voice_lines or not key_c
                or res.voice.get("rejected")):  # fmt: skip
            continue
        sims = sorted(((float(clu_c[c] @ v), k) for k, v in key_c.items()), reverse=True)
        best, k = sims[0]
        second = sims[1][0] if len(sims) > 1 else -1.0
        res.voice = {"key": k, "sim": round(best, 3), "second": round(second, 3)}
        if best >= p.voice_sim and best - second >= p.voice_margin:
            res.key, res.source = k, "voice"
            res.confidence = round(0.4 + 0.4 * ramp(best, p.voice_sim, p.voice_sim + 0.2), 3)
            res.rationale = (f"Mostly off screen; the voice matches {cands[k].label}'s lines "
                             f"(cosine {best:.2f}, next {second:.2f})")  # fmt: skip
    for res in clusters.values():
        if res.key is None:
            res.offscreen = res.coverage < p.offscreen_coverage
            rej = res.voice.get("key") if res.voice.get("rejected") else None
            res.rationale = (
                ("Voice-over / off screen: faces are on screen for only "
                 f"{res.coverage:.0%} of its lines" if res.offscreen
                 else f"{cands[rej].label} is seen speaking, but the voice differs from their "
                 "other lines" if rej in cands
                 else "No face is clearly seen speaking its lines")
                + (f"; nearest voice {cands[res.voice['key']].label} ({res.voice['sim']:.2f})"
                   if res.voice.get("key") in cands and not rej else "")
            )  # fmt: skip

    # 4. lines
    for ln in lines:
        cr = clusters.get(ln.cluster) if ln.cluster else None
        if cr is not None and cr.key is not None:
            ln.key, ln.confidence, ln.source = cr.key, cr.confidence, cr.source
            ln.rationale = f"{ln.cluster} → {cands[cr.key].label}"
        vis: list[tuple[float, int, str]] = sorted(
            ((float(mm), int(nn), kk) for kk, (mm, nn) in ln.seen.items()), reverse=True
        )
        if not vis:
            continue
        mp, n, k = vis[0]
        cover = n / max(ln.dur * FPS, 1.0)
        runner = vis[1][0] if len(vis) > 1 else 0.0
        own = ln.seen.get(ln.key)[0] if ln.key and ln.key in ln.seen else 0.0  # type: ignore[index]
        if k == ln.key:
            ln.confidence = round(max(ln.confidence or 0.0, min(0.99, mp)), 3)
            ln.rationale += f"; seen speaking ({mp:.2f})"
        elif (mp >= p.line_p and cover >= p.line_coverage and mp - runner >= p.line_margin
              and own < p.line_other_max):  # fmt: skip
            was = cands[ln.key].label if ln.key else "unresolved"
            ln.key, ln.source = k, "line"
            ln.confidence = round(min(0.95, mp) * ramp(cover, 0.3, 0.8) * 0.5 + 0.45, 3)
            ln.rationale = (f"{cands[k].label} is seen speaking this line ({mp:.2f}, "
                            f"{cover:.0%} of it) while {ln.cluster or 'its voice'} is "
                            f"{was}")  # fmt: skip

    # 5. edits
    outcomes = apply_edits(lines, clusters, cands, edits, people)
    return list(clusters.values()), outcomes, cands


def edit_key(v: dict[str, Any], cands: dict[str, Candidate], people: dict[int, str]) -> str | None:
    """The key an edit assigns (adds a candidate for a cast member or a new name)."""
    if v.get("key"):
        return str(v["key"]) if str(v["key"]) in cands else None
    if v.get("person_id") is not None:
        pid = int(v["person_id"])
        key = f"person:{pid}"
        if key not in cands:
            name = people.get(pid, f"Person {pid}")
            cands[key] = Candidate(key, name, None, pid, name)
        return key
    if v.get("name"):
        name = str(v["name"]).strip()
        key = f"name:{slug(name)}"
        if key not in cands:
            cands[key] = Candidate(key, name, name, None)
        return key
    return None


def apply_edits(
    lines: list[Line],
    clusters: dict[str, ClusterResult],
    cands: dict[str, Candidate],
    edits: list[tuple[int, dict[str, Any]]],
    people: dict[int, str],
) -> list[EditOutcome]:
    out: list[EditOutcome] = []
    starts = np.asarray([ln.start for ln in lines])
    for eid, v in edits:
        scope = str(v.get("scope") or "cluster")
        a, b = float(v.get("start_s", -1)), float(v.get("end_s", -1))
        # anchor: the line overlapping the edited line's time the most
        best, best_o = None, 0.0
        lo = int(np.searchsorted(starts, a - 60.0))
        for ln in lines[lo:]:
            if ln.start > b:
                break
            o = min(ln.end, b) - max(ln.start, a)
            if o > best_o:
                best, best_o = ln, o
        if best is None:
            out.append(EditOutcome(eid, scope, False, reason="the line no longer exists"))
            continue
        unresolve = bool(v.get("unresolved"))
        key = None if unresolve else edit_key(v, cands, people)
        if key is None and not unresolve:
            out.append(EditOutcome(eid, scope, False, reason="unknown character"))
            continue
        label = cands[key].label if key else "nobody (unresolved)"
        targets = ([ln for ln in lines if ln.cluster == best.cluster] if scope == "cluster"
                   and best.cluster else [best])  # fmt: skip
        for ln in targets:
            ln.key, ln.source = key, "manual"
            ln.confidence = 1.0 if key else None
            ln.rationale = (f"Set by hand to {label}" + (f" for all of {best.cluster}"
                            if scope == "cluster" else " for this line"))  # fmt: skip
        if scope == "cluster" and best.cluster in clusters:
            res = clusters[best.cluster]
            res.key, res.source, res.confidence = key, "manual", 1.0 if key else None
            res.rationale = f"Set by hand to {label}"
            res.offscreen = False if key else res.offscreen
        out.append(EditOutcome(eid, scope, True, best.cluster, len(targets)))
    return out


# --------------------------------------------------------------------------------------------
# per-person metrics
# --------------------------------------------------------------------------------------------
def person_metrics(lines: list[Line], gap_s: float) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for ln in lines:
        if ln.key is None:
            continue
        d = out.setdefault(ln.key, {"dialogue_s": 0.0, "lines": 0, "words": 0,
                                    "clusters": set(), "first_s": ln.start})  # fmt: skip
        d["dialogue_s"] += ln.dur
        d["lines"] += 1
        d["words"] += ln.words
        if ln.cluster:
            d["clusters"].add(ln.cluster)
    # longest monologue: consecutive lines of one key, nobody else in between, gaps ≤ gap_s
    ordered = sorted((ln for ln in lines if ln.key), key=lambda ln: ln.start)
    i = 0
    while i < len(ordered):
        j = i
        while (j + 1 < len(ordered) and ordered[j + 1].key == ordered[i].key
               and ordered[j + 1].start - ordered[j].end <= gap_s):  # fmt: skip
            j += 1
        k = ordered[i].key
        run = {"start_s": round(ordered[i].start, 2), "end_s": round(ordered[j].end, 2),
               "duration_s": round(ordered[j].end - ordered[i].start, 2),
               "talk_s": round(sum(x.dur for x in ordered[i : j + 1]), 2),
               "lines": j - i + 1}  # fmt: skip
        assert k is not None
        best = out[k].get("longest_monologue")
        if best is None or run["duration_s"] > best["duration_s"]:
            out[k]["longest_monologue"] = run
        i = j + 1
    for d in out.values():
        d["clusters"] = sorted(d["clusters"])
        d["dialogue_s"] = round(d["dialogue_s"], 2)
        d["wpm"] = round(d["words"] / (d["dialogue_s"] / 60), 1) if d["dialogue_s"] > 0 else 0.0
    return out


def word_count(words: Any, text: str | None) -> int:
    if isinstance(words, list) and words:
        return len(words)
    return len((text or "").split())
