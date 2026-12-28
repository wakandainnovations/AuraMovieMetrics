"""Reference scenes, songs and score cues for the Director Studio (P27).

**Which films.** Tiers, best first: benchmark films marked `hit`, any benchmark film that is not a
flop, then every analysed film. The first tier with enough scenes of the declared type is used and
named in the review (`basis`), so nobody mistakes "your own library" for "hit films".

**What is compared.** Each reference is cut out of its film and measured by `clip_measure`, the
same way as the clip. Measurements are cached per film in `$AMM_DATA_DIR/_studio/refs/`, keyed by
the film's analysis, the rubrics and studio.yaml.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select

from amm.core.storage import atomic_output, movie_dir
from amm.db.models import Benchmark, Movie, Scene, Song, StageRun
from amm.services import audience_model as am
from amm.services import clip_measure as cm

log = logging.getLogger(__name__)

STUDIO_DIR = "_studio"
CREDIT_REGIONS = ("opening_credits", "title_card", "end_credits")
BASIS_LABEL = {
    "hits": "hit films in your benchmark library",
    "benchmarks": "benchmark films (not only hits)",
    "library": "analysed films in your library (none marked as a hit)",
    "none": "no reference scenes",
}


@dataclass
class Ref:
    """One reference: where it is, and its criteria (as `clip_measure.score_criteria` rows)."""

    movie_id: int
    title: str
    label: str | None  # hit | average | unknown | None = not a benchmark film
    kind: str  # scene | song | bgm
    idx: int
    start_s: float
    end_s: float
    summary: str | None
    criteria: list[dict[str, Any]]
    extra: dict[str, Any] = field(default_factory=dict)  # duration, drop offset, emotion mix…

    @property
    def value(self) -> float | None:
        return cm.total(self.criteria)[0]


@dataclass
class Pool:
    basis: str
    refs: list[Ref]

    @property
    def films(self) -> int:
        return len({r.movie_id for r in self.refs})

    def view(self, thin: int) -> dict[str, Any]:
        return {
            "basis": self.basis,
            "label": BASIS_LABEL[self.basis],
            "n": len(self.refs),
            "films": self.films,
            "thin": len(self.refs) < thin,
        }


def tiers(s: Any, exclude: int) -> list[tuple[str, dict[int, tuple[str, str | None]]]]:
    """[(basis, {movie_id: (title, label)})], best first."""
    films = {
        int(i): str(t)
        for i, t in s.execute(
            select(Movie.id, Movie.title).where(
                Movie.kind == "film",
                Movie.id != exclude,
                Movie.id.in_(select(Scene.movie_id).where(Scene.scores != {})),
            )
        )
    }
    labels = {
        int(m): str(lab)
        for m, lab in s.execute(
            select(Benchmark.movie_id, Benchmark.label).where(Benchmark.active.is_(True))
        )
        if int(m) in films
    }
    return [
        ("hits", {m: (films[m], lab) for m, lab in labels.items() if lab == "hit"}),
        ("benchmarks", {m: (films[m], lab) for m, lab in labels.items() if lab != "flop"}),
        ("library", {m: (t, labels.get(m)) for m, t in films.items()}),
    ]


def scenes_of_type(s: Any, movie_ids: list[int], scene_type: str, cfg: Any) -> list[Scene]:
    """Scenes of these films that are a `scene_type`, most confident first."""
    out: list[tuple[float, Scene]] = []
    if not movie_ids:
        return []
    for sc in s.scalars(select(Scene).where(Scene.movie_id.in_(movie_ids))):
        if sc.region in CREDIT_REGIONS or sc.end_s - sc.start_s < cfg.min_scene_s:
            continue
        conf = max(
            (
                float(t.get("confidence") or 0)
                for t in sc.scene_types or []
                if isinstance(t, dict) and t.get("type") == scene_type
            ),
            default=0.0,
        )
        if conf >= cfg.min_type_confidence:
            out.append((conf, sc))
    out.sort(key=lambda x: (-x[0], x[1].movie_id, x[1].idx))
    return [sc for _, sc in out[: cfg.max_refs]]


def _pick(options: list[tuple[str, list[Any]]], min_refs: int) -> tuple[str, list[Any]]:
    """The first tier with enough references, else the best-filled one (earlier wins ties)."""
    for basis, rows in options:
        if len(rows) >= min_refs:
            return basis, rows
    basis, rows = max(options, key=lambda x: len(x[1]), default=("none", []))
    return (basis, rows) if rows else ("none", [])


# --------------------------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------------------------
class RefCache:
    """`refs/<movie_id>.json`: {"key": …, "items": {"<kind>:<type>:<scene idx>": Ref json}}."""

    def __init__(self, s: Any, data_dir: Path, params_key: str) -> None:
        self.s, self.dir, self.params_key = s, data_dir / STUDIO_DIR / "refs", params_key
        self.docs: dict[int, dict[str, Any]] = {}
        self.dirty: set[int] = set()

    def key(self, movie_id: int) -> str:
        from amm.taxonomy.audience import audience_hash, rubrics_hash
        from amm.taxonomy.studio import studio_hash

        runs = self.s.execute(
            select(StageRun.id)
            .where(StageRun.movie_id == movie_id, StageRun.status == "done")
            .order_by(StageRun.id.desc())
            .limit(1)
        ).scalar()
        raw = [cm.MEASURE_VERSION, runs, audience_hash(), rubrics_hash(), studio_hash(),
               self.params_key]  # fmt: skip
        return hashlib.sha256(json.dumps(raw).encode()).hexdigest()[:16]

    def doc(self, movie_id: int) -> dict[str, Any]:
        if movie_id not in self.docs:
            key, f = self.key(movie_id), self.dir / f"{movie_id}.json"
            got: dict[str, Any] = {}
            if f.is_file():
                try:
                    got = json.loads(f.read_text("utf-8"))
                except (OSError, json.JSONDecodeError):
                    got = {}
            self.docs[movie_id] = got if got.get("key") == key else {"key": key, "items": {}}
        return self.docs[movie_id]

    def get(self, movie_id: int, item: str, make: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        items: dict[str, Any] = self.doc(movie_id)["items"]
        if item not in items:
            items[item] = make()
            self.dirty.add(movie_id)
        out: dict[str, Any] = items[item]
        return out

    def save(self) -> None:
        for mid in self.dirty:
            with atomic_output(self.dir / f"{mid}.json") as tmp:
                tmp.write_text(json.dumps(self.docs[mid], ensure_ascii=False), "utf-8")
        self.dirty.clear()


# --------------------------------------------------------------------------------------------
# pools
# --------------------------------------------------------------------------------------------
def scene_extra(m: cm.Measured, scene_type: str) -> dict[str, Any]:
    """What findings compare besides the criteria."""
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    got = cm.drop_offset(m.ctx, tax.key_role.get(scene_type), tax.findings.sync_window_s)
    return {
        "duration_s": round(m.ctx.dur, 1),
        "drop_offset_s": None if got is None else round(got[1], 2),
        "families": (m.ctx.audience or {}).get("families") or {},
        "emb": None if m.emb is None else [round(float(x), 4) for x in m.emb],
    }


def scene_pool(
    s: Any,
    data_dir: Path,
    clip_movie_id: int,
    scene_type: str,
    group: str,  # scene | bgm
    params: am.Params,
    novelty_window_s: float,
    progress: Callable[[float], None] = lambda f: None,
) -> Pool:
    from amm.taxonomy.studio import load_studio

    cfg = load_studio().benchmark
    options: list[tuple[str, list[Any]]] = []
    names: dict[int, tuple[str, str | None]] = {}
    for basis, films in tiers(s, clip_movie_id):
        rows = scenes_of_type(s, list(films), scene_type, cfg)
        if group == "bgm":  # only scenes that have a score cue to compare with
            rows = [sc for sc in rows if _has_cue(s, sc)]
        names.update({k: v for k, v in films.items() if k not in names})
        options.append((basis, rows))
    basis, rows = _pick(options, cfg.min_refs)
    cache = RefCache(s, data_dir, json.dumps([params.__dict__, novelty_window_s], default=str))
    criteria = cm.criteria_for(scene_type, group)
    bundles: dict[int, cm.Bundle] = {}

    def make(sc: Scene) -> dict[str, Any]:
        mid = int(sc.movie_id)
        if mid not in bundles:
            bundles.clear()  # one film in memory at a time
            bundles[mid] = cm.load_bundle(s, movie_dir(data_dir, mid), mid)
        bd = bundles[mid]
        a, b = float(sc.start_s), float(sc.end_s)
        if group == "bgm":
            span = cm.cue_span(bd, a, b)
            if span is None or span[1] - span[0] < cfg.min_cue_s:
                return {}
            m = cm.measure_cue(bd, *span, scene_type)
            a, b = span
            extra: dict[str, Any] = {"duration_s": round(b - a, 1)}
        else:
            m = cm.measure_scene(bd, sc, scene_type, params, novelty_window_s)
            extra = scene_extra(m, scene_type)
        return {
            "start_s": round(a, 2),
            "end_s": round(b, 2),
            "summary": sc.summary,
            "criteria": cm.score_criteria(m.ctx, criteria),
            "extra": {**extra, "emb_model": bd.emb_model},
        }

    refs = []
    order = sorted(rows, key=lambda sc: (sc.movie_id, sc.idx))
    for i, sc in enumerate(order):
        got = cache.get(
            int(sc.movie_id),
            f"{group}:{scene_type}:{sc.idx}",
            lambda sc=sc: make(sc),  # type: ignore[misc]
        )
        if got:
            title, label = names[int(sc.movie_id)]
            refs.append(Ref(int(sc.movie_id), title, label, group, int(sc.idx), **got))
        progress((i + 1) / len(order))
    cache.save()
    return Pool(basis if refs else "none", refs)


def _has_cue(s: Any, sc: Scene) -> bool:
    from amm.db.models import BgmCue

    q = select(BgmCue.id).where(
        BgmCue.movie_id == sc.movie_id, BgmCue.end_s > sc.start_s, BgmCue.start_s < sc.end_s
    )
    return s.scalar(q.limit(1)) is not None


def song_criteria(scores: dict[str, Any], subscores: tuple[str, ...]) -> list[dict[str, Any]]:
    """A song's P15 criteria as one flat list. Each sub-score keeps its overall weight."""
    from amm.taxonomy.songs import load_songs

    overall: dict[str, float] = {str(k): v for k, v in load_songs().overall_weights.items()}
    out = []
    for name in subscores:
        rows = (scores.get(name) or {}).get("criteria") or []
        w = sum(float(r["weight"]) for r in rows) or 1.0
        for r in rows:
            out.append(
                {
                    **{k: r.get(k) for k in ("label", "value", "score", "mode", "target", "why")},
                    "id": r["id"],
                    "signal": r["id"],
                    "params": {},
                    "weight": round(float(overall[name]) * float(r["weight"]) / w, 4),
                    "detail": f"{r.get('signal')} {r['value']:g}"
                    if r.get("value") is not None
                    else f"no {r.get('signal')}",
                    "part": name,
                }
            )
    return out


def song_pool(s: Any, clip_movie_id: int, subscores: tuple[str, ...]) -> Pool:
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    options: list[tuple[str, list[Any]]] = []
    names: dict[int, tuple[str, str | None]] = {}
    for basis, films in tiers(s, clip_movie_id):
        names.update({k: v for k, v in films.items() if k not in names})
        q = select(Song).where(Song.movie_id.in_(list(films)), Song.scores != {})
        options.append((basis, list(s.scalars(q.order_by(Song.movie_id, Song.idx)))))
    basis, rows = _pick(options, tax.benchmark.min_refs)
    refs = [
        Ref(
            int(r.movie_id),
            names[int(r.movie_id)][0],
            names[int(r.movie_id)][1],
            "song",
            int(r.idx or 0),
            float(r.start_s),
            float(r.end_s),
            r.title,
            song_criteria(r.scores, subscores),
            {"duration_s": round(float(r.end_s - r.start_s), 1), "song_type": r.song_type},
        )
        for r in rows[: tax.benchmark.max_refs]
    ]
    return Pool(basis if refs else "none", refs)


# --------------------------------------------------------------------------------------------
# comparing
# --------------------------------------------------------------------------------------------
def percentile(x: float, ref: list[float]) -> float:
    """Share of the references below x, ties counted half (0..100)."""
    a = np.asarray(ref)
    return round(100.0 * float((a < x - 1e-9).mean() + 0.5 * (np.abs(a - x) <= 1e-9).mean()), 1)


def rate(rows: list[dict[str, Any]], pool: Pool, min_refs: int) -> list[dict[str, Any]]:
    """Each criterion with its percentile and the references' median. No percentile below
    `min_refs` references: two scenes are not a benchmark."""
    out = []
    for r in rows:
        same = [
            c
            for ref in pool.refs
            for c in ref.criteria
            if c["id"] == r["id"] and c.get("part") == r.get("part") and c["score"] is not None
        ]
        vals = [float(c["value"]) for c in same if c["value"] is not None]
        enough = len(same) >= min_refs
        out.append(
            {
                **r,
                "n_refs": len(same),
                "ref_median": round(float(np.median(vals)), 3) if vals and enough else None,
                "percentile": percentile(float(r["score"]), [float(c["score"]) for c in same])
                if enough and r["score"] is not None
                else None,
            }
        )
    return out


def closest(rows: list[dict[str, Any]], pool: Pool, cfg: Any) -> list[dict[str, Any]]:
    """The references most like the clip on the criteria both have (weighted RMS distance of the
    criterion scores)."""
    mine = {(r.get("part"), r["id"]): r for r in rows if r["score"] is not None}
    need = cfg.min_shared * sum(r["weight"] for r in mine.values())
    out = []
    for ref in pool.refs:
        shared = [
            (mine[k], c)
            for c in ref.criteria
            if c["score"] is not None and (k := (c.get("part"), c["id"])) in mine
        ]
        w = sum(a["weight"] for a, _ in shared)
        if not shared or w < need:
            continue
        d = (sum(a["weight"] * (a["score"] - c["score"]) ** 2 for a, c in shared) / w) ** 0.5
        gaps = sorted(shared, key=lambda x: abs(x[0]["score"] - x[1]["score"]))
        out.append(
            {
                "movie_id": ref.movie_id,
                "title": ref.title,
                "label": ref.label,
                "kind": ref.kind,
                "idx": ref.idx,
                "start_s": ref.start_s,
                "end_s": ref.end_s,
                "summary": ref.summary,
                "score": ref.value,
                "similarity": round(max(0.0, 100.0 - d), 1),
                "alike": [a["label"] for a, _ in gaps[:2]],
                "differs": [
                    a["label"] for a, c in reversed(gaps[-2:]) if abs(a["score"] - c["score"]) >= 15
                ],
            }
        )
    out.sort(key=lambda x: -x["similarity"])
    return out[: cfg.closest]
