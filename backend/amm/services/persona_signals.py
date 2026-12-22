"""Per-post and per-film signals for audience personas (P23), computed before any trait.

- `classify`: the genuine-post filter (personas.yaml `genuine`): drop invalid rows, fan posts
  (fandom strength, never opinion), exclusions, opinion; everything else is "other".
- `polarity`: AuraSentimentAnalyser's label (POSITIVE = score/100, NEGATIVE = -(1 - score/100),
  NEUTRAL 0, as P18), else the social.yaml lexicon on the text, else unknown.
- `Gazetteer` / `link_posts`: people named in the text (folded full names, distinctive first /
  last names, fan aliases) and the people, film and genres of the post's entity.
- `membership`: home posts (the persona's languages, from its regions or an unknown one) and
  cross-language posts (its home regions, another language).
- `assign_segments`: sub-audiences from the YAML rules (a post can be in several).
- `fan_wars`, `bursts`, `rating_bombing`: rival-fandom negativity, coordinated near-duplicate
  bursts and rating-side bombing, each with its evidence.
- `clashes`, `recency_weight`, `composite_weights`.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, TypeVar

import numpy as np

from amm.services.aura_history import letters
from amm.services.persona_source import Film, Post, SourceData, truth
from amm.services.social_text import fold_key, lexicon_sentiment
from amm.taxonomy.personas import Persona, PersonaTaxonomy, Rule, Segment
from amm.taxonomy.social import SocialTaxonomy

T = TypeVar("T")
_TOK = re.compile(r"[a-z0-9]+")


# --------------------------------------------------------------------------------------------
# Keyword sets: one compiled pattern per list (whole words for Latin terms, substrings otherwise,
# as social_text.contains_term)
# --------------------------------------------------------------------------------------------
class TermSet:
    def __init__(self, terms: Iterable[str]):
        latin: list[str] = []
        other: list[str] = []
        for t in terms:
            t = t.lower()
            if not t:
                continue
            (latin if re.fullmatch(r"[a-z0-9' -]+", t) else other).append(t)
        self.other = other
        self.rx = (
            re.compile(
                r"(?<![a-z0-9])(?:"
                + "|".join(re.escape(t) for t in sorted(latin, key=len, reverse=True))
                + r")(?![a-z0-9])"
            )
            if latin
            else None
        )

    def any(self, low: str) -> bool:
        if self.rx is not None and self.rx.search(low):
            return True
        return any(t in low for t in self.other)


_TERMSETS: dict[tuple[str, ...], TermSet] = {}


def termset(terms: Sequence[str]) -> TermSet:
    k = tuple(terms)
    ts = _TERMSETS.get(k)
    if ts is None:
        ts = _TERMSETS[k] = TermSet(terms)
    return ts


def keyword_evidence(p: Post, tax: PersonaTaxonomy, soc: SocialTaxonomy) -> None:
    """Keyword themes and emotions of a post's text, once (`p.kw`)."""
    low = (p.text or "").lower()
    if not low:
        if not p.from_capture:
            p.kw = {"themes": [], "emotions": [], "rules": []}
        return
    p.kw = {
        "themes": [th.id for th in tax.themes if th.keywords and termset(th.keywords).any(low)],
        "emotions": [fam for fam, terms in soc.emotions.items() if termset(terms).any(low)],
        # sub-audience rules whose keywords the text has (kept for when the text is gone)
        "rules": [
            rule_id(sg.id, i)
            for sg in tax.segments
            for i, r in enumerate(sg.rules)
            if r.keywords and termset(r.keywords).any(low)
        ],
    }


def rule_id(segment: str, i: int) -> str:
    return f"{segment}:{i}"


# --------------------------------------------------------------------------------------------
# Genuine filter + polarity
# --------------------------------------------------------------------------------------------
def classify(p: Post, tax: PersonaTaxonomy) -> str:
    g = tax.genuine
    if p.category in g.drop_categories:
        return "dropped"
    if p.intent in g.fan_intents or p.author_type in g.fan_author_types:
        if p.author_type in ("bot_spam", "irrelevant"):
            return "excluded"
        return "fan"
    if p.intent in g.exclude_intents or p.author_type in g.exclude_author_types:
        return "excluded"
    if g.exclude_promotional and p.promo:
        return "excluded"
    if p.intent in g.opinion_intents and p.author_type in g.opinion_author_types:
        return "opinion"
    return "other"


def polarity(p: Post, soc: SocialTaxonomy) -> tuple[float | None, str | None]:
    if p.label in ("POSITIVE", "NEGATIVE", "NEUTRAL"):
        sc = (p.label_score if p.label_score is not None else 50) / 100.0
        if p.label == "POSITIVE":
            return round(max(sc, 0.5), 3), "analyser"
        if p.label == "NEGATIVE":
            return round(-max(1 - sc, 0.5), 3), "analyser"
        return 0.0, "analyser"
    if p.text:
        lex = lexicon_sentiment(p.text, soc.sentiment)
        if lex is not None:
            return lex.polarity, "lexicon"
    return None, None


def sign(pol: float | None, neg_max: float = -0.2) -> int:
    """+1 positive, -1 negative, 0 neutral / unknown."""
    if pol is None:
        return 0
    if pol <= neg_max:
        return -1
    if pol >= 0.2:
        return 1
    return 0


# --------------------------------------------------------------------------------------------
# People gazetteer + linking
# --------------------------------------------------------------------------------------------
@dataclass
class Person:
    name: str
    roles: set[str] = field(default_factory=set)  # lead | director | music_director | supporting
    languages: Counter[str] = field(default_factory=Counter)


def fold_tokens(text: str, soc: SocialTaxonomy) -> tuple[str, ...]:
    """Heavy folding (social.yaml `fold`), for word sets (bursts), not for names."""
    return tuple(_TOK.findall(fold_key(text, soc.fold)))


def name_tokens(text: str) -> tuple[str, ...]:
    """Person-name tokens: the credit-name phonetic key of names.py (romanised, initials joined,
    aa→a, th→t, doubled letters…). Much lighter than the lyric fold, so "Vidhu" never meets
    "with" and "Sithara" never meets "star"."""
    from amm.services.names import phonetic_key

    return tuple(phonetic_key(text).split())


_SHORT_ALIAS = 4  # an alias this short must appear in capitals or as a #tag / @mention


class Gazetteer:
    """Name phrases → people. Full names always; a distinctive first or last name of a
    multi-word name when it is unique, long enough and not ambiguous; aliases from the YAML.
    A single-word name needs a phonetic key of at least `min_name_chars` letters."""

    def __init__(self, films: Sequence[Film], tax: PersonaTaxonomy, soc: SocialTaxonomy):
        self.soc = soc
        self.people: dict[str, Person] = {}
        self._resolved: dict[str, str | None] = {}
        self._tokens: dict[str, frozenset[str]] = {}
        self._letters: dict[str, list[str]] = {}
        for f in films:
            for i, n in enumerate(f.leads):
                self._add(n, "lead", f.language).roles.add(f"lead_{i + 1}")
            if f.director:
                self._add(f.director, "director", f.language)
            if f.music_director:
                self._add(f.music_director, "music_director", f.language)
            for n, _ in f.supporting:
                self._add(n, "supporting", f.language)
        pc = tax.people
        ambiguous = {name_tokens(a) for a in pc.ambiguous_single_names}
        self.phrases: dict[tuple[str, ...], tuple[str, str]] = {}  # phrase → (name, method)
        handles: dict[tuple[str, ...], set[str]] = defaultdict(set)
        for name in self.people:
            toks = name_tokens(name)
            if not toks:
                continue
            if len(toks) == 1:
                if len(toks[0]) >= pc.min_name_chars and toks not in ambiguous:
                    self.phrases[toks] = (name, "name")
                continue
            if (
                sum(len(t) for t in toks) >= pc.min_name_chars + 2
            ):  # "Nyla Usha" → "nil usa": too short
                self.phrases[toks] = (name, "name")
            for t in {toks[0], toks[-1]}:
                if len(t) >= max(6, pc.min_name_chars) and (t,) not in ambiguous:
                    handles[(t,)].add(name)
        for h, names in handles.items():
            if len(names) == 1 and h not in self.phrases:
                self.phrases[h] = (next(iter(names)), "handle")
        self.unresolved_aliases: list[str] = []
        self.short_aliases: dict[str, str] = {}  # upper-case acronym → name
        for alias, target in pc.aliases.items():
            hit = self.resolve(target)
            if hit is None:
                self.unresolved_aliases.append(alias)
                continue
            if len(alias.replace(" ", "")) <= _SHORT_ALIAS:
                self.short_aliases[alias.replace(" ", "").upper()] = hit
            else:
                self.phrases[name_tokens(alias)] = (hit, "alias")
        self._short_rx = (
            re.compile(
                r"(?<![A-Za-z0-9])(?:(?:[#@](?i:"
                + "|".join(map(re.escape, self.short_aliases))
                + r"))|(?:"
                + "|".join(map(re.escape, self.short_aliases))
                + r"))(?![A-Za-z0-9])"
            )
            if self.short_aliases
            else None
        )
        self.max_len = max((len(k) for k in self.phrases), default=1)

    def _add(self, name: str, role: str, lang: str) -> Person:
        p = self.people.setdefault(name, Person(name))
        p.roles.add(role)
        if lang:
            p.languages[lang] += 1
        return p

    def resolve(self, target: str) -> str | None:
        """An alias target → a gazetteer name (same letters, else token containment, unique)."""
        if target in self.people:
            return target
        if target in self._resolved:
            return self._resolved[target]
        if not self._tokens:
            self._tokens = {n: frozenset(name_tokens(n)) for n in self.people}
            self._letters = defaultdict(list)
            for n in self.people:
                self._letters[letters(n)].append(n)
        out: str | None = None
        same = self._letters.get(letters(target))
        if same:
            out = same[0]
        else:
            tt = frozenset(name_tokens(target))
            if tt:
                cands = [n for n, nt in self._tokens.items() if nt and (nt >= tt or nt <= tt)]
                leads = [n for n in cands if "lead" in self.people[n].roles]
                pick = leads or cands
                out = pick[0] if len(pick) == 1 else None
        self._resolved[target] = out
        return out

    def find(self, text: str) -> dict[str, str]:
        """People named in a text: name → how (name | handle | alias)."""
        toks = name_tokens(text)
        out: dict[str, str] = {}
        n = len(toks)
        i = 0
        while i < n:
            step = 1
            for k in range(min(self.max_len, n - i), 0, -1):
                hit = self.phrases.get(toks[i : i + k])
                if hit is not None:
                    out.setdefault(hit[0], hit[1])
                    step = k  # a matched phrase consumes its tokens ("Preethi Asrani" ≠ "Asrani")
                    break
            i += step
        if self._short_rx is not None:
            for m in self._short_rx.finditer(text):
                key = m.group(0).lstrip("#@").upper()
                name = self.short_aliases.get(key)
                if name:
                    out.setdefault(name, "alias")
        return out


def link_posts(data: SourceData, gaz: Gazetteer, tax: PersonaTaxonomy) -> dict[str, int]:
    """Fill people / film / genres on every post. Returns counts by link method."""
    films = {f.key: f for f in data.films}
    roles = tax.people.entity_roles
    stats: Counter[str] = Counter()
    for p in data.posts:
        ent = data.entities.get(p.entity) if p.entity else None
        if ent is not None:
            p.genres = list(ent.genres)
            p.film_key = ent.film_key
            f = films.get(ent.film_key) if ent.film_key else None
            if f is not None:
                for r in roles:
                    who = (
                        f.leads[0]
                        if r == "lead_1" and f.leads
                        else f.leads[1]
                        if r == "lead_2" and len(f.leads) > 1
                        else f.director
                        if r == "director"
                        else f.music_director
                        if r == "music_director"
                        else None
                    )
                    if who:
                        p.people.add(who)
                        stats["entity_film"] += 1
            elif ent.director and "director" in roles:
                name = gaz.resolve(ent.director)
                if name:
                    p.people.add(name)
                    stats["entity_director"] += 1
        if p.text:
            p.text_people = gaz.find(p.text)
        for name, how in p.text_people.items():  # from the text, or captured while it existed
            p.people.add(name)
            stats[f"captured_{how}" if p.from_capture else how] += 1
    return dict(stats)


# --------------------------------------------------------------------------------------------
# Persona membership + composite weights + recency
# --------------------------------------------------------------------------------------------
def membership(p: Post, persona: Persona) -> str | None:
    """home | cross | None. A home post is about a film in the persona's languages, posted from
    one of its regions or an unknown one; a cross post is from its home regions about a film in
    another language. A post with no film language from a home region counts as home."""
    langs = persona.languages
    if p.language in langs:
        if p.region is None or p.region in persona.regions:
            return "home"
        return None
    if p.region in persona.home_regions:
        return "home" if p.language is None else "cross"
    return None


def film_in(f: Film, persona: Persona) -> bool:
    return f.language in persona.languages


def composite_weights(
    items: Sequence[T], lang_of: Callable[[T], str | None], weights: dict[str, float]
) -> list[float]:
    """Per item: its language's market weight ÷ that language's share of the items, so each
    language contributes its weight whatever its count (mean weight 1). Items with a language
    outside the weights (or none) get 1. A single-language persona gets all 1."""
    if len(weights) <= 1:
        return [1.0] * len(items)
    counts = Counter(lang_of(x) for x in items)
    n_in = sum(c for lang, c in counts.items() if lang in weights)
    present = {lang: w for lang, w in weights.items() if counts.get(lang)}
    tot = sum(present.values()) or 1.0
    out = []
    for x in items:
        lang = lang_of(x)
        if lang in present:
            out.append((present[lang] / tot) / (counts[lang] / n_in))
        else:
            out.append(1.0)
    return out


def months_between(a: date, b: date) -> float:
    return (b - a).days / 30.4375


def recency_weight(d: date | datetime, as_of: date, half_life_months: float) -> float:
    dd = d.date() if isinstance(d, datetime) else d
    age = max(0.0, months_between(dd, as_of))
    return float(0.5 ** (age / half_life_months))


# --------------------------------------------------------------------------------------------
# Sub-audiences
# --------------------------------------------------------------------------------------------
def author_fan_share(posts: Iterable[Post]) -> dict[str, float]:
    tot: Counter[str] = Counter()
    fan: Counter[str] = Counter()
    for p in posts:
        if p.author and p.kind in ("opinion", "fan", "rival", "burst"):
            tot[p.author] += 1
            fan[p.author] += p.kind == "fan"
    return {a: fan[a] / n for a, n in tot.items() if n}


def rule_matches(p: Post, r: Rule, fan_share: dict[str, float], rid: str = "") -> bool:
    if r.platforms and p.platform not in r.platforms:
        return False
    if r.author_types and p.author_type not in r.author_types:
        return False
    if r.regions and p.region not in r.regions:
        return False
    if r.topics and p.topic not in r.topics:
        return False
    if r.min_words and p.words < r.min_words:
        return False
    if r.min_author_fan_share is not None and (
        not p.author or fan_share.get(p.author, 0.0) < r.min_author_fan_share
    ):
        return False
    if r.llm_tags and not (set(r.llm_tags) & set(p.tags.get("labels", []))):
        return False
    if r.keywords:
        low = (p.text or "").lower()
        if low:
            if not termset(r.keywords).any(low):
                return False
        elif rid not in p.kw.get("rules", []):  # text gone: the captured rule hits
            return False
    return True


def assign_segments(
    posts: Iterable[Post], segments: Sequence[Segment], fan_share: dict[str, float]
) -> Counter[str]:
    n: Counter[str] = Counter()
    for p in posts:
        p.segments = {
            s.id
            for s in segments
            if any(rule_matches(p, r, fan_share, rule_id(s.id, i)) for i, r in enumerate(s.rules))
        }
        for s in p.segments:
            n[s] += 1
    return n


# --------------------------------------------------------------------------------------------
# Fan wars: negative posts about hero A by fans of a rival hero B
# --------------------------------------------------------------------------------------------
@dataclass
class FanWarResult:
    fandom: dict[str, dict[str, int]]  # loyal fan author → hero / film → fan posts
    rival: dict[str, list[Post]]  # target A → rival-fan negative posts
    rival_of: dict[str, Counter[str]]  # target A → rival fandom B → posts
    kinds: dict[str, str] = field(default_factory=dict)  # target → "hero" | "film"


def _fan_targets(p: Post, heroes: set[str], film_level: bool) -> set[str]:
    out = p.people & heroes
    if film_level and p.entity:
        out = out | {p.entity}
    return out


def fan_wars(posts: Sequence[Post], heroes: set[str], tax: PersonaTaxonomy) -> FanWarResult:
    """Rival-fandom negativity. An author is a fan of a hero (or, with `film_level`, of a film)
    with ≥ `min_fan_posts` fan posts for it, and loyal when a fan of at most `max_fandoms`
    targets (more is a promo / aggregator account). A loyal fan's negative opinion post about
    another hero or film, that does not also touch their own, is rival negativity: it is taken
    out of opinion and counted beside the target, never as dislike."""
    cfg = tax.fan_war
    fandom: dict[str, Counter[str]] = defaultdict(Counter)
    for p in posts:
        if p.kind == "fan" and p.author:
            for h in _fan_targets(p, heroes, cfg.film_level):
                fandom[p.author][h] += 1
    fans: dict[str, set[str]] = {}
    for a, c in fandom.items():
        mine = {h for h, n in c.items() if n >= cfg.min_fan_posts}
        if mine and len(mine) <= cfg.max_fandoms:
            fans[a] = mine
    rival: dict[str, list[Post]] = defaultdict(list)
    rival_of: dict[str, Counter[str]] = defaultdict(Counter)
    for p in posts:
        if p.kind != "opinion" or not p.author or sign(p.polarity, cfg.negative_max_polarity) >= 0:
            continue
        own = fans.get(p.author)
        if not own:
            continue
        about = _fan_targets(p, heroes, cfg.film_level)
        targets = about - own
        if not targets or about & own:  # nothing rival, or (also) about their own idol
            continue
        p.kind = "rival"
        p.flags.append("rival_fan")
        for a in targets:
            rival[a].append(p)
            for b in own:
                rival_of[a][b] += 1
    kinds = {t: ("hero" if t in heroes else "film") for t in rival}
    return FanWarResult(
        {a: dict(c) for a, c in fandom.items() if a in fans}, dict(rival), dict(rival_of), kinds
    )


# --------------------------------------------------------------------------------------------
# Coordinated bursts: near-duplicate posts close together by low-history authors
# --------------------------------------------------------------------------------------------
@dataclass
class Burst:
    target: str
    direction: int
    posts: list[Post]
    low_history_share: float

    @property
    def key(self) -> str:
        return f"{self.target}|{self.direction}|{min(p.at for p in self.posts).isoformat()}"

    def stored(self) -> dict[str, Any]:
        """What persona_post_signals keeps on each member post."""
        return {
            "key": self.key,
            "target": self.target,
            "direction": self.direction,
            "low": round(self.low_history_share, 3),
        }

    def evidence(self, k: int) -> dict[str, Any]:
        ts = [p.at for p in self.posts]
        return {
            "target": self.target,
            "direction": "positive" if self.direction > 0 else "negative",
            "posts": len(self.posts),
            "authors": len({p.author for p in self.posts}),
            "low_history_share": round(self.low_history_share, 2),
            "from": min(ts).isoformat(timespec="minutes"),
            "to": max(ts).isoformat(timespec="minutes"),
            "examples": [
                p.to_example() for p in sorted(self.posts, key=Post.readable_first_key)[:k]
            ],
        }


def _wordset(p: Post, soc: SocialTaxonomy) -> frozenset[str]:
    t = re.sub(r"https?://\S+|[@#]\w+", " ", (p.text or "").lower())
    return frozenset(fold_tokens(t, soc))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def bursts(
    posts: Sequence[Post], author_posts: dict[str, int], tax: PersonaTaxonomy, soc: SocialTaxonomy
) -> list[Burst]:
    cfg = tax.bursts
    win = timedelta(hours=cfg.window_hours)
    groups: dict[tuple[str, int], list[Post]] = defaultdict(list)
    for p in posts:
        if p.kind != "opinion" or not p.text or p.words < cfg.min_words:
            continue
        d = sign(p.polarity, tax.fan_war.negative_max_polarity)
        if d == 0:
            continue
        target = p.entity or (sorted(p.people)[0] if p.people else None)
        if target:
            groups[(target, d)].append(p)
    out: list[Burst] = []
    for (target, d), ps in groups.items():
        if len(ps) < cfg.min_cluster:
            continue
        ps.sort(key=lambda x: x.at)
        sets = {p.uid: _wordset(p, soc) for p in ps}
        clusters: list[list[Post]] = []
        for p in ps:
            best, best_s = None, 0.0
            for c in clusters:
                if p.at - c[0].at > win:  # the whole cluster fits in one window (no chaining)
                    continue
                s = jaccard(sets[p.uid], sets[c[0].uid])
                if s >= cfg.similarity and s > best_s:
                    best, best_s = c, s
            if best is None:
                clusters.append([p])
            else:
                best.append(p)
        for c in clusters:
            if len(c) < cfg.min_cluster:
                continue
            low = sum(
                1 for p in c if author_posts.get(p.author or "", 0) <= cfg.low_history_max_posts
            ) / len(c)
            if low < cfg.low_history_share:
                continue
            for p in c:
                p.kind = "burst"
                p.flags.append("burst")
            out.append(Burst(target, d, c, low))
    out.sort(key=lambda b: -len(b.posts))
    return out


# --------------------------------------------------------------------------------------------
# Rating-side bombing
# --------------------------------------------------------------------------------------------
def rating_bombing(
    films: Sequence[Film],
    tax: PersonaTaxonomy,
    film_sentiment: dict[str, tuple[float, int]],
) -> dict[str, dict[str, Any]]:
    """Films whose rating_10 is far below what their hit label, revenue / budget and genuine
    sentiment suggest (leave-one-out fit over the persona's films), with a vote band far above
    the median of films of their budget tercile. film key → evidence."""
    cfg = tax.rating_bombing
    hv = tax.truth.hit_values
    rows = []
    for f in films:
        r, src = truth(f, tax)
        if r is None or src != "rating_10" or f.hit_label not in hv:
            continue
        lr = math.log(f.revenue / f.budget) if f.revenue and f.budget else None
        rows.append((f, r, hv[f.hit_label], lr))
    if len(rows) < tax.min_counts.persona_films:
        return {}
    # budget terciles → median vote band
    budgets = sorted(f.budget for f, *_ in rows if f.budget)
    cuts = [budgets[len(budgets) // 3], budgets[2 * len(budgets) // 3]] if len(budgets) >= 3 else []

    def tercile(f: Film) -> int:
        if not f.budget or not cuts:
            return -1
        return 0 if f.budget < cuts[0] else 1 if f.budget < cuts[1] else 2

    bands: dict[int, list[int]] = defaultdict(list)
    for f, *_ in rows:
        bands[tercile(f)].append(int(f.rating_range or 0))
    med = {t: float(np.median(v)) for t, v in bands.items() if v}
    mean_sent = (
        float(np.mean([s for s, n in film_sentiment.values() if n >= cfg.min_posts_for_sentiment]))
        if any(n >= cfg.min_posts_for_sentiment for _, n in film_sentiment.values())
        else 0.0
    )
    X = np.array(
        [
            [1.0, h, lr if lr is not None else 0.0, 1.0 if lr is None else 0.0]
            for _, _, h, lr in rows
        ]
    )
    y = np.array([r for _, r, _, _ in rows])
    out: dict[str, dict[str, Any]] = {}
    for i, (f, r, _h, lr) in enumerate(rows):
        mask = np.ones(len(rows), dtype=bool)
        mask[i] = False
        coef, *_ = np.linalg.lstsq(X[mask], y[mask], rcond=None)
        exp = float(X[i] @ coef)
        sent = film_sentiment.get(f.key)
        if sent and sent[1] >= cfg.min_posts_for_sentiment:
            exp += cfg.sentiment_slope * (sent[0] - mean_sent)
        resid = r - exp
        band = int(f.rating_range or 0)
        m = med.get(tercile(f))
        if resid <= -cfg.residual and m and band >= cfg.vote_band_factor * m:
            out[f.key] = {
                "film": f.title,
                "release": f.release.isoformat(),
                "rating_10": r,
                "expected": round(exp, 2),
                "residual": round(resid, 2),
                "hit_label": f.hit_label,
                "revenue_budget": round(math.exp(lr), 2) if lr is not None else None,
                "genuine_sentiment": round(sent[0], 3) if sent else None,
                "sentiment_posts": sent[1] if sent else 0,
                "vote_band": band,
                "median_band_for_budget": m,
                "weight": cfg.weight,
            }
    return out


# --------------------------------------------------------------------------------------------
# Clashes
# --------------------------------------------------------------------------------------------
def is_big(f: Film, tax: PersonaTaxonomy) -> bool:
    c = tax.traits.clash
    return bool(
        (f.budget and f.budget >= c.min_budget_usd) or (f.screens and f.screens >= c.min_screens)
    )


def clashes(films: Sequence[Film], tax: PersonaTaxonomy) -> dict[str, list[str]]:
    """film key → titles of the big films in the same language released within ± days."""
    days = tax.traits.clash.days
    big = [f for f in films if is_big(f, tax)]
    out: dict[str, list[str]] = {}
    for f in films:
        rivals = [
            g.title
            for g in big
            if g.key != f.key
            and g.language == f.language
            and abs((g.release - f.release).days) <= days
        ]
        out[f.key] = rivals
    return out
