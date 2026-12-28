"""The two LLM uses of personas (P23), both optional, cached and cost-capped.

- **Tagger** (`persona_tags` prompt): genuine opinion posts → the sensitive themes they bring up,
  whether they are about family viewing, and the emotions (emotions.yaml families) they express.
  Answers are cached **per post** (`$AMM_DATA_DIR/personas/post_tags.jsonl`, keyed by prompt
  version + post id + text), so each monthly rebuild only pays for new posts. Posts without a tag
  fall back to the YAML keywords / social.yaml emotion lexicon, and the traits say which.
- **Profile** (`persona_profile` prompt): the computed traits → a short profile citing trait keys.
  Cited keys are checked; an item citing nothing real is dropped. Cached per persona version
  input. With no LLM a template profile is written from the same traits (`method: template`).

An LLM error never fails a build: the tagger stops and keywords stand in.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from amm.llm.prompts import load_prompt
from amm.llm.provider import LLMError, LLMProvider, call_json, purpose_config
from amm.llm.schema import strict_schema
from amm.services.persona_source import Post
from amm.taxonomy.personas import PersonaTaxonomy

log = logging.getLogger(__name__)


class _Tag(BaseModel):
    post: int
    themes: list[str] = Field(default_factory=list)
    family: bool = False
    emotions: list[str] = Field(default_factory=list)


class _Tags(BaseModel):
    answers: list[_Tag]


class _Claim(BaseModel):
    text: str
    cites: list[str]


class _Profile(BaseModel):
    summary: str
    loves: list[_Claim]
    punishes: list[_Claim]


def resolve_provider(tax: PersonaTaxonomy, purpose: str) -> LLMProvider | None:
    """personas.yaml `llm.provider` → a provider, or None (`none`, or nothing configured)."""
    from amm.core.config import get_settings
    from amm.llm.provider import LLMUnavailable, get_provider

    name = tax.llm.provider
    if name == "none":
        return None
    settings = get_settings()
    if name == "auto":
        if settings.amm_llm_provider == "none":  # the user wants no language model at all
            return None
        name = "claude" if settings.anthropic_api_key else "ollama"
    try:
        return get_provider(
            name,
            settings,
            purpose=purpose,
            fixtures=Path(tax.llm.fixtures) if tax.llm.fixtures else None,
        )
    except LLMUnavailable as exc:
        log.warning("persona LLM unavailable: %s", exc)
        return None


# --------------------------------------------------------------------------------------------
# Tagger
# --------------------------------------------------------------------------------------------
class Tagger:
    def __init__(
        self,
        provider: LLMProvider | None,
        cache_file: Path,
        tax: PersonaTaxonomy,
        sessions: Any = None,
    ) -> None:
        from amm.taxonomy.loader import load_emotions

        self.provider = provider
        self.cache_file = cache_file
        self.tax = tax
        self.sessions = sessions
        self.prompt = load_prompt("persona_tags")
        self.themes = [t.id for t in tax.themes]
        self.emotions = [f.id for f in load_emotions().families]
        self.cost = 0.0
        self.calls = 0
        self.errors: list[str] = []
        self._cache: dict[str, dict[str, Any]] = {}
        if cache_file.is_file():
            for line in cache_file.read_text("utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    self._cache[rec["k"]] = rec
                except (json.JSONDecodeError, KeyError):
                    continue

    def key(self, p: Post) -> str:
        """By prompt and post id, not text: the text is deleted at the source after 28 days."""
        return hashlib.sha1(f"{self.prompt.file_hash}|{p.uid}".encode()).hexdigest()[:24]

    def legacy_key(self, p: Post) -> str:
        """The first key (prompt, id and text), so tags cached before the change are reused."""
        h = hashlib.sha1(f"{self.prompt.file_hash}|{p.uid}|{p.text}".encode()).hexdigest()
        return h[:24]

    def _apply(self, p: Post, rec: dict[str, Any]) -> None:
        labels = ["family"] if rec.get("family") else []
        p.tags = {
            "llm": True,
            "themes": [t for t in rec.get("themes", []) if t in self.themes],
            "emotions": [e for e in rec.get("emotions", []) if e in self.emotions][:3],
            "labels": labels,
        }

    def tag(self, posts: Sequence[Post]) -> dict[str, Any]:
        """Apply cached tags, then ask for the missing ones (highest engagement first, up to
        `tag_max_posts` and `budget_usd`). Returns run stats."""
        cfg = self.tax.llm
        pool = [p for p in posts if p.text and len(p.text) >= cfg.tag_min_chars]
        missing = []
        for p in pool:
            rec = self._cache.get(self.key(p)) or self._cache.get(self.legacy_key(p))
            if rec is not None:
                self._apply(p, rec)
            else:
                missing.append(p)
        cached = len(pool) - len(missing)
        asked = 0
        if self.provider is not None and missing and cfg.tag_max_posts:
            missing.sort(key=lambda p: (-p.engagement, p.uid))
            todo = missing[: cfg.tag_max_posts]
            pc = purpose_config("persona_tags")
            system = self.prompt.render_system(
                themes=", ".join(self.themes), emotions=", ".join(self.emotions)
            )
            schema = strict_schema(_Tags)
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_file.open("a", encoding="utf-8") as fh:
                for i in range(0, len(todo), cfg.tag_batch):
                    if self.cost >= cfg.budget_usd:
                        self.errors.append(f"budget ${cfg.budget_usd:.2f} reached")
                        break
                    batch = todo[i : i + cfg.tag_batch]
                    user = self.prompt.render_user(
                        posts="\n\n".join(
                            f"POST {j + 1}: {(p.text or '')[:600]}" for j, p in enumerate(batch)
                        )
                    )
                    try:
                        res = call_json(
                            self.provider,
                            system,
                            user,
                            schema,
                            max_tokens=int(pc.get("max_tokens", 6000)),
                            effort=pc.get("effort"),
                            cache_dir=None,
                            purpose=self.prompt.tag,
                            movie_id=None,
                            sessions=self.sessions,
                            model_cls=_Tags,
                        )
                    except LLMError as exc:
                        self.errors.append(str(exc)[:300])
                        log.warning("persona tagger stopped: %s", exc)
                        break
                    self.calls += 1
                    self.cost += res.cost_usd
                    by_n = {a.post: a for a in _Tags.model_validate(res.data).answers}
                    for j, p in enumerate(batch):
                        a = by_n.get(j + 1)
                        if a is None:
                            continue
                        rec = {"k": self.key(p), **a.model_dump(exclude={"post"})}
                        self._cache[rec["k"]] = rec
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        self._apply(p, rec)
                        asked += 1
        return {
            "pool": len(pool),
            "cached": cached,
            "tagged_now": asked,
            "untagged": len(pool) - cached - asked,
            "calls": self.calls,
            "cost_usd": round(self.cost, 4),
            "errors": self.errors,
            "provider": getattr(self.provider, "name", None),
            "model": getattr(self.provider, "model", None),
        }


# --------------------------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------------------------
def compact(traits: dict[str, Any]) -> dict[str, Any]:
    """The traits the profile may cite, small enough for one prompt."""
    b = traits["base"]
    people = traits["people"]

    def ppl(table: str, n: int) -> list[dict[str, Any]]:
        return [
            {
                "key": r["key"],
                "name": r["name"],
                "support": r["support"],
                "films": r["films"],
                "rating_delta": r["rating"].get("delta"),
                "hit_delta": r["hit"].get("delta"),
                "net_sentiment": r["net_sentiment"],
                "opinion_posts": r["opinion_posts"],
            }
            for r in people[table]["rows"][:n]
        ]

    # Only when there is something to say: an unchanged input keeps its cached profile.
    summ = [
        {k: a[k] for k in ("key", "label", "films", "net", "liked_in", "disliked_in")}
        | {
            "praise": [x["text"] for x in a["praise"]],
            "criticism": [x["text"] for x in a["criticism"]],
        }
        for a in (traits.get("reception") or {}).get("aspects", [])
        if a["status"] == "ok"
    ][:10]
    fans = [
        {k: r[k] for k in ("key", "name", "roles", "fan_posts", "accounts")}
        for r in (traits.get("fanbase") or {}).get("rows", [])[:5]
        if r["accounts"] >= 20
    ]
    extra: dict[str, Any] = {}
    if summ:
        extra["audience_summaries"] = summ
    if fans:
        extra["largest_fanbases"] = fans
    return extra | {
        "base": {
            "key": "base",
            "rating_mean": b["rating"]["weighted"],
            "rated_films": b["rating"]["n"],
            "hit_rate": b["hit"]["weighted"],
            "hit_shares": b["hit"]["shares"],
            "net_sentiment": b["sentiment"]["weighted"],
        },
        "likes": traits["likes"],
        "dislikes": traits["dislikes"],
        "rating_vs_hit": [
            {"key": d["key"], "text": d["text"]} for d in traits["rating_vs_hit"][:5]
        ],
        "heroes": [h for h in people["heroes"].get("top", [])] or ppl("heroes", 5),
        "directors": ppl("directors", 3),
        "music_directors": ppl("music_directors", 3),
        "themes": [
            {"key": t["key"], "verdict": t["verdict"], "text": t["rationale"]}
            for t in traits["themes"]
            if t["verdict"] != "not_enough_data"
        ],
        "emotions": [
            {"key": e["key"], "share": e["share"], "net": e.get("net")}
            for e in traits["emotions"][:5]
        ],
        "segment_splits": [
            {"key": s["key"], "text": s["text"]} for s in traits["segment_splits"][:3]
        ],
        "coverage": {
            "key": "coverage",
            **{
                k: traits["coverage"][k]
                for k in ("films", "rated_films", "genuine_opinion_posts", "share_films_with_posts")
            },
        },
    }


def _keys(c: dict[str, Any]) -> set[str]:
    out: set[str] = set()

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if isinstance(x.get("key"), str):
                out.add(x["key"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(c)
    return out


_TARGET = {"rating": "In ratings", "hit": "At the box office"}


def _claim(t: str, x: dict[str, Any]) -> dict[str, Any]:
    d = x["delta"]
    amount = f"{d:+.2f} points" if t == "rating" else f"{d * 100:+.0f} pts hit rate"
    return {"text": f"{_TARGET[t]}: {x['label']} ({amount}, n={x['n']}).", "cites": [x["key"]]}


def template_profile(c: dict[str, Any], label: str) -> dict[str, Any]:
    """The profile without an LLM: the same traits, in fixed sentences."""
    b = c["base"]
    mean = b["rating_mean"]
    summary = (
        f"The {label} audience in this window: {c['coverage']['rated_films']} rated films "
        f"(mean {mean if mean is not None else 'n/a'}) and "
        f"{c['coverage']['genuine_opinion_posts']} genuine opinion posts."
    )
    loves = [_claim(t, x) for t in ("rating", "hit") for x in c["likes"][t][:2]]
    loves += [
        {"text": f"Supports {h['name']} (support {h['support']:+.2f}).", "cites": [h["key"]]}
        for h in c["heroes"][:2]
        if h["support"] is not None
    ]
    punishes = [_claim(t, x) for t in ("rating", "hit") for x in c["dislikes"][t][:2]]
    punishes += [
        {"text": th["text"], "cites": [th["key"]]}
        for th in c["themes"]
        if th["verdict"] == "punishes"
    ][:2]
    return {"method": "template", "summary": summary, "loves": loves[:5], "punishes": punishes[:5]}


def write_profile(
    provider: LLMProvider | None,
    traits: dict[str, Any],
    label: str,
    cache_dir: Path | None,
    sessions: Any = None,
) -> dict[str, Any]:
    c = compact(traits)
    keys = _keys(c)
    if provider is None:
        return template_profile(c, label)
    prompt = load_prompt("persona_profile")
    pc = purpose_config("persona_profile")
    try:
        res = call_json(
            provider,
            prompt.render_system(),
            prompt.render_user(
                persona=label, traits=json.dumps(c, ensure_ascii=False, default=str)
            ),
            strict_schema(_Profile),
            max_tokens=int(pc.get("max_tokens", 8000)),
            effort=pc.get("effort"),
            cache_dir=cache_dir,
            purpose=prompt.tag,
            movie_id=None,
            sessions=sessions,
            model_cls=_Profile,
        )
    except LLMError as exc:
        out = template_profile(c, label)
        out["error"] = str(exc)[:300]
        return out
    prof = _Profile.model_validate(res.data)
    dropped = 0

    def keep(items: list[_Claim]) -> list[dict[str, Any]]:
        nonlocal dropped
        out = []
        for it in items:
            cites = [k for k in it.cites if k in keys]
            if not cites:
                dropped += 1
                continue
            out.append({"text": it.text, "cites": cites})
        return out[:5]

    return {
        "method": "llm",
        "model": res.model,
        "cached": res.cached,
        "cost_usd": round(res.cost_usd, 4),
        "summary": prof.summary,
        "loves": keep(prof.loves),
        "punishes": keep(prof.punishes),
        "uncited_dropped": dropped,
    }
