"""Running the tuner over every analysed film (P18): gathers per-scene samples (features from the
stored scores and `audience/steps.parquet`, targets from `validation_results` and annotations),
fits each kind (services/tuning.py) and stores proposals as `model_versions` rows. Activation
writes the overlay the stages read and marks the version active (rolling back = activating
`baseline`, i.e. clearing the overlay)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.core.config import Settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, ModelVersion, Movie, Scene, ValidationResult
from amm.services import tuning as tu

KINDS = ("scene_emotion", "audience_stimulus")


def baselines() -> dict[str, dict[str, float]]:
    from amm.pipeline.profiles import load_pipeline_config
    from amm.taxonomy.audience import load_audience

    stim = dict(load_pipeline_config().data.stages["audience_model"]["stimulus"])
    return {
        "scene_emotion": {k: float(v) for k, v in load_audience().scores.emotion.items()},
        "audience_stimulus": {k: float(v) for k, v in stim.items()},
    }


def _pct(vals: dict[Any, float]) -> dict[Any, float]:
    """Within-film percentile (0..1), so films with different scene counts pool fairly."""
    from scipy.stats import rankdata

    if len(vals) < 2:
        return {k: 0.5 for k in vals}
    keys = list(vals)
    r = rankdata([vals[k] for k in keys])
    return {k: float((x - 1) / (len(keys) - 1)) for k, x in zip(keys, r, strict=True)}


def _steps_features(settings: Settings, movie_id: int) -> dict[int, dict[str, float]]:
    """Per scene idx: the mean of each stimulus feature over its steps."""
    import pyarrow.parquet as pq

    p = movie_dir(settings.amm_data_dir, movie_id) / "audience" / "steps.parquet"
    if not p.is_file():
        return {}
    tab = pq.read_table(p)
    cols = [c for c in tab.column_names if c.startswith("f_")]
    if "scene" not in tab.column_names or not cols:
        return {}
    sc = tab.column("scene").to_numpy()
    out: dict[int, dict[str, float]] = {}
    arrs = {c[2:]: tab.column(c).to_numpy().astype(float) for c in cols}
    for idx in np.unique(sc):
        if idx < 0:
            continue
        m = sc == idx
        out[int(idx)] = {k: float(np.nanmean(v[m])) for k, v in arrs.items()}
    return out


def gather(session: Session, settings: Settings, tax: Any) -> dict[str, list[tu.Sample]]:
    """Samples per kind across every film with validation rows or annotations."""
    # movie → metric → scene id → observed
    vr: dict[int, dict[str, dict[int, float]]] = defaultdict(lambda: defaultdict(dict))
    for r in session.scalars(
        select(ValidationResult).where(ValidationResult.target_type == "scene")
    ):
        if r.observed is not None and r.target_id is not None:
            vr[r.movie_id][r.metric][r.target_id] = float(r.observed)
    ratings: dict[int, dict[int, float]] = defaultdict(dict)
    movies = set(vr)
    anns = list(
        session.scalars(
            select(Annotation).where(Annotation.target_type.in_(("scene_emotion", "scene_score")))
        )
    )
    films = set(session.scalars(select(Movie.id).where(Movie.kind == "film")))
    movies = (movies | {a.movie_id for a in anns}) & films  # P27 clips have no film to rank in
    out: dict[str, list[tu.Sample]] = {k: [] for k in KINDS}
    for mid in sorted(movies):
        scenes = list(
            session.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
        )
        by_t = [(s.id, float(s.start_s), float(s.end_s)) for s in scenes]
        for a in anns:
            if a.movie_id != mid:
                continue
            nv = a.new_value or {}
            if a.target_type == "scene_emotion" and a.field == "rating" and a.at_s is not None:
                sid = next((i for i, lo, hi in by_t if lo <= a.at_s < hi), None)
                if sid is not None and isinstance(nv.get("intensity"), (int, float)):
                    ratings[mid][sid] = float(nv["intensity"])
            elif (
                a.target_type == "scene_score"
                and a.field == "emotion"
                and a.target_id is not None
                and isinstance(nv.get("value"), (int, float))
            ):
                ratings[mid].setdefault(int(a.target_id), float(nv["value"]) / 20.0)
        targets: dict[str, dict[int, float]] = {
            "approval": _pct(vr[mid].get("approval", {})) if vr[mid].get("approval") else {},
            "buzz": _pct(vr[mid].get("buzz", {})) if vr[mid].get("buzz") else {},
            "rating": _pct(ratings[mid]) if ratings[mid] else {},
        }
        feats = _steps_features(settings, mid)
        for s in scenes:
            t = {k: v[s.id] for k, v in targets.items() if s.id in v}
            if not t:
                continue
            inp = ((s.scores or {}).get("emotion") or {}).get("inputs") or {}
            ii, p90, rp = (
                inp.get("induced_intensity"),
                inp.get("engagement_p90"),
                inp.get("reaction_peak"),
            )
            out["scene_emotion"].append(
                tu.Sample(
                    f"{mid}:scene:{s.id}",
                    {
                        "induced_intensity": None if ii is None else float(ii) / 100.0,
                        "engagement_p90": None if p90 is None else float(p90) / 100.0,
                        "reaction_peak": None if rp is None else float(rp),
                    },
                    t,
                )
            )
            f = feats.get(int(s.idx))
            if f:
                out["audience_stimulus"].append(tu.Sample(f"{mid}:scene:{s.id}", dict(f), t))
    return out


def run(
    session: Session, settings: Settings, kinds: tuple[str, ...] = KINDS, note: str | None = None
) -> list[ModelVersion]:
    from amm.taxonomy.social import load_social

    tax = load_social()
    t = tax.tune
    samples = gather(session, settings, tax)
    base = baselines()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = []
    for kind in kinds:
        k = t.kinds.get(kind)
        if k is None:
            continue
        tw: dict[str, float] = {
            str(tg): (t.annotation_weight if tg == "rating" else 1.0) for tg in k.targets
        }
        model = tu.weighted_mean_model if kind == "scene_emotion" else tu.power_mean_model
        b = {kk: v for kk, v in base[kind].items()}
        rep = tu.propose(
            kind,
            samples[kind],
            b,
            model,
            target_weights=tw,
            l2=t.l2,
            max_ratio=t.max_weight_ratio,
            accept_gain=t.accept_gain,
            min_samples=k.min_samples or t.min_samples,
        )
        rep["movies"] = sorted({s.key.split(":")[0] for s in samples[kind]})
        mv = ModelVersion(
            kind=kind,
            version=f"{kind}-{stamp}",
            status="proposed" if rep["status"] != "insufficient" else "insufficient",
            weights=rep["weights"],
            baseline=b,
            report=rep,
            n_samples=len(samples[kind]),
            note=note,
        )
        session.add(mv)
        rows.append(mv)
    session.flush()
    return rows


def activate(session: Session, settings: Settings, version_id: int) -> ModelVersion:
    mv = session.get(ModelVersion, version_id)
    if mv is None or mv.kind not in KINDS:  # audience_rating (P22) has its own activate
        raise KeyError(version_id)
    for other in session.scalars(
        select(ModelVersion).where(ModelVersion.kind == mv.kind, ModelVersion.status == "active")
    ):
        other.status = "retired"
    mv.status = "active"
    mv.activated_at = datetime.now().astimezone()
    tu.write_active(
        mv.kind, mv.version, {k: float(v) for k, v in mv.weights.items()}, settings.amm_data_dir
    )
    return mv


def rollback(session: Session, settings: Settings, kind: str) -> None:
    """Back to the YAML weights for `kind`."""
    for other in session.scalars(
        select(ModelVersion).where(ModelVersion.kind == kind, ModelVersion.status == "active")
    ):
        other.status = "retired"
    tu.write_active(kind, None, None, settings.amm_data_dir)


def versions(session: Session, settings: Settings) -> dict[str, Any]:
    rows = list(
        session.scalars(
            select(ModelVersion)
            .where(ModelVersion.kind.in_(KINDS))
            .order_by(ModelVersion.created_at.desc(), ModelVersion.id.desc())
        )
    )
    active = tu.active_doc(settings.amm_data_dir)
    return {
        "active": {k: v.get("version") for k, v in active.items()},
        "baselines": baselines(),
        "versions": [
            {
                "id": r.id,
                "kind": r.kind,
                "version": r.version,
                "status": r.status,
                "weights": r.weights,
                "baseline": r.baseline,
                "n_samples": r.n_samples,
                "note": r.note,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "activated_at": r.activated_at.isoformat() if r.activated_at else None,
                "report": {
                    k: (r.report or {}).get(k)
                    for k in (
                        "status",
                        "rationale",
                        "gain_loo",
                        "changes",
                        "before",
                        "after",
                        "movies",
                        "target_weights",
                    )
                },
            }
            for r in rows
        ],
    }
