"""LLM review of scene boundaries (P13 `refine_scenes`).

**Candidates** come from the saved plan (`scenes/plan.json`):

- *merge candidates*: automatic boundaries (`auto` / `max_split`) whose confidence is below
  `merge_below`, or that leave a scene shorter than `short_scene_s`;
- *split candidates*: in scenes longer than `split_above_s`, the strongest unchosen shot
  boundaries (score >= `split_min_score`, at least `min_scene_s` from either edge).

Region (credits) and human boundaries are never candidates. Each candidate is shown with the
lines on both sides, the speakers, its signals and a keyframe before and after; candidates go in
batches of `batch_size`. A `merge`/`split` answer at confidence >= `apply_threshold` is applied;
everything (applied, kept, below threshold) is written to `scenes/refinements.json` with its
reason. The scenes are then re-derived from the plan + refinements + human edits.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from amm.llm.budget import (
    CallEstimate,
    StageEstimate,
    estimate_cost,
    estimate_input_tokens,
    expected_output,
    text_tokens,
)
from amm.llm.prompts import Prompt
from amm.llm.provider import LLMProvider, Part, TextPart, call_json, purpose_config, request_hash
from amm.services.scenes import ScenePlan, plan_key
from amm.services.story_evidence import FilmEvidence, dur, tc
from amm.services.story_models import RefineAnswer, schema_for

PURPOSE = "refine_scenes"


@dataclass(frozen=True)
class RefineConfig:
    merge_below: float = 0.62
    short_scene_s: float = 20.0
    split_above_s: float = 240.0
    split_min_score: float = 0.35
    split_per_scene: int = 2
    max_candidates: int = 40
    batch_size: int = 6
    context_lines: int = 6
    apply_threshold: float = 0.75
    min_scene_s: float = 8.0
    frame_width: int = 384


@dataclass
class Candidate:
    n: int
    kind: str  # boundary | inside
    t: float
    score: float
    confidence: float | None
    left: tuple[float, float]
    right: tuple[float, float]
    signals: dict[str, float]
    source: str


def candidates(plan: ScenePlan, cfg: RefineConfig) -> list[Candidate]:
    edges = [0.0, *(c.t for c in plan.chosen), plan.duration]
    bounds = np.asarray(plan.bounds, dtype=np.float64)
    out: list[Candidate] = []
    merge: list[Candidate] = []
    for j, c in enumerate(plan.chosen):
        if c.source not in ("auto", "max_split"):
            continue
        left, right = (edges[j], c.t), (c.t, edges[j + 2])
        short = min(left[1] - left[0], right[1] - right[0]) < cfg.short_scene_s
        if c.confidence < cfg.merge_below or short:
            merge.append(
                Candidate(
                    0,
                    "boundary",
                    c.t,
                    c.confidence,
                    c.confidence,
                    left,
                    right,
                    dict(c.signals),
                    c.source,
                )
            )
    split: list[Candidate] = []
    chosen_t = {round(c.t, 3) for c in plan.chosen}
    for a, b in itertools.pairwise(edges):
        if b - a <= cfg.split_above_s or not len(bounds):
            continue
        inside = [
            i
            for i in range(len(bounds))
            if a + cfg.min_scene_s <= bounds[i] <= b - cfg.min_scene_s
            and round(float(bounds[i]), 3) not in chosen_t
            and plan.scores[i] >= cfg.split_min_score
        ]
        inside.sort(key=lambda i: -plan.scores[i])
        for i in inside[: cfg.split_per_scene]:
            t = float(bounds[i])
            split.append(
                Candidate(
                    0,
                    "inside",
                    t,
                    float(plan.scores[i]),
                    None,
                    (a, t),
                    (t, b),
                    {k: v[i] for k, v in plan.signals.items()},
                    "plan",
                )
            )
    merge.sort(key=lambda c: c.confidence or 0.0)
    split.sort(key=lambda c: -c.score)
    half = cfg.max_candidates // 2
    pick = merge[:half] + split[:half]
    rest = merge[half:] + split[half:]
    pick += rest[: max(0, cfg.max_candidates - len(pick))]
    pick.sort(key=lambda cand: cand.t)
    for n, cand in enumerate(pick, 1):
        cand.n = n
    out.extend(pick)
    return out


def _frame_near(ev: FilmEvidence, t: float, before: bool, width: int) -> Any:
    shots = [s for s in ev.shots if s["keyframes"]]
    if before:
        cand = [s for s in shots if s["start_s"] < t - 1e-3]
        shot = cand[-1] if cand else None
    else:
        cand = [s for s in shots if s["start_s"] >= t - 1e-3]
        shot = cand[0] if cand else None
    if shot is None:
        return None
    kf = next((k for k in shot["keyframes"] if k.get("kind") == "mid"), shot["keyframes"][0])
    return ev.frame(kf, width)


def candidate_parts(ev: FilmEvidence, c: Candidate, cfg: RefineConfig) -> list[Part]:
    before = [u for u in ev.lines_in(*c.left) if u["kind"] != "lyrics"][-cfg.context_lines :]
    after = [u for u in ev.lines_in(*c.right) if u["kind"] != "lyrics"][: cfg.context_lines]

    def fmt(us: list[dict[str, Any]]) -> str:
        if not us:
            return "  (no dialogue)"
        return "\n".join(
            f"  {tc(u['start_s'])} {ev.speaker(u)}: {u['en'] or u['text']}" for u in us
        )

    what = (
        "EXISTING BOUNDARY (merge or keep)"
        if c.kind == "boundary"
        else "POSSIBLE SPLIT inside a long scene (split or keep)"
    )
    sig = ", ".join(f"{k} {v:.2f}" for k, v in sorted(c.signals.items()))

    def people(a: float, b: float) -> str:
        if not ev.characters:  # refine runs before faces are named: no on-screen list
            return ""
        names = ", ".join(p.name for p, s in ev.on_screen(a, b)[:4] if s >= 2)
        return f", on screen {names or 'none named'}"

    text = (
        f"\n### Candidate {c.n}: {what} at {tc(c.t)}\n"
        f"Score {c.score:.2f} ({sig or 'no signals'}). Before: {tc(c.left[0])}-{tc(c.left[1])} "
        f"({dur(c.left[1] - c.left[0])}){people(*c.left)}. After: {tc(c.right[0])}-"
        f"{tc(c.right[1])} ({dur(c.right[1] - c.right[0])}){people(*c.right)}.\n"
        f"Last lines before:\n{fmt(before)}\nFirst lines after:\n{fmt(after)}"
    )
    parts: list[Part] = [TextPart(text)]
    for label, img in (
        ("just before", _frame_near(ev, c.t, True, cfg.frame_width)),
        ("just after", _frame_near(ev, c.t, False, cfg.frame_width)),
    ):
        if img is not None:
            parts += [TextPart(f"Candidate {c.n}, frame {label}:"), img]
    return parts


def batches(ev: FilmEvidence, cands: list[Candidate], cfg: RefineConfig) -> list[list[Part]]:
    out = []
    for k in range(0, len(cands), cfg.batch_size):
        group = cands[k : k + cfg.batch_size]
        parts: list[Part] = [
            TextPart(f"Review these {len(group)} candidates (numbers {group[0].n}-{group[-1].n}).")
        ]
        for c in group:
            parts += candidate_parts(ev, c, cfg)
        out.append(parts)
    return out


def review(
    ev: FilmEvidence,
    plan: ScenePlan,
    provider: LLMProvider,
    prompt: Prompt,
    cfg: RefineConfig,
    *,
    cache_dir: Any,
    budget: Any,
    sessions: Any,
    should_stop: Callable[[], bool] = lambda: False,
    on_batch: Callable[[int, int], None] = lambda i, n: None,
) -> dict[str, Any]:
    cands = candidates(plan, cfg)
    system = prompt.render_system(movie=ev.movie_text())
    schema = schema_for(RefineAnswer)
    pc = purpose_config(PURPOSE)
    decisions: dict[int, Any] = {}
    groups = batches(ev, cands, cfg)
    cost = 0.0
    for gi, parts in enumerate(groups):
        if should_stop():
            raise InterruptedError
        user: list[Part] = [TextPart(prompt.render_user()), *parts]
        res = call_json(
            provider,
            system,
            user,
            schema,
            max_tokens=int(pc.get("max_tokens", 16000)),
            effort=pc.get("effort"),
            cache_dir=cache_dir,
            purpose=prompt.tag,
            movie_id=ev.movie_id,
            sessions=sessions,
            model_cls=RefineAnswer,
            budget=budget,
            stage=PURPOSE,
        )
        cost += res.cost_usd
        for d in RefineAnswer.model_validate(res.data).decisions:
            decisions[d.candidate] = d
        on_batch(gi, len(groups))
    return decide(plan, cands, decisions, cfg) | {
        "cost_usd": round(cost, 4),
        "batches": len(groups),
    }


def decide(
    plan: ScenePlan, cands: list[Candidate], decisions: dict[int, Any], cfg: RefineConfig
) -> dict[str, Any]:
    applied, kept, weak, missing = [], [], [], []
    edges = sorted([0.0, plan.duration, *(c.t for c in plan.chosen)])
    for c in cands:
        d = decisions.get(c.n)
        rec = {"candidate": c.n, "kind": c.kind, "t": round(c.t, 4), "score": round(c.score, 3)}
        if d is None:
            missing.append(rec)
            continue
        rec |= {"action": d.action, "confidence": round(d.confidence, 3), "why": d.why}
        valid = (d.action == "merge" and c.kind == "boundary") or (
            d.action == "split" and c.kind == "inside"
        )
        if not valid or d.action == "keep":
            kept.append(rec)
        elif d.confidence < cfg.apply_threshold:
            weak.append(rec)
        elif d.action == "split":
            i = int(np.searchsorted(edges, c.t))
            if c.t - edges[i - 1] >= cfg.min_scene_s and edges[i] - c.t >= cfg.min_scene_s:
                applied.append(rec | {"op": "split"})
                edges.insert(i, c.t)
            else:
                weak.append(rec | {"note": "too close to another boundary"})
        else:
            applied.append(rec | {"op": "merge"})
    return {
        "plan_key": plan_key(plan),
        "candidates": [asdict(c) for c in cands],
        "applied": applied,
        "kept": kept,
        "below_threshold": weak,
        "unanswered": missing,
        "apply_threshold": cfg.apply_threshold,
    }


def estimate(
    ev: FilmEvidence,
    plan: ScenePlan,
    prompt: Prompt,
    cfg: RefineConfig,
    model: str,
    provider: str,
    cache_dir: Any,
    sessions: Any = None,
) -> StageEstimate:
    est = StageEstimate(PURPOSE, provider, model)
    cands = candidates(plan, cfg)
    if not cands:
        est.note = "no uncertain boundaries"
        return est
    system = prompt.render_system(movie=ev.movie_text())
    schema = schema_for(RefineAnswer)
    sys_t = text_tokens(system)
    out_t = expected_output(PURPOSE, sessions)
    for gi, parts in enumerate(batches(ev, cands, cfg)):
        user: list[Part] = [TextPart(prompt.render_user()), *parts]
        h = request_hash(provider, model, system, user, schema)
        hit = cache_dir is not None and (cache_dir / f"{h}.json").is_file()
        ut = estimate_input_tokens("", user)
        est.add(
            CallEstimate(
                PURPOSE,
                model,
                sys_t + ut,
                out_t,
                sum(1 for p in user if not isinstance(p, TextPart)),
                estimate_cost(model, sys_t, ut, out_t, gi > 0),
                hit,
            )
        )
    est.note = f"{len(cands)} candidate boundaries"
    return est


def write(movie_dir: Any, result: dict[str, Any]) -> None:
    f = movie_dir / "scenes" / "refinements.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    tmp.replace(f)
