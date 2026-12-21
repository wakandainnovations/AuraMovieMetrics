"""P19 units: the feature schema, AuraPredictor's cast and crew history (services/aura_history.py,
ported from its history.py / handlers.py), the /v1/predict/upcoming contract (recorded from
AuraPredictor's API README, sent through a mock transport, never the network), and the Compare
helpers. No DB."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from amm.services import aura_history as ah
from amm.services import aura_predictor as ap
from amm.services import compare as cmp
from amm.taxonomy.predictor import load_predictor, render_markdown, splice_markdown

SCHEMA = load_predictor()
CFG = SCHEMA.aura_predictor
DOCS = Path(__file__).resolve().parents[2] / "docs" / "FEATURES.md"
FX = json.loads(
    (Path(__file__).parent / "fixtures" / "aurapredictor" / "predict_upcoming.json").read_text()
)


def test_schema_loads_and_is_versioned() -> None:
    assert SCHEMA.version.count(".") == 2
    assert len(SCHEMA.keys("movie")) > 100 and SCHEMA.keys("scene") and SCHEMA.keys("song")
    groups = {f.group for f in SCHEMA.features("movie")}
    assert groups == {"content", "music", "star_crew", "craft", "audience", "social"}
    # social is post-release only; nothing pre-release is in the social group
    assert all(f.avail == "post" for f in SCHEMA.features("movie") if f.group == "social")
    # AuraPredictor's own names are reused verbatim
    for k in ("lead_actor_hits_last3", "director_hit_flop_ratio_last3", "director_movie_count"):
        f = SCHEMA.feature(k)
        assert f is not None and f.aura == k
    # every request field we send is one AuraPredictor's UpcomingMovieRequest has
    assert set(CFG.request) <= set(FX["upcoming_request_fields"])
    assert {"movieName", "releaseDate", "language", "budget", "runtime"} <= set(CFG.request)


def test_features_doc_is_in_sync() -> None:
    """docs/FEATURES.md's generated section matches predictor.yaml (`amm features doc`)."""
    doc = DOCS.read_text()
    assert splice_markdown(doc, SCHEMA) == doc
    md = render_markdown(SCHEMA)
    for f in SCHEMA.features("movie"):
        assert f"`{f.key}`" in md


def test_validate_values() -> None:
    ok = dict.fromkeys(SCHEMA.keys("movie"))
    assert SCHEMA.validate_values(ok) == []  # every feature may be null
    bad = {
        **ok,
        "va_rating": 11.0,
        "scene_count": 2.5,
        "arc_shape": "spiral",
        "genres": "Drama",
        "social_matched": 1,
        "extra": 1,
    }
    bad.pop("runtime_min")
    errs = {e["key"]: e["error"] for e in SCHEMA.validate_values(bad)}
    assert "outside" in errs["va_rating"] and "integer" in errs["scene_count"]
    assert "not one of" in errs["arc_shape"] and "list" in errs["genres"]
    assert "boolean" in errs["social_matched"] and errs["extra"] == "not in the schema"
    assert errs["runtime_min"] == "missing"


def test_json_schema_and_pre_release() -> None:
    js = SCHEMA.json_schema("movie")
    assert js["additionalProperties"] is False and set(js["required"]) == set(SCHEMA.keys())
    p = js["properties"]["social_approval"]
    assert p["x-availability"] == "post_release" and p["maximum"] == 100
    rec = dict.fromkeys(SCHEMA.keys(), 1)
    pre = SCHEMA.pre_release(rec)
    assert "social_approval" not in pre and "tmdb_vote_average" not in pre and "va_rating" in pre


def _film(title: str, d: str, revenue: float | None, budget: float | None) -> dict[str, Any]:
    return {"movie_name": title, "release_date": d, "revenue": revenue, "budget": budget}


HC = CFG.history


@pytest.mark.parametrize(
    ("films", "as_of", "want"),
    [
        # newest first after sorting; only the last 3 before the date count; blockbuster is a hit
        (
            [
                _film("a", "2019", 10, 1),  # blockbuster, but 4th most recent
                _film("b", "2021-03-01", 25, 10),  # 2.5x hit
                _film("c", "2022-06-01", 20, 10),  # exactly 2x: flop
                _film("d", "2023-01-05", 40, 10),  # 4x blockbuster
                _film("e", "2026-12-01", 90, 10),  # after the date: not prior
            ],
            "2026-11-20",
            (4, 2, 1, 2.0),
        ),
        ([_film("a", "2020", 1, 10), _film("b", "2021", 1, 10)], "2026-01-01", (2, 0, 2, 0.0)),
        ([_film("a", "2020", 30, 10)], "2026-01-01", (1, 1, 0, 1.0)),  # no flop: ratio = hits
        ([_film("a", "2020", 30, None)], "2026-01-01", (1, 0, 0, None)),  # no budget: neither
        ([_film("a", "2026", 30, 10)], "2026-01-01", (0, 0, 0, None)),  # year-only = 1 Jan
        ([], "2026-01-01", (0, 0, 0, None)),  # a debut
    ],
)
def test_history_matches_aurapredictor(
    films: list[dict[str, Any]], as_of: str, want: tuple[Any, ...]
) -> None:
    h = ah.history(films, as_of, HC)
    assert (
        h["prior_films_count"],
        h["hits_last3"],
        h["flops_last3"],
        h["hit_flop_ratio_last3"],
    ) == want


def test_history_helpers() -> None:
    assert ah.parse_date("2024-02-30") is not None and ah.parse_date("2024").month == 1  # type: ignore[union-attr]
    assert ah.parse_date("soon") is None and ah.is_indian("hindi, english")
    assert not ah.is_indian("english") and ah.norm_name("  Sam  C S ") == "sam c s"
    assert ah.AuraData.key("Kaala  Samudram", "2024-05-01") == ("kaala samudram", 2024)
    pts = [("2019-01-01", 10), ("2022-05-01", 14), ("2027-01-01", 20)]
    assert ah.movie_count_as_of(pts, "2026-11-20") == 15  # latest earlier count + 1
    assert ah.movie_count_as_of(pts[2:], "2026-11-20") == 20  # only later films
    assert ah.movie_count_as_of([], "2026-11-20") is None
    assert [ah.tier(x, HC) for x in (None, 2.0, 2.5, 3.0, 3.1)] == [
        None, "flop", "hit", "hit", "blockbuster",
    ]  # fmt: skip


def _features() -> dict[str, Any]:
    f: dict[str, Any] = dict.fromkeys(SCHEMA.keys())
    f |= {
        "genres": ["Drama", "Crime"],
        "lead_actor_name": "Lead",
        "lead_actor_aura_name": "Lead",
        "supporting_actors": ["A", "B.", "C", "D", "E"],
        "supporting_actors_aura": ["A", "B", "C", "D", "E"],
        "supporting_actors_known": 4,
        "director_name": "Dir",
        "music_director_name": "Comp S",
        "music_director_aura_name": "Comp. S",
        "runtime_min": 132.27,
        "language": "ta",
        "certification_band": "UA 13+",
        "production_companies": ["Zee Studios", "Drumsticks Productions"],
        "va_rating": 6.4,
    }
    return f


def test_inputs_mapping_and_user_override() -> None:
    inp, src = ap.inputs(_features(), title="T", tmdb={"release_date": "2026-11-20"}, cfg=CFG)
    assert inp["genre"] == "Drama, Crime" and inp["runtime_min"] == 132
    assert inp["language"] == "tamil" and inp["release_date"] == "2026-11-20"
    assert inp["cbfc_rating"] == "UA" and "not a real certificate" in src["cbfc_rating"]
    assert inp["production_company"] == "Zee Studios, Drumsticks Productions"
    # AuraPredictor's spelling, the credited name when it does not know the person
    assert inp["music_director"] == "Comp. S" and "credited as 'Comp S'" in src["music_director"]
    assert inp["director"] == "Dir" and "unknown there" in src["director"]
    assert inp["supporting_actors"] == ["A", "B", "C", "D"]  # billing slots 2-5
    assert ap.missing(inp, CFG) == ["budget"]  # AuraPredictor requires a budget
    inp, src = ap.inputs(
        _features(),
        title="T",
        tmdb={},
        cfg=CFG,
        user={"release_date": "2027-01-14", "budget": 4e6, "director": "X"},
    )
    assert inp["release_date"] == "2027-01-14" and inp["budget"] == 4e6 and inp["director"] == "X"
    assert src["director"] == "entered" and ap.missing(inp, CFG) == []
    body = ap.request_body(inp, CFG, 6.43)
    assert body["leadActor"] == "Lead" and body["supportingActors"] == ["A", "B", "C", "D"]
    assert body["releaseDate"] == "2027-01-14" and body["runtime"] == 132
    assert body["ratings"] == [4.0, 6.0, 6.4, 8.0]  # ours among the defaults
    assert body["budget"] == 4e6 and body["cbfcRating"] == "UA"
    assert set(body) <= set(FX["upcoming_request_fields"])
    no_genre = {**_features(), "genres": None, "primary_genre": "thriller"}
    assert ap.inputs(no_genre, title="T", tmdb={}, cfg=CFG)[0]["genre"] == "Thriller"
    gaps = ap.missing(ap.inputs(_features(), title="T", tmdb={}, cfg=CFG)[0], CFG)
    assert gaps == ["release_date", "budget"]
    assert ap.missing({**inp, "budget": 0}, CFG) == ["budget"]  # must be > 0
    assert ap.ratings(None, CFG) == [4.0, 6.0, 8.0] and ap.ratings(6.0, CFG) == [4.0, 6.0, 8.0]


def test_accepted_request_fixture_has_the_contract() -> None:
    """The request our client built for a real film, as AuraPredictor accepted it."""
    req = FX["accepted_request"]
    assert {"movieName", "releaseDate", "language", "budget", "runtime"} <= set(req)
    assert set(req) <= set(FX["upcoming_request_fields"]) and len(req["supportingActors"]) <= 4


def test_parse_documented_response() -> None:
    bands, idx, why = ap.parse_predictions(FX["docs_response"], 8.0, CFG)
    assert [(b["rating"], b["revenue"], b["low"], b["high"]) for b in bands] == [
        (6.0, 10585771.0, 5879985.0, 19057626.0),
        (8.0, 23729593.0, 13180868.0, 42720524.0),
    ]
    assert idx == 1 and "8.0" in why and bands[0]["currency"] == "USD"
    assert ap.parse_predictions(FX["docs_response"], 9.4, CFG)[1] is None  # not sent
    assert (
        "above about 8.05"
        in ap.parse_predictions(
            {"predictions": [{"rating": 9.4, "revenue": 1, "low": 1, "high": 1}]}, 9.4, CFG
        )[2]
    )
    assert ap.parse_predictions(FX["docs_response"], None, CFG)[1] is None
    assert ap.parse_predictions({"hello": 1}, 6.0, CFG)[0] == []


def _transport(handler: Any) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def test_predict_ok_error_and_unavailable() -> None:
    inp, _ = ap.inputs(
        _features(), title="T", tmdb={"release_date": "2026-11-20"}, cfg=CFG, user={"budget": 4e6}
    )
    seen: list[dict[str, Any]] = []

    def ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body)
        assert req.url.path == "/v1/predict/upcoming"
        doc = FX["docs_response"]
        preds = [
            {"rating": r, "revenue": r * 1e6, "low": r * 6e5, "high": r * 1.7e6}
            for r in body["ratings"]
        ]
        return httpx.Response(200, json={**doc, "predictions": preds})

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(ok))
    assert out["status"] == "ok" and out["bands"][out["chosen"]]["revenue"] == 6.4e6
    assert out["model_version"] == "2026-10-19" and len(out["notes"]) == 3
    assert seen[0]["leadActor"] == "Lead" and seen[0]["budget"] == 4e6

    def bad(req: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json=FX["docs_422"])

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(bad))
    assert out["status"] == "error" and "422" in out["message"]
    assert "releaseDate: Value error, must be a date" in out["message"]

    def untrained(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json=FX["docs_503"])

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(untrained))
    assert out["status"] == "unavailable" and "no trained revenue model" in out["message"]

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(down))
    assert out["status"] == "unavailable" and "not reachable" in out["message"]

    def junk(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hello": "world"})

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(junk))
    assert out["status"] == "error" and out["bands"] == []
    assert ap.health(CFG, "http://ap", _transport(down))["reachable"] is False

    def healthz(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/healthz"
        return httpx.Response(200, json={"status": "ok", "modelLoaded": False})

    h = ap.health(CFG, "http://ap", _transport(healthz))
    assert h["reachable"] is True and h["model_loaded"] is False


def test_resample_arc_and_diff() -> None:
    arc = {
        "t": [0, 50, 100, 150, 200],
        "story_span": [0, 200],
        "engagement_smooth": [10, 20, None, 40, 50],
        "fortune_z": [0, 1, 0, -1, 0],
    }
    r = cmp.resample_arc(arc, 5)
    assert r is not None and r["engagement"] == [10.0, 20.0, 30.0, 40.0, 50.0]
    assert r["fortune"][1] == 1.0 and cmp.resample_arc(None, 5) is None
    a = dict.fromkeys(SCHEMA.keys())
    b = dict.fromkeys(SCHEMA.keys())
    a |= {"va_rating": 5.0, "engagement_mean": 50.0, "arc_shape": "tragedy", "genres": ["Drama"]}
    b |= {"va_rating": 7.0, "engagement_mean": 51.0, "arc_shape": "icarus", "genres": ["Drama"]}
    rows = cmp.feature_diff(SCHEMA, [a, b])
    by = {r["key"]: r for r in rows}
    assert by["arc_shape"]["spread"] == 1.0 and by["genres"]["spread"] == 0.0
    assert by["va_rating"]["spread"] == 0.2 and by["va_rating"]["deltas"] == [None, 2.0]
    assert rows[0]["key"] == "arc_shape" and by["runtime_min"]["spread"] is None
    sc = {r["key"]: r for r in cmp.scorecard_rows(SCHEMA, [a, b])}
    assert sc["va_rating"]["deltas"] == [None, 2.0] and sc["sagging_middle_min"]["better"] == "down"
