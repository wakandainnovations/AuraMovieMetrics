"""Speaker identity from saved files, shared by the `speaker_identity` stage and the API (a
speaker reassignment or a face edit re-derives without models).

Reads `speaker/identity_plan.json` (params), `speaker/asd.parquet` (active speaker),
`speaker/voices.npz` (one voice embedding per dialogue line, keyed by its time),
`faces/identity.json` (tracks → people) and the `speaker` annotations; writes the utterances'
`person_id` / `character` / `data.speaker_id` and `speaker/speakers.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from amm.core.storage import atomic_output
from amm.services import speaker_identity as si
from amm.services.active_speaker import ASD_PARQUET, load_scores

EDIT_TARGET = "speaker"
SPEAKER_PLAN_FILE = si.SPEAKER_PLAN


class SpeakersNotReady(RuntimeError):
    """speaker_identity has not run for this movie yet."""


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_output(path) as tmp:
        Path(tmp).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))


def load_lines(session: Any, movie_id: int) -> list[si.Line]:
    from sqlalchemy import select

    from amm.db.models import Utterance

    rows = session.execute(
        select(Utterance.id, Utterance.idx, Utterance.start_s, Utterance.end_s,
               Utterance.speaker_cluster, Utterance.words, Utterance.text_original)
        .where(Utterance.movie_id == movie_id, Utterance.kind == "dialogue")
        .order_by(Utterance.start_s, Utterance.idx)
    ).all()  # fmt: skip
    return [si.Line(int(r[0]), int(r[1]), float(r[2]), float(r[3]), r[4],
                    si.word_count(r[5], r[6])) for r in rows]  # fmt: skip


def candidates_from_identity(
    movie_dir: Path, people: dict[int, str], min_character_s: float
) -> tuple[dict[str, si.Candidate], dict[int, str]]:
    """Character keys (as the characters stage groups them) and track → key."""
    doc = json.loads((movie_dir / "faces/identity.json").read_text())
    groups: dict[str, list[dict[str, Any]]] = {}
    for c in doc["clusters"]:
        if c.get("discarded") or c.get("extra"):
            continue
        key = f"person:{c['person_id']}" if c.get("person_id") is not None else f"cluster:{c['id']}"
        groups.setdefault(key, []).append(c)
    cands: dict[str, si.Candidate] = {}
    track_key: dict[int, str] = {}
    for key, cl in groups.items():
        cl.sort(key=lambda c: -float(c.get("screen_s") or 0))
        main = cl[0]
        name = next((c.get("character") for c in cl if c.get("character")), None)
        screen = sum(float(c.get("screen_s") or 0) for c in cl)
        if main.get("person_id") is None and not name and screen < min_character_s:
            continue
        pid = main.get("person_id")
        cands[key] = si.Candidate(key, str(main.get("label") or key), name,
                                  int(pid) if pid is not None else None,
                                  people.get(int(pid)) if pid is not None else None)  # fmt: skip
        for c in cl:
            for t in c["tracks"]:
                track_key[int(t)] = key
    return cands, track_key


def load_voices(movie_dir: Path, lines: list[si.Line]) -> np.ndarray | None:
    path = movie_dir / si.VOICES_NPZ
    if not path.is_file():
        return None
    with np.load(path) as z:
        emb, st, en = z["emb"], z["start_s"], z["end_s"]
    pos = {(round(float(a), 3), round(float(b), 3)): i
           for i, (a, b) in enumerate(zip(st, en, strict=True))}  # fmt: skip
    out = np.zeros((len(lines), emb.shape[1] if emb.ndim == 2 else 1), np.float32)
    for i, ln in enumerate(lines):
        j = pos.get((round(ln.start, 3), round(ln.end, 3)))
        if j is not None:
            out[i] = emb[j]
    return out


def load_edits(session: Any, movie_id: int) -> list[tuple[int, dict[str, Any]]]:
    from sqlalchemy import select

    from amm.db.models import Annotation

    rows = session.scalars(
        select(Annotation).where(Annotation.movie_id == movie_id,
                                 Annotation.target_type == EDIT_TARGET)
        .order_by(Annotation.created_at, Annotation.id)
    )  # fmt: skip
    return [(int(a.id), dict(a.new_value or {})) for a in rows]


def derive_speakers(session: Any, movie_dir: Path, movie_id: int) -> dict[str, Any]:
    from amm.services.faces_derive import person_names

    plan_path = movie_dir / si.SPEAKER_PLAN
    if not plan_path.is_file() or not (movie_dir / ASD_PARQUET).is_file():
        raise SpeakersNotReady("speaker identity has not been computed for this movie yet")
    plan = json.loads(plan_path.read_text())
    p = si.SpeakerParams.from_dict(plan["params"])
    idoc = json.loads((movie_dir / "faces/identity.json").read_text())
    edits = load_edits(session, movie_id)
    pids = {int(c["person_id"]) for c in idoc["clusters"] if c.get("person_id") is not None}
    pids |= {int(v["person_id"]) for _, v in edits if v.get("person_id") is not None}
    from amm.services.face_identity import load_cast

    cast = load_cast(session, movie_id)
    pids |= {c.person_id for c in cast}
    people = person_names(session, pids)
    cands, track_key = candidates_from_identity(movie_dir, people, p.min_character_s)
    lines = load_lines(session, movie_id)
    scores = load_scores(movie_dir / ASD_PARQUET)
    voices = load_voices(movie_dir, lines)
    clusters, outcomes, cands = si.identify_speakers(lines, cands, track_key, scores, voices,
                                                     edits, people, p)  # fmt: skip
    metrics = si.person_metrics(lines, p.monologue_gap_s)
    persist_lines(session, movie_id, lines, cands)

    resolved = sum(ln.dur for ln in lines if ln.key)
    total = sum(ln.dur for ln in lines) or 1.0
    by_src: dict[str, float] = {}
    for ln in lines:
        by_src[ln.source] = by_src.get(ln.source, 0.0) + ln.dur
    doc = {
        "params": plan["params"],
        "method": plan.get("asd_method"),
        "voice_backend": plan.get("voice_backend"),
        "resolved_share": round(resolved / total, 4),
        "talk_by_source": {k: round(v, 1) for k, v in by_src.items()},
        "lines_overridden": sum(1 for ln in lines if ln.source == "line"),
        "clusters": [c.__dict__ for c in clusters],
        "people": {
            k: {"key": k, "label": cands[k].label, "character": cands[k].character,
                "person_id": cands[k].person_id, "actor": cands[k].actor, **m}
            for k, m in sorted(metrics.items(), key=lambda kv: -kv[1]["dialogue_s"])
        },
        "edits": [o.__dict__ for o in outcomes],
    }  # fmt: skip
    _write_json(movie_dir / si.SPEAKERS_JSON, doc)
    return doc


def persist_lines(
    session: Any, movie_id: int, lines: list[si.Line], cands: dict[str, si.Candidate]
) -> None:
    from sqlalchemy import bindparam, select, update

    from amm.db.models import Utterance

    data = dict(session.execute(select(Utterance.id, Utterance.data)
                                .where(Utterance.movie_id == movie_id)).all())  # fmt: skip
    rows = []
    for ln in lines:
        c = cands.get(ln.key) if ln.key else None
        d = dict(data.get(ln.id) or {})
        d["speaker_id"] = {
            "key": ln.key,
            "label": c.label if c else None,
            "confidence": ln.confidence,
            "source": ln.source,
            "rationale": ln.rationale,
            "seen": {k: [round(m, 3), n] for k, (m, n) in sorted(ln.seen.items(),
                                                              key=lambda kv: -kv[1][0])[:3]},
            "coverage": round(ln.coverage, 3),
        }  # fmt: skip
        rows.append({"uid": ln.id, "pid": c.person_id if c else None,
                     "ch": (c.character or c.label) if c else None, "d": d})  # fmt: skip
    stmt = (
        update(Utterance)
        .where(Utterance.id == bindparam("uid"))
        .values(person_id=bindparam("pid"), character=bindparam("ch"), data=bindparam("d"))
    )
    conn = session.connection()
    for i in range(0, len(rows), 500):
        conn.execute(stmt, rows[i : i + 500])


def load_speakers(movie_dir: Path) -> dict[str, Any] | None:
    path = movie_dir / si.SPEAKERS_JSON
    return json.loads(path.read_text()) if path.is_file() else None


def rederive_after_speaker_edit(session: Any, movie_dir: Path, movie_id: int) -> dict[str, Any]:
    """Speakers, then characters (dialogue time feeds the lead ranking)."""
    from amm.services.faces_derive import CHARACTERS_PLAN, derive_characters

    doc = derive_speakers(session, movie_dir, movie_id)
    if (movie_dir / CHARACTERS_PLAN).is_file():
        derive_characters(session, movie_dir, movie_id)
    return doc
