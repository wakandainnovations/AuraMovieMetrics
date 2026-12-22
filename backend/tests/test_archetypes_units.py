"""P24 units on hand-made films (no database, no LLM): the taxonomy, tag normalisation, what the
LLM may see, the freshness maths, the leakage guard, the validation switching the weight off, the
composite board and the hero image-break trait."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from amm.services import freshness as fr
from amm.services import image_break as ib
from amm.services.archetype_tags import TagStore, film_block, normalise
from amm.services.persona_source import Film, Post
from amm.services.personas import diff
from amm.taxonomy.archetypes import ArchetypeTaxonomy, load_archetypes
from amm.taxonomy.personas import PersonaTaxonomy, load_personas

AS_OF = date(2026, 12, 22)


@pytest.fixture(scope="module")
def tax() -> PersonaTaxonomy:
    return load_personas()


@pytest.fixture(scope="module")
def atax() -> ArchetypeTaxonomy:
    return load_archetypes()


def film(
    key: str,
    release: date,
    *,
    lang: str = "tamil",
    rating: float | None = 6.0,
    hit: str | None = "flop",
    leads: tuple[str, ...] = ("Arulmozhi Varman",),
) -> Film:
    return Film(
        key=key, title=f"Film {key}", release=release, languages=[lang], genres=["Drama"],
        rating_10=rating, rating_range=10000, hit_label=hit, budget=1e6, revenue=1e6, screens=None,
        runtime=140, cbfc="UA", remake=False, event_type=None, event_name=None, has_songs=True,
        leads=list(leads), director="Kavin Director", music_director="Isai Composer",
    )  # fmt: skip


def tag(aid: str, weight: float = 1.0, confidence: float = 0.9) -> dict[str, Any]:
    return {"id": aid, "weight": weight, "confidence": confidence, "reason": "r"}


def store(tags: dict[str, list[dict[str, Any]]]) -> TagStore:
    return TagStore(tags, dict.fromkeys(tags, "metadata"), 0.35)


# --------------------------------------------------------------------------------------------
def test_taxonomy_is_complete_and_validated(atax: ArchetypeTaxonomy) -> None:
    assert {
        "hero_mass_action", "period_epic", "mythological_devotional", "horror_comedy",
        "village_rural_drama", "gangster_saga", "investigative_thriller", "family_entertainer",
        "romantic_comedy", "sports_underdog", "social_message_drama", "scifi_fantasy", "biopic",
        "anthology",
    } <= set(atax.ids)  # fmt: skip
    for a in atax.archetypes:
        assert a.definition and a.positive and a.negative and a.examples
        assert a.id in atax.prompt_text()
    raw = atax.model_dump()
    with pytest.raises(ValueError, match="duplicate archetype"):
        ArchetypeTaxonomy.model_validate(raw | {"archetypes": [raw["archetypes"][0]] * 2})
    bad = [dict(raw["spot_checks"][0], archetype="nope")]
    with pytest.raises(ValueError, match="unknown archetypes"):
        ArchetypeTaxonomy.model_validate(raw | {"spot_checks": bad})


def test_normalise_keeps_three_known_archetypes(atax: ArchetypeTaxonomy) -> None:
    out = normalise(
        [
            tag("horror_comedy", 0.5),
            tag("horror_comedy", 0.2),  # a duplicate
            tag("not_in_the_list", 0.9),
            tag("family_entertainer", 0.3),
            tag("romantic_comedy", 0.2),
            tag("gangster_saga", 0.2),
            tag("biopic", 0.01),  # a flavour
        ],
        atax,
    )
    assert [t["id"] for t in out] == ["horror_comedy", "family_entertainer", "gangster_saga"]
    assert sum(t["weight"] for t in out) == pytest.approx(1, abs=0.005)
    assert normalise([], atax) == [] and normalise([tag("nope")], atax) == []


def test_the_llm_never_sees_the_outcome(atax: ArchetypeTaxonomy) -> None:
    f = film("a", date(2020, 1, 1), rating=8.7, hit="hit")
    f.revenue = 98765432.0
    facts = {"overview": "A ghost story.", "keywords": ["ghost"], "vote_average": 8.7}
    txt = film_block(1, f, facts, atax)
    assert "A ghost story." in txt and "ghost" in txt
    for leak in ("8.7", "hit", "98765432", "flop"):
        assert leak not in txt


def test_low_confidence_tags_are_not_used_but_overrides_are() -> None:
    s = store({"a": [tag("biopic", 0.6, 0.2), tag("horror_comedy", 0.4, 0.8)]})
    assert [t["id"] for t in s.get("a")] == ["horror_comedy"]
    s.source["a"] = "override"
    assert len(s.get("a")) == 2
    assert s.get("unknown") == []


# --------------------------------------------------------------------------------------------
def _market(
    atax: ArchetypeTaxonomy, films: list[Film], tags: dict[str, list[dict[str, Any]]]
) -> fr.Market:
    return fr.Market(films, store(tags), atax)


def test_freshness_rises_with_the_gap_and_is_capped(atax: ArchetypeTaxonomy) -> None:
    hit = film("h", date(2015, 1, 1), hit="hit")
    other = [film(f"o{i}", date(2014, 1, 1) + timedelta(days=30 * i)) for i in range(150)]
    m = _market(
        atax, [hit, *other], {"h": [tag("horror_comedy")]} | {o.key: [tag("biopic")] for o in other}
    )
    full = atax.freshness.full_at_months

    def at(months: float) -> fr.State:
        return m.state("horror_comedy", hit.release + timedelta(days=round(months * 30.4375)))

    s6, s18, s36, s90 = at(6), at(18), at(full), at(90)
    assert s6.gap_months == pytest.approx(6, abs=0.1)
    assert (s6.gap_score or 0) < (s18.gap_score or 0) < (s36.gap_score or 0)
    assert s36.gap_score == pytest.approx(1, abs=0.01) and s90.gap_score == 1  # capped
    assert s90.index == 1 and s90.status == "overdue" and s6.status != "overdue"
    assert s6.last_hit is hit and s6.n12 == 1 and s90.n12 == 0


def test_a_hit_counts_only_once_it_could_be_known(atax: ArchetypeTaxonomy) -> None:
    hit = film("h", date(2015, 1, 1), hit="hit")
    m = _market(atax, [hit], {"h": [tag("biopic")]})
    lag = atax.freshness.known_after_days
    assert m.state("biopic", hit.release).films == 0  # its own release day: not yet seen
    early = m.state("biopic", hit.release + timedelta(days=lag - 1))
    assert early.films == 1 and early.status == "unproven" and early.index is None
    assert m.state("biopic", hit.release + timedelta(days=lag)).last_hit is hit


def test_a_type_that_never_worked_is_unproven_not_overdue(atax: ArchetypeTaxonomy) -> None:
    f = film("a", date(2006, 1, 1), hit="flop")
    m = _market(atax, [f], {"a": [tag("anthology")]})
    s = m.state("anthology", date(2020, 1, 1))
    assert s.status == "unproven" and s.index is None
    assert m.score([tag("anthology")], date(2020, 1, 1))[0] is None
    # a film mostly in proven types is still scored, on those alone
    g = film("b", date(2006, 1, 1), hit="hit")
    m = _market(atax, [f, g], {"a": [tag("anthology")], "b": [tag("biopic")]})
    mixed = [tag("biopic", 0.7), tag("anthology", 0.3)]
    assert m.score(mixed, date(2020, 1, 1))[0] == m.state("biopic", date(2020, 1, 1)).index
    assert m.score([tag("biopic", 0.3), tag("anthology", 0.7)], date(2020, 1, 1))[0] is None


def test_saturation_lowers_freshness(atax: ArchetypeTaxonomy) -> None:
    """The same gap, with and without a wave of copies in the last year."""
    films, tags = [film("h", date(2015, 1, 1), hit="hit")], {"h": [tag("horror_comedy")]}
    for i in range(120):
        f = film(f"o{i}", date(2010, 1, 1) + timedelta(days=30 * i))
        films.append(f)
        tags[f.key] = [tag("biopic")]
    copies = [film(f"c{i}", date(2017, 8, 1) + timedelta(days=20 * i)) for i in range(14)]
    on = date(2018, 6, 1)  # the hit itself has left both windows
    calm = _market(atax, films, tags).state("horror_comedy", on)
    flood = _market(
        atax, [*films, *copies], tags | {c.key: [tag("horror_comedy")] for c in copies}
    ).state("horror_comedy", on)
    assert flood.gap_months == calm.gap_months and flood.gap_score == calm.gap_score
    assert calm.saturation == 0 and flood.saturation > 0.5
    assert (flood.index or 0) < (calm.index or 0)
    assert flood.index == pytest.approx(
        (flood.gap_score or 0) * (1 - atax.freshness.saturation.penalty * flood.saturation)
    )
    assert flood.n12 == 14 and flood.status == "saturated"


# --------------------------------------------------------------------------------------------
TYPES = ("horror_comedy", "biopic", "gangster_saga", "romantic_drama", "family_drama", "anthology")


def world(
    atax: ArchetypeTaxonomy,
    *,
    slope: float = 0.0,
    type_quality: dict[str, float] | None = None,
    hit_rate: dict[str, float] | None = None,
    lang: str = "tamil",
    seed: int = 1,
) -> tuple[list[Film], TagStore]:
    """~20 years of films. Hits are drawn at random (per type), so freshness is random too; the
    rating then follows freshness with `slope`, and / or the type's own quality."""
    rng = np.random.default_rng(seed)
    films, tags = [], {}
    for i in range(700):
        t = TYPES[int(rng.integers(len(TYPES)))]
        p = (hit_rate or {}).get(t, 0.12)
        f = film(
            f"{lang}{i}", date(2005, 1, 5) + timedelta(days=11 * i), lang=lang,
            hit="hit" if rng.random() < p else "flop",
        )  # fmt: skip
        films.append(f)
        tags[f.key] = [tag(t)]
    st = store(tags)
    m = fr.Market(films, st, atax)
    for f in films:
        x = m.score(tags[f.key], f.release)[0] or 0.0
        q = (type_quality or {}).get(tags[f.key][0]["id"], 0.0)
        f.rating_10 = float(np.clip(6 + slope * x + q + rng.normal(0, 0.7), 1, 10))
    return films, st


def _validate(
    films: list[Film], st: TagStore, tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> dict[str, Any]:
    h = fr.build_history(films, st, tax, atax, AS_OF)
    return fr.freshness_trait(h, tax.persona("tamil"), tax, atax, AS_OF)


def test_a_real_effect_is_credible_and_its_weight_is_capped(
    tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    f = _validate(*world(atax, slope=1.0), tax, atax)
    v = f["validation"]["rating"]
    assert v["credible"] and 0 < v["ci_low"] < 1.0 < v["ci_high"] + 0.1
    assert v["weight"] == atax.validation.max_weight["rating"]  # the slope is above the cap
    assert v["overdue"]["mean_residual"] > v["rest"]["mean_residual"]
    assert f["active"] and f["weight"]["rating"] > 0 and "supports" in f["note"]
    assert "one of 10 tests" in f["note"]


def test_no_effect_switches_the_weight_off(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    f = _validate(*world(atax, slope=0.0), tax, atax)
    v = f["validation"]["rating"]
    assert v["status"] == "ok" and v["ci_low"] < 0 < v["ci_high"]
    assert not v["credible"] and v["weight"] == 0
    assert f["weight"] == {"rating": 0.0, "hit": 0.0} and not f["active"]
    assert "weight is 0" in f["note"] and f["board"]  # still shown, for information


def test_overdue_doing_worse_is_never_a_bonus(
    tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    v = _validate(*world(atax, slope=-1.0), tax, atax)["validation"]["rating"]
    assert v["ci_high"] < 0 and v["weight"] == 0 and "other way" in v["reason"]


def test_type_quality_alone_does_not_pass_as_freshness(
    tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    """Rarely-hit types that critics like have long gaps and good ratings, with no freshness
    effect at all. Taking out each type's own record shrinks it."""
    rare = {"horror_comedy": 0.02, "biopic": 0.02, "gangster_saga": 0.02}
    good = dict.fromkeys(rare, 1.0)
    common = dict.fromkeys(("romantic_drama", "family_drama", "anthology"), 0.35)
    films, st = world(atax, type_quality=good, hit_rate=rare | common)
    v = _validate(films, st, tax, atax)["validation"]["rating"]
    assert v["ci_low"] > 0  # the raw test is fooled …
    assert v["adjusted_effect"] < 0.35 * v["effect"]  # … the adjusted effect is not


def test_too_few_films_is_not_enough_data(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    films, st = world(atax, slope=1.0)
    f = _validate(films[:120], st, tax, atax)
    assert f["validation"]["rating"]["status"] == "not_enough_data" and not f["active"]
    empty = _validate(films, store({}), tax, atax)
    assert empty["status"] == "not_tagged" and empty["weight"]["rating"] == 0


def test_validation_uses_earlier_films_only(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    """Changing every later film's outcome and type changes nothing about an earlier film."""
    films, st = world(atax, slope=0.5)
    cut = films[400].release

    def seen(fs: list[Film], tags: TagStore) -> list[Any]:
        h = fr.build_history(fs, tags, tax, atax, AS_OF)
        return [
            (o.film.key, o.index, o.residual, o.adjusted, o.base)
            for o in h.outcomes["tamil"]
            if o.film.release <= cut
        ]

    before = seen(films, st)
    changed = [
        film(f.key, f.release, rating=1.0, hit="hit") if f.release > cut else f for f in films
    ]
    tags2 = store(
        {f.key: [tag("anthology")] if f.release > cut else st.by_key[f.key] for f in films}
    )
    assert seen(changed, tags2) == before
    assert seen([f for f in films if f.release <= cut], st) == before
    # and `before` cuts the history itself
    h = fr.build_history(films, st, tax, atax, cut)
    assert max(f.release for f in h.films) < cut
    assert h.markets["tamil"].state("biopic", AS_OF).films == sum(
        1 for f in films if f.release < cut and st.by_key[f.key][0]["id"] == "biopic"
    )


def test_a_film_does_not_see_its_own_outcome(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    films, st = world(atax)
    last = films[-1]
    a = fr.build_history(films, st, tax, atax, AS_OF).outcomes["tamil"][-1]
    last.rating_10, last.hit_label = 1.0, "hit"
    b = fr.build_history(films, st, tax, atax, AS_OF).outcomes["tamil"][-1]
    assert a.film is b.film is last
    assert a.index == b.index and a.base == b.base


# --------------------------------------------------------------------------------------------
def test_composite_board_averages_the_language_markets(
    tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    films = [
        film("t1", date(2016, 1, 1), lang="tamil", hit="hit"),
        film("e1", date(2026, 9, 1), lang="telugu", hit="hit"),
        film("k1", date(2020, 1, 1), lang="kannada", hit="flop"),
    ]
    st = store({f.key: [tag("horror_comedy")] for f in films})
    h = fr.build_history(films, st, tax, atax, AS_OF)
    row = fr.board(h, tax.persona("south_indian"), tax, atax, AS_OF)[0]
    by = row["by_language"]
    assert by["tamil"]["status"] == "overdue" and by["kannada"]["status"] == "unproven"
    lw = tax.language_market_size
    want = (lw["tamil"] * by["tamil"]["index"] + lw["telugu"] * by["telugu"]["index"]) / (
        lw["tamil"] + lw["telugu"]
    )
    assert row["index"] == pytest.approx(want, abs=0.002)
    assert row["last_hit"]["language"] == "telugu" and row["films"] == 3
    # a Tamil film is scored in the Tamil market, whatever Telugu just did
    assert h.markets["tamil"].state("horror_comedy", AS_OF).status == "overdue"


def test_board_order_and_diff(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    films = [
        film("a", date(2016, 1, 1), hit="hit"),
        film("b", date(2026, 9, 1), hit="hit"),
        film("c", date(2020, 1, 1), hit="flop"),
    ]
    st = store({"a": [tag("biopic")], "b": [tag("gangster_saga")], "c": [tag("anthology")]})
    h = fr.build_history(films, st, tax, atax, AS_OF)
    rows = fr.board(h, tax.persona("tamil"), tax, atax, AS_OF)
    assert [r["id"] for r in rows] == ["biopic", "gangster_saga", "anthology"]
    assert "Film a (2016-01)" in rows[0]["rationale"]
    assert "cannot be overdue" in rows[2]["rationale"]
    prev = {"_version": "2026-11", "freshness": {"board": [dict(rows[0], status="neutral")]}}
    d = diff(prev, {"freshness": {"board": rows}}, tax)
    assert [i["text"] for i in d["items"]] == ["Biopic: neutral → overdue"]
    assert d["items"][0]["target"] == "freshness"


# --------------------------------------------------------------------------------------------
def _hero_world(
    atax: ArchetypeTaxonomy, tax: PersonaTaxonomy, dramas: int = 4
) -> tuple[fr.History, list[Film]]:
    """A mass hero: action films at the base rate, then quiet dramas rated 2 points higher."""
    films, tags = [], {}
    for i in range(300):  # everyone else, at 6.0
        f = film(f"x{i}", date(2005, 1, 5) + timedelta(days=26 * i), leads=("Someone Else",))
        films.append(f)
        tags[f.key] = [tag("biopic")]
    mine = []
    for i in range(6):
        mine.append(film(f"m{i}", date(2012, 1, 9) + timedelta(days=300 * i), leads=("Mass Hero",)))
        tags[f"m{i}"] = [tag("hero_mass_action")]
    for i in range(dramas):
        f = film(
            f"d{i}", date(2018, 1, 9) + timedelta(days=300 * i), rating=8.0, hit="hit",
            leads=("Mass Hero",),
        )  # fmt: skip
        mine.append(f)
        tags[f.key] = [tag("slice_of_life", 0.8), tag("hero_mass_action", 0.2)]
    return fr.build_history([*films, *mine], store(tags), tax, atax, AS_OF), mine


def test_image_break_is_measured_and_shrunk(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    h, _ = _hero_world(atax, tax)
    t = ib.image_break_trait(h, tax.persona("tamil"), atax)
    row = next(r for r in t["rows"] if r["name"] == "Mass Hero")
    r = row["rating"]
    # action films 4-6 are inside (the first 3 build the image); dramas 1-3 are breaks; by the
    # 4th, dramas are ≥ 25% of the earlier films, so it is inside too
    assert r["n_outside"] == 3 and r["n_inside"] == 4
    assert r["raw_delta"] > 0.8
    n = 2 * 3 * 4 / 7
    k = atax.image_break.shrink_k
    assert r["delta"] == pytest.approx(r["raw_delta"] * n / (n + k), abs=0.002)
    assert row["hit"]["delta"] > 0 and "outside their usual type" in row["rationale"]
    assert row["outside_films"][0]["title"] == "Film d0"
    # P25's hook: another drama is no longer a break for this hero, a horror film is
    view = ib.for_film(t, "Mass Hero", [tag("horror_comedy")], atax)
    assert view and view["is_break"] and view["rating"] == r["delta"]
    same = ib.for_film(t, "Mass Hero", [tag("hero_mass_action")], atax)
    assert same and not same["is_break"]
    assert ib.for_film(t, "Nobody", [tag("biopic")], atax) is None


def test_image_break_needs_films_on_both_sides(
    tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    h, _ = _hero_world(atax, tax, dramas=1)
    t = ib.image_break_trait(h, tax.persona("tamil"), atax)
    assert all(r["name"] != "Mass Hero" for r in t["rows"])
    cfg = atax.image_break
    assert ib.usual([[tag("biopic")]] * (cfg.min_prior_films - 1), cfg) == []


def test_image_break_per_sub_audience(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> None:
    h, _ = _hero_world(atax, tax)

    def posts(key: str, polarity: float, n: int, segment: str) -> list[Post]:
        return [
            Post(
                uid=f"x:{key}{segment}{i}", platform="x", post_id=str(i), text="t",
                at=datetime(2026, 12, 1), author="a", entity=None, language="tamil", region=None,
                raw_region=None, intent=None, author_type=None, promo=False, repost=False,
                topic=None, category=None, label=None, label_score=None, engagement=0,
                permalink=None, polarity=polarity, film_key=key, segments={segment},
            )
            for i in range(n)
        ]  # fmt: skip

    ps = [
        *posts("m4", 0.8, 30, "mass"),
        *posts("d0", -0.8, 30, "mass"),
        *posts("d0", 0.8, 5, "family"),
    ]
    segs = [("mass", "Mass"), ("family", "Family")]
    t = ib.image_break_trait(h, tax.persona("tamil"), atax, ps, segs)
    row = next(r for r in t["rows"] if r["name"] == "Mass Hero")
    mass = row["segments"]["mass"]
    assert mass["status"] == "ok" and mass["raw_delta"] == -2.0 and -2 < mass["delta"] < 0
    assert row["segments"]["family"]["status"] == "not_enough_data"
