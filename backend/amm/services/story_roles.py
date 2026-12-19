"""Story roles, BGM theme ownership and key segments (P13 `roles`).

Evidence (one Opus call per film):

- **characters** (keys C1...): screen time, lines and words, first appearance, lead rank and
  billing, scenes present, how often the scene analyses named them a key character, the punch /
  threat / humor lines they speak (from `utterances.impact`), and hero shots they appear in;
- **BGM themes**: each recurring theme's cues, seconds, mood, energy, the characters on screen
  while it plays (share of its playing time) and the scene types it plays under;
- **scenes**: one line each (time, % of runtime, types, narrative function, induced emotion,
  key characters, summary).

Stored: `characters.story_role` + `characters.story`, `bgm_cues.theme_role` +
`associated_character_id` for every cue of a linked theme, key-segment scene types added to
`scenes.scene_types` (`source: roles`), and `movies.story.{roles, themes, key_segments}`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from amm.llm.budget import CallEstimate, StageEstimate, estimate_cost, expected_output, text_tokens
from amm.llm.prompts import Prompt
from amm.llm.provider import LLMProvider, call_json, purpose_config, request_hash
from amm.services.story_evidence import CharInfo, FilmEvidence, overlap, tc
from amm.services.story_models import RolesAnswer, schema_for, vocabularies
from amm.taxonomy.story import load_story

PURPOSE = "roles"
SEGMENT_TYPES = {
    "hero_intro",
    "hero_buildup",
    "heroine_intro",
    "villain_intro",
    "interval_block",
    "pre_climax",
    "climax",
    "song",
}


@dataclass(frozen=True)
class RolesConfig:
    max_characters: int = 14
    min_theme_cues: int = 2
    impact_min: float = 0.6
    min_confidence: float = 0.4


def _hero_shot_spans(ev: FilmEvidence) -> list[tuple[float, float]]:
    by_idx = {s["idx"]: s for s in ev.shots}
    out = []
    for sc in ev.scenes:
        for h in (sc.visual or {}).get("hero_shots") or []:
            idx = h.get("shot") if isinstance(h, dict) else h
            s = by_idx.get(idx) if isinstance(idx, int) else None
            if s:
                out.append((s["start_s"], s["end_s"]))
    return out


def character_table(ev: FilmEvidence, cfg: RolesConfig) -> tuple[list[CharInfo], str]:
    chars = sorted(ev.characters.values(), key=lambda c: (c.lead_rank or 999, -c.screen_s))
    chars = [c for c in chars if c.screen_s >= 30 or c.lines >= 10][: cfg.max_characters]
    key_mentions: Counter[str] = Counter()
    for sc in ev.scenes:
        for n in (sc.llm or {}).get("key_characters") or []:
            key_mentions[str(n).strip().lower()] += 1
    speech: dict[str, Counter[str]] = defaultdict(Counter)
    for u in ev.utterances:
        imp = u.get("impact") or {}
        if u["character"] and imp:
            for k, v in (imp.get("kinds") or {}).items():
                if float(v) >= cfg.impact_min:
                    speech[u["character"]][k] += 1
    heroes = _hero_shot_spans(ev)
    lines = []
    for c in chars:
        n_scenes = sum(
            1
            for sc in ev.scenes
            if any(p.id == c.id and s >= 5 for p, s in ev.on_screen(sc.start_s, sc.end_s))
        )
        hero_n = sum(1 for a, b in heroes if any(p.id == c.id for p, _ in ev.on_screen(a, b)))
        mentions = key_mentions.get(c.name.lower(), 0)
        sp = speech.get(c.name, Counter())
        gender = {1: "female", 2: "male"}.get(c.gender or 0, "gender unknown")
        lines.append(
            f"{c.key} {c.label}: {gender}; {c.screen_s / 60:.1f} min on screen in {n_scenes} "
            f"scenes; {c.lines} lines / {c.words} words"
            + (f"; first seen {tc(c.first_s)}" if c.first_s is not None else "")
            + (f"; lead rank #{c.lead_rank}" if c.lead_rank else "")
            + (f"; billed #{c.billing + 1}" if c.billing is not None else "")
            + f"; key character in {mentions} scene analyses"
            + (
                "; notable lines: " + ", ".join(f"{k} x{v}" for k, v in sp.most_common())
                if sp
                else ""
            )
            + (f"; in {hero_n} hero shot(s)" if hero_n else "")
        )
    return chars, "\n".join(lines)


def theme_table(ev: FilmEvidence, cfg: RolesConfig) -> tuple[list[int], str]:
    by_theme: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for c in ev.cues:
        if c["theme"] is not None:
            by_theme[int(c["theme"])].append(c)
    themes = sorted(t for t, cs in by_theme.items() if len(cs) >= cfg.min_theme_cues)
    key_of = {c.id: c.key for c in ev.characters.values()}
    lines = []
    for t in themes:
        cs = by_theme[t]
        secs = sum(c["end_s"] - c["start_s"] for c in cs)
        mood: Counter[str] = Counter()
        for c in cs:
            for k, v in (c["mood"] or {}).items():
                mood[k] += float(v) * (c["end_s"] - c["start_s"])
        top_mood = ", ".join(f"{k} {v / max(secs, 1):.2f}" for k, v in mood.most_common(2))
        energy = [c["energy"] for c in cs if c["energy"] is not None]
        who: dict[str, float] = defaultdict(float)
        types: Counter[str] = Counter()
        for c in cs:
            for p, s in ev.on_screen(c["start_s"], c["end_s"]):
                who[key_of.get(p.id, p.name)] += s
            for sc in ev.scenes:
                if overlap(sc.start_s, sc.end_s, c["start_s"], c["end_s"]) > 2:
                    for ty in sc.scene_types[:2]:
                        if isinstance(ty, dict) and ty.get("type"):
                            types[str(ty["type"])] += 1
        who_txt = ", ".join(
            f"{k} {100 * v / max(secs, 1):.0f}%"
            for k, v in sorted(who.items(), key=lambda kv: -kv[1])[:4]
        )
        lines.append(
            f"Theme {t}: {len(cs)} cues, {secs / 60:.1f} min, first {tc(cs[0]['start_s'])}, "
            f"last {tc(cs[-1]['start_s'])}; mood {top_mood or 'n/a'}"
            + (f"; energy {sum(energy) / len(energy):.2f}" if energy else "")
            + f"; on screen while playing: {who_txt or 'nobody identified'}"
            + (
                f"; scene types: {', '.join(f'{k} x{v}' for k, v in types.most_common(4))}"
                if types
                else ""
            )
        )
    return themes, "\n".join(lines) or "(no recurring themes)"


def scene_digest(ev: FilmEvidence) -> str:
    out = []
    for i, sc in enumerate(ev.scenes):
        a = sc.llm or {}
        pct = 100 * sc.start_s / ev.duration if ev.duration else 0
        types = ", ".join(
            f"{t['type']} {float(t.get('confidence') or 0):.1f}"
            for t in sc.scene_types[:3]
            if isinstance(t, dict)
        )
        nf = (a.get("narrative_function") or {}).get("primary", "?")
        ind = a.get("induced_emotion") or {}
        keys = ", ".join(a.get("key_characters") or [])
        out.append(
            f"S{i + 1} {tc(sc.start_s)}-{tc(sc.end_s)} ({pct:.0f}%)"
            + (f" [{sc.region}]" if sc.region else "")
            + f" types: {types or 'none'}; function {nf}"
            + (
                f"; audience {ind.get('family')}/{ind.get('nuance')} "
                f"{float(ind.get('intensity') or 0):.0f}"
                if ind
                else ""
            )
            + (f"; key: {keys}" if keys else "")
            + f"\n   {sc.summary or a.get('summary') or '(no summary)'}"
        )
    return "\n".join(out)


def evidence_text(ev: FilmEvidence, cfg: RolesConfig) -> tuple[list[CharInfo], list[int], str]:
    chars, ctab = character_table(ev, cfg)
    themes, ttab = theme_table(ev, cfg)
    text = (
        f"FILM: {ev.movie_text()}\n\nCHARACTERS (use these keys):\n{ctab}\n\n"
        f"BGM THEMES:\n{ttab}\n\nSCENES:\n{scene_digest(ev)}"
    )
    return chars, themes, text


def system_prompt(prompt: Prompt) -> str:
    v = vocabularies()
    return prompt.render_system(
        roles=", ".join(v["story_roles"]),
        theme_roles=", ".join(v["bgm_theme_roles"]),
        segments="\n".join(
            f"- {t.id}" + (f": {t.description}" if t.description else "")
            for t in load_story().key_segments
        ),
    )


def decide(
    ev: FilmEvidence,
    provider: LLMProvider,
    prompt: Prompt,
    cfg: RolesConfig,
    *,
    cache_dir: Any,
    budget: Any,
    sessions: Any,
) -> tuple[RolesAnswer, dict[str, Any], list[CharInfo]]:
    chars, _themes, text = evidence_text(ev, cfg)
    pc = purpose_config(PURPOSE)
    res = call_json(
        provider,
        system_prompt(prompt),
        prompt.render_user(evidence=text),
        schema_for(RolesAnswer),
        max_tokens=int(pc.get("max_tokens", 32000)),
        effort=pc.get("effort"),
        cache_dir=cache_dir,
        purpose=prompt.tag,
        movie_id=ev.movie_id,
        sessions=sessions,
        model_cls=RolesAnswer,
        budget=budget,
        stage=PURPOSE,
    )
    meta = {
        "model": res.model,
        "prompt": prompt.tag,
        "cached": res.cached,
        "cost_usd": round(res.cost_usd, 5),
    }
    return RolesAnswer.model_validate(res.data), meta, chars


def estimate(
    ev: FilmEvidence,
    prompt: Prompt,
    cfg: RolesConfig,
    model: str,
    provider: str,
    cache_dir: Any,
    sessions: Any = None,
) -> StageEstimate:
    est = StageEstimate(PURPOSE, provider, model)
    _, _, text = evidence_text(ev, cfg)
    system, user = system_prompt(prompt), prompt.render_user(evidence=text)
    h = request_hash(provider, model, system, user, schema_for(RolesAnswer))
    hit = cache_dir is not None and (cache_dir / f"{h}.json").is_file()
    st, ut = text_tokens(system), text_tokens(user)
    out_t = expected_output(PURPOSE, sessions)
    est.add(
        CallEstimate(
            PURPOSE, model, st + ut, out_t, 0, estimate_cost(model, st, ut, out_t, False), hit
        )
    )
    if not any(sc.llm.get("summary") for sc in ev.scenes):
        est.note = "scene summaries not ready yet: estimated from the evidence without them"
    return est


def persist(
    session: Any,
    ev: FilmEvidence,
    ans: RolesAnswer,
    meta: dict[str, Any],
    chars: list[CharInfo],
    cfg: RolesConfig,
) -> dict[str, Any]:
    from sqlalchemy import select, update

    from amm.db.models import BgmCue, Character, Movie, Scene

    by_key = {c.key: c for c in chars} | {c.key: c for c in ev.characters.values()}
    session.execute(
        update(Character).where(Character.movie_id == ev.movie_id).values(story_role=None, story={})
    )
    roles_out = []
    seen: set[int] = set()
    for r in sorted(ans.roles, key=lambda r: -r.confidence):
        c = by_key.get(r.character.strip())
        if c is None or c.id in seen or r.confidence < cfg.min_confidence:
            continue
        seen.add(c.id)
        rec = {
            "role": r.role,
            "confidence": round(r.confidence, 3),
            "why": r.why,
            "source": "llm",
            "prompt": meta["prompt"],
        }
        session.execute(
            update(Character).where(Character.id == c.id).values(story_role=r.role, story=rec)
        )
        roles_out.append(
            {"character_id": c.id, "key": c.key, "name": c.name, "actor": c.actor, **rec}
        )

    # BGM themes
    session.execute(
        update(BgmCue)
        .where(BgmCue.movie_id == ev.movie_id)
        .values(theme_role=None, associated_character_id=None)
    )
    themes_out = []
    for t in ans.themes:
        if t.role == "none" or t.confidence < cfg.min_confidence:
            continue
        c = by_key.get(t.character.strip()) if t.character else None
        role = t.role.removesuffix("_theme")
        session.execute(
            update(BgmCue)
            .where(BgmCue.movie_id == ev.movie_id, BgmCue.theme_id == t.theme)
            .values(theme_role=role, associated_character_id=c.id if c else None)
        )
        themes_out.append(
            {
                "theme": t.theme,
                "role": role,
                "character_id": c.id if c else None,
                "name": c.name if c else None,
                "confidence": round(t.confidence, 3),
                "why": t.why,
            }
        )

    # key segments (scene numbers in the answer are 1-based)
    n = len(ev.scenes)
    segs = []
    single_done: set[str] = set()
    singles = {k.id for k in load_story().key_segments if k.single}
    for k in sorted(ans.key_segments, key=lambda k: -k.confidence):
        a, b = sorted((k.start_scene, k.end_scene))
        if not (1 <= a <= n) or k.confidence < cfg.min_confidence:
            continue
        b = min(b, n)
        if k.kind in singles:
            if k.kind in single_done:
                continue
            single_done.add(k.kind)
        segs.append(
            {
                "kind": k.kind,
                "start_scene": a - 1,
                "end_scene": b - 1,
                "start_s": ev.scenes[a - 1].start_s,
                "end_s": ev.scenes[b - 1].end_s,
                "confidence": round(k.confidence, 3),
                "why": k.why,
            }
        )
    segs.sort(key=lambda s: (s["start_s"], s["kind"]))

    # key segments -> scene types (source "roles"), without duplicating a type
    for sc in session.scalars(select(Scene).where(Scene.movie_id == ev.movie_id)):
        types = [t for t in (sc.scene_types or []) if t.get("source") != "roles"]
        have = {t.get("type") for t in types}
        for s in segs:
            if (
                s["kind"] in SEGMENT_TYPES
                and s["start_scene"] <= sc.idx <= s["end_scene"]
                and s["kind"] not in have
            ):
                types.append(
                    {
                        "type": s["kind"],
                        "confidence": s["confidence"],
                        "why": s["why"],
                        "source": "roles",
                    }
                )
                have.add(s["kind"])
        sc.scene_types = types

    m = session.get(Movie, ev.movie_id)
    m.story = {
        **(m.story or {}),
        "roles": roles_out,
        "themes": themes_out,
        "key_segments": segs,
        "roles_meta": meta,
    }
    return {"roles": len(roles_out), "themes": len(themes_out), "key_segments": len(segs)}
