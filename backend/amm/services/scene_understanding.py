"""Per-scene LLM understanding (P13).

For each scene, in film order: the evidence text + 4-8 keyframes (`story_evidence`), and the
**story so far**: every earlier scene's one-line summary and types, plus the open threads not yet
paid off. The answer (`SceneAnalysis`) is validated, then stored:

- `scenes.scene_types` ← `[{type, confidence, why, source: "llm"}]` (>= `min_type_confidence`)
- `scenes.genre_mix` ← `{genre: weight}`, `summary`, `location`, `time_of_day`
- `scenes.llm_analysis` ← the whole answer + model, prompt tag, evidence hash, cost
- `utterances.impact` ← `{kinds: {punch: 0.8, ...}, top, why, scene}` for the notable lines

Calls are sequential (each scene needs the summaries before it). Every response is cached by
request hash under `llm/scene_understanding/`, so a re-run with unchanged evidence costs nothing
and an interrupted run resumes at the first uncached scene.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from amm.llm.budget import (
    Budget,
    CallEstimate,
    StageEstimate,
    estimate_cost,
    estimate_input_tokens,
    expected_output,
    text_tokens,
)
from amm.llm.prompts import Prompt
from amm.llm.provider import (
    LLMProvider,
    Part,
    TextPart,
    call_json,
    purpose_config,
    request_hash,
)
from amm.services.story_evidence import FilmEvidence, tc
from amm.services.story_models import SceneAnalysis, schema_for, vocabularies

PURPOSE = "scene_understanding"


@dataclass(frozen=True)
class SUConfig:
    min_type_confidence: float = 0.3
    keyframes_min: int = 4
    keyframes_max: int = 8
    keyframe_every_s: float = 25.0
    frame_width: int = 512
    max_lines: int = 220
    open_threads: int = 12
    skip_regions: tuple[str, ...] = ()


def _vocab_text() -> dict[str, str]:
    from amm.taxonomy.loader import load_emotions, load_scene_types
    from amm.taxonomy.story import load_story

    st, story, em = load_scene_types(), load_story(), load_emotions()
    groups = {g.id: g.label for g in st.groups}
    types = "\n".join(
        f"- {t.id} ({groups.get(t.group, t.group)}): {t.label}" for t in st.scene_types
    )
    return {
        "scene_types": types,
        "genres": ", ".join(g.id for g in st.genres),
        "narrative_functions": "\n".join(
            f"- {t.id}: {t.description or t.label}" for t in story.narrative_functions
        ),
        "emotions": "\n".join(
            f"- {f.id}"
            + (" (audience only)" if f.scope == "audience" else "")
            + f": {', '.join(f.nuances)}"
            for f in em.families
        ),
        "tonalities": ", ".join(story.ids("tonalities")),
        "impacts": "\n".join(
            f"- {t.id}: {t.description or t.label}" for t in story.dialogue_impacts
        ),
    }


def system_prompt(prompt: Prompt, ev: FilmEvidence) -> str:
    return prompt.render_system(**_vocab_text(), movie=ev.movie_text())


def story_so_far(
    done: list[tuple[int, SceneAnalysis | None]], ev: FilmEvidence, n_threads: int
) -> str:
    if not done:
        return "(this is the first scene)"
    lines = []
    threads: list[str] = []
    for i, a in done:
        sc = ev.scenes[i]
        if a is None:
            lines.append(f"S{i + 1} {tc(sc.start_s)}: (not analysed)")
            continue
        types = ", ".join(t.type for t in sorted(a.scene_types, key=lambda t: -t.confidence)[:3])
        lines.append(f"S{i + 1} {tc(sc.start_s)} [{types}] {a.summary}")
        threads.extend(a.open_threads)
    seen: list[str] = []
    for t in reversed(threads):
        if t not in seen:
            seen.append(t)
        if len(seen) >= n_threads:
            break
    out = "\n".join(lines)
    if seen:
        out += "\nOpen threads (most recent first): " + "; ".join(seen)
    return out


def scene_request(
    prompt: Prompt, ev: FilmEvidence, i: int, so_far: str, cfg: SUConfig
) -> list[Part]:
    text = prompt.render_user(story_so_far=so_far, scene=ev.scene_text(i, max_lines=cfg.max_lines))
    parts: list[Part] = [TextPart(text)]
    for shot, kf in ev.keyframe_times(
        i, cfg.keyframes_min, cfg.keyframes_max, cfg.keyframe_every_s
    ):
        img = ev.frame(kf, cfg.frame_width)
        if img is None:
            continue
        t = float(kf.get("t", shot["start_s"]))  # keyframe times are absolute film time
        parts.append(TextPart(f"Keyframe at {tc(t)} (shot {shot['idx']}):"))
        parts.append(img)
    return parts


def evidence_hash(parts: list[Part]) -> str:
    return request_hash("evidence", "-", "", parts, {})[:16]


def analyse(
    ev: FilmEvidence,
    provider: LLMProvider,
    prompt: Prompt,
    cfg: SUConfig,
    *,
    cache_dir: Any,
    budget: Budget | None,
    sessions: Any,
    should_stop: Callable[[], bool] = lambda: False,
    on_scene: Callable[[int, SceneAnalysis | None, Any], None] = lambda i, a, r: None,
) -> list[tuple[SceneAnalysis | None, dict[str, Any]]]:
    """Analyse every scene in order. Returns (analysis or None when skipped, meta) per scene."""
    system = system_prompt(prompt, ev)
    schema = schema_for(SceneAnalysis)
    pc = purpose_config(PURPOSE)
    done: list[tuple[int, SceneAnalysis | None]] = []
    out: list[tuple[SceneAnalysis | None, dict[str, Any]]] = []
    for i, sc in enumerate(ev.scenes):
        if should_stop():
            raise InterruptedError
        if sc.region in cfg.skip_regions:
            out.append((None, {"skipped": f"region {sc.region}"}))
            done.append((i, None))
            on_scene(i, None, None)
            continue
        parts = scene_request(prompt, ev, i, story_so_far(done, ev, cfg.open_threads), cfg)
        res = call_json(
            provider,
            system,
            parts,
            schema,
            max_tokens=int(pc.get("max_tokens", 16000)),
            effort=pc.get("effort"),
            cache_dir=cache_dir,
            purpose=prompt.tag,
            movie_id=ev.movie_id,
            sessions=sessions,
            model_cls=SceneAnalysis,
            budget=budget,
            stage=PURPOSE,
        )
        a = SceneAnalysis.model_validate(res.data)
        meta = {
            "model": res.model,
            "provider": res.provider,
            "prompt": prompt.tag,
            "evidence_hash": evidence_hash(parts),
            "cached": res.cached,
            "cost_usd": round(res.cost_usd, 5),
            "images": sum(1 for p in parts if not isinstance(p, TextPart)),
        }
        out.append((a, meta))
        done.append((i, a))
        on_scene(i, a, res)
    return out


def estimate(
    ev: FilmEvidence,
    prompt: Prompt,
    cfg: SUConfig,
    model: str,
    provider: str,
    cache_dir: Any,
    sessions: Any = None,
) -> StageEstimate:
    """Dry run: the same requests (keyframes included), with the story so far approximated by
    earlier cached answers or a typical line per scene. A scene whose exact request is cached
    is free."""
    est = StageEstimate(PURPOSE, provider, model)
    system = system_prompt(prompt, ev)
    schema = schema_for(SceneAnalysis)
    sys_t = text_tokens(system)
    out_t = expected_output(PURPOSE, sessions)
    done: list[tuple[int, SceneAnalysis | None]] = []
    exact = True  # the story so far is exact while every earlier scene is cached
    for i, sc in enumerate(ev.scenes):
        if sc.region in cfg.skip_regions:
            done.append((i, None))
            continue
        so_far = story_so_far(done, ev, cfg.open_threads)
        if not exact:
            so_far += "\n" + "S0 0:00 [typical] " + "a typical one-line scene summary " * 3
        parts = scene_request(prompt, ev, i, so_far, cfg)
        h = request_hash(provider, model, system, parts, schema)
        hit = exact and cache_dir is not None and (cache_dir / f"{h}.json").is_file()
        a: SceneAnalysis | None = None
        if hit:
            import json

            try:
                a = SceneAnalysis.model_validate(
                    json.loads((cache_dir / f"{h}.json").read_text("utf-8"))["data"]
                )
            except Exception:
                a, hit = None, False
        if not hit:
            exact = False
        user_t = estimate_input_tokens("", parts)
        cost = estimate_cost(model, sys_t, user_t, out_t, system_cached=i > 0)
        est.add(
            CallEstimate(
                PURPOSE,
                model,
                sys_t + user_t,
                out_t,
                sum(1 for p in parts if not isinstance(p, TextPart)),
                cost,
                hit,
            )
        )
        done.append((i, a))
    return est


# --------------------------------------------------------------------------------------------
# Persist
# --------------------------------------------------------------------------------------------
def scene_columns(a: SceneAnalysis, meta: dict[str, Any], min_conf: float) -> dict[str, Any]:
    types = [
        {"type": t.type, "confidence": round(t.confidence, 3), "why": t.why, "source": "llm"}
        for t in sorted(a.scene_types, key=lambda t: -t.confidence)
        if t.confidence >= min_conf
    ]
    return {
        "scene_types": types,
        "genre_mix": {g.genre: g.weight for g in a.genre_mix},
        "summary": a.summary,
        "location": a.location or None,
        "time_of_day": a.time_of_day if a.time_of_day != "unknown" else None,
        "llm_analysis": {**a.model_dump(), "meta": meta},
    }


def impact_value(li: Any, scene_idx: int, prompt_tag: str) -> dict[str, Any]:
    kinds = {k.kind: round(k.score, 3) for k in li.kinds}
    top = max(kinds.items(), key=lambda kv: kv[1])[0] if kinds else None
    return {
        "kinds": kinds,
        "top": top,
        "why": li.why,
        "scene": scene_idx,
        "source": "llm",
        "prompt": prompt_tag,
    }


def persist(
    session: Any,
    ev: FilmEvidence,
    results: list[tuple[SceneAnalysis | None, dict[str, Any]]],
    cfg: SUConfig,
    prompt_tag: str,
) -> dict[str, int]:
    from sqlalchemy import update

    from amm.db.models import Scene, Utterance

    session.execute(update(Utterance).where(Utterance.movie_id == ev.movie_id).values(impact={}))
    by_idx = {u["idx"]: u for u in ev.utterances}
    n_impact = 0
    for i, (a, meta) in enumerate(results):
        sc = ev.scenes[i]
        if a is None:
            session.execute(
                update(Scene).where(Scene.id == sc.id).values(llm_analysis={"meta": meta})
            )
            continue
        session.execute(
            update(Scene)
            .where(Scene.id == sc.id)
            .values(**scene_columns(a, meta, cfg.min_type_confidence))
        )
        for li in a.dialogue_impact:
            u = by_idx.get(li.line)
            if u is None or not (sc.start_s - 1 <= u["start_s"] <= sc.end_s + 1):
                continue
            session.execute(
                update(Utterance)
                .where(Utterance.id == u["id"])
                .values(impact=impact_value(li, sc.idx, prompt_tag))
            )
            n_impact += 1
    return {"scenes": sum(1 for a, _ in results if a is not None), "impact_lines": n_impact}


def hash_text(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:12]


def vocab_version() -> str:
    return hash_text(repr(sorted(vocabularies().items())))
