"""Who each face cluster is: cast matching, human edits, character names.

Everything here is numpy over saved files plus DB rows, with no models. The `identity` stage
builds the reference embeddings (TMDB profile photos through InsightFace) and saves them; this
module turns them into identities. The API re-derives through it after each human edit in
milliseconds, the way scene edits replay `scenes/plan.json`.

1. **Edits** (annotations `target_type = face_cluster`) replay over the auto clusters in order:
   `merge`, `split` (move tracks to a new or existing cluster), `discard` (not a person: a
   poster, a false detection), `assign` (a person, or `null` = nobody in the cast) and `rename`
   (character name). Clusters are found by their *anchor tracks* (the tracks the cluster had when
   the edit was made, majority vote), so an edit survives a `face_clusters` re-run that
   renumbers the clusters. An edit that no longer finds its cluster reports `stale`.
2. **Scores**: a cluster's best `top_tracks` tracks against each person's reference photos.
   For each track take the best photo, then score = the mean of the `top_m` best tracks.
3. **Assignment**: greedy by score. A cluster takes a person when score ≥ `accept_sim` and it beats
   the next person by `margin` (or score ≥ `strong_sim`). Several clusters may be one person (looks
   the re-merge missed) only if they never share a frame.
4. **Names**: matched people take their TMDB/credits character. **Transcript mentions**: a cast
   character name (or nickname) said while a cluster is on screen, far more often than that
   cluster's screen share would predict, names the cluster. If that character's actor matched no
   cluster, the cluster also gets the actor (source `mention`). Remaining clusters with
   ≥ `min_unknown_s` on screen are "Unknown #n" by screen time; smaller ones are extras. An
   unnamed cluster whose faces average below `min_cluster_quality` (screen-weighted) is an extra
   too ("Low-quality faces"): blur, crowds and false detections (a dog, a sign, a logo) collapse
   together in embedding space, so a cluster of them can have real screen time but no person.

Every cluster keeps its inputs (scores, candidates, mention counts) and a one-line rationale.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from amm.services.names import fold, phonetic_key

IDENTITY_JSON = "faces/identity.json"
IDENTITY_PLAN = "faces/identity_plan.json"
REFERENCES_NPZ = "faces/references.npz"
CLUSTERS_JSON = "faces/clusters.json"
TRACKS_NPZ = "faces/tracks.npz"

EDIT_TARGET = "face_cluster"
EDIT_FIELD = "identity"
OPS = ("merge", "split", "discard", "assign", "rename")


@dataclass(frozen=True)
class NameParams:
    pad_s: float = 1.0  # a mention counts a cluster on screen within ±pad of the line
    min_mentions: int = 3  # co-occurrences needed…
    min_share: float = 0.4  # …this share of the name's mentions…
    min_lift: float = 2.0  # …and this many times the cluster's chance level (its screen share)
    prefix_min_len: int = 4  # a name key this long also matches inflected words ("Veeravukku")
    mention_confidence: float = 0.55  # an actor found only through mentions: at most this


@dataclass(frozen=True)
class IdentityParams:
    top_tracks: int = 10
    top_m: int = 5
    accept_sim: float = 0.3
    strong_sim: float = 0.45
    margin: float = 0.05
    min_unknown_s: float = 5.0
    min_cluster_quality: float = 0.08
    full_confidence_sim: float = 0.6  # confidence ramps 0.5 → 1 from accept_sim to this
    recover_sim: float = 0.4  # unclustered track → matched person (0 disables)
    recover_margin: float = 0.1
    names: NameParams = field(default_factory=NameParams)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> IdentityParams:
        d = dict(d)
        names = NameParams(**(d.pop("names", None) or {}))
        keep = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**keep, names=names)


@dataclass
class CastMember:
    person_id: int
    name: str
    character: str | None
    billing_order: int | None
    gender: int | None
    profile_file: str | None = None


@dataclass
class EditOutcome:
    id: int
    op: str
    applied: bool
    reason: str | None = None
    cluster: int | None = None


@dataclass
class ClusterIdentity:
    id: int
    tracks: list[int]  # track ids
    screen_s: float
    first_s: float
    person_id: int | None = None
    character: str | None = None
    label: str = ""
    source: str = "auto"  # auto | manual | mention | none
    name_source: str | None = None  # credits | mention | manual
    confidence: float | None = None
    score: float | None = None
    candidates: list[dict[str, Any]] = field(default_factory=list)
    mentions: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""
    discarded: bool = False
    extra: bool = False  # unnamed and tiny or low-quality: counted, not a character
    quality: float | None = None  # screen-weighted mean track quality
    recovered: list[int] = field(default_factory=list)  # unclustered tracks attached by similarity

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tracks": self.tracks,
            "n": len(self.tracks),
            "screen_s": round(self.screen_s, 2),
            "first_s": round(self.first_s, 2),
            "person_id": self.person_id,
            "character": self.character,
            "label": self.label,
            "source": self.source,
            "name_source": self.name_source,
            "confidence": None if self.confidence is None else round(self.confidence, 3),
            "score": None if self.score is None else round(self.score, 4),
            "candidates": self.candidates,
            "mentions": self.mentions,
            "rationale": self.rationale,
            "discarded": self.discarded,
            "extra": self.extra,
            "quality": None if self.quality is None else round(self.quality, 3),
            "recovered": self.recovered,
        }


@dataclass
class TrackData:
    """`faces/tracks.npz` plus the auto cluster labels, indexed by track position."""

    track_id: np.ndarray
    embedding: np.ndarray
    has_emb: np.ndarray
    quality: np.ndarray
    start_s: np.ndarray
    end_s: np.ndarray
    labels: np.ndarray  # auto cluster per track
    cannot_link: set[tuple[int, int]]  # track ids

    @property
    def index_of(self) -> dict[int, int]:
        return {int(t): i for i, t in enumerate(self.track_id)}


def load_track_data(movie_dir: Path) -> TrackData:
    with np.load(movie_dir / TRACKS_NPZ, allow_pickle=False) as z:
        tr = {k: z[k] for k in z.files}
    doc = json.loads((movie_dir / CLUSTERS_JSON).read_text())
    labels = np.asarray(doc["labels"], np.int64)
    return TrackData(
        track_id=tr["track_id"].astype(np.int64),
        embedding=tr["embedding"].astype(np.float32),
        has_emb=tr["has_emb"].astype(bool),
        quality=tr["quality"].astype(np.float64),
        start_s=tr["start_s"].astype(np.float64),
        end_s=tr["end_s"].astype(np.float64),
        labels=labels,
        cannot_link={(int(a), int(b)) for a, b in doc.get("cannot_link") or []},
    )


def load_references(path: Path) -> dict[int, np.ndarray]:
    if not path.is_file():
        return {}
    with np.load(path, allow_pickle=False) as z:
        pids, emb = z["person_id"].astype(np.int64), z["emb"].astype(np.float32)
    out: dict[int, np.ndarray] = {}
    for pid in sorted(set(pids.tolist())):
        out[int(pid)] = emb[pids == pid]
    return out


# --------------------------------------------------------------------------------------------
# 1. edits
# --------------------------------------------------------------------------------------------
def _resolve(labels: np.ndarray, index_of: dict[int, int], anchors: list[int]) -> int | None:
    votes = Counter(
        int(labels[index_of[t]]) for t in anchors if t in index_of and labels[index_of[t]] >= 0
    )
    return votes.most_common(1)[0][0] if votes else None


def apply_edits(
    td: TrackData, edits: list[tuple[int, dict[str, Any]]]
) -> tuple[np.ndarray, dict[int, dict[str, Any]], set[int], list[EditOutcome]]:
    """Labels after the structural edits, identity overrides per cluster, discarded clusters, and
    an outcome per edit. `edits` are (annotation id, new_value) in creation order."""
    labels = td.labels.copy()
    index_of = td.index_of
    overrides: dict[int, dict[str, Any]] = {}
    discarded: set[int] = set()
    outcomes: list[EditOutcome] = []
    next_id = int(labels.max()) + 1 if len(labels) and labels.max() >= 0 else 0

    def anchors_of(v: dict[str, Any], key: str = "anchors") -> list[int]:
        return [int(t) for t in v.get(key) or []]

    for eid, v in edits:
        op = str(v.get("op"))
        if op not in OPS:
            outcomes.append(EditOutcome(eid, op, False, "unknown op"))
            continue
        if op == "split":
            idx = [index_of[int(t)] for t in v.get("tracks") or [] if int(t) in index_of]
            if not idx:
                outcomes.append(EditOutcome(eid, op, False, "stale: tracks not found"))
                continue
            target = _resolve(labels, index_of, anchors_of(v, "into_anchors"))
            if v.get("into_anchors") and target is None:
                outcomes.append(EditOutcome(eid, op, False, "stale: target cluster not found"))
                continue
            if target is None:
                target = next_id
                next_id += 1
            labels[idx] = target
            discarded.discard(target)
            outcomes.append(EditOutcome(eid, op, True, cluster=target))
            continue
        cid = _resolve(labels, index_of, anchors_of(v))
        if cid is None:
            outcomes.append(EditOutcome(eid, op, False, "stale: cluster not found"))
            continue
        if op == "merge":
            others = [
                o for o in (_resolve(labels, index_of, [int(t) for t in a])
                            for a in v.get("merge_anchors") or []) if o is not None and o != cid
            ]  # fmt: skip
            if not others:
                outcomes.append(EditOutcome(eid, op, False, "stale: nothing to merge"))
                continue
            for o in others:
                labels[labels == o] = cid
                if o in overrides and cid not in overrides:
                    overrides[cid] = overrides[o]
                overrides.pop(o, None)
                discarded.discard(o)
            outcomes.append(EditOutcome(eid, op, True, cluster=cid))
        elif op == "discard":
            discarded.add(cid)
            outcomes.append(EditOutcome(eid, op, True, cluster=cid))
        elif op == "assign":
            ov = overrides.setdefault(cid, {})
            ov["person_id"] = v.get("person_id")
            ov["assigned"] = True
            if v.get("character"):
                ov["character"] = str(v["character"])
            discarded.discard(cid)
            outcomes.append(EditOutcome(eid, op, True, cluster=cid))
        elif op == "rename":
            ov = overrides.setdefault(cid, {})
            ov["character"] = (str(v.get("name") or "").strip()) or None
            discarded.discard(cid)
            outcomes.append(EditOutcome(eid, op, True, cluster=cid))
    return labels, overrides, discarded, outcomes


# --------------------------------------------------------------------------------------------
# 2-3. scores + assignment
# --------------------------------------------------------------------------------------------
def score_cluster(
    td: TrackData, members: np.ndarray, refs: dict[int, np.ndarray], p: IdentityParams
) -> list[tuple[int, float]]:
    """(person_id, score) best first."""
    sel = members[td.has_emb[members]]
    if not len(sel) or not refs:
        return []
    sel = sel[np.argsort(-td.quality[sel])][: p.top_tracks]
    t = td.embedding[sel]
    out = []
    for pid, r in refs.items():
        per_track = (t @ r.T).max(axis=1)
        top = np.sort(per_track)[::-1][: p.top_m]
        out.append((pid, float(top.mean())))
    out.sort(key=lambda x: -x[1])
    return out


def cluster_conflicts(td: TrackData, labels: np.ndarray) -> set[tuple[int, int]]:
    idx = td.index_of
    out: set[tuple[int, int]] = set()
    for a, b in td.cannot_link:
        if a in idx and b in idx:
            ca, cb = int(labels[idx[a]]), int(labels[idx[b]])
            if ca >= 0 and cb >= 0 and ca != cb:
                out.add((min(ca, cb), max(ca, cb)))
    return out


def confidence(score: float, margin: float, p: IdentityParams) -> float:
    span = max(p.full_confidence_sim - p.accept_sim, 1e-6)
    s = min(1.0, max(0.0, 0.5 + 0.5 * (score - p.accept_sim) / span))
    m = min(1.0, max(0.0, margin / max(2 * p.margin, 1e-6)))
    return round(s * (0.6 + 0.4 * m), 3)


def assign_people(
    scores: dict[int, list[tuple[int, float]]],
    conflicts: set[tuple[int, int]],
    p: IdentityParams,
) -> dict[int, tuple[int, float, float]]:
    """cluster → (person_id, score, margin over the next person)."""
    pairs = sorted(
        ((s, c, pid) for c, lst in scores.items() for pid, s in lst if s >= p.accept_sim),
        key=lambda x: (-x[0], x[1], x[2]),
    )
    out: dict[int, tuple[int, float, float]] = {}
    taken: dict[int, list[int]] = {}
    for s, c, pid in pairs:
        if c in out:
            continue
        other = max((x for q, x in scores[c] if q != pid), default=0.0)
        margin = s - other
        if margin < p.margin and s < p.strong_sim:
            continue
        if any((min(c, o), max(c, o)) in conflicts for o in taken.get(pid, [])):
            continue
        out[c] = (pid, s, margin)
        taken.setdefault(pid, []).append(c)
    return out


# --------------------------------------------------------------------------------------------
# 4. names from transcript mentions
# --------------------------------------------------------------------------------------------
_WORD = re.compile("[A-Za-z\\u00c0-\\u024f\\u1e00-\\u1eff]+")


def name_variants(character: str) -> list[str]:
    """'Athiveeran "Veera"' → ['Athiveeran Veera', 'Athiveeran', 'Veera']; generic roles
    ('Opposition Chief', 'Young Veera') keep only distinctive tokens."""
    raw = character.strip()
    if not raw:
        return []
    quoted = re.findall(r"['\"‘’“”]([^'\"‘’“”]+)['\"‘’“”]", raw)  # noqa: RUF001
    plain = re.sub(r"['\"‘’“”]", " ", raw)  # noqa: RUF001
    plain = re.sub(r"\(.*?\)", " ", plain)
    toks = [t for t in re.split(r"[\s/,]+", plain) if t]
    out = [" ".join(toks)] if toks else []
    out += [q.strip() for q in quoted]
    out += [t for t in toks if len(t) >= 3]
    seen: set[str] = set()
    res = []
    for v in out:
        k = phonetic_key(v)
        if k and k not in seen and k not in _GENERIC:
            seen.add(k)
            res.append(v)
    return res


_GENERIC = {phonetic_key(w) for w in (
    "young", "old", "chief", "father", "mother", "brother", "sister", "son", "daughter", "wife",
    "husband", "police", "officer", "inspector", "doctor", "himself", "herself", "man", "woman",
    "boy", "girl", "friend", "minister", "opposition", "uncle", "aunt", "grandmother",
    "grandfather", "the", "mr", "mrs", "sir", "madam", "leader", "party", "member", "villager",
)}  # fmt: skip


def _keys(text: str) -> list[str]:
    return [phonetic_key(w) for w in _WORD.findall(fold(text))]


def mention_counts(
    utterances: list[dict[str, Any]],
    names: dict[str, str],  # phonetic key → display name
    presence: dict[int, list[tuple[float, float]]],  # cluster → on-screen intervals
    p: NameParams,
) -> tuple[Counter[str], dict[str, Counter[int]]]:
    """How often each name is said, and per name, which clusters were on screen."""
    said: Counter[str] = Counter()
    with_cluster: dict[str, Counter[int]] = {}
    if not names:
        return said, with_cluster
    starts = {c: np.asarray([a for a, _ in iv]) for c, iv in presence.items()}
    ends = {c: np.asarray([b for _, b in iv]) for c, iv in presence.items()}
    multi = {k: k.split(" ") for k in names if " " in k}
    for u in utterances:
        words: list[str] = []
        for fld in ("text_en", "text_roman"):
            words += _keys(str(u.get(fld) or ""))
        if not words:
            continue
        hit: set[str] = set()
        joined = " ".join(words)
        for k in names:
            if k in multi:
                if f" {k} " in f" {joined} ":
                    hit.add(k)
            elif any(w == k or (len(k) >= p.prefix_min_len and w.startswith(k)) for w in words):
                hit.add(k)
        if not hit:
            continue
        a, b = float(u["start_s"]) - p.pad_s, float(u["end_s"]) + p.pad_s
        on = [c for c in presence if np.any((starts[c] < b) & (ends[c] > a))]
        for k in hit:
            said[k] += 1
            with_cluster.setdefault(k, Counter()).update(on)
    return said, with_cluster


def name_clusters(
    said: Counter[str],
    with_cluster: dict[str, Counter[int]],
    screen_share: dict[int, float],
    p: NameParams,
) -> list[tuple[str, int, dict[str, Any]]]:
    """Accepted (name key, cluster, evidence), best first, one name per cluster and vice versa."""
    cands = []
    for k, cnt in with_cluster.items():
        n = said[k]
        for c, kc in cnt.items():
            share = kc / max(n, 1)
            lift = share / max(screen_share.get(c, 0.0), 1e-3)
            if kc >= p.min_mentions and share >= p.min_share and lift >= p.min_lift:
                cands.append((share * min(lift, 10.0), k, c, {"mentions": n, "with_cluster": kc,
                              "share": round(share, 3), "lift": round(lift, 2)}))  # fmt: skip
    cands.sort(key=lambda x: (-x[0], x[1], x[2]))
    used_k: set[str] = set()
    used_c: set[int] = set()
    out = []
    for _, k, c, ev in cands:
        if k in used_k or c in used_c:
            continue
        used_k.add(k)
        used_c.add(c)
        out.append((k, c, ev))
    return out


# --------------------------------------------------------------------------------------------
# putting it together
# --------------------------------------------------------------------------------------------
def intervals(td: TrackData, members: np.ndarray) -> list[tuple[float, float]]:
    """Union of the members' track spans."""
    spans = sorted(zip(td.start_s[members].tolist(), td.end_s[members].tolist(), strict=True))
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _overlap(spans: list[tuple[float, float]], a: float, b: float) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in spans)


def recover_tracks(
    td: TrackData,
    labels: np.ndarray,
    out: dict[int, ClusterIdentity],
    members_of: dict[int, np.ndarray],
    p: IdentityParams,
) -> None:
    """Attach unclustered tracks to a matched person (their biggest cluster).

    Clustering leaves most low-quality tracks (small, profile, blurred, dark faces) unclustered,
    and with them a real share of the leads' screen time (~20 min across people on a 2 h film).
    Once people are known, such a track joins the person whose tracks it resembles most, when the
    similarity to their centroid is ≥ `recover_sim` and beats the next person by
    `recover_margin`, and never while that person is already on screen in another track (one
    face per person at a time). Recovered tracks keep label -1, so edits never anchor on them.
    """
    if p.recover_sim <= 0:
        return
    norm = td.embedding / np.maximum(np.linalg.norm(td.embedding, axis=1, keepdims=True), 1e-6)
    main: dict[int, int] = {}  # person → their biggest cluster
    idx_of_person: dict[int, list[int]] = {}
    for cid, ci in out.items():
        if ci.discarded or ci.person_id is None:
            continue
        idx_of_person.setdefault(ci.person_id, []).extend(members_of[cid].tolist())
        if ci.person_id not in main or ci.screen_s > out[main[ci.person_id]].screen_s:
            main[ci.person_id] = cid
    people = [pid for pid, ii in idx_of_person.items() if td.has_emb[ii].any()]
    if len(people) < 1:
        return
    cents = []
    for pid in people:
        ii = [i for i in idx_of_person[pid] if td.has_emb[i]]
        v = norm[ii].mean(0)
        cents.append(v / max(float(np.linalg.norm(v)), 1e-6))
    cand = np.flatnonzero((labels < 0) & td.has_emb)
    if not len(cand):
        return
    sims = norm[cand] @ np.stack(cents).T
    order = np.sort(sims, axis=1)
    best = order[:, -1]
    margin = best - (order[:, -2] if len(people) > 1 else 0.0)
    who = sims.argmax(axis=1)
    spans = {pid: intervals(td, np.asarray(idx_of_person[pid])) for pid in people}
    for j in np.argsort(-best):
        if best[j] < p.recover_sim or margin[j] < p.recover_margin:
            continue
        i, pid = int(cand[j]), people[int(who[j])]
        a, b = float(td.start_s[i]), float(td.end_s[i])
        if _overlap(spans[pid], a, b) > 0.1 * max(b - a, 1e-6):
            continue  # that person is already on screen in another face
        spans[pid] = sorted([*spans[pid], (a, b)])
        ci = out[main[pid]]
        ci.recovered.append(int(td.track_id[i]))
        ci.tracks.append(int(td.track_id[i]))
        members_of[ci.id] = np.append(members_of[ci.id], i)
    for cid in set(main.values()):
        ci = out[cid]
        if not ci.recovered:
            continue
        before = ci.screen_s
        ci.screen_s = float(sum(y - x for x, y in intervals(td, members_of[cid])))
        ci.first_s = float(td.start_s[members_of[cid]].min())
        ci.rationale += (
            f"; +{len(ci.recovered)} low-quality track(s) ({(ci.screen_s - before) / 60:.1f} min)"
            f" attached by similarity ≥ {p.recover_sim:g}"
        )


def identify(
    td: TrackData,
    refs: dict[int, np.ndarray],
    cast: list[CastMember],
    utterances: list[dict[str, Any]],
    edits: list[tuple[int, dict[str, Any]]],
    p: IdentityParams,
    film_s: float,
    people: dict[int, str] | None = None,
) -> tuple[list[ClusterIdentity], list[EditOutcome]]:
    """Clusters with identities (best on screen first) and the edit outcomes."""
    labels, overrides, discarded, outcomes = apply_edits(td, edits)
    by_pid = {c.person_id: c for c in cast}
    names_of = dict(people or {})
    names_of.update({c.person_id: c.name for c in cast})
    out: dict[int, ClusterIdentity] = {}
    members_of: dict[int, np.ndarray] = {}
    for cid in sorted(set(labels.tolist()) - {-1}):
        m = np.flatnonzero(labels == cid)
        members_of[cid] = m
        iv = intervals(td, m)
        out[cid] = ClusterIdentity(
            id=int(cid),
            tracks=td.track_id[m].astype(int).tolist(),
            screen_s=float(sum(b - a for a, b in iv)),
            first_s=float(td.start_s[m].min()),
            discarded=cid in discarded,
            quality=float(
                np.average(td.quality[m], weights=np.maximum(td.end_s[m] - td.start_s[m], 1e-3))
            ),
        )
    live = [c for c in out if not out[c].discarded]

    # 2-3. scores + assignment (clusters a human assigned are fixed)
    scores = {c: score_cluster(td, members_of[c], refs, p) for c in live}
    conflicts = cluster_conflicts(td, labels)
    free = {c: s for c, s in scores.items() if "assigned" not in overrides.get(c, {})}
    auto = assign_people(free, conflicts, p)
    for c in live:
        ci = out[c]
        ci.candidates = [{"person_id": pid, "name": names_of.get(pid), "score": round(s, 4)}
                         for pid, s in scores[c][:3]]  # fmt: skip
        ov = overrides.get(c, {})
        if "assigned" in ov:
            ci.person_id = ov.get("person_id")
            ci.source = "manual"
            ci.confidence = 1.0
            who = names_of.get(ci.person_id, "nobody in the cast") if ci.person_id else "nobody"
            ci.rationale = f"Assigned by an editor to {who}"
        elif c in auto:
            pid, s, margin = auto[c]
            ci.person_id, ci.score = pid, s
            ci.confidence = confidence(s, margin, p)
            nref = len(refs.get(pid, []))
            nxt = next((x for x in ci.candidates if x["person_id"] != pid), None)
            ci.rationale = (
                f"Face similarity {s:.2f} to {names_of.get(pid, pid)}'s {nref} TMDB photo"
                f"{'s' if nref != 1 else ''} (best {min(p.top_m, len(members_of[c]))} of the "
                f"cluster's tracks)" + (f"; next {nxt['name']} {nxt['score']:.2f}" if nxt else "")
            )
        else:
            best = ci.candidates[0] if ci.candidates else None
            ci.source = "none"
            ci.rationale = (
                f"No cast photo matched (best {best['name']} {best['score']:.2f} < "
                f"{p.accept_sim:.2f} or too close to the next)" if best
                else "No cast photos to compare with"
            )  # fmt: skip
        if ci.person_id is not None and ci.person_id in by_pid and by_pid[ci.person_id].character:
            ci.character = by_pid[ci.person_id].character
            ci.name_source = "credits"

    # 4. names from mentions
    name_of_key: dict[str, str] = {}
    pid_of_key: dict[str, int] = {}
    for cm in cast:
        for v in name_variants(cm.character or ""):
            k = phonetic_key(v)
            name_of_key.setdefault(k, cm.character or v)
            pid_of_key.setdefault(k, cm.person_id)
    presence = {c: intervals(td, members_of[c]) for c in live}
    share = {c: out[c].screen_s / max(film_s, 1.0) for c in live}
    said, with_cluster = mention_counts(utterances, name_of_key, presence, p.names)
    matched_people = {out[c].person_id for c in live if out[c].person_id is not None}
    for k, c, ev in name_clusters(said, with_cluster, share, p.names):
        ci = out[c]
        ci.mentions = {"name": name_of_key[k], **ev}
        mpid = pid_of_key.get(k)
        if ci.person_id is None and ci.source != "manual" and mpid not in matched_people:
            ci.person_id = mpid
            ci.source = "mention"
            ci.confidence = round(min(p.names.mention_confidence, ev["share"]), 3)
            ci.character = name_of_key[k]
            ci.name_source = "mention"
            ci.rationale = (
                f"'{name_of_key[k]}' is said while this face is on screen in {ev['with_cluster']}"
                f" of {ev['mentions']} mentions ({ev['lift']}x chance); played by "
                f"{names_of.get(mpid or -1, '?')} per the credits"
            )
            if mpid is not None:
                matched_people.add(mpid)
        elif ci.character is None and ci.source != "manual":
            ci.character = name_of_key[k]
            ci.name_source = "mention"

    # manual names win
    for c in live:
        ov = overrides.get(c, {})
        if ov.get("character"):
            out[c].character = ov["character"]
            out[c].name_source = "manual"

    recover_tracks(td, labels, out, members_of, p)

    # labels: character (actor) / actor / Unknown #n / extra
    ordered = sorted(out.values(), key=lambda x: (-x.screen_s, x.id))
    unknown_n = 0
    for ci in ordered:
        if ci.discarded:
            ci.label = "Not a person"
            continue
        actor = names_of.get(ci.person_id) if ci.person_id is not None else None
        if ci.character and actor:
            ci.label = f"{ci.character} ({actor})"
        elif ci.character:
            ci.label = ci.character
        elif actor:
            ci.label = actor
        elif (
            ci.quality is not None
            and ci.quality < p.min_cluster_quality
            and not overrides.get(ci.id, {}).get("assigned")
        ):
            ci.label = "Low-quality faces"
            ci.extra = True
            ci.rationale = (
                f"Faces average quality {ci.quality:.2f} < {p.min_cluster_quality:g} (blur, crowd"
                " or not a face); not counted as a character. " + ci.rationale
            ).strip()
        elif ci.screen_s >= p.min_unknown_s or overrides.get(ci.id, {}).get("assigned"):
            unknown_n += 1
            ci.label = f"Unknown #{unknown_n}"
        else:
            ci.label = "Extra"
            ci.extra = True
    return ordered, outcomes


# --------------------------------------------------------------------------------------------
# DB helpers (shared by the stage and the API)
# --------------------------------------------------------------------------------------------
def load_cast(session: Any, movie_id: int) -> list[CastMember]:
    from sqlalchemy import select

    from amm.db.models import Credit, Person

    rows = session.execute(
        select(Credit, Person)
        .join(Person, Person.id == Credit.person_id)
        .where(Credit.movie_id == movie_id, Credit.role == "actor",
               Credit.status.notin_(("rejected", "unverified")))
        .order_by(Credit.billing_order.asc().nulls_last(), Credit.id)
    ).all()  # fmt: skip
    out: dict[int, CastMember] = {}
    for c, person in rows:
        if person.id in out:
            continue
        g = (person.data or {}).get("gender")
        out[person.id] = CastMember(
            person_id=person.id,
            name=person.name,
            character=c.character,
            billing_order=c.billing_order,
            gender=int(g) if isinstance(g, int | float) else None,
            profile_file=(person.data or {}).get("profile_file"),
        )
    return list(out.values())


def load_utterances(session: Any, movie_id: int) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from amm.db.models import Utterance

    rows = session.execute(
        select(Utterance.start_s, Utterance.end_s, Utterance.speaker_cluster, Utterance.text_en,
               Utterance.text_roman, Utterance.kind)
        .where(Utterance.movie_id == movie_id).order_by(Utterance.start_s)
    ).all()  # fmt: skip
    return [
        {"start_s": r[0], "end_s": r[1], "speaker": r[2], "text_en": r[3], "text_roman": r[4],
         "kind": r[5]}
        for r in rows
    ]  # fmt: skip


def load_edits(session: Any, movie_id: int) -> list[tuple[int, dict[str, Any]]]:
    from sqlalchemy import select

    from amm.db.models import Annotation

    rows = session.scalars(
        select(Annotation)
        .where(Annotation.movie_id == movie_id, Annotation.target_type == EDIT_TARGET)
        .order_by(Annotation.created_at, Annotation.id)
    )
    return [(a.id, dict(a.new_value or {})) for a in rows]


def persist_identity(
    session: Any, movie_id: int, td: TrackData, clusters: list[ClusterIdentity]
) -> None:
    """face_tracks.cluster_id / person_id after edits and matching."""
    from sqlalchemy import bindparam, update

    from amm.db.models import FaceTrack

    of: dict[int, tuple[int | None, int | None]] = {int(t): (None, None) for t in td.track_id}
    for c in clusters:
        for t in c.tracks:
            of[t] = (None if c.discarded else c.id, None if c.discarded else c.person_id)
    rows = [{"tid": t, "cid": c, "pid": p} for t, (c, p) in of.items()]
    stmt = (
        update(FaceTrack)
        .where(FaceTrack.movie_id == movie_id, FaceTrack.track_id == bindparam("tid"))
        .values(cluster_id=bindparam("cid"), person_id=bindparam("pid"))
    )
    conn = session.connection()
    for i in range(0, len(rows), 1000):
        conn.execute(stmt, rows[i : i + 1000])
