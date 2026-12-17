"""Characters from identified face clusters: screen time, scenes, dialogue, lead ranking.

* A **character** is a person (all their clusters: looks the re-merge missed) or an unmatched
  cluster with a name or at least `min_character_s` on screen ("Unknown #n"). Extras and
  discarded clusters are counted on screen but are not characters.
* **Screen time** = the union of the character's track spans (a track sample covers 1/fps),
  minus excluded regions (end credits: bloopers and photo montages are not story).
* **Scenes present**: scenes where the character is on screen ≥ `min_scene_overlap_s`.
* **Dialogue time:** from `speaker_identity` (P10: active speaker → named lines) when it has
  run: each character gets the talk time, lines, words per minute and longest monologue of the
  lines attributed to them. Without it, a **provisional** map: each diarized speaker maps to the
  character most on screen while that voice talks (share ≥ `speaker_min_share` of its talk
  time), which shot/reverse-shot cutting makes approximate.
* **Lead score** = screen^w_screen · billing^w_billing · dialogue^w_dialogue (each normalised to
  the film's top value, billing = 1 / (1 + order / billing_half)). The top male and top female
  by score are provisional hero and heroine, and the next is a provisional third lead (the
  villain slot). P13 finalises roles from the story. `is_lead` marks these `n_leads`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.services.face_identity import CastMember, ClusterIdentity

CHARACTERS_JSON = "faces/characters.json"
SERIES_KEY = "faces.people"


@dataclass(frozen=True)
class LeadParams:
    w_screen: float = 1.0
    w_billing: float = 0.6
    w_dialogue: float = 0.6
    billing_half: float = 3.0
    billing_unknown: float = 0.3
    dialogue_floor: float = 0.05
    n_leads: int = 3
    role_pool: int = 6  # hero/heroine are looked for among this many top-ranked


@dataclass(frozen=True)
class CharacterParams:
    min_character_s: float = 5.0
    min_scene_overlap_s: float = 1.0
    exclude_regions: tuple[str, ...] = ("end_credits",)
    speaker_min_share: float = 0.4
    speaker_min_overlap_s: float = 3.0
    lead: LeadParams = field(default_factory=LeadParams)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CharacterParams:
        d = dict(d)
        lead = LeadParams(**(d.pop("lead", None) or {}))
        d["exclude_regions"] = tuple(d.get("exclude_regions") or ())
        keep = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**keep, lead=lead)


@dataclass
class CharacterRow:
    key: str  # person:<id> | cluster:<id>
    clusters: list[int]
    tracks: list[int]
    person_id: int | None
    name: str | None  # character name
    label: str
    actor: str | None
    intervals: list[tuple[float, float]]
    screen_s: float = 0.0  # face visible (track spans)
    shot_s: float = 0.0  # in the shot: whole shots in which the face is seen
    first_s: float | None = None
    scenes: list[int] = field(default_factory=list)
    dialogue_s: float = 0.0
    speakers: list[dict[str, Any]] = field(default_factory=list)
    dialogue: dict[str, Any] = field(default_factory=dict)  # P10: lines, words, wpm, monologue
    billing_order: int | None = None
    gender: int | None = None
    confidence: float | None = None
    source: str = "auto"
    score: float = 0.0
    score_parts: dict[str, float] = field(default_factory=dict)
    rank: int | None = None
    is_lead: bool = False
    lead_role: str | None = None
    rationale: str = ""


def union(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


Spans = list[tuple[float, float]]


def subtract(spans: Spans, cut: Spans) -> Spans:
    out = []
    for a, b in spans:
        pieces = [(a, b)]
        for c0, c1 in cut:
            nxt = []
            for x, y in pieces:
                if c1 <= x or c0 >= y:
                    nxt.append((x, y))
                    continue
                if x < c0:
                    nxt.append((x, c0))
                if c1 < y:
                    nxt.append((c1, y))
            pieces = nxt
        out.extend(pieces)
    return out


def overlap(spans: list[tuple[float, float]], a: float, b: float) -> float:
    return float(sum(max(0.0, min(y, b) - max(x, a)) for x, y in spans if x < b and y > a))


def build_characters(
    clusters: list[ClusterIdentity],
    track_spans: dict[int, tuple[float, float]],
    cast: list[CastMember],
    people: dict[int, str],
    scenes: list[dict[str, Any]],
    utterances: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    p: CharacterParams,
    shots: list[tuple[float, float]] | None = None,
    speakers: dict[str, Any] | None = None,
) -> tuple[list[CharacterRow], dict[str, Any]]:
    """Character rows (ranked) and a summary (speaker map, per-scene presence).

    `speakers`: the speaker_identity document (P10). When given, dialogue comes from it; else
    from the provisional on-screen overlap map.

    Two screen times: `screen_s` counts only the time the face is visible (detected); `shot_s`
    counts every shot the face is seen in, whole, which includes the moments within a shot when
    the person turns away, is occluded or out of focus (end-credit regions excluded from both).
    """
    import bisect

    shot_starts = [a for a, _ in shots or []]
    by_pid = {c.person_id: c for c in cast}
    cut = [(float(r["start_s"]), float(r["end_s"])) for r in regions
           if r.get("kind") in p.exclude_regions]  # fmt: skip
    groups: dict[str, list[ClusterIdentity]] = defaultdict(list)
    for c in clusters:
        if c.discarded or c.extra:
            continue
        groups[f"person:{c.person_id}" if c.person_id is not None else f"cluster:{c.id}"].append(c)

    rows: list[CharacterRow] = []
    for key, cl in groups.items():
        cl.sort(key=lambda c: -c.screen_s)
        main = cl[0]
        tracks = sorted(t for c in cl for t in c.tracks)
        iv = subtract(union([track_spans[t] for t in tracks if t in track_spans]), cut)
        screen = float(sum(b - a for a, b in iv))
        in_shots: list[tuple[float, float]] = []
        for a, b in iv:
            k = max(0, bisect.bisect_right(shot_starts, a) - 1)
            while shots and k < len(shots) and shots[k][0] < b:
                if shots[k][1] > a:
                    in_shots.append(shots[k])
                k += 1
        shot_s = float(sum(y - x for x, y in subtract(union(in_shots), cut))) if shots else screen
        if screen <= 0 or (
            main.person_id is None and not main.character and screen < p.min_character_s
        ):
            continue  # only in excluded regions (end credits), or an unnamed bit part
        cm = by_pid.get(main.person_id) if main.person_id is not None else None
        name = next((c.character for c in cl if c.character), None)
        rows.append(
            CharacterRow(
                key=key,
                clusters=[c.id for c in cl],
                tracks=tracks,
                person_id=main.person_id,
                name=name,
                label=main.label,
                actor=people.get(main.person_id) if main.person_id is not None else None,
                intervals=iv,
                screen_s=screen,
                shot_s=max(shot_s, screen),
                first_s=iv[0][0] if iv else None,
                billing_order=cm.billing_order if cm else None,
                gender=cm.gender if cm else None,
                confidence=max((c.confidence or 0.0) for c in cl) if main.person_id else None,
                source=main.source,
            )
        )

    # scenes
    scene_rows = []
    for sc in scenes:
        a, b = float(sc["start_s"]), float(sc["end_s"])
        present = []
        for r in rows:
            o = overlap(r.intervals, a, b)
            if o >= min(p.min_scene_overlap_s, 0.5 * (b - a)):
                r.scenes.append(int(sc["idx"]))
                present.append({"key": r.key, "screen_s": round(o, 2)})
        scene_rows.append({"idx": int(sc["idx"]), "start_s": a, "end_s": b,
                           "characters": present, "n_characters": len(present)})  # fmt: skip

    by_key = {r.key: r for r in rows}
    talk: dict[str, float] = defaultdict(float)
    speaker_map: dict[str, dict[str, Any]] = {}
    for u in utterances:
        if u.get("speaker") and u.get("kind") != "lyrics":
            talk[u["speaker"]] += float(u["end_s"]) - float(u["start_s"])
    if speakers is not None:
        source = "speaker_identity"
        for key, m in (speakers.get("people") or {}).items():
            row = by_key.get(key)
            if row is None:
                continue
            row.dialogue_s = float(m["dialogue_s"])
            row.dialogue = {k: m.get(k) for k in ("lines", "words", "wpm", "longest_monologue",
                                                "clusters", "first_s")}  # fmt: skip
        for c in speakers.get("clusters") or []:
            if c.get("key") in by_key:
                speaker_map[c["id"]] = {"character": c["key"], "source": c.get("source"),
                                        "confidence": c.get("confidence"),
                                        "talk_s": round(float(c.get("talk_s") or 0),
                                                        1)}  # fmt: skip
                by_key[c["key"]].speakers.append({"speaker": c["id"], "source": c.get("source"),
                                                  "confidence": c.get("confidence"),
                                                  "talk_s": round(float(c.get("talk_s") or 0),
                                                                  1)})  # fmt: skip
    else:
        source = "provisional"
        over: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for u in utterances:
            spk = u.get("speaker")
            if not spk or u.get("kind") == "lyrics":
                continue
            a, b = float(u["start_s"]), float(u["end_s"])
            for r in rows:
                o = overlap(r.intervals, a, b)
                if o > 0:
                    over[spk][r.key] += o
        for spk, total in talk.items():
            if not over[spk]:
                continue
            key, o = max(over[spk].items(), key=lambda kv: kv[1])
            share = o / max(total, 1e-6)
            if share >= p.speaker_min_share and o >= p.speaker_min_overlap_s:
                speaker_map[spk] = {"character": key, "share": round(share, 3),
                                    "talk_s": round(total, 1)}  # fmt: skip
                by_key[key].dialogue_s += total
                by_key[key].speakers.append({"speaker": spk, "share": round(share, 3),
                                             "talk_s": round(total, 1)})  # fmt: skip

    rank_leads(rows, p.lead, have_dialogue=bool(talk))
    summary = {
        "speaker_map": speaker_map,
        "dialogue_source": source,
        "speakers_total": len(talk),
        "scenes": scene_rows,
        "excluded": cut,
    }
    return rows, summary


def rank_leads(rows: list[CharacterRow], lp: LeadParams, have_dialogue: bool) -> None:
    if not rows:
        return
    top_screen = max(r.screen_s for r in rows) or 1.0
    top_dlg = max(r.dialogue_s for r in rows) or 0.0
    for r in rows:
        s = r.screen_s / top_screen
        b = (1.0 / (1.0 + r.billing_order / lp.billing_half) if r.billing_order is not None
             else lp.billing_unknown)  # fmt: skip
        d = max(r.dialogue_s / top_dlg, lp.dialogue_floor) if have_dialogue and top_dlg else 1.0
        r.score_parts = {"screen": round(s, 4), "billing": round(b, 4), "dialogue": round(d, 4)}
        r.score = float(s**lp.w_screen * b**lp.w_billing * d**lp.w_dialogue)
    rows.sort(key=lambda r: (-r.score, -r.screen_s, r.key))
    for i, r in enumerate(rows):
        r.rank = i + 1
    pool = rows[: lp.role_pool]
    picks: list[tuple[CharacterRow, str]] = []
    hero = next((r for r in pool if r.gender == 2), None)
    heroine = next((r for r in pool if r.gender == 1), None)
    if hero:
        picks.append((hero, "hero"))
    if heroine:
        picks.append((heroine, "heroine"))
    for r in rows:
        if len(picks) >= lp.n_leads:
            break
        if all(r is not x for x, _ in picks):
            picks.append((r, "lead"))
    for r, role in picks:
        r.is_lead = True
        r.lead_role = role
    for r in rows:
        parts = r.score_parts
        billing = f"#{r.billing_order + 1}" if r.billing_order is not None else "unknown"
        r.rationale = (
            f"Rank {r.rank}: {r.screen_s / 60:.1f} min on screen ({parts['screen']:.2f} of the "
            f"top), billing {billing}"
            f" ({parts['billing']:.2f}), dialogue {r.dialogue_s / 60:.1f} min "
            f"({parts['dialogue']:.2f})"
            + (f", {r.dialogue['lines']} lines" if r.dialogue.get("lines") else "")
            + (f"; provisional {r.lead_role} (P13 decides story roles)" if r.lead_role else "")
        )  # fmt: skip


# --------------------------------------------------------------------------------------------
# persistence (shared by the stage and the API re-derive)
# --------------------------------------------------------------------------------------------
def persist_characters(
    session: Any, movie_id: int, rows: list[CharacterRow], summary: dict[str, Any]
) -> dict[str, int]:
    """Replace the movie's characters and point face_tracks at them. Returns key → id."""
    from sqlalchemy import bindparam, delete, update

    from amm.db.models import Character, FaceTrack

    session.execute(update(FaceTrack).where(FaceTrack.movie_id == movie_id)
                    .values(character_id=None))  # fmt: skip
    session.execute(delete(Character).where(Character.movie_id == movie_id))
    ids: dict[str, int] = {}
    for r in rows:
        ch = Character(
            movie_id=movie_id,
            cluster_id=r.clusters[0] if r.clusters else None,
            person_id=r.person_id,
            character_name=r.name,
            screen_time_s=round(r.screen_s, 2),
            is_lead=r.is_lead,
            lead_rank=r.rank,
            first_appearance_s=r.first_s,
            stats={
                "key": r.key,
                "label": r.label,
                "actor": r.actor,
                "clusters": r.clusters,
                "tracks": len(r.tracks),
                "scenes": r.scenes,
                "dialogue_s": round(r.dialogue_s, 2),
                "shot_s": round(r.shot_s, 2),
                "speakers": r.speakers,
                "dialogue": r.dialogue,
                "billing_order": r.billing_order,
                "gender": r.gender,
                "confidence": r.confidence,
                "source": r.source,
                "score": round(r.score, 5),
                "score_parts": r.score_parts,
                "lead_role": r.lead_role,
                "rationale": r.rationale,
            },
        )
        session.add(ch)
        session.flush()
        ids[r.key] = ch.id
    stmt = (
        update(FaceTrack)
        .where(FaceTrack.movie_id == movie_id, FaceTrack.track_id == bindparam("tid"))
        .values(character_id=bindparam("chid"))
    )
    data = [{"tid": t, "chid": ids[r.key]} for r in rows for t in r.tracks]
    conn = session.connection()
    for i in range(0, len(data), 1000):
        conn.execute(stmt, data[i : i + 1000])
    return ids


def people_series(
    frames: np.ndarray,
    tracks: np.ndarray,
    all_frames: np.ndarray,
    char_of_track: dict[int, int],
    leads: set[int],
    n_frames: int,
) -> dict[str, np.ndarray]:
    """Per sample: faces (all detections), characters (distinct on screen), leads on screen."""
    faces = np.bincount(all_frames.astype(np.int64), minlength=n_frames)[:n_frames]
    ch = np.asarray([char_of_track.get(int(t), -1) for t in tracks], np.int64)
    sel = ch >= 0
    pairs = np.unique(np.stack([frames[sel].astype(np.int64), ch[sel]], axis=1), axis=0)
    zeros = np.zeros(n_frames, np.int64)
    if not len(pairs):
        chars, lead_n = zeros, zeros
    else:
        chars = np.bincount(pairs[:, 0], minlength=n_frames)[:n_frames]
        lp = pairs[np.asarray([c in leads for c in pairs[:, 1]], bool)]
        lead_n = np.bincount(lp[:, 0], minlength=n_frames)[:n_frames] if len(lp) else zeros
    return {"faces": faces.astype(np.float64), "characters": chars.astype(np.float64),
            "leads": lead_n.astype(np.float64)}  # fmt: skip


def scene_face_stats(scene_rows: list[dict[str, Any]], all_frames: np.ndarray, fps: float) -> None:
    """Add max / mean faces per sample frame to each scene summary."""
    if not len(all_frames):
        for s in scene_rows:
            s.update(max_faces=0, mean_faces=0.0)
        return
    counts = np.bincount(all_frames.astype(np.int64))
    for s in scene_rows:
        a = int(np.floor(s["start_s"] * fps))
        b = max(a + 1, int(np.ceil(s["end_s"] * fps)))
        seg = counts[a:b] if a < len(counts) else np.zeros(0, np.int64)
        s["max_faces"] = int(seg.max()) if len(seg) else 0
        s["mean_faces"] = round(float(seg.sum()) / max(b - a, 1), 3)
