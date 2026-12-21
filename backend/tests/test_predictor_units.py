"""P19 units: the feature schema, AuraPredictor's last-3 track-record features, the
/v1/predict/upcoming mapping and response parsing (with a mock transport, never the network),
and the Compare helpers. No DB."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from amm.services import aura_predictor as ap
from amm.services import compare as cmp
from amm.services import predictor_features as pf
from amm.taxonomy.predictor import load_predictor, render_markdown, splice_markdown

SCHEMA = load_predictor()
CFG = SCHEMA.aura_predictor
DOCS = Path(__file__).resolve().parents[2] / "docs" / "FEATURES.md"


def test_schema_loads_and_is_versioned() -> None:
    assert SCHEMA.version.count(".") == 2
    assert len(SCHEMA.keys("movie")) > 100 and SCHEMA.keys("scene") and SCHEMA.keys("song")
    groups = {f.group for f in SCHEMA.features("movie")}
    assert groups == {"content", "music", "star_crew", "craft", "audience", "social"}
    # social is post-release only; nothing pre-release is in the social group
    assert all(f.avail == "post" for f in SCHEMA.features("movie") if f.group == "social")
    # AuraPredictor's own names are reused verbatim
    for k in ("lead_actor_hits_last3", "director_hit_flop_ratio_last3", "music_director_name"):
        f = SCHEMA.feature(k)
        assert f is not None and f.aura == k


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


@pytest.mark.parametrize(
    ("verdicts", "hits", "flops", "ratio"),
    [
        (["hit", "flop", "flop"], 1, 2, 0.5),
        (["hit", "hit", "flop"], 2, 1, 2.0),
        (["hit", "hit", "hit", "flop"], 3, 0, 3.0),  # only the last 3 count
        (["avg", "avg", "avg"], 0, 0, None),
        (["flop", "flop", "flop"], 0, 3, 0.0),
    ],
)
def test_last3_matches_aurapredictor(
    verdicts: list[str], hits: int, flops: int, ratio: float | None
) -> None:
    block = {"prior": {"films": 9, "hit_rate": 0.4, "recent": [{"verdict": v} for v in verdicts]}}
    r = pf.last3(block)
    assert (r["hits"], r["flops"], r["ratio"], r["films"]) == (hits, flops, ratio, 9)
    assert pf.last3({})["ratio"] is None and pf.last3(None)["films"] is None


def _features() -> dict[str, Any]:
    f: dict[str, Any] = dict.fromkeys(SCHEMA.keys())
    f |= {
        "genres": ["Drama", "Crime"],
        "lead_actor_name": "Lead",
        "supporting_actors": ["A", "B"],
        "director_name": "Dir",
        "music_director_name": "Comp",
        "runtime_min": 132.27,
        "language": "ta",
        "va_rating": 6.4,
    }
    return f


def test_inputs_mapping_and_user_override() -> None:
    inp, src = ap.inputs(_features(), title="T", tmdb={"release_date": "2026-11-20"}, cfg=CFG)
    assert inp["genre"] == "Drama, Crime" and inp["runtime_min"] == 132
    assert inp["language"] == "tamil" and inp["release_date"] == "2026-11-20"
    assert ap.missing(inp) == []
    inp, src = ap.inputs(
        _features(),
        title="T",
        tmdb={},
        cfg=CFG,
        user={"release_date": "2027-01-14", "budget": 40, "director": "X"},
    )
    assert inp["release_date"] == "2027-01-14" and inp["budget"] == 40 and inp["director"] == "X"
    assert src["director"] == "entered"
    body = ap.request_body(inp, CFG)
    assert body["leadActor"] == "Lead" and body["supportingActors"] == ["A", "B"]
    assert body["releaseDate"] == "2027-01-14" and body["runtime"] == 132
    no_genre = {**_features(), "genres": None, "primary_genre": "thriller"}
    assert ap.inputs(no_genre, title="T", tmdb={}, cfg=CFG)[0]["genre"] == "Thriller"
    assert "release_date" in ap.missing(ap.inputs(_features(), title="T", tmdb={}, cfg=CFG)[0])


@pytest.mark.parametrize(
    "payload",
    [
        {
            "bands": [
                {
                    "rating": 5,
                    "predicted_revenue": 10,
                    "confidence_band_low": 7,
                    "confidence_band_high": 13,
                },
                {"rating": 7, "predicted_revenue": 30},
            ]
        },
        {
            "data": {
                "predictions": [
                    {"rating_range": "6.5-7.5", "revenue": 30},
                    {"rating_range": "4.5-5.5", "revenue": 10},
                ]
            }
        },
        {"by_rating": {"5": {"revenue": 10}, "7": 30}},
        [{"imdb_rating": 7, "prediction": "30"}, {"imdb_rating": 5, "prediction": 10}],
    ],
)
def test_parse_bands_shapes(payload: Any) -> None:
    bands = ap.parse_bands(payload, CFG)
    assert [b["revenue"] for b in bands] == [10.0, 30.0]  # sorted by rating
    i, why = ap.choose_band(bands, 6.8, CFG.rating_scale)
    assert i == 1 and "6.8" in why


def test_parse_single_and_choose_band() -> None:
    one = ap.parse_bands({"predicted_revenue": 99, "performance_tier": "hit"}, CFG)
    assert len(one) == 1 and one[0]["tier"] == "hit" and one[0]["rating"] is None
    assert ap.choose_band(one, 5.0)[0] == 0
    bands = ap.parse_bands(
        {"bands": [{"rating": [5, 6], "revenue": 1}, {"rating": [6, 7], "revenue": 2}]}, CFG
    )
    i, why = ap.choose_band(bands, 6.4)
    assert i == 1 and "falls in the 6\u20137 band" in why
    i, why = ap.choose_band(bands, 9.0)
    assert i == 1 and "closest" in why
    assert ap.choose_band(bands, None)[0] is None
    assert ap.choose_band([], 5)[0] is None


def _transport(handler: Any) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def test_predict_ok_error_and_unavailable() -> None:
    inp, _ = ap.inputs(_features(), title="T", tmdb={"release_date": "2026-11-20"}, cfg=CFG)
    seen: list[dict[str, Any]] = []

    def ok(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        assert req.url.path == CFG.path
        return httpx.Response(
            200,
            json={"bands": [{"rating": r, "predicted_revenue": r * 10} for r in (4, 5, 6, 7, 8)]},
        )

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(ok))
    assert out["status"] == "ok" and out["bands"][out["chosen"]]["revenue"] == 60.0
    assert seen[0]["leadActor"] == "Lead" and "budget" not in seen[0]

    def boom(req: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "unknown actor"})

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(boom))
    assert (
        out["status"] == "error" and "422" in out["message"] and "unknown actor" in out["message"]
    )

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(down))
    assert out["status"] == "unavailable" and "not reachable" in out["message"]

    def junk(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hello": "world"})

    out = ap.predict(inp, rating=6.4, cfg=CFG, url="http://ap", transport=_transport(junk))
    assert out["status"] == "error" and out["bands"] == []
    assert ap.health(CFG, "http://ap", _transport(down))["reachable"] is False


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
