"""Identity → characters from saved files, shared by the `identity` / `characters` stages and the
API (re-derive after a cluster edit, no models).

Plans hold each stage's parameters, so the API uses the same values the stage ran with:
`faces/identity_plan.json` (identity params, film length) and `faces/characters_plan.json`
(character params, fps).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from amm.core.storage import atomic_output
from amm.services import face_identity as fi
from amm.services.characters import (
    CHARACTERS_JSON,
    SERIES_KEY,
    CharacterParams,
    CharacterRow,
    build_characters,
    people_series,
    persist_characters,
    scene_face_stats,
)

CHARACTERS_PLAN = "faces/characters_plan.json"


class FacesNotReady(RuntimeError):
    """The faces chain has not produced what this needs yet."""


@dataclass
class IdentityResult:
    clusters: list[fi.ClusterIdentity]
    outcomes: list[fi.EditOutcome]
    people: dict[int, str]


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_output(path) as tmp:
        Path(tmp).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))


def person_names(session: Any, ids: set[int]) -> dict[int, str]:
    from sqlalchemy import select

    from amm.db.models import Person

    if not ids:
        return {}
    return {int(i): str(n) for i, n in session.execute(
        select(Person.id, Person.name).where(Person.id.in_(ids)))}  # fmt: skip


def derive_identity(session: Any, movie_dir: Path, movie_id: int) -> IdentityResult:
    plan_path = movie_dir / fi.IDENTITY_PLAN
    if not plan_path.is_file() or not (movie_dir / fi.CLUSTERS_JSON).is_file():
        raise FacesNotReady("face identity has not been computed for this movie yet")
    plan = json.loads(plan_path.read_text())
    p = fi.IdentityParams.from_dict(plan["params"])
    td = fi.load_track_data(movie_dir)
    refs = fi.load_references(movie_dir / fi.REFERENCES_NPZ)
    cast = fi.load_cast(session, movie_id)
    edits = fi.load_edits(session, movie_id)
    wanted = {c.person_id for c in cast} | {
        int(v["person_id"]) for _, v in edits if v.get("op") == "assign" and v.get("person_id")
    }
    people = person_names(session, wanted)
    utts = fi.load_utterances(session, movie_id)
    clusters, outcomes = fi.identify(td, refs, cast, utts, edits, p, float(plan["film_s"]), people)
    fi.persist_identity(session, movie_id, td, clusters)
    _write_json(
        movie_dir / fi.IDENTITY_JSON,
        {
            "params": plan["params"],
            "references": plan.get("references", {}),
            "clusters": [c.to_json() for c in clusters],
            "edits": [o.__dict__ for o in outcomes],
        },
    )
    return IdentityResult(clusters, outcomes, people)


def load_identity(movie_dir: Path) -> list[fi.ClusterIdentity]:
    doc = json.loads((movie_dir / fi.IDENTITY_JSON).read_text())
    out = []
    for c in doc["clusters"]:
        keep = {k: v for k, v in c.items() if k in fi.ClusterIdentity.__dataclass_fields__}
        out.append(fi.ClusterIdentity(**keep))
    return out


def derive_characters(
    session: Any,
    movie_dir: Path,
    movie_id: int,
    identity: IdentityResult | None = None,
    stage_version: str | None = None,
) -> tuple[list[CharacterRow], dict[str, Any]]:
    import pyarrow.parquet as pq
    from sqlalchemy import select

    from amm.db.models import Region, Scene, Shot
    from amm.services.series import write_series

    plan_path = movie_dir / CHARACTERS_PLAN
    if not plan_path.is_file():
        raise FacesNotReady("characters have not been computed for this movie yet")
    plan = json.loads(plan_path.read_text())
    p = CharacterParams.from_dict(plan["params"])
    fps = float(plan["fps"])
    n_frames = int(plan["n_frames"])

    clusters = identity.clusters if identity else load_identity(movie_dir)
    td = fi.load_track_data(movie_dir)
    spans = {int(t): (float(a), float(b))
             for t, a, b in zip(td.track_id, td.start_s, td.end_s, strict=True)}  # fmt: skip
    cast = fi.load_cast(session, movie_id)
    people = person_names(session, {c.person_id for c in clusters if c.person_id is not None})
    scenes = [{"idx": r.idx, "start_s": r.start_s, "end_s": r.end_s}
              for r in session.scalars(select(Scene).where(Scene.movie_id == movie_id)
                                       .order_by(Scene.idx))]  # fmt: skip
    region_rows = session.scalars(select(Region).where(Region.movie_id == movie_id))
    regions = [{"kind": r.kind, "start_s": r.start_s, "end_s": r.end_s} for r in region_rows]
    utts = fi.load_utterances(session, movie_id)
    shots = [(float(a), float(b)) for a, b in session.execute(
        select(Shot.start_s, Shot.end_s).where(Shot.movie_id == movie_id)
        .order_by(Shot.start_s))]  # fmt: skip
    from amm.services.speaker_derive import load_speakers

    speakers = load_speakers(movie_dir)
    rows, summary = build_characters(clusters, spans, cast, people, scenes, utts, regions, p,
                                     shots, speakers)  # fmt: skip
    ids = persist_characters(session, movie_id, rows, summary)

    # per-frame people series + per-scene face counts
    tp = pq.read_table(movie_dir / "faces/tracks.parquet", columns=["frame", "track"])
    frames = tp.column("frame").to_numpy()
    tracks = tp.column("track").to_numpy()
    all_frames = pq.read_table(movie_dir / "faces/detections.parquet",
                               columns=["frame"]).column("frame").to_numpy()  # fmt: skip
    char_of_track = {t: ids[r.key] for r in rows for t in r.tracks}
    leads = {ids[r.key] for r in rows if r.is_lead}
    scene_face_stats(summary["scenes"], all_frames, fps)
    if n_frames:
        cols = people_series(frames, tracks, all_frames, char_of_track, leads, n_frames)
        write_series(session, movie_dir, movie_id, SERIES_KEY, np.arange(n_frames) / fps, cols,
                     resolution_hz=fps, stage_version=stage_version)  # fmt: skip
    for s in summary["scenes"]:
        s["characters"] = [{**c, "id": ids[c["key"]]} for c in s["characters"]]
    _write_json(
        movie_dir / CHARACTERS_JSON,
        {
            "params": plan["params"],
            "characters": [
                {"id": ids[r.key], "key": r.key, "label": r.label, "name": r.name,
                 "person_id": r.person_id, "screen_s": round(r.screen_s, 2),
                 "shot_s": round(r.shot_s, 2), "rank": r.rank,
                 "is_lead": r.is_lead, "lead_role": r.lead_role, "scenes": r.scenes,
                 "dialogue_s": round(r.dialogue_s, 2), "dialogue": r.dialogue,
                 "score_parts": r.score_parts,
                 "rationale": r.rationale}
                for r in rows
            ],
            **summary,
        },
    )  # fmt: skip
    return rows, summary


def rederive(session: Any, movie_dir: Path, movie_id: int) -> IdentityResult:
    """After a cluster edit: identity, speakers (faces → voices), then characters, each when its
    stage has run."""
    from amm.services.speaker_derive import SPEAKER_PLAN_FILE, derive_speakers

    res = derive_identity(session, movie_dir, movie_id)
    if (movie_dir / SPEAKER_PLAN_FILE).is_file() and (movie_dir / "speaker/asd.parquet").is_file():
        derive_speakers(session, movie_dir, movie_id)
    if (movie_dir / CHARACTERS_PLAN).is_file():
        derive_characters(session, movie_dir, movie_id, res)
    return res
