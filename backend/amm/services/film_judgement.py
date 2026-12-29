"""How well a film's story, direction, supporting cast and emotion work (0-100 each): what no
single scene shows. One LLM call reads the scene-by-scene record and scores the criteria of
taxonomy/judgement.yaml; the aspects feed the rating (movie_scorecard).

The record leaves out the title, the actors and everything known after a release, so the score
cannot lean on a film's reputation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, field_validator, model_validator

from amm.llm.prompts import Prompt
from amm.llm.provider import LLMProvider, call_json, purpose_config
from amm.llm.schema import strict_schema
from amm.services.movie_synthesis import film_stats, notable_lines
from amm.services.story_evidence import FilmEvidence, tc
from amm.services.story_roles import scene_digest
from amm.taxonomy.judgement import JudgementTaxonomy, load_judgement

PURPOSE = "film_judgement"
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

    @model_validator(mode="after")
    def _complete(self) -> Judgement:
        """A criterion left out would shift the score without a word. Checked here, so that such
        an answer is asked again and never cached."""
        got = {s.id for s in self.scores}
        want = [f"{a}.{c}" for a, x in load_judgement().aspects.items() for c in x.criteria]
        if missing := [k for k in want if k not in got]:
            raise ValueError(f"the judgement left out {', '.join(missing)}")
        return self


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
) -> str:
    syn = story.get("synthesis") or {}
    genre = syn.get("genre") or {}
    genres = ", ".join([str(genre.get("primary") or "unknown"), *(genre.get("secondary") or [])])
    text = (
        f"FILM: runtime {tc(ev.duration)}, {len(ev.scenes)} scenes, genre {genres}\n\n"
        f"PLOT:\n{syn.get('plot_summary') or '(no summary)'}\n\n"
        f"CHARACTERS:\n{_characters(ev, story)}\n\nKEY SEGMENTS:\n{_segments(story)}\n\n"
        f"STATISTICS:\n{film_stats(ev)}\n\nSCENES:\n{scene_digest(ev)}\n\n"
        f"NOTABLE LINES:\n{notable_lines(ev, lines_per_scene)}\n\n"
        f"CRAFT PER SCENE:\n{_measured(scene_scores)}"
    )
    # summaries may name an actor; a one-word name can be a character's too, so it stays
    for c in ev.characters.values():
        if c.actor and c.actor != c.name and " " in c.actor.strip():
            text = text.replace(c.actor, "an actor")
    return _mask(text, titles)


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
    evidence: str,
    n_scenes: int,
    provider: LLMProvider,
    prompt: Prompt,
    tx: JudgementTaxonomy,
    *,
    movie_id: int,
    cache_dir: Any = None,
    budget: Any = None,
    sessions: Any = None,
) -> dict[str, Any]:
    pc = purpose_config(PURPOSE)
    res = call_json(
        provider,
        system_prompt(prompt, tx),
        prompt.render_user(evidence=evidence),
        strict_schema(Judgement),
        max_tokens=int(pc.get("max_tokens", 32000)),
        effort=pc.get("effort"),
        cache_dir=cache_dir,
        purpose=prompt.tag,
        movie_id=movie_id,
        sessions=sessions,
        model_cls=Judgement,
        budget=budget,
        stage=PURPOSE,
    )
    return {
        "aspects": aspects(Judgement.model_validate(res.data), n_scenes, tx),
        "meta": {
            "model": res.model,
            "prompt": prompt.tag,
            "taxonomy": tx.version,
            "cached": res.cached,
            "cost_usd": round(res.cost_usd, 5),
        },
    }
