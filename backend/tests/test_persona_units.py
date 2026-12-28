"""P23 persona units on hand-made rows (no database, no LLM): taxonomy, shrinkage and effect
maths, recency weighting, composite weighting, the genuine filter, polarity, name linking,
membership, sub-audiences, fan wars, bursts, rating-side bombing, clashes, rating-vs-hit
disagreements, the diff, and the template profile."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest

from amm.services import persona_signals as sig
from amm.services.persona_llm import compact, template_profile
from amm.services.persona_source import Film, Post, SourceData, truth
from amm.services.persona_traits import (
    Base,
    FilmRow,
    build_ctx,
    disagreements,
    film_effect,
    n_eff,
    shrink,
)
from amm.services.personas import diff, period
from amm.taxonomy.personas import PersonaTaxonomy, load_personas
from amm.taxonomy.social import load_social

AS_OF = date(2026, 12, 22)


@pytest.fixture(scope="module")
def tax() -> PersonaTaxonomy:
    return load_personas()


def film(
    key: str,
    lang: str = "tamil",
    *,
    rating: float | None = 7.0,
    band: int = 10000,
    hit: str | None = "hit",
    genres: tuple[str, ...] = ("Drama",),
    days_ago: int = 100,
    leads: tuple[str, ...] = ("Arulmozhi Varman",),
    budget: float | None = 1e6,
    revenue: float | None = 3e6,
    screens: int | None = None,
    cbfc: str | None = "UA",
) -> Film:
    return Film(
        key=key, title=f"Film {key}", release=AS_OF - timedelta(days=days_ago), languages=[lang],
        genres=list(genres), rating_10=rating, rating_range=band, hit_label=hit, budget=budget,
        revenue=revenue, screens=screens, runtime=140, cbfc=cbfc, remake=False, event_type="Normal",
        event_name=None, has_songs=True, leads=list(leads), director="Kavin Director",
        music_director="Isai Composer",
    )  # fmt: skip


_n = iter(range(1, 10**6))


def post(
    text: str | None = "a good film",
    *,
    platform: str = "x",
    author: str | None = None,
    lang: str | None = "tamil",
    region: str | None = "tamil_nadu",
    intent: str | None = "organic_opinion",
    author_type: str | None = "general_public",
    label: str | None = "POSITIVE",
    score: int | None = 90,
    at: datetime | None = None,
    promo: bool = False,
    category: str | None = "media.movie",
    topic: str | None = "general",
    entity: str | None = None,
) -> Post:
    i = next(_n)
    return Post(
        uid=f"{platform}:{i}", platform=platform, post_id=str(i), text=text,
        at=at or datetime(2026, 12, 1, 12), author=f"{platform}:{author or f'user{i}'}",
        entity=entity, language=lang, region=region, raw_region=region, intent=intent,
        author_type=author_type, promo=promo, repost=False, topic=topic, category=category,
        label=label, label_score=score, engagement=1, permalink=None,
    )  # fmt: skip


def data(films: list[Film], posts: list[Post] | None = None) -> SourceData:
    return SourceData(
        as_of=AS_OF, window_start=date(2023, 12, 22), films=films, roles={}, entities={},
        posts=posts or [], author_posts={}, feedback=[], counts={},
    )  # fmt: skip


# --------------------------------------------------------------------------------------------
def test_taxonomy_and_composite_weights(tax: PersonaTaxonomy) -> None:
    assert [p.id for p in tax.enabled] == [
        "south_indian",
        "tamil",
        "telugu",
        "kannada",
        "malayalam",
    ]
    assert not tax.persona("bollywood").enabled and not tax.persona("north_indian").enabled
    w = tax.language_weights(tax.persona("south_indian"))
    assert abs(sum(w.values()) - 1) < 1e-9 and w["telugu"] > w["kannada"]
    # missing market size → equal weights
    t2 = tax.model_copy(update={"language_market_size": {"tamil": 0.5}})
    assert t2.language_weights(t2.persona("south_indian")) == {
        k: 0.25 for k in ("tamil", "telugu", "kannada", "malayalam")
    }
    assert tax.region("telangana") == "andhra_telangana"
    assert tax.region("unknown") is None and tax.region("kerala") == "kerala"


def test_composite_base_is_market_weighted(tax: PersonaTaxonomy) -> None:
    """Two languages with 10 and 30 films: each counts by its market weight, not its count."""
    t2 = tax.model_copy(
        update={"language_market_size": {"tamil": 0.5, "telugu": 0.5, "kannada": 0, "malayalam": 0}}
    )
    films = [film(f"t{i}", "tamil", rating=8.0) for i in range(10)]
    films += [film(f"u{i}", "telugu", rating=6.0) for i in range(30)]
    p = t2.persona("south_indian")
    c = build_ctx(
        t2,
        p,
        data(films),
        sig.Gazetteer(films, t2, load_social()),
        sig.FanWarResult({}, {}, {}),
        {},
        {},
    )
    assert c.base.rating_mean == pytest.approx(7.0)  # flat count mean would be 6.5
    single = build_ctx(
        t2,
        t2.persona("tamil"),
        data(films),
        sig.Gazetteer(films, t2, load_social()),
        sig.FanWarResult({}, {}, {}),
        {},
        {},
    )
    assert single.base.rating_mean == pytest.approx(8.0)


def test_shrinkage_and_effect_maths() -> None:
    assert shrink(1.0, 5, 5) == pytest.approx(0.5)
    assert shrink(1.0, 95, 5) == pytest.approx(0.95)
    assert n_eff([1, 1, 1, 1]) == pytest.approx(4)
    assert n_eff([1, 0.25]) < 2
    base = Base(6.0, 6.0, 1.0, 0.5, 0.5, 0.5, 0.0, 0.0, 1.0)
    rows = [FilmRow(film(str(i)), 8.0, "rating_10", 1.0, 1.0, 1.0, 1.0) for i in range(5)]
    e = film_effect(rows, base, "rating", k=5, min_n=3)
    assert e["status"] == "ok" and e["flat"]["raw_delta"] == pytest.approx(2.0)
    assert e["flat"]["delta"] == pytest.approx(1.0)  # 2 · 5 / (5 + 5)
    assert film_effect(rows[:2], base, "rating", k=5, min_n=3)["status"] == "not_enough_data"
    assert "flat" not in film_effect(rows[:2], base, "rating", k=5, min_n=3)


def test_recency_weighting(tax: PersonaTaxonomy) -> None:
    hl = tax.recency.half_life_months
    assert sig.recency_weight(AS_OF, AS_OF, hl) == pytest.approx(1.0)
    year_ago = AS_OF - timedelta(days=365)
    assert sig.recency_weight(year_ago, AS_OF, 12) == pytest.approx(0.5, abs=0.01)
    # weighted and flat differ when old films rate differently from new ones
    films = [film(f"o{i}", rating=5.0, days_ago=900) for i in range(5)]
    films += [film(f"n{i}", rating=8.0, days_ago=30) for i in range(5)]
    c = build_ctx(
        tax,
        tax.persona("tamil"),
        data(films),
        sig.Gazetteer(films, tax, load_social()),
        sig.FanWarResult({}, {}, {}),
        {},
        {},
    )
    assert c.base.rating_mean == pytest.approx(6.5)
    assert c.base.rating_mean_w is not None and c.base.rating_mean_w > 7.5


def test_truth_order(tax: PersonaTaxonomy) -> None:
    assert truth(film("a", rating=7.0, band=10000), tax) == (7.0, "rating_10")
    assert truth(film("b", rating=7.0, band=100), tax) == (None, None)  # too few votes: hit only
    f = film("c", rating=7.0, band=100)
    f.imdb = 8.1
    assert truth(f, tax) == (8.1, "imdb")


def test_genuine_filter(tax: PersonaTaxonomy) -> None:
    assert sig.classify(post(), tax) == "opinion"
    assert sig.classify(post(intent="fan_amplified_promo", promo=True), tax) == "fan"
    assert sig.classify(post(author_type="fan_page", intent=None), tax) == "fan"
    assert sig.classify(post(promo=True), tax) == "excluded"
    assert sig.classify(post(intent="official_promo"), tax) == "excluded"
    assert sig.classify(post(author_type="bot_spam"), tax) == "excluded"
    assert sig.classify(post(author_type="media_press"), tax) == "excluded"
    assert sig.classify(post(category="invalid"), tax) == "dropped"
    assert sig.classify(post(intent=None), tax) == "other"


def test_polarity_from_labels_then_lexicon() -> None:
    soc = load_social()
    assert sig.polarity(post(label="POSITIVE", score=90), soc) == (0.9, "analyser")
    assert sig.polarity(post(label="NEGATIVE", score=20), soc) == (-0.8, "analyser")
    pol, src = sig.polarity(post("worst boring film", label=None), soc)
    assert src == "lexicon" and pol is not None and pol < 0
    assert sig.polarity(post("hmm", label=None), soc) == (None, None)


def test_gazetteer_names_handles_aliases(tax: PersonaTaxonomy) -> None:
    films = [
        film("a", leads=("Vijay Sethupathi", "Vidhu", "Nyla Usha")),
        film("b", leads=("Vijay", "Preethi Asrani", "Asrani")),
    ]
    g = sig.Gazetteer(films, tax, load_social())
    assert g.find("Vijay Sethupathi was brilliant") == {"Vijay Sethupathi": "name"}
    assert g.find("#VJS mass") == {"Vijay Sethupathi": "alias"}
    assert "Vijay Sethupathi" not in g.find("vjs was ok")  # short alias: capitals or #/@ only
    assert g.find("Sethupathi rocks") == {"Vijay Sethupathi": "handle"}
    assert g.find("A film with a good subject") == {}  # "Vidhu" must never meet "with"
    assert g.find("Nil usa something") == {}  # too-short multi-word name
    assert g.find("Preethi Asrani was bold") == {"Preethi Asrani": "name"}  # not also "Asrani"
    assert g.find("Thalapathy fans") == {"Vijay": "alias"}


def test_membership_home_and_cross(tax: PersonaTaxonomy) -> None:
    tamil = tax.persona("tamil")
    assert sig.membership(post(lang="tamil", region="tamil_nadu"), tamil) == "home"
    assert sig.membership(post(lang="tamil", region=None), tamil) == "home"
    assert sig.membership(post(lang="tamil", region="diaspora_international"), tamil) == "home"
    assert sig.membership(post(lang="tamil", region="kerala"), tamil) is None  # Kerala's cross post
    assert sig.membership(post(lang="telugu", region="tamil_nadu"), tamil) == "cross"
    assert sig.membership(post(lang="telugu", region="diaspora_international"), tamil) is None
    assert (
        sig.membership(post(lang="malayalam", region="kerala"), tax.persona("malayalam")) == "home"
    )


def test_sub_audience_assignment(tax: PersonaTaxonomy) -> None:
    fan_author = [
        post(author="ff", platform="youtube", intent="fan_amplified_promo") for _ in range(3)
    ]
    for p in fan_author:
        p.kind = "fan"
    yt = post("superb", platform="youtube", author="ff")
    rd = post("The screenplay is tight and the direction precise", platform="reddit")
    long_x = post(" ".join(["story"] * 30), topic="story_screenplay")
    fam = post("watched with family and kids, clean fun")
    llm_fam = post("we all went together")
    llm_fam.tags = {"llm": True, "labels": ["family"], "themes": [], "emotions": []}
    dia = post("great", region="diaspora_international")
    mass_kw = post("Thalaivar mass intro whistle", platform="x")
    plain = post("nice", platform="instagram")
    ps = [*fan_author, yt, rd, long_x, fam, llm_fam, dia, mass_kw, plain]
    for p in ps[3:]:
        p.kind = "opinion"
    share = sig.author_fan_share(ps)
    sig.assign_segments(ps, tax.segments, share)
    assert "mass" in yt.segments  # YouTube, general public, the author's posts are mostly fan posts
    assert rd.segments == {"young_urban"}
    assert "young_urban" in long_x.segments
    assert "family" in fam.segments and "family" in llm_fam.segments
    assert "diaspora" in dia.segments
    assert "mass" in mass_kw.segments
    assert plain.segments == set()
    both = post("Watched with family, mass whistle moments", platform="youtube")
    both.kind = "opinion"
    sig.assign_segments([both], tax.segments, {})
    assert {"mass", "family"} <= both.segments  # a post can be in several


def test_fan_wars_are_kept_apart(tax: PersonaTaxonomy) -> None:
    heroes = {"Arulmozhi Varman", "Karikalan Chola"}
    fans = [post(author="rival", intent="fan_amplified_promo") for _ in range(2)]
    for p in fans:
        p.kind, p.people = "fan", {"Karikalan Chola"}
    attack = post("Arulmozhi Varman film is a disaster", author="rival", label="NEGATIVE", score=10)
    genuine = post("Arulmozhi Varman was weak here", author="neutral", label="NEGATIVE", score=10)
    praise = post("Arulmozhi Varman good", author="rival", label="POSITIVE")
    for p in (attack, genuine, praise):
        p.kind, p.people = "opinion", {"Arulmozhi Varman"}
        p.polarity, _ = sig.polarity(p, load_social())
    res = sig.fan_wars([*fans, attack, genuine, praise], heroes, tax)
    assert attack.kind == "rival" and "rival_fan" in attack.flags
    assert genuine.kind == "opinion" and praise.kind == "opinion"
    assert [p.uid for p in res.rival["Arulmozhi Varman"]] == [attack.uid]
    assert res.rival_of["Arulmozhi Varman"]["Karikalan Chola"] == 1


def test_film_level_fan_wars_and_aggregators(tax: PersonaTaxonomy) -> None:
    """Fans of film A attacking film B are rivals; promo accounts fan of many films are not;
    a fan criticising their own film is genuine opinion."""
    soc = load_social()

    def fan(author: str, entity: str) -> Post:
        p = post("book now", author=author, intent="fan_amplified_promo", promo=True, entity=entity)
        p.kind = "fan"
        return p

    def neg(author: str, entity: str) -> Post:
        p = post(
            f"{entity} is a total bore", author=author, label="NEGATIVE", score=10, entity=entity
        )
        p.kind = "opinion"
        p.polarity, _ = sig.polarity(p, soc)
        return p

    posts = [fan("a_fan", "Film A"), fan("a_fan", "Film A")]
    posts += [fan("promo", e) for e in ("Film A", "Film A", "Film C", "Film C", "Film D", "Film D")]
    attack, promo_neg, own = neg("a_fan", "Film B"), neg("promo", "Film B"), neg("a_fan", "Film A")
    res = sig.fan_wars([*posts, attack, promo_neg, own], set(), tax)
    assert attack.kind == "rival" and res.kinds == {"Film B": "film"}
    assert res.rival_of["Film B"] == {"Film A": 1}
    assert promo_neg.kind == "opinion"  # fan of 3 films > max_fandoms: not a rival
    assert own.kind == "opinion"  # about their own film
    assert "x:promo" not in res.fandom
    off = tax.model_copy(update={"fan_war": tax.fan_war.model_copy(update={"film_level": False})})
    b2 = neg("a_fan", "Film B")
    assert sig.fan_wars([*posts, b2], set(), off).rival == {} and b2.kind == "opinion"


def test_coordinated_bursts(tax: PersonaTaxonomy) -> None:
    soc = load_social()
    t0 = datetime(2026, 12, 5, 10)
    burst = [
        post("Worst movie ever made total disaster avoid it", author=f"new{i}", label="NEGATIVE",
             score=5, at=t0 + timedelta(minutes=10 * i), entity="Film X")
        for i in range(6)
    ]  # fmt: skip
    spread = [
        post("Worst movie ever made total disaster avoid it", author=f"old{i}", label="NEGATIVE",
             score=5, at=t0 + timedelta(days=i + 1), entity="Film X")
        for i in range(6)
    ]  # fmt: skip
    history = {f"x:old{i}": 50 for i in range(6)}
    for p in burst + spread:
        p.kind = "opinion"
        p.polarity, _ = sig.polarity(p, soc)
    found = sig.bursts(burst + spread, history, tax, soc)
    assert len(found) == 1 and len(found[0].posts) == 6
    assert all(p.kind == "burst" for p in burst) and all(p.kind == "opinion" for p in spread)
    ev = found[0].evidence(3)
    assert (
        ev["direction"] == "negative"
        and ev["low_history_share"] == 1.0
        and len(ev["examples"]) == 3
    )


def test_rating_bombing(tax: PersonaTaxonomy) -> None:
    films = [
        film(f"h{i}", rating=7.5, band=1000, hit="hit", budget=1e6 * (1 + i % 3)) for i in range(8)
    ]
    films += [
        film(f"f{i}", rating=5.0, band=1000, hit="flop", revenue=5e5, budget=1e6 * (1 + i % 3))
        for i in range(8)
    ]
    bombed = film("bomb", rating=3.0, band=100000, hit="hit", budget=1e6)
    flagged = sig.rating_bombing([*films, bombed], tax, {"bomb": (0.8, 40)})
    assert list(flagged) == ["bomb"]
    ev = flagged["bomb"]
    assert ev["residual"] <= -tax.rating_bombing.residual and ev["vote_band"] == 100000
    assert ev["weight"] == tax.rating_bombing.weight
    # the same rating with an ordinary vote band is not bombing
    plain = film("plain", rating=3.0, band=1000, hit="hit", budget=1e6)
    assert sig.rating_bombing([*films, plain], tax, {}) == {}


def test_clash_detection(tax: PersonaTaxonomy) -> None:
    a = film("a", days_ago=100, budget=1e7)
    b = film("b", days_ago=104, budget=1e5)  # small film 4 days after a big one
    c = film("c", days_ago=130, budget=1e5)
    d = film("d", "telugu", days_ago=101, budget=2e7)  # other language: no clash
    cl = sig.clashes([a, b, c, d], tax)
    assert cl["b"] == ["Film a"] and cl["c"] == [] and cl["a"] == [] and cl["d"] == []


def test_rating_vs_hit_disagreement() -> None:
    base = Base(6.0, 6.0, 1.0, 0.4, 0.4, 0.5, 0.0, 0.0, 1.0)
    ok = {"status": "ok", "n": 8}
    cands = [
        {"key": "genre:Action", "label": "Action", "kind": "genre",
         "rating": {**ok, "delta": -0.4}, "hit": {**ok, "delta": 0.15}},
        {"key": "genre:Drama", "label": "Drama", "kind": "genre",
         "rating": {**ok, "delta": 0.4}, "hit": {**ok, "delta": 0.15}},
    ]  # fmt: skip
    d = disagreements(cands, base, 0.15)
    assert [x["key"] for x in d] == ["genre:Action"]
    assert "rewarded at the box office, not in ratings" in d[0]["text"]


def test_traits_end_to_end_in_memory(tax: PersonaTaxonomy) -> None:
    """Genre likes for both targets, hero support, the leakage guard and the profile."""
    from amm.services.persona_traits import compute

    soc = load_social()
    films = [
        film(f"hc{i}", genres=("Horror", "Comedy"), rating=8.0, hit="hit", days_ago=50 + 20 * i)
        for i in range(6)
    ]
    films += [
        film(
            f"ac{i}",
            genres=("Action",),
            rating=5.0,
            hit="flop",
            leads=("Karikalan Chola",),
            days_ago=60 + 20 * i,
        )
        for i in range(6)
    ]
    films += [
        film(f"dr{i}", genres=("Drama",), rating=6.5, hit="avg", days_ago=70 + 20 * i)
        for i in range(4)
    ]
    later = film("future", genres=("Action",), rating=9.9, hit="hit", days_ago=-30)
    posts = [post(f"Arulmozhi Varman superb {i}", label="POSITIVE") for i in range(30)]
    posts += [post(f"Karikalan Chola boring {i}", label="NEGATIVE", score=10) for i in range(30)]
    d = data([*films, later], posts)
    gaz = sig.Gazetteer(d.films, tax, soc)
    for p in d.posts:
        p.kind = sig.classify(p, tax)
        p.polarity, _ = sig.polarity(p, soc)
    sig.link_posts(d, gaz, tax)
    c = build_ctx(
        tax,
        tax.persona("tamil"),
        d,
        gaz,
        sig.FanWarResult({}, {}, {}),
        {},
        sig.clashes(d.films, tax),
    )
    tr = compute(c, [], {}, {}, 0)
    assert tr["base"]["rating"]["n"] == 16  # the future film is not seen (leakage guard)
    likes = {x["label"] for x in tr["likes"]["rating"]}
    dislikes = {x["label"] for x in tr["dislikes"]["hit"]}
    assert "Horror" in likes and "comedy-horror" in likes and "Action" in dislikes
    heroes = {r["name"]: r for r in tr["people"]["heroes"]["rows"]}
    assert heroes["Arulmozhi Varman"]["support"] > 0 > heroes["Karikalan Chola"]["support"]
    assert heroes["Arulmozhi Varman"]["positive"] == 30
    assert tr["people"]["heroes"]["top"][0]["name"] == "Arulmozhi Varman"
    assert all("rationale" in g for g in tr["genres"])
    prof = template_profile(compact(tr), "Tamil")
    keys = {x["key"] for t in ("rating", "hit") for x in tr["likes"][t] + tr["dislikes"][t]}
    assert prof["method"] == "template" and all(
        set(c_["cites"]) <= keys | {h["key"] for h in tr["people"]["heroes"]["top"]}
        for c_ in prof["loves"]
    )


def test_diff_lists_moves(tax: PersonaTaxonomy) -> None:
    ok = {"status": "ok"}
    old: dict[str, Any] = {
        "_version": "2026-11",
        "genres": [
            {
                "key": "genre:Horror",
                "genre": "Horror",
                "rating": {**ok, "delta": 0.1},
                "hit": {**ok, "delta": 0.0},
            }
        ],
        "people": {
            "heroes": {
                "rows": [{"key": "lead:X", "name": "X", "support": 0.5, "net_sentiment": 0.3}]
            }
        },
        "likes": {"rating": [], "hit": []},
        "base": {"rating": {"weighted": 6.5}, "hit": {"weighted": 0.4}},
    }
    new = {
        "genres": [
            {
                "key": "genre:Horror",
                "genre": "Horror",
                "rating": {**ok, "delta": 0.5},
                "hit": {**ok, "delta": 0.0},
            }
        ],
        "people": {
            "heroes": {
                "rows": [{"key": "lead:X", "name": "X", "support": 0.38, "net_sentiment": 0.3}]
            }
        },
        "likes": {"rating": [{"key": "genre:Horror", "label": "Horror", "delta": 0.5}], "hit": []},
        "base": {"rating": {"weighted": 6.5}, "hit": {"weighted": 0.4}},
    }
    d = diff(old, new, tax)
    texts = [i["text"] for i in d["items"]]
    assert d["from_version"] == "2026-11"
    assert "Horror +0.40" in texts and "hero X support down 12%" in texts
    assert "new top rating like: Horror" in texts
    assert diff(None, new, tax)["summary"] == "First version."
    assert period(date(2026, 12, 1)) == "2026-12"


def test_no_language_model_means_none_for_personas_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from amm.services import persona_llm

    off = SimpleNamespace(amm_llm_provider="none", anthropic_api_key=None)
    monkeypatch.setattr("amm.core.config.get_settings", lambda: off)
    assert persona_llm.resolve_provider(load_personas(), "persona_tags") is None
