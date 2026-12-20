"""The Screening Room's moments feed (P16): one time-sorted list of the film's notable events,
gathered from what earlier stages wrote, with thresholds in `taxonomy/screening.yaml`.

Categories:
* `reaction`: virtual-audience reaction markers (P14) and attention-drop windows (`drop`).
* `line`: high-impact dialogue (P13 line impact: punch, humor, quotable, threat).
* `bgm_drop`: background-score drops (P06).
* `scene`: entries into notable scene types (P13: hero intro, interval block, fight, …).
* `song`: song starts (P15).

Each moment keeps a `why` (what put it in the feed) and its `strength` (0-1), so the UI can
explain it. Same-category moments closer than `merge_within_s` collapse into the stronger one.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from amm.services import segments as segsvc
from amm.taxonomy.screening import ScreeningTaxonomy

CATEGORIES = ("reaction", "line", "bgm_drop", "scene", "song")


@dataclass
class Moment:
    t: float
    end_s: float
    category: str
    kind: str
    label: str
    strength: float
    why: str
    scene_idx: int | None = None
    ref: str | None = None  # the source segment id
    data: dict[str, Any] = field(default_factory=dict)


def _scene_idx_at(scenes: list[segsvc.Segment], t: float) -> int | None:
    for s in scenes:
        if s.start_s <= t < s.end_s:
            idx = s.data.get("idx")
            return int(idx) if isinstance(idx, int) else None
    return None


def collect(
    session: Session,
    movie_id: int,
    base: Path,
    tx: ScreeningTaxonomy,
    duration_s: float | None = None,
) -> list[Moment]:
    cfg = tx.moments
    lim = 100_000
    scenes, _ = segsvc.db_segments(session, movie_id, "scene", None, None, lim)
    out: list[Moment] = []

    # reactions + attention drops
    for r in segsvc.reaction_segments(base):
        p = float(r.data.get("p") or 0)
        if r.group == "drop":
            if p < cfg.reactions.drop_min_p:
                continue
            why = str(r.data.get("why") or "attention-drop risk")
            out.append(Moment(r.start_s, r.end_s, "reaction", "drop", "Attention drop", p, why,
                              ref=r.id))  # fmt: skip
        elif p >= cfg.reactions.min_p:
            out.append(Moment(r.start_s, r.end_s, "reaction", r.group or "reaction",
                              r.label or "Reaction", p,
                              str(r.data.get("why") or f"p = {p:.2f}"), ref=r.id))  # fmt: skip

    # high-impact lines
    utts, _ = segsvc.db_segments(session, movie_id, "utterance", None, None, lim)
    for u in utts:
        imp = u.data.get("impact") or {}
        kinds: dict[str, float] = imp.get("kinds") or {}
        top = imp.get("top") or (max(kinds, key=lambda k: kinds[k]) if kinds else None)
        spec = cfg.lines.kinds.get(str(top)) if top else None
        v = float(kinds.get(str(top), 0) or 0) if top else 0.0
        if spec is None or v < spec.min:
            continue
        text = u.data.get("text_en") or u.label or ""
        who = u.data.get("character")
        out.append(Moment(u.start_s, u.end_s, "line", str(top), spec.label, v,
                          str(imp.get("why") or f"{top} {v:.2f}"), ref=u.id,
                          data={"text": text, "speaker": who}))  # fmt: skip

    # BGM drops: above the floor, then the strongest `max_per_hour` of them
    drops, _ = segsvc.db_segments(session, movie_id, "bgm_drop", None, None, lim)
    drops = [d for d in drops if float(d.data.get("rise") or 0) >= cfg.bgm_drops.min_rise]
    if cfg.bgm_drops.max_per_hour and duration_s:
        keep = max(1, math.ceil(cfg.bgm_drops.max_per_hour * duration_s / 3600))
        drops = sorted(drops, key=lambda d: -float(d.data.get("rise") or 0))[:keep]
    for d in drops:
        rise = float(d.data.get("rise") or 0)
        theme = d.data.get("theme_id")
        out.append(Moment(d.start_s, d.end_s, "bgm_drop", "bgm_drop", "BGM drop",
                          min(1.0, rise),
                          f"score energy rises {rise:.2f}"
                          + (f" (theme {theme})" if theme is not None else ""),
                          ref=d.id, data={"theme_id": theme}))  # fmt: skip

    # scene-type entries
    wanted = set(cfg.scene_types.types)
    for s in scenes:
        types = s.data.get("scene_types") or []
        top = types[0] if types else None
        if not top or top.get("type") not in wanted:
            continue
        conf = float(top.get("confidence") or 0)
        if conf < cfg.scene_types.min_confidence:
            continue
        label = str(top.get("label") or top["type"]).replace("_", " ")
        out.append(Moment(s.start_s, s.end_s, "scene", str(top["type"]), label, conf,
                          str(top.get("why") or f"scene type {top['type']} ({conf:.2f})"),
                          ref=s.id))  # fmt: skip

    # songs
    if cfg.songs:
        songs, _ = segsvc.db_segments(session, movie_id, "song", None, None, lim)
        for g in songs:
            overall = g.data.get("overall")
            out.append(Moment(g.start_s, g.end_s, "song", "song", g.label or "Song",
                              float(overall) / 100 if isinstance(overall, int | float) else 0.5,
                              "song start", ref=g.id, data={"idx": g.data.get("idx")}))  # fmt: skip

    out = merge_close(out, cfg.merge_within_s)
    for m in out:
        m.scene_idx = _scene_idx_at(scenes, m.t)
    return out


def merge_close(items: list[Moment], within_s: float) -> list[Moment]:
    """Same category and kind within `within_s` of the kept one → keep the stronger."""
    items = sorted(items, key=lambda m: (m.t, -m.strength))
    kept: list[Moment] = []
    last: dict[tuple[str, str], int] = {}
    for m in items:
        key = (m.category, m.kind)
        j = last.get(key)
        if j is not None and m.t - kept[j].t < within_s:
            if m.strength > kept[j].strength:
                kept[j] = m
            continue
        last[key] = len(kept)
        kept.append(m)
    kept.sort(key=lambda m: m.t)
    return kept


def to_json(m: Moment) -> dict[str, Any]:
    d = asdict(m)
    d["t"] = round(m.t, 3)
    d["end_s"] = round(m.end_s, 3)
    d["strength"] = round(m.strength, 3)
    return d
