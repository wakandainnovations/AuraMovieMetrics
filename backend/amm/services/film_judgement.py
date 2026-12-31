"""How well a film's story, direction, supporting cast, emotion, visuals, action, comedy and
villain work (0-100 each): what no single scene shows. An LLM reads the scene-by-scene record with
the whole dialogue and scores the criteria of taxonomy/judgement.yaml. What has to be seen
(direction, visuals, action) is judged in a call of its own from contact sheets of the key scenes.
The first four feed the rating (movie_scorecard).

The record leaves out the title, the actors and everything known after a release, so the score
cannot lean on a film's reputation.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

import numpy as np
from pydantic import BaseModel, field_validator, model_validator

from amm.llm.prompts import Prompt
from amm.llm.provider import (
    ImagePart,
    LLMProvider,
    Part,
    TextPart,
    UserContent,
    call_json,
    purpose_config,
)
from amm.llm.schema import strict_schema
from amm.services.movie_synthesis import film_stats, notable_lines
from amm.services.story_evidence import FilmEvidence, tc
from amm.services.story_roles import scene_digest
from amm.taxonomy.judgement import JudgementTaxonomy

PURPOSE = "film_judgement"
DIRECTION = "direction_judgement"  # the aspects judged with frames
HALVES = "halves_judgement"  # the aspects about one half
JUDGEMENT_JSON = "story/judgement.json"


class CriterionScore(BaseModel):
    id: str
    reason: str
    scenes: list[int]
    score: float

    @field_validator("score")
    @classmethod
    def _bound(cls, v: float) -> float:
        return min(10.0, max(0.0, v))


class Judgement(BaseModel):
    scores: list[CriterionScore]


def answer_model(tx: JudgementTaxonomy) -> type[Judgement]:
    """The answer to the aspects of `tx`. A criterion left out would shift the score without a
    word. Checked here, so that such an answer is asked again and never cached."""
    want = [f"{a}.{c}" for a, x in tx.aspects.items() for c in x.criteria]

    class Complete(Judgement):
        @model_validator(mode="after")
        def _complete(self) -> Complete:
            got = {s.id for s in self.scores}
            if missing := [k for k in want if k not in got]:
                raise ValueError(f"the judgement left out {', '.join(missing)}")
            return self

    return Complete


# --------------------------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------------------------
def _characters(ev: FilmEvidence, story: Mapping[str, Any]) -> str:
    role = {r.get("character_id"): r["role"] for r in story.get("roles") or []}
    out = [
        f"- {c.name}: {role.get(c.id, 'no story role')}; on screen {c.screen_s / 60:.0f} min, "
        f"{c.lines} lines" + ("" if c.first_s is None else f", first seen {tc(c.first_s)}")
        for c in sorted(ev.characters.values(), key=lambda c: -c.screen_s)[:20]
    ]
    return "\n".join(out) or "(none known)"


def _segments(story: Mapping[str, Any]) -> str:
    return (
        "\n".join(
            f"- {k['kind']}: S{k['start_scene'] + 1}-S{k['end_scene'] + 1}"
            for k in story.get("key_segments") or []
        )
        or "(none)"
    )


def _measured(scores: Sequence[Mapping[str, Any]]) -> str:
    """One line per scene: how strongly it held the virtual audience, and its craft."""
    out = []
    for i, x in enumerate(scores):
        parts = [
            f"{name} {float(v['value']):.0f}"
            for name, v in (x.get("craft") or {}).items()
            if isinstance(v, dict) and v.get("value") is not None
        ]
        if parts:
            out.append(f"S{i + 1}: " + ", ".join(parts))
    return "\n".join(out) or "(not measured)"


def dialogue(ev: FilmEvidence) -> str:
    """Everything that is said, scene by scene. Summaries leave out the line that explains a turn,
    and a judge who reads only them finds plot holes the film does not have."""
    out = []
    for i, sc in enumerate(ev.scenes):
        said, last = [], None
        for u in ev.lines_in(sc.start_s, sc.end_s):
            words = str(u["en"] or u["text"] or "").strip()
            if u["kind"] == "lyrics" or not words:
                continue
            who = ev.speaker(u)
            said.append(words if who == last else f"{who}: {words}")
            last = who
        if said:
            out.append(f"S{i + 1}\n" + " / ".join(said))
    return "\n".join(out) or "(no dialogue)"


def not_judged(ev: FilmEvidence, story: Mapping[str, Any], tx: JudgementTaxonomy) -> dict[str, str]:
    """Aspect -> why this film is not scored on it (`needs` in judgement.yaml)."""
    out = {}
    have = {r["role"] for r in story.get("roles") or []}
    for name, a in tx.aspects.items():
        if a.needs is None:
            continue
        if a.needs.roles:
            if not have & {*a.needs.roles}:
                out[name] = "Nobody in this film was recognised as an antagonist."
            continue
        sec = sum(
            sc.end_s - sc.start_s
            for sc in ev.scenes
            if any(
                t.get("type") in a.needs.types
                and float(t.get("confidence") or 0) >= tx.min_confidence
                for t in sc.scene_types
                if isinstance(t, dict)
            )
        )
        if sec < 60 * a.needs.min_minutes:
            kinds = " / ".join(t.replace("_", " ") for t in a.needs.types)
            out[name] = (
                f"Only {sec / 60:.1f} min of {kinds} scenes; "
                f"scored from {a.needs.min_minutes:g} min."
            )
    return out


def _mask(text: str, titles: Sequence[str]) -> str:
    """The text without the film's title, however it is spaced or punctuated. Titles under six
    letters stay: they are everyday words too ("Om")."""
    parts = {p for t in titles for p in (t, *re.split(r"[:\u2013\u2014-]", t))}
    names = {re.sub(r"[\W_]", "", p) for p in parts}
    for name in sorted((n for n in names if len(n) >= 6), key=len, reverse=True):
        text = re.sub(r"[\W_]*".join(map(re.escape, name)), "[the title]", text, flags=re.I)
    return text


def evidence_text(
    ev: FilmEvidence,
    story: Mapping[str, Any],
    scene_scores: Sequence[Mapping[str, Any]],
    lines_per_scene: int,
    titles: Sequence[str] = (),
    whole_dialogue: bool = False,
) -> str:
    """`whole_dialogue`: every line instead of the notable ones."""
    said = (
        f"DIALOGUE (translated by machine; lines of one speaker are joined by /):\n{dialogue(ev)}"
        if whole_dialogue
        else f"NOTABLE LINES:\n{notable_lines(ev, lines_per_scene)}"
    )
    syn = story.get("synthesis") or {}
    genre = syn.get("genre") or {}
    genres = ", ".join([str(genre.get("primary") or "unknown"), *(genre.get("secondary") or [])])
    text = (
        f"FILM: runtime {tc(ev.duration)}, {len(ev.scenes)} scenes, genre {genres}\n\n"
        f"PLOT:\n{syn.get('plot_summary') or '(no summary)'}\n\n"
        f"CHARACTERS:\n{_characters(ev, story)}\n\nKEY SEGMENTS:\n{_segments(story)}\n\n"
        f"STATISTICS:\n{film_stats(ev)}\n\nSCENES:\n{scene_digest(ev)}\n\n"
        f"{said}\n\n"
        f"CRAFT PER SCENE:\n{_measured(scene_scores)}"
    )
    # summaries may name an actor; a one-word name can be a character's too, so it stays
    for c in ev.characters.values():
        if c.actor and c.actor != c.name and " " in c.actor.strip():
            text = text.replace(c.actor, "an actor")
    return _mask(text, titles)


def with_break(text: str, ev: FilmEvidence, at_s: float, basis: str) -> str | None:
    """The record, headed by which scenes are in which half; None when a half has no scene."""
    n = len(ev.scenes)
    first = sum((sc.start_s + sc.end_s) / 2 < at_s for sc in ev.scenes)
    if not 0 < first < n:
        return None
    where = "the interval" if basis == "interval" else "its midpoint; no interval was found"
    return (
        f"THE HALVES: the film is split at {where}, {tc(at_s)}. The first half is S1-S{first}, "
        f"the second half S{first + 1}-S{n}.\n\n{text}"
    )


# --------------------------------------------------------------------------------------------
# The pictures
# --------------------------------------------------------------------------------------------
KEY_KINDS = ("hero_intro", "interval_block", "climax", "pre_climax", "heroine_intro",
             "villain_intro", "twist_reveal")  # fmt: skip


MIN_SHOTS = 3  # a scene of fewer shots shows little of how it was directed
SIDE = 0.025  # cut from each side of a frame: recorders and channels put their marks there


@dataclass(frozen=True)
class Sheet:
    label: str
    scenes: tuple[int, int]  # first and last scene, 0-based
    start_s: float
    end_s: float


def pick_sheets(ev: FilmEvidence, story: Mapping[str, Any], n: int, n_songs: int) -> list[Sheet]:
    """The scenes shown: the opening, the key segments, the longest songs, then the scene in the
    middle of the longest stretch not shown yet, until there are `n`. In story order. No scene is
    chosen for how it looks."""
    usable = [
        i
        for i, sc in enumerate(ev.scenes)
        if not sc.region
        and sum(bool(x["keyframes"]) for x in ev.shots_in(sc.start_s, sc.end_s)) >= MIN_SHOTS
    ]
    if not usable:
        return []
    out: list[Sheet] = []

    def add(label: str, a: int, b: int) -> None:
        a, b = max(a, usable[0]), min(b, usable[-1])
        if len(out) < n and a <= b and not any(a <= s.scenes[1] and b >= s.scenes[0] for s in out):
            out.append(Sheet(label, (a, b), ev.scenes[a].start_s, ev.scenes[b].end_s))

    segs = list(story.get("key_segments") or [])
    for kind in KEY_KINDS:
        for k in segs:
            if k["kind"] == kind:
                add(kind.replace("_", " "), int(k["start_scene"]), int(k["end_scene"]))
    songs = sorted((k for k in segs if k["kind"] == "song"),
                   key=lambda k: float(k["start_s"]) - float(k["end_s"]))  # fmt: skip
    for k in songs[:n_songs]:
        add("song", int(k["start_scene"]), int(k["end_scene"]))
    add("opening", usable[0], usable[0])
    while len(out) < n:
        shown = sorted((s.start_s, s.end_s) for s in out)
        edges = [(0.0, 0.0), *shown, (ev.duration, ev.duration)]
        free = [
            i for i in usable if not any(s.scenes[0] <= i <= s.scenes[1] for s in out)
        ]  # fmt: skip
        if not free:
            break
        a, b = max(((x[1], y[0]) for x, y in pairwise(edges)), key=lambda g: g[1] - g[0])
        mid = (a + b) / 2
        i = min(free, key=lambda i: abs((ev.scenes[i].start_s + ev.scenes[i].end_s) / 2 - mid))
        add("scene", i, i)
    return sorted(out, key=lambda s: s.start_s)


def _mid(shot: Mapping[str, Any]) -> dict[str, Any]:
    kfs: list[dict[str, Any]] = shot["keyframes"]
    return next((x for x in kfs if x.get("kind") == "mid"), kfs[0])


def picture_area(ev: FilmEvidence, cell: int, n: int = 40) -> tuple[float, float]:
    """Top and bottom of the picture as shares of the frame height. Black bars go, and with them
    what players and subtitles write there: a player's bar shows the film's title. The median over
    many shots, so that neither a dark shot nor a caption in the bar decides it."""
    from PIL import Image

    shots = [s for s in ev.shots if s["keyframes"]]
    rows = []
    for s in shots[:: max(1, len(shots) // n)]:
        if (p := ev.frame(_mid(s), cell)) is not None:
            with Image.open(p.path) as im:
                rows.append(np.asarray(im.convert("L"), np.float32).mean(1))
    rows = [r for r in rows if r.size == rows[0].size]
    if len(rows) < 5:
        return 0.0, 1.0
    lit = np.flatnonzero(np.median(np.stack(rows), 0) > 6.0)
    if lit.size < 0.4 * rows[0].size:
        return 0.0, 1.0
    return float(lit[0] / rows[0].size), float((lit[-1] + 1) / rows[0].size)


def sheet_image(
    ev: FilmEvidence, sheet: Sheet, frames: int, cell: int, area: tuple[float, float] = (0.0, 1.0)
) -> ImagePart | None:
    """Mid frames of shots spread evenly over the scene, three in a row (cached), cropped to the
    picture (`area`)."""
    shots = [s for s in ev.shots_in(sheet.start_s, sheet.end_s) if s["keyframes"]]
    if not shots:
        return None
    k = min(frames, len(shots))
    pick = [shots[round(j * (len(shots) - 1) / max(1, k - 1))] for j in range(k)]
    imgs = []
    for s in pick:
        if (part := ev.frame(_mid(s), cell)) is not None:
            imgs.append(part)
    if not imgs:
        return None
    from PIL import Image

    key = "|".join(p.digest() for p in imgs) + f"|{cell}|{area[0]:.3f}|{area[1]:.3f}|{SIDE}"
    dst = ev.movie_dir / "llm" / "sheets" / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.jpg"
    boxes = [
        (round(SIDE * p.width), round(area[0] * p.height),
         round((1 - SIDE) * p.width), round(area[1] * p.height))
        for p in imgs
    ]  # fmt: skip
    w, h = max(b[2] - b[0] for b in boxes), max(b[3] - b[1] for b in boxes)
    cols = min(3, len(imgs))
    size = (cols * w, math.ceil(len(imgs) / cols) * h)
    if not dst.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        page = Image.new("RGB", size)
        for j, p in enumerate(imgs):
            with Image.open(p.path) as im:
                page.paste(im.crop(boxes[j]), ((j % cols) * w, (j // cols) * h))
        tmp = dst.with_suffix(".tmp.jpg")
        page.save(tmp, "JPEG", quality=85)
        tmp.replace(dst)
    return ImagePart(dst, "image/jpeg", *size)


def with_sheets(
    text: str, ev: FilmEvidence, sheets: Sequence[Sheet], frames: int, cell: int
) -> list[Part]:
    parts: list[Part] = [TextPart("CONTACT SHEETS, in story order:")]
    area = picture_area(ev, cell) if sheets else (0.0, 1.0)
    for s in sheets:
        img = sheet_image(ev, s, frames, cell, area)
        if img is not None:
            a, b = s.scenes[0] + 1, s.scenes[1] + 1
            where = f"S{a}" if a == b else f"S{a}-S{b}"
            parts += [TextPart(f"{where} {tc(s.start_s)}-{tc(s.end_s)} ({s.label}):"), img]
    return [*parts, TextPart(f"THE RECORD\n\n{text}")]


# --------------------------------------------------------------------------------------------
# The call and the scores
# --------------------------------------------------------------------------------------------
def system_prompt(prompt: Prompt, tx: JudgementTaxonomy) -> str:
    return prompt.render_system(
        anchors="\n".join(f"- {v:g}: {text}" for v, text in tx.anchors),
        max_scenes=str(tx.max_scenes),
        criteria="\n".join(
            f"- {a}.{c}: {x.label}. {x.ask}"
            for a, aspect in tx.aspects.items()
            for c, x in aspect.criteria.items()
        ),
    )


def aspects(ans: Judgement, n_scenes: int, tx: JudgementTaxonomy) -> dict[str, dict[str, Any]]:
    """Aspect → {value 0-100, label, criteria}."""
    got = {s.id: s for s in ans.scores}
    out: dict[str, dict[str, Any]] = {}
    for a, aspect in tx.aspects.items():
        rows = [
            {
                "id": c,
                "label": x.label,
                "score": round(got[f"{a}.{c}"].score, 1),
                "weight": x.weight,
                "why": got[f"{a}.{c}"].reason.strip(),
                "scenes": [n for n in got[f"{a}.{c}"].scenes if 1 <= n <= n_scenes][
                    : tx.max_scenes
                ],
            }
            for c, x in aspect.criteria.items()
        ]
        total = sum(x.weight for x in aspect.criteria.values())
        mean = sum(float(str(r["score"])) * float(str(r["weight"])) for r in rows) / total
        out[a] = {"value": round(10 * mean, 1), "label": aspect.label, "criteria": rows}
    return out


def judge(
    evidence: str | Sequence[Part],
    n_scenes: int,
    provider: LLMProvider,
    prompt: Prompt,
    tx: JudgementTaxonomy,
    *,
    movie_id: int,
    cache_dir: Any = None,
    budget: Any = None,
    sessions: Any = None,
    purpose: str = PURPOSE,
) -> dict[str, Any]:
    """`tx`: the aspects this call is about. `evidence`: text, or text and pictures."""
    pc = purpose_config(purpose)
    model = answer_model(tx)
    user: UserContent = (
        prompt.render_user(evidence=evidence) if isinstance(evidence, str) else list(evidence)
    )
    res = call_json(
        provider,
        system_prompt(prompt, tx),
        user,
        strict_schema(Judgement),
        max_tokens=int(pc.get("max_tokens", 32000)),
        effort=pc.get("effort"),
        cache_dir=cache_dir,
        purpose=prompt.tag,
        movie_id=movie_id,
        sessions=sessions,
        model_cls=model,
        budget=budget,
        stage=PURPOSE,
    )
    return {
        "aspects": aspects(model.model_validate(res.data), n_scenes, tx),
        "meta": {
            "model": res.model,
            "prompt": prompt.tag,
            "taxonomy": tx.version,
            "cached": res.cached,
            "cost_usd": round(res.cost_usd, 5),
        },
    }
