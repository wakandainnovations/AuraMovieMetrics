"""P25 term maths on hand-made traits: every term, the gate, hype, sub-audiences, hit chance,
similar films, the fit's accept and reject paths. No database."""

from __future__ import annotations

import copy
from datetime import date
from typing import Any

import numpy as np
import pytest

from amm.services import persona_fit as fit
from amm.services import persona_rating as pr
from amm.services import persona_terms as pt
from amm.services.persona_market import Surroundings, buzz_of, film_key, surround, without_entity
from amm.services.persona_source import Entity, Film, Post, SourceData
from amm.taxonomy.archetypes import load_archetypes
from amm.taxonomy.persona_rating import FITTED, PersonaRatingTaxonomy, load_persona_rating
from amm.taxonomy.personas import load_personas

CFG, TAX, ATAX = load_persona_rating(), load_personas(), load_archetypes()
REL = date(2026, 6, 1)


def eff(rating: float | None, hit: float | None = None) -> dict[str, Any]:
    def one(x: float | None) -> dict[str, Any]:
        return {"status": "not_enough_data"} if x is None else {"status": "ok", "delta": x}

    return {"rating": one(rating), "hit": one(hit)}


def person(name: str, rating: float | None, sentiment: float | None, **kw: Any) -> dict[str, Any]:
    s = {"status": "ok", "delta": sentiment} if sentiment is not None else {"status": "ned"}
    return {"key": f"p:{name}", "name": name, **eff(rating), "sentiment": s, "flags": [],
            "rationale": f"{name}.", "by_entity": {}, **kw}  # fmt: skip


def level(level_: str, rating: float, hit: float | None = None) -> dict[str, Any]:
    return {"key": f"l:{level_}", "level": level_, **eff(rating, hit), "rationale": level_}


def make_traits(**over: Any) -> dict[str, Any]:
    t: dict[str, Any] = {
        "persona": {"id": "tamil", "label": "Tamil", "languages": ["tamil"]},
        "base": {
            "rating": {"weighted": 6.5, "sd": 1.0},
            "hit": {"weighted": 0.4, "counts": {"hit": 40, "avg": 20, "flop": 40}, "n": 100},
            "sentiment": {"weighted": 0.2},
        },
        "genres": [
            {"key": "genre:Drama", "genre": "Drama", **eff(0.5, 0.1), "rationale": "drama"},
            {"key": "genre:Action", "genre": "Action", **eff(-0.4, 0.2), "rationale": "action"},
        ],
        "genre_pairs": [],
        "archetypes": [
            {"key": "archetype:courtroom_drama", "id": "courtroom_drama", **eff(0.6),
             "rationale": "court"}
        ],
        "format": {
            "runtime": {"label": "Runtime", "levels": [level("standard", 0.2)]},
            "songs": {"label": "Songs", "levels": [level("no songs", -0.1)]},
            "certificate": {"label": "Certificate", "levels": [level("UA", -0.2)]},
            "remake": {"label": "Remake", "levels": [level("remake", -0.3)]},
            "release_timing": {"label": "Timing", "levels": [level("festival / holiday", 0.3)]},
        },
        "release_context": {"levels": [level("clash", -0.4, -0.1), level("no clash", 0.1, 0.02)]},
        "people": {
            "heroes": {"index": [person("Star A", 0.8, 0.3), person("Post Only", None, 0.5)]},
            "directors": {"index": [person("Dir B", -0.5, None)]},
            "music_directors": {"index": []},
            "supporting": {"index": [person("Comic C", 0.4, None, flags=["comedian"])]},
        },
        "themes": [
            {"id": "politics", "label": "Politics", "status": "ok", "delta": -0.5,
             "verdict": "punishes", "rationale": "politics."},
            {"id": "religion", "label": "Religion", "status": "ok", "delta": 0.4,
             "verdict": "neutral", "rationale": "religion."},
        ],
        "emotions": [
            {"emotion": "joy", "status": "ok", "delta": 0.3, "posts": 50},
            {"emotion": "boredom", "status": "ok", "delta": -0.7, "posts": 50},
        ],
        "aspects": {"topics": [
            {"topic": "music_songs", "posts": 70}, {"topic": "story_screenplay", "posts": 10},
            {"topic": "cast_performance", "posts": 10},
            {"topic": "direction_technical_craft", "posts": 10}]},
        "cross_language": {"languages": [
            {"key": "cross:telugu", "language": "telugu", "status": "ok", "delta": 0.25,
             "posts": 90, "rationale": "telugu."},
            {"key": "cross:kannada", "language": "kannada", "status": "ned", "posts": 4,
             "rationale": "few."}]},
        "segments": {
            "mass": {"id": "mass", "label": "Mass", "status": "ok", "posts": 500, "delta": 0.3,
                     "genres": [{"genre": "Drama", "status": "ok", "delta": 0.3}],
                     "themes": [], "emotions": [], "topics": [], "heroes_index": []},
            "young_urban": {"id": "young_urban", "label": "Young urban", "status": "ok",
                            "posts": 200, "delta": -0.3,
                            "genres": [{"genre": "Drama", "status": "ok", "delta": -0.9}],
                            "themes": [], "emotions": [], "topics": [], "heroes_index": []},
            "family": {"id": "family", "label": "Family", "status": "not_enough_data", "posts": 9},
        },
        "coverage": {"genuine_opinion_posts": 1000},
        "freshness": {"weight": {"rating": 0.0, "hit": 0.0}, "note": "Not validated."},
        "image_break": {"index": []},
    }  # fmt: skip
    return t | over


def make_facts(**over: Any) -> pt.Facts:
    kw: dict[str, Any] = {
        "title": "Our Film", "release": REL, "language": "tamil", "genres": ["Drama"],
        "leads": ["Star A"], "craft_points": 0.5, "craft_why": "VA 7.0",
    }  # fmt: skip
    return pt.Facts(**(kw | over))


def terms(
    traits: dict[str, Any] | None = None, facts: pt.Facts | None = None,
    market: pt.Market | None = None, segment: dict[str, Any] | None = None,
) -> pt.FilmTerms:  # fmt: skip
    return pt.FilmTerms(
        traits or make_traits(), facts or make_facts(), market or pt.Market(), CFG, TAX, segment
    )


def total(t: pt.Term) -> float:
    return sum(p.rating for p in t.parts)


# -- each term ----
def test_craft_moves_rating_and_hit_and_says_when_unknown() -> None:
    t = terms().craft()
    assert total(t) == 0.5
    assert t.parts[0].hit == pytest.approx(0.5 * CFG.craft.hit_logit_per_point)
    assert terms(facts=make_facts(craft_points=None)).craft().status == "no_data"


def test_taste_sums_genre_type_format_emotions_and_aspects() -> None:
    f = make_facts(
        tags=[{"id": "courtroom_drama", "weight": 0.5}],
        runtime=140,
        has_songs=False,
        cbfc="UA",
        cbfc_note="Ours.",
        remake=True,
        emotions={"joy": 0.4, "boredom": 0.6},
        scores={"songs": 30, "craft.bgm_fit": 30, "craft.performance": 80, "climax": 80,
                "craft.pacing": 80},
    )  # fmt: skip
    parts = {p.id: p for p in terms(facts=f).taste().parts}
    c = CFG.taste
    assert parts["genre:Drama"].rating == pytest.approx(c.genre * 0.5)
    assert parts["genre:Drama"].hit > 0
    assert parts["archetype:courtroom_drama"].rating == pytest.approx(c.archetype * 0.5 * 0.6)
    assert parts["l:remake"].rating == pytest.approx(c.format * -0.3)
    assert parts["l:UA"].why.endswith("Ours.")
    assert "l:no songs" in parts
    assert parts["emotion:joy"].rating > 0 > parts["emotion:boredom"].rating
    # they talk about music most, and the music is this film's weak side
    assert parts["aspect:music_songs"].rating < 0
    assert "genre:Action" not in parts


def test_support_uses_ratings_and_posts_and_names_the_unknown() -> None:
    f = make_facts(leads=["star a.", "Post Only"], director="Dir B", music_director="Nobody",
                   supporting=["Comic C"])  # fmt: skip
    t = terms(facts=f).support()
    parts = {p.label: p.rating for p in t.parts}
    c = CFG.support
    want = c.roles["lead_1"] * (0.8 + c.sentiment * CFG.points.per_net * 0.3)
    assert parts["Star A (lead)"] == pytest.approx(want)
    assert parts["Post Only (second lead)"] == pytest.approx(
        c.roles["lead_2"] * c.post_only * CFG.points.per_net * 0.5
    )
    assert parts["Dir B (director)"] < 0 < parts["Comic C (comedian)"]
    assert "Nobody" in t.why
    assert terms(facts=make_facts(leads=["Who"])).support().status == "no_data"


def test_image_break_themes_cross_language_and_buzz() -> None:
    b = {"hero": "Star A", "is_break": True, "rating": -0.3, "hit": -0.1, "rationale": "r"}
    assert total(terms(market=pt.Market(image_break=b)).image_break()) == -0.3
    off = terms(market=pt.Market(image_break=b | {"is_break": False})).image_break()
    assert off.status == "off" and not off.parts

    th = {"politics": {"strength": 0.8, "why": "w"}, "religion": {"strength": 1.0, "why": "w"},
          "caste": {"strength": 0.9, "why": "w"},
          "violence": {"strength": 0.1, "why": "w"}}  # fmt: skip
    t = terms(facts=make_facts(themes=th)).themes()
    got = {p.id: p.rating for p in t.parts}
    assert got == {
        "theme:politics": pytest.approx(-0.5 * 0.8 * CFG.themes.per_net),
        "theme:religion": 0.0,
    }
    assert "caste" in t.why

    assert terms().cross_language().status == "off"
    x = terms(facts=make_facts(language="telugu")).cross_language()
    assert total(x) == pytest.approx(0.25 * CFG.cross_language.per_net)
    assert terms(facts=make_facts(language="kannada")).cross_language().status == "no_data"

    buzz = {"labelled": 40, "posts": 50, "delta": 0.5, "positive_share": 0.6, "negative_share": 0.1}
    assert total(terms(market=pt.Market(buzz=buzz)).buzz()) == pytest.approx(0.5 * CFG.buzz.per_net)
    assert terms(market=pt.Market(buzz=buzz | {"labelled": 3})).buzz().status == "no_data"
    assert terms(market=pt.Market(buzz_why="already out")).buzz().why == "already out"


def test_clash_and_festival_timing() -> None:
    t = terms(market=pt.Market(clash_with=["Big One"]), facts=make_facts(event_type="Festival"))
    parts = {p.label: p.rating for p in t.context().parts}
    assert parts["Clash with Big One"] == -0.4
    if "Festival" in TAX.traits.festival_event_types:
        assert parts["Timing: festival / holiday"] == 0.3
    assert terms().context().parts[0].rating == 0.1


def test_freshness_is_zero_until_validated() -> None:
    m = pt.Market(fresh={"index": 0.9, "archetypes": [{"label": "Court", "status": "overdue"}]})
    assert terms(market=m).freshness().status == "off"
    tr = make_traits(freshness={"weight": {"rating": 0.5, "hit": 0.0},
                                "center": {"rating": 0.5}, "note": ""})  # fmt: skip
    assert total(terms(tr, market=m).freshness()) == pytest.approx(0.5 * 0.4)


# -- hype and the gate ----
def hype(level_: float, craft: float) -> tuple[pt.Term, dict[str, Any]]:
    m = pt.Market(hype={"level": level_, "components": [{"label": "Budget"}]})
    return terms(facts=make_facts(craft_points=craft), market=m).hype()


def test_hype_penalty_sleeper_bonus_and_dead_zone() -> None:
    t, g = hype(0.95, -0.5)
    assert t.id == "disappointment" and total(t) < 0 and g["verdict"] == "disappointment"
    worse, _ = hype(0.95, -1.5)
    assert total(worse) < total(t)
    t, g = hype(0.1, 1.0)
    assert t.id == "sleeper" and total(t) > 0 and g["verdict"] == "sleeper"
    t, g = hype(0.5, 0.0)
    assert not t.parts and g["verdict"] == "as_expected"
    # the penalty costs rating more than it costs the hit chance
    assert CFG.weights.hit["disappointment"] < CFG.weights.rating["disappointment"]


def scored(tr: dict[str, Any], f: pt.Facts, m: pt.Market | None = None, **kw: Any) -> pt.Scored:
    return pt.score_audience(tr, f, m or pt.Market(), CFG, TAX, pt.default_weights(CFG), **kw)


def test_quality_gate_caps_support_for_a_badly_made_film() -> None:
    def support(craft: float, rating: float = 0.8) -> float:
        tr = make_traits()
        tr["people"]["heroes"]["index"][0] = person("Star A", rating, 0.3)
        s = scored(tr, make_facts(craft_points=craft))
        return next(t.rating for t in s.terms if t.id == "support")

    good, bad = support(1.5), support(-1.5)
    assert good > 0
    assert bad == pytest.approx(good * CFG.gate.floor)
    # a loved star cannot lift a low-craft film above the audience's average
    assert scored(make_traits(), make_facts(craft_points=-1.5)).rating < 6.5
    # a disliked star is not excused by low craft
    assert support(-1.5, -0.8) == pytest.approx(support(1.5, -0.8))


def test_caps_hold_and_parts_always_add_up() -> None:
    tr = make_traits()
    tr["people"]["heroes"]["index"][0] = person("Star A", 5.0, 1.0)
    s = scored(tr, make_facts(craft_points=2.0))
    t = next(t for t in s.terms if t.id == "support")
    assert t.rating == pytest.approx(CFG.support.cap * CFG.weights.rating["support"])
    for t in s.terms:
        assert sum(p.points for p in t.parts) == pytest.approx(t.rating)
        assert sum(p.logit for p in t.parts) == pytest.approx(t.hit)
    assert s.points == pytest.approx(s.base + sum(t.rating for t in s.terms))


# -- hit chance ----
def test_hit_chance_starts_at_the_base_shares_and_moves_with_the_terms() -> None:
    shares = pt.base_shares(make_traits())
    assert sum(shares.values()) == pytest.approx(1)
    assert pt.hit_probs(0, shares) == pytest.approx(shares)
    up, down = pt.hit_probs(1, shares), pt.hit_probs(-1, shares)
    assert up["hit"] > shares["hit"] > down["hit"]
    assert up["flop"] < shares["flop"] < down["flop"]
    assert sum(up.values()) == pytest.approx(1)
    assert all(0 <= v <= 1 for v in pt.hit_probs(30, shares).values())


def test_disagreement_is_explained_only_when_they_differ() -> None:
    rows = [{"label": "Taste fit", "points": 0.6, "logit": -0.8}]
    d = pr.disagreement(7.1, 6.5, 0.2, 0.4, rows, CFG)
    assert d is not None and "taste fit" in d["text"] and "above" in d["text"]
    assert pr.disagreement(7.1, 6.5, 0.6, 0.4, rows, CFG) is None
    assert pr.disagreement(6.51, 6.5, 0.2, 0.4, rows, CFG) is None


# -- sub-audiences ----
def audiences(tr: dict[str, Any], f: pt.Facts, cfg: PersonaRatingTaxonomy = CFG) -> list[pt.Scored]:
    sh = pt.segment_shares(tr, cfg)
    center = sum(w * tr["segments"][k]["delta"] for k, w in sh.items())
    out = [scored(tr, f, segment=tr["segments"][k], share=w, mood_center=center)
           for k, w in sh.items()]  # fmt: skip
    return [*out, scored(tr, f, share=1 - sum(sh.values()), mood_center=center)]


def test_sub_audiences_combine_by_share_and_the_breakdown_adds_up() -> None:
    tr = make_traits()
    assert pt.segment_shares(tr, CFG) == {"mass": 0.5, "young_urban": 0.2}
    aud = audiences(tr, make_facts())
    mass, young, rest = aud
    assert mass.rating > rest.rating > young.rating
    value = sum(a.share * a.points for a in aud)
    rows = pt.combine(aud)
    assert 6.5 + sum(r["points"] for r in rows) == pytest.approx(value, abs=0.01)
    assert all(r["id"] != "mood" for r in rows)  # centred: it cancels out in the headline
    sp = pr.split_of(aud, CFG)
    assert sp is not None and sp["is_split"] and (sp["high"], sp["low"]) == ("mass", "young_urban")
    assert "drama" in sp["text"].lower()


def test_shares_can_be_set_by_hand_and_never_exceed_one() -> None:
    tr = make_traits()
    cfg = CFG.model_copy(
        update={"segments": CFG.segments.model_copy(
            update={"shares": {"mass": 0.9, "young_urban": None, "family": None, "diaspora": None}}
        )}
    )  # fmt: skip
    sh = pt.segment_shares(tr, cfg)
    assert sum(sh.values()) == pytest.approx(1) and sh["mass"] == pytest.approx(0.9 / 1.1)


# -- leaving the film's own posts out ----
def test_the_films_own_posts_are_taken_out_of_the_leads_sentiment() -> None:
    tr = make_traits()
    row = person("Star A", None, 0.4)
    row["by_entity"] = {"Our Film": [100, 90.0, 100.0, 100.0], "Old": [100, 20.0, 100.0, 100.0]}
    tr["people"]["heroes"]["index"] = [row]
    before = copy.deepcopy(tr)
    out = without_entity(tr, "Our Film", TAX)
    got = out["people"]["heroes"]["index"][0]
    assert got["sentiment"]["delta"] == pytest.approx(0.0, abs=1e-6)  # 20/100 is the base, 0.2
    assert "left out" in got["rationale"]
    assert tr == before
    assert without_entity(tr, None, TAX)["people"] == tr["people"]


# -- the market ----
def film(i: int, release: date, budget: float | None = 1e6, **kw: Any) -> Film:
    d: dict[str, Any] = dict(
        key=f"f{i}", title=f"Film {i}", release=release, languages=["tamil"], genres=["Drama"],
        rating_10=6.0, rating_range=5000, hit_label="hit", budget=budget, revenue=None,
        screens=None, runtime=140.0, cbfc="UA", remake=None, event_type=None, event_name=None,
        has_songs=True, leads=["Star A"], director=None, music_director=None,
    )  # fmt: skip
    return Film(**(d | kw))


def test_expected_level_uses_only_earlier_films_and_readings() -> None:
    past = [film(i, date(2025, 1, 1 + i), 1e6 * (i + 1), leads=[f"L{i}"]) for i in range(12)]
    late = film(99, date(2027, 1, 1), 5e8)
    sur = Surroundings([*past, late], {}, TAX, CFG)
    f = make_facts(budget=2e8)
    h = sur.hype(f, None)
    assert h is not None and h["level"] == 1.0
    assert [c["id"] for c in h["components"]] == ["budget"]
    assert "Trailer and teaser views before release" in h["missing"]
    assert sur.hero_scale("Star A", REL) is None  # the only Star A film is later
    assert sur.hero_scale("Star A", date(2028, 1, 1)) == 5e8
    with_views = {film_key(p.title, p.release): 1000.0 for p in past}
    h = Surroundings(past, with_views, TAX, CFG).hype(f, None, views=10.0)
    assert h is not None and h["components"][-1]["percentile"] == 0


def test_clash_needs_a_big_film_in_the_same_week() -> None:
    big = film(1, date(2026, 6, 4), 2e7)
    small = film(2, date(2026, 6, 4), 1e5)
    far = film(3, date(2026, 6, 20), 2e7)
    sur = Surroundings([big, small, far], {}, TAX, CFG)
    assert sur.clash_with(make_facts(), ["tamil"], None) == ["Film 1"]
    assert sur.clash_with(make_facts(), ["telugu"], None) == []
    assert sur.clash_with(make_facts(), ["tamil"], "f1") == []


def test_buzz_counts_only_posts_from_before_the_release() -> None:
    from datetime import datetime

    def post(i: int, day: date, pol: float, kind: str = "opinion") -> Post:
        return Post(uid=f"x:{i}", platform="x", post_id=str(i), text="t",
                    at=datetime(day.year, day.month, day.day), author=None, entity="Our Film",
                    language="tamil", region=None, raw_region=None, intent=None, author_type=None,
                    promo=False, repost=False, topic=None, category=None, label=None,
                    label_score=None, engagement=0, permalink=None, kind=kind,
                    polarity=pol)  # fmt: skip

    posts = [post(1, date(2026, 5, 1), 1.0), post(2, date(2026, 5, 2), 1.0),
             post(3, REL, -1.0), post(4, date(2026, 7, 1), -1.0),
             post(5, date(2026, 5, 3), 1.0, "fan")]  # fmt: skip
    data = SourceData(REL, date(2023, 6, 1), [], {}, {"Our Film": Entity("Our Film", "tamil", [],
                      None, REL)}, posts, {}, [], {})  # fmt: skip
    b = buzz_of(data, "Our Film", REL, TAX.persona("tamil"), make_traits(), TAX)
    assert (b["all_posts"], b["posts"], b["labelled"]) == (3, 2, 2)
    assert b["net"] == 1.0 and 0 < b["delta"] < 0.8


# -- similar films ----
class FakeTags:
    def __init__(self, by: dict[str, list[dict[str, Any]]]) -> None:
        self.by = by

    def get(self, key: str) -> list[dict[str, Any]]:
        return self.by.get(key, [])


def test_similar_films_come_from_both_ends_of_the_ratings() -> None:
    court = [{"id": "courtroom_drama", "weight": 1.0}]
    mass = [{"id": "hero_mass_action", "weight": 1.0}]
    fs = [film(i, date(2025, 1, 1 + i), leads=[f"L{i}"], genres=["Drama"] if i % 2 else ["Action"])
          for i in range(20)]  # fmt: skip
    tags = {f.key: court if i % 2 else mass for i, f in enumerate(fs)}

    class L:
        cfg, atax = CFG, ATAX
        surroundings = Surroundings(fs, {}, TAX, CFG)

    L.tags = FakeTags(tags)  # type: ignore[attr-defined]
    own = film(50, REL, title="Our Film")
    subject = pr.Subject(1, make_facts(tags=court, runtime=140), None, {}, own)
    rated = [(f, 4.0 + 0.2 * i) for i, f in enumerate(fs)] + [(own, 9.9)]
    out = pr.similar_films(subject, rated, L)  # type: ignore[arg-type]
    assert out["pool"] == 20  # the film itself is not its own neighbour
    assert [len(out["loved"]), len(out["disliked"])] == [3, 3]
    assert min(x["rating"] for x in out["loved"]) > max(x["rating"] for x in out["disliked"])
    assert all("courtroom" in " ".join(x["why"]).lower() for x in out["loved"] + out["disliked"])
    assert pr.similar_films(subject, [], L)["loved"] == []  # type: ignore[arg-type]


# -- reading it ----
def test_improvements_are_reranked_by_what_the_audience_talks_about() -> None:
    items = [{"id": "drag_share", "rank": 1, "impact_rating": 0.2},
             {"id": "songs", "rank": 2, "impact_rating": 0.15},
             {"id": "unknown", "rank": 3, "impact_rating": 0.01}]  # fmt: skip
    out = pr.rerank_improvements(items, terms().topic_shares(), CFG)
    assert [x["id"] for x in out] == ["songs", "drag_share", "unknown"]
    assert out[0]["factor"] == CFG.rerank[1] and out[1]["factor"] == CFG.rerank[0]
    assert out[0]["general_rank"] == 2 and "70%" in out[0]["persona_why"]
    assert pr.rerank_improvements(items, {}, CFG)[0]["id"] == "drag_share"


def test_loves_and_dislikes_come_from_the_breakdown() -> None:
    rows = pt.combine(audiences(make_traits(), make_facts(director="Dir B")))
    loves, dislikes = pr.love_and_dislike(rows, CFG)
    assert any("Star A" in x["label"] for x in loves)
    assert any("Dir B" in x["label"] for x in dislikes)
    assert all(x["points"] >= CFG.notes.min_points for x in loves)


# -- the fit ----
def case(i: int, x: float, rating: float, label: str, expected: float | None = 0.5) -> fit.Case:
    zero: dict[str, float] = {k: 0.0 for k in FITTED}
    return fit.Case(
        film=film(i, date(2025, 1, 1)),
        x={"rating": {**zero, "taste": x}, "hit": {**zero, "taste": x}},
        base=6.0, shares={"hit": 0.4, "avg": 0.2, "flop": 0.4}, rating=rating, label=label,
        weight=1.0, bombed=False, expected=expected, posts=10,
    )  # fmt: skip


def test_fit_is_accepted_when_the_terms_predict_and_rejected_when_not() -> None:
    rng = np.random.default_rng(1)
    xs = rng.normal(0, 0.6, 60)
    good = [case(i, x, 6 + 1.2 * x + rng.normal(0, 0.15),
                 "hit" if x > 0.2 else "flop" if x < -0.2 else "avg")
            for i, x in enumerate(xs)]  # fmt: skip
    rep = fit.report_of(good, CFG)
    assert rep["rating"]["accepted"] and rep["hit"]["accepted"]
    assert rep["rating"]["loo_mae"]["fitted"] < rep["rating"]["loo_mae"]["base"]
    assert 0.8 < rep["rating"]["weights"]["taste"] < 1.3
    # a term that was never seen keeps its default
    assert rep["rating"]["weights"]["freshness"] == CFG.weights.rating["freshness"]

    noise = [case(i, x, 6 + rng.normal(0, 1), str(rng.choice(["hit", "avg", "flop"])))
             for i, x in enumerate(xs)]  # fmt: skip
    rep = fit.report_of(noise, CFG)
    assert not rep["rating"]["accepted"] and rep["rating"]["status"] == "rejected"
    assert "default weights stay" in rep["rating"]["why"]
    assert fit.report_of(good[:5], CFG)["rating"]["status"] == "insufficient"


def test_fitted_weights_stay_in_bounds() -> None:
    d = np.array([0.5, 0.5])
    X = np.random.default_rng(0).normal(0, 1, (80, 2))
    b = fit.fit_rating(X, X @ np.array([9.0, -3.0]), np.ones(80), d, CFG)
    assert b.tolist() == [CFG.max_weight, 0.0]


def test_hype_history_and_the_biggest_penalties() -> None:
    rng = np.random.default_rng(2)
    es = rng.uniform(0, 1, 60)
    cs = [case(i, 0, 7 - 2 * e + rng.normal(0, 0.2), "hit", float(e)) for i, e in enumerate(es)]
    h = fit.hype_effect(cs, CFG)
    assert h["ci_high"] < 0 and "supports a hype penalty" in h["text"]
    top = fit.hype_penalties(cs, CFG)
    assert len(top) == 5 and top[0]["expected"] > top[0]["delivered"]
    assert all(x["penalty"] < 0 for x in top)


def test_surround_scores_the_persona_s_own_market() -> None:
    from amm.services.archetype_tags import TagStore
    from amm.services.freshness import build_history

    fs = [film(i, date(2024, 1, 1 + i)) for i in range(12)]
    tag = [{"id": "courtroom_drama", "weight": 1.0, "confidence": 0.9, "reason": ""}]
    store = TagStore({f.key: tag for f in fs}, {}, 0.0)
    h = build_history(fs, store, TAX, ATAX, REL)
    m = surround(make_facts(tags=tag), None, Surroundings(fs, {}, TAX, CFG), TAX.persona("tamil"),
                 make_traits(), h, ATAX)  # fmt: skip
    assert m.fresh is not None and 0 < m.fresh["index"] <= 1
    assert m.fresh["archetypes"][0]["label"] == ATAX.label("courtroom_drama")
    assert m.image_break is None
