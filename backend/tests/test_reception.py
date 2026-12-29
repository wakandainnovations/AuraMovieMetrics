"""Audience summaries, fans against everyone else, fanbases, and the guarded learning loop."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ModelVersion
from amm.services import persona_rating as pr
from amm.services import persona_reception as rec
from amm.services import whistle as wh
from amm.services import whistle_fit as wf
from amm.services.persona_market import without_entity
from amm.services.persona_source import Entity, Feedback, Post
from amm.services.persona_terms import default_weights, features
from amm.taxonomy.persona_rating import FITTED, load_persona_rating
from amm.taxonomy.personas import load_personas
from amm.taxonomy.reception import load_reception
from amm.taxonomy.whistle import load_whistle
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_persona_terms import make_facts, make_traits, terms
from tests.test_whistle import clean, entry, feed  # noqa: F401  (fixtures)

CFG, REC, WT = load_persona_rating(), load_reception(), load_whistle()


def fb(film: int, polarity: str, aspect: str, n: int, detail: str = "", **kw: Any) -> Feedback:
    return Feedback(film, f"Film {film}", "tamil", polarity, aspect, n, None, detail=detail, **kw)


def post(kind: str, author: str | None, pol: float | None, entity: str = "Film 1", day: int = 5,
         people: tuple[str, ...] = ()) -> Post:  # fmt: skip
    p = Post(
        uid=f"x:{author}{day}{kind}{pol}", platform="x", post_id="1", text="t",
        at=datetime(2026, 12, day), author=author, entity=entity, language="tamil", region=None,
        raw_region=None, intent=None, author_type=None, promo=False, repost=False, topic=None,
        category=None, label=None, label_score=None, engagement=0, permalink=None,
    )  # fmt: skip
    p.kind, p.polarity, p.people = kind, pol, set(people)
    return p


def ctx(feedback: list[Feedback], posts: list[Post], **kw: Any) -> Any:
    people = {n: SimpleNamespace(roles=r) for n, r in kw.pop("people", {}).items()}
    names = {f.film for f in feedback} | {p.entity for p in posts}
    ents = {str(n): Entity(str(n), "tamil", [], None, date(2026, 12, 4)) for n in names}
    data = SimpleNamespace(feedback=feedback, posts=posts, entities=ents, genders=kw)
    row = [SimpleNamespace(post=p) for p in posts]
    return SimpleNamespace(
        data=data,
        persona=SimpleNamespace(languages=["tamil"]),
        home=[r for r in row if r.post.kind == "opinion"],
        fans=[r for r in row if r.post.kind == "fan"],
        gaz=SimpleNamespace(people=people),
    )


def test_every_film_counts_once_however_many_posts_it_has() -> None:
    rows = [fb(1, "liked", "music", 5000, "Loved the songs"),
            fb(2, "disliked", "music", 30, "Flat"),
            fb(3, "disliked", "music", 30, "Noisy"), fb(4, "liked", "music", 3)]  # fmt: skip
    t = rec.reception(ctx(rows, []))
    music = t["aspects"][0]
    assert len(t["films"]) == 3  # film 4 has too few posts to speak for its audience
    assert (music["films"], music["liked_in"], music["disliked_in"]) == (3, 1, 2)
    assert music["net"] == pytest.approx(-1 / 3, abs=1e-3) and music["status"] == "ok"
    assert music["praise"][0]["text"] == "Loved the songs"
    few = rec.reception(ctx(rows[:2], []))["aspects"][0]
    assert few["status"] == "not_enough_data" and few["net"] is None


def test_a_film_liked_by_its_fans_only_says_so() -> None:
    fans = [post("fan", f"f{i}", None) for i in range(12)]
    warm = [post("opinion", f"f{i}", 1.0) for i in range(12)]
    cold = [post("opinion", f"o{i}", -1.0) for i in range(12)]
    early = [post("opinion", f"e{i}", 1.0, day=1) for i in range(50)]  # before the release
    unknown = [post("opinion", None, 1.0) for _ in range(50)]
    rows = [fb(1, "liked", "story", 40)]
    f = rec.reception(ctx(rows, fans + warm + cold + early + unknown))["films"][0]
    assert (f["fan_posts"], f["other_posts"], f["gap"], f["driver"]) == (12, 12, 2.0, "fans")
    f = rec.reception(ctx(rows, fans + warm + [post("opinion", f"o{i}", 1.0) for i in range(12)]))
    assert f["films"][0]["driver"] == "everyone"
    f = rec.reception(ctx(rows, fans + warm + cold[:5]))
    assert f["films"][0]["driver"] == "not_enough_data"


def test_a_films_own_fan_posts_are_not_its_peoples_following() -> None:
    posts = [post("fan", f"a{i}", None, "Old Film", people=("Star A",)) for i in range(9)]
    posts += [post("fan", f"b{i}", None, "Our Film", people=("Star A", "Extra")) for i in range(90)]
    block = rec.fanbase(ctx([], posts, people={"Star A": {"lead"}, "Extra": {"supporting"}},
                            **{"Star A": "female"}))  # fmt: skip
    assert [(r["name"], r["fan_posts"], r["accounts"], r["gender"]) for r in block["rows"]] == [
        ("Star A", 99, 99, "female")
    ]
    t = without_entity(make_traits(fanbase=block), "Our Film", load_personas())
    x, found = rec.for_film(t["fanbase"], ["Star A"], None, None)
    assert found == [("lead_1", "Star A", 9)] and x == pytest.approx(np.log1p(9))
    assert rec.for_film({}, ["Star A"], "D", None) == (0.0, [])


def test_the_fanbase_moves_a_rating_only_after_it_was_shown_to_help() -> None:
    block = {"index": {"stara": {"name": "Star A", "by_entity": {"Old Film": 9}}}}
    ft = terms(make_traits(fanbase=block), make_facts())
    assert features(ft)["fanbase"] == pytest.approx(np.log1p(9))
    t = ft.fanbase()
    t.finish(default_weights(CFG), 1.0)
    assert t.rating == 0 and t.status == "off" and "9 fan posts" in t.why
    t = ft.fanbase()
    t.finish({"fanbase": 0.2, "fanbase_center": 1.0}, 1.0)
    assert t.rating == pytest.approx(0.2 * (np.log1p(9) - 1)) == sum(p.points for p in t.parts)
    t = ft.fanbase()
    t.finish({"fanbase": 50.0, "fanbase_center": 0.0}, 1.0)
    assert t.rating == REC.fanbase.cap


def test_our_scores_are_checked_against_the_audience() -> None:
    rows = [fb(1, "liked", "climax", 18, "A satisfying peak"), fb(1, "disliked", "climax", 3),
            fb(1, "disliked", "first_half", 7), fb(1, "liked", "first_half", 3),
            fb(1, "disliked", "pacing", 6), fb(1, "liked", "comedy", 9),
            fb(1, "liked", "background_score", 2)]  # fmt: skip
    scores = {"climax": 72.0, "first_half": 48.6, "pacing": 80.0, "craft.bgm_fit": 39.0}
    d = rec.check(rows, scores, 65.0)
    got = {a["aspect"]: (a["audience"], a["verdict"], a["agree"]) for a in d["aspects"]}
    assert got["climax"] == ("liked", "works", True)
    assert got["first_half"] == ("disliked", "needs_work", True)
    assert got["pacing"] == ("disliked", "works", False)
    assert got["comedy"] == ("liked", None, None)  # we do not measure it
    assert got["background_score"] == ("few", "needs_work", None)
    assert (d["agreed"], d["compared"]) == (2, 3)


# -- learning ----
def scored(i: int, y: float, fans: float = 0.0) -> wh.Scored:
    x = dict.fromkeys(map(str, FITTED), 0.0) | {"fanbase": fans}
    return wh.Scored(f"f{i}", f"Film {i}", "tamil", date(2026, 12, 4), y, x, 9.0)


def test_the_fanbase_needs_enough_films_and_a_clear_gain() -> None:
    rng = np.random.default_rng(1)
    fans = rng.uniform(0, 6, 40)

    def films(slope: float, some: int = 40) -> list[wh.Scored]:
        return [scored(i, 5 + slope * x + rng.normal(0, 0.2), float(x) if i < some else 0.0)
                for i, x in enumerate(fans)]  # fmt: skip

    good = wf.judge(films(0.5), CFG, WT)["fanbase"]
    assert good["counts"] and good["mae_with"] < good["mae_without"]
    assert not wf.judge(films(0.0), CFG, WT)["fanbase"]["counts"]
    few = wf.judge(films(0.5, 5), CFG, WT)["fanbase"]
    assert not few["counts"] and "5 of 40" in few["why"]
    w = wh.fanbase_weights(films(-0.5), default_weights(CFG), 2.0, 10.0)
    assert w["fanbase"] == 0.0  # a bigger following never means a worse film


@pytest.mark.db
def test_learning_never_replaces_a_version_that_does_better(
    clean: None,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lens = pr.Lens(psf, today=date(2026, 12, 24))
    films = [scored(i, 7.0 + (i % 3) / 10) for i in range(16)]
    for f in films[::2]:  # two audiences with their own level: something to learn
        f.language, f.y = "telugu", f.y - 2.5
    monkeypatch.setattr(wf, "collect", lambda *a, **k: (films, []))

    def release(n: int) -> None:
        wh.sync(psf, feed(tmp_path, *[entry(f"f{i}", 70, auraId=i) for i in range(n)]))

    def active() -> str | None:
        with psf() as s:
            c = wh.active(s)
            return c.version if c else None

    release(5)
    assert wf.learn(lens)["status"] == "waiting" and active() is None
    release(16)
    first = wf.learn(lens)
    assert first["status"] == "adopted" and active() == first["version"]
    assert wf.learn(lens)["status"] == "waiting"  # nothing new

    release(20)  # four new films, of which none can be used
    kept = wf.learn(lens)
    assert kept["status"] in ("adopted", "kept") and kept["new_mae"] <= kept["active_mae"] + 1e-9
    assert wf.learn(lens)["status"] == "waiting"  # the unusable ones are not tried every day

    before = active()
    monkeypatch.setattr(wf, "predict_one", lambda f, *a: f.y)  # the version in use is perfect
    worse = wf.learn(lens, force=True)
    assert worse["status"] == "kept" and active() == before
    with psf() as s:
        v = s.scalars(select(ModelVersion).where(ModelVersion.version == worse["version"])).one()
        assert v.status == "rejected" and not v.report["against_active"]["adopted"]
        assert next(h["adopted"] for h in wf.status(s)["learning"]) is False

    with psf.begin() as s:
        wf.rollback(s)
    assert wf.learn(lens, force=True)["status"] == "off" and active() is None


def test_a_score_can_count_as_working_from_its_own_mark() -> None:
    rows = [fb(1, "liked", "story", 9)]
    assert rec.check(rows, {"story": 55.0}, 65.0)["aspects"][0]["agree"] is False
    assert rec.check(rows, {"story": 55.0}, 65.0, {"story": 50.0})["aspects"][0]["agree"] is True


def test_a_few_posts_are_not_a_clear_opinion() -> None:
    assert rec.side(0, 4, REC) == "few" and rec.side(0, 5, REC) == "disliked"
