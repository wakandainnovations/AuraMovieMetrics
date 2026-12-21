"""The film's segments as social targets (P18): first half, second half, interval, climax, songs
and BGM, with their spans and scenes. The halves split where the scorecard splits them (the
audience model's interval point, else P13's interval block, else the story's midpoint); the
interval and climax are P13's key segments or scene types, else `social.yaml` fallbacks."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from amm.services.social_link import SceneT, Segment, SongT

LABELS = {
    "first_half": "First half",
    "second_half": "Second half",
    "interval": "Interval block",
    "climax": "Climax",
    "songs": "Songs",
    "bgm": "Background score",
}


def build_segments(
    scenes: Sequence[SceneT],
    songs: Sequence[SongT],
    story: dict[str, Any],
    interval_s: float | None,
    duration: float,
    tax: Any,
) -> dict[str, Segment]:
    L = tax.link
    story_scenes = [s for s in scenes] or []
    if story_scenes:
        a, b = story_scenes[0].start, story_scenes[-1].end
    else:
        a, b = 0.0, duration
    keys = story.get("key_segments") or []

    def _key(kind: str) -> tuple[float, float] | None:
        for k in keys:
            if (
                k.get("kind") == kind
                and k.get("start_s") is not None
                and k.get("end_s") is not None
            ):
                return float(k["start_s"]), float(k["end_s"])
        return None

    if interval_s and a < interval_s < b:
        split = float(interval_s)
    elif (ib := _key("interval_block")) is not None:
        split = ib[1]
    else:
        split = a + (b - a) / 2

    def _in(lo: float, hi: float) -> list[int]:
        return [
            s.id
            for s in scenes
            if s.start < hi
            and s.end > lo
            and (min(s.end, hi) - max(s.start, lo)) > 0.5 * (s.end - s.start)
        ]

    out: dict[str, Segment] = {
        "first_half": Segment("first_half", LABELS["first_half"], a, split, _in(a, split)),
        "second_half": Segment("second_half", LABELS["second_half"], split, b, _in(split, b)),
    }
    # interval block
    iv = _key("interval_block")
    if iv is None:
        typed = [s for s in scenes if set(s.types) & set(L.interval_types)]
        if typed:
            iv = (min(s.start for s in typed), max(s.end for s in typed))
        elif split:
            near = [s for s in scenes if split - L.interval_window_s <= s.end <= split + 1]
            if near:
                iv = (near[0].start, near[-1].end)
    if iv:
        out["interval"] = Segment("interval", LABELS["interval"], iv[0], iv[1], _in(*iv))
    # climax
    cl = _key("climax")
    if cl is None:
        typed = [s for s in scenes if set(s.types) & set(L.climax_types)]
        if typed:
            cl = (min(s.start for s in typed), max(s.end for s in typed))
        else:
            cl = (b - L.climax_share * (b - a), b)
    out["climax"] = Segment("climax", LABELS["climax"], cl[0], cl[1], _in(*cl))
    if songs:
        ids = sorted({sid for g in songs for sid in _in(g.start, g.end)})
        out["songs"] = Segment(
            "songs", LABELS["songs"], min(g.start for g in songs), max(g.end for g in songs), ids
        )
    out["bgm"] = Segment("bgm", LABELS["bgm"], a, b, [])
    return out
