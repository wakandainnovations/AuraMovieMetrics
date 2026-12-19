"""Whole-film synthesis (P13 `movie_synthesis`, Opus): plot summary, acts, themes, genre, tone,
target audience and a draft of what worked / what didn't.

Evidence: the film header, roles and key segments (from `roles`), every scene's line (time,
types, narrative function, expressed vs induced emotion, summary, its notable lines), and film
statistics (scene-length and emotion mix, genre mix weighted by scene length, songs, fights).
Stored in `movies.story.synthesis` and `story/synthesis.json`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from amm.llm.budget import CallEstimate, StageEstimate, estimate_cost, expected_output, text_tokens
from amm.llm.prompts import Prompt
from amm.llm.provider import LLMProvider, call_json, purpose_config, request_hash
from amm.services.story_evidence import FilmEvidence, tc
from amm.services.story_models import Synthesis, schema_for, vocabularies
from amm.services.story_roles import scene_digest

PURPOSE = "movie_synthesis"
SYNTHESIS_JSON = "story/synthesis.json"


@dataclass(frozen=True)
class SynthesisConfig:
    lines_per_scene: int = 2


def film_stats(ev: FilmEvidence) -> str:
    n = len(ev.scenes)
    if not n:
        return "(no scenes)"
    lengths = sorted(sc.duration for sc in ev.scenes)
    genre: dict[str, float] = defaultdict(float)
    induced: dict[str, float] = defaultdict(float)
    types: Counter[str] = Counter()
    for sc in ev.scenes:
        a = sc.llm or {}
        for g in a.get("genre_mix") or []:
            genre[g["genre"]] += float(g["weight"]) * sc.duration
        ind = a.get("induced_emotion") or {}
        if ind.get("family"):
            induced[ind["family"]] += sc.duration
        for t in sc.scene_types:
            if isinstance(t, dict) and float(t.get("confidence") or 0) >= 0.5:
                types[str(t["type"])] += 1
    tot = sum(sc.duration for sc in ev.scenes) or 1.0

    def mix(c: dict[str, float]) -> str:
        return ", ".join(
            f"{k} {100 * v / tot:.0f}%" for k, v in sorted(c.items(), key=lambda kv: -kv[1])[:6]
        )

    return (
        f"{n} scenes; length median {lengths[n // 2]:.0f} s, longest {lengths[-1]:.0f} s.\n"
        f"Genre mix (by time): {mix(genre) or 'n/a'}.\n"
        f"Induced audience emotion (by time): {mix(induced) or 'n/a'}.\n"
        f"Scene types (confidence >= 0.5): "
        + (", ".join(f"{k} x{v}" for k, v in types.most_common(12)) or "n/a")
    )


def roles_text(story: dict[str, Any], ev: FilmEvidence) -> str:
    out = []
    for r in story.get("roles") or []:
        out.append(
            f"- {r['name']}"
            + (f" ({r['actor']})" if r.get("actor") else "")
            + f": {r['role']} ({r['confidence']:.2f})"
        )
    for s in story.get("key_segments") or []:
        out.append(
            f"- {s['kind']}: scenes {s['start_scene'] + 1}-{s['end_scene'] + 1} "
            f"({tc(s['start_s'])}-{tc(s['end_s'])})"
        )
    for t in story.get("themes") or []:
        out.append(
            f"- BGM theme {t['theme']}: {t['role']}" + (f" of {t['name']}" if t.get("name") else "")
        )
    return "\n".join(out) or "(roles not decided)"


def notable_lines(ev: FilmEvidence, per_scene: int) -> str:
    out = []
    for i, sc in enumerate(ev.scenes):
        lines = [u for u in ev.lines_in(sc.start_s, sc.end_s) if u.get("impact")]
        lines.sort(key=lambda u: -max((u["impact"].get("kinds") or {"x": 0}).values()))
        for u in lines[:per_scene]:
            imp = u["impact"]
            out.append(
                f'S{i + 1} {tc(u["start_s"])} {ev.speaker(u)}: "{u["en"] or u["text"]}"'
                f" [{imp.get('top')}]"
            )
    return "\n".join(out) or "(none marked)"


def evidence_text(ev: FilmEvidence, story: dict[str, Any], cfg: SynthesisConfig) -> str:
    return (
        f"FILM: {ev.movie_text()}\n\nROLES AND KEY SEGMENTS:\n{roles_text(story, ev)}\n\n"
        f"STATISTICS:\n{film_stats(ev)}\n\nSCENES:\n{scene_digest(ev)}\n\n"
        f"NOTABLE LINES:\n{notable_lines(ev, cfg.lines_per_scene)}"
    )


def system_prompt(prompt: Prompt) -> str:
    v = vocabularies()
    return prompt.render_system(
        genres=", ".join(v["genres"]),
        tonalities=", ".join(v["tonalities"]),
        acts=", ".join(v["acts"]),
    )


def synthesise(
    ev: FilmEvidence,
    story: dict[str, Any],
    provider: LLMProvider,
    prompt: Prompt,
    cfg: SynthesisConfig,
    *,
    cache_dir: Any,
    budget: Any,
    sessions: Any,
) -> tuple[Synthesis, dict[str, Any]]:
    pc = purpose_config(PURPOSE)
    res = call_json(
        provider,
        system_prompt(prompt),
        prompt.render_user(evidence=evidence_text(ev, story, cfg)),
        schema_for(Synthesis),
        max_tokens=int(pc.get("max_tokens", 32000)),
        effort=pc.get("effort"),
        cache_dir=cache_dir,
        purpose=prompt.tag,
        movie_id=ev.movie_id,
        sessions=sessions,
        model_cls=Synthesis,
        budget=budget,
        stage=PURPOSE,
    )
    meta = {
        "model": res.model,
        "prompt": prompt.tag,
        "cached": res.cached,
        "cost_usd": round(res.cost_usd, 5),
    }
    return Synthesis.model_validate(res.data), meta


def estimate(
    ev: FilmEvidence,
    story: dict[str, Any],
    prompt: Prompt,
    cfg: SynthesisConfig,
    model: str,
    provider: str,
    cache_dir: Any,
    sessions: Any = None,
) -> StageEstimate:
    est = StageEstimate(PURPOSE, provider, model)
    system = system_prompt(prompt)
    user = prompt.render_user(evidence=evidence_text(ev, story, cfg))
    h = request_hash(provider, model, system, user, schema_for(Synthesis))
    hit = cache_dir is not None and (cache_dir / f"{h}.json").is_file()
    st, ut = text_tokens(system), text_tokens(user)
    if not any(sc.llm.get("summary") for sc in ev.scenes):
        ut += 90 * len(ev.scenes)  # the scene summaries it will get
        est.note = "scene summaries not ready yet: their size is approximated"
    out_t = expected_output(PURPOSE, sessions)
    est.add(
        CallEstimate(
            PURPOSE, model, st + ut, out_t, 0, estimate_cost(model, st, ut, out_t, False), hit
        )
    )
    return est
