"""Timeline API (P04): series downsampling on the power-of-two ladder, segments, caching headers."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Movie, Scene, Shot, StageRun, Utterance
from amm.services import series as sersvc
from amm.services.segments import parse_vtt, pick_subtitle_track


# --------------------------------------------------------------------------------------------
# Pure functions
# --------------------------------------------------------------------------------------------
def test_ladder_level() -> None:
    assert sersvc.ladder_level(100, 1000, 1.0) == 0  # fewer samples than buckets
    assert sersvc.ladder_level(1000, 1000, 1.0) == 0
    assert sersvc.ladder_level(1001, 1000, 1.0) == 1
    assert sersvc.ladder_level(4000, 1000, 1.0) == 2
    assert sersvc.ladder_level(4001, 1000, 1.0) == 3
    # float noise from tile arithmetic must not bump the level
    dt = 1 / 24
    span = (7 + 1) * 1024 * dt * 8 - 7 * 1024 * dt * 8
    assert sersvc.ladder_level(span, 1024, dt) == 3
    assert sersvc.ladder_level(10, 0, 1.0) == 0 and sersvc.ladder_level(10, 5, 0) == 0


def _brute(t: np.ndarray, v: np.ndarray, t0: float, t1: float, bucket: float) -> dict[int, Any]:
    out: dict[int, list[float]] = {}
    for ti, vi in zip(t, v, strict=True):
        if t0 <= ti < t1:
            out.setdefault(int(np.floor(ti / bucket + 1e-9)), []).append(vi)
    return out


def test_downsample_matches_brute_force_with_nans() -> None:
    rng = np.random.default_rng(7)
    t = np.arange(0, 600, 0.25)  # 4 Hz for 10 minutes
    v = rng.normal(size=t.size)
    v[rng.random(t.size) < 0.1] = np.nan
    v[400:420] = np.nan  # a whole bucket of NaN at some levels
    data = sersvc.SeriesData(t=t, columns={"value": v, "neg": -v})
    ds = sersvc.downsample(data, 13.3, 401.7, 200, 0.25)
    assert ds.level == sersvc.ladder_level(401.7 - 13.3, 200, 0.25)
    assert ds.bucket_s == pytest.approx(0.25 * 2**ds.level)
    ref = _brute(t, v, 13.3, 401.7, ds.bucket_s)
    assert len(ds.t) == len(ref) <= 200 + 1
    for i, (bt, n) in enumerate(zip(ds.t, ds.count, strict=True)):
        key = round(bt / ds.bucket_s)
        vals = np.array(ref[key])
        assert n == vals.size
        ok = vals[np.isfinite(vals)]
        got = {s: ds.values["value"][s][i] for s in ("min", "max", "mean")}
        if ok.size == 0:
            assert got == {"min": None, "max": None, "mean": None}
        else:
            assert got["min"] == pytest.approx(ok.min(), abs=1e-6)
            assert got["max"] == pytest.approx(ok.max(), abs=1e-6)
            assert got["mean"] == pytest.approx(ok.mean(), abs=1e-6)
            assert ds.values["neg"]["max"][i] == pytest.approx(-ok.min(), abs=1e-6)


def test_downsample_buckets_are_aligned_across_pans() -> None:
    t = np.arange(0, 3600, 1.0)
    data = sersvc.SeriesData(t=t, columns={"value": np.sin(t / 50)})
    a = sersvc.downsample(data, 100, 1100, 250, 1.0)
    b = sersvc.downsample(data, 260, 1260, 250, 1.0)  # same span, panned
    assert a.bucket_s == b.bucket_s == 4.0
    common = sorted(set(a.t) & set(b.t))
    assert len(common) > 150
    for x in common:
        ia, ib = a.t.index(x), b.t.index(x)
        if a.count[ia] == b.count[ib] == 4:  # edge buckets may be partial
            assert a.values["value"]["mean"][ia] == b.values["value"]["mean"][ib]
    # every bucket start is a multiple of bucket_s
    assert all(abs(x / 4.0 - round(x / 4.0)) < 1e-9 for x in a.t)


def test_downsample_native_level_and_empty_window() -> None:
    t = np.arange(0, 10, 0.5)
    data = sersvc.SeriesData(t=t, columns={"value": t * 2})
    ds = sersvc.downsample(data, 2, 4, 1000, 0.5)
    assert ds.level == 0 and ds.t == [2.0, 2.5, 3.0, 3.5]
    assert ds.values["value"]["min"] == ds.values["value"]["max"] == [4.0, 5.0, 6.0, 7.0]
    empty = sersvc.downsample(data, 50, 60, 100, 0.5)
    assert empty.t == [] and empty.values["value"]["mean"] == []


def test_read_series_validates_and_sorts(tmp_path: Path) -> None:
    p = tmp_path / "s.parquet"
    pq.write_table(pa.table({"t": [2.0, 0.0, 1.0], "v": [20, 0, 10], "name": ["a", "b", "c"]}), p)
    d = sersvc.read_series(p)
    assert d.t.tolist() == [0.0, 1.0, 2.0] and d.columns["v"].tolist() == [0.0, 10.0, 20.0]
    assert "name" not in d.columns  # non-numeric columns are ignored
    bad = tmp_path / "bad.parquet"
    pq.write_table(pa.table({"time": [0.0], "v": [1.0]}), bad)
    with pytest.raises(sersvc.SeriesFormatError, match="time column"):
        sersvc.read_series(bad)


def test_parse_vtt() -> None:
    text = (
        "﻿WEBVTT\n\nNOTE a comment\n--> not a cue\n\nSTYLE\n::cue { color: red }\n\n"
        "1\n00:00:01.500 --> 00:00:03.000 align:start\n<i>Hello</i> &amp; welcome\n\n"
        "00:04.000 --> 00:05.25\n<c.yellow>Two</c>\nlines\n\n"
        "1:00:00.000 --> 1:00:02.000\nAn hour in\n\n"
        "00:00:09.000 --> 00:00:08.000\nbackwards (dropped)\n\n"
        "00:00:10.000 --> 00:00:11.000\n\n"
    )
    assert parse_vtt(text) == [
        (1.5, 3.0, "Hello & welcome"),
        (4.0, 5.25, "Two\nlines"),
        (3600.0, 3602.0, "An hour in"),
    ]


def test_pick_subtitle_track() -> None:
    subs: list[dict[str, Any]] = [
        {"kind": "bitmap", "default": True},
        {"kind": "text", "vtt": "a.vtt"},
        {"kind": "text", "vtt": "b.vtt", "default": True},
    ]
    assert pick_subtitle_track(subs, None) == 2
    assert pick_subtitle_track(subs, 1) == 1
    assert pick_subtitle_track(subs, 0) is None  # bitmap: no cues
    assert pick_subtitle_track(subs[:2], None) == 1
    assert pick_subtitle_track([], None) is None


# --------------------------------------------------------------------------------------------
# API (needs Postgres)
# --------------------------------------------------------------------------------------------
@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    sersvc.clear_cache()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def movie_id(sf: sessionmaker[Session], pipe_settings: Settings) -> int:
    with sf() as s:
        m = Movie(title="Timeline Test", source_path="/nonexistent/x.mkv", duration_s=3600.0)
        s.add(m)
        s.flush()
        mid = m.id
        base = movie_dir(pipe_settings.amm_data_dir, mid)
        t = np.arange(0, 3600, 0.5)  # 2 Hz
        sersvc.write_series(s, base, mid, "audio.loudness", t, {"value": np.sin(t / 30)}, 2.0, "1")
        fam = {f: np.clip(np.cos(t / (40 + i * 7)), 0, None) for i, f in enumerate(["joy", "fear"])}
        sersvc.write_series(s, base, mid, "emotion.audience", t, fam, 2.0, "1")
        sersvc.write_series(s, base, mid, "emotion.expressed", t[::2], {"joy": t[::2] * 0}, 1.0)
        s.commit()
    return mid


@pytest.mark.db
def test_series_catalog(client: TestClient, movie_id: int) -> None:
    res = client.get(f"/api/movies/{movie_id}/series/catalog")
    assert res.status_code == 200
    items = {i["key"]: i for i in res.json()["items"]}
    assert set(items) == {"audio.loudness", "emotion.audience", "emotion.expressed"}
    a = items["emotion.audience"]
    assert a["resolution_hz"] == 2.0 and a["columns"] == ["joy", "fear"]
    assert a["summary"]["n"] == 7200 and a["summary"]["t_end"] == pytest.approx(3599.5)
    assert client.get("/api/movies/999999/series/catalog").status_code == 404


@pytest.mark.db
def test_series_window_levels_prefix_and_missing(client: TestClient, movie_id: int) -> None:
    url = f"/api/movies/{movie_id}/series"
    full = client.get(url, params={"keys": "audio.loudness", "resolution": 1000}).json()
    s = full["series"][0]
    # 3600 s at 2 Hz = 7200 samples → level 3 (bucket 4 s) gives 900 ≤ 1000 buckets
    assert s["level"] == 3 and s["bucket_s"] == 4.0 and len(s["t"]) == 900
    assert full["from_s"] == 0 and full["to_s"] == 3600 and full["missing"] == []
    assert set(s["values"]["value"]) == {"min", "max", "mean"}
    assert all(c == 8 for c in s["count"])

    # 2 s window: native resolution (level 0), raw samples
    zoom = client.get(url, params={"keys": "audio.loudness", "from": 100, "to": 102}).json()
    z = zoom["series"][0]
    assert z["level"] == 0 and z["t"] == [100.0, 100.5, 101.0, 101.5]
    assert z["values"]["value"]["min"] == z["values"]["value"]["max"]

    fam = client.get(url, params={"keys": "emotion.*,nope", "resolution": 100}).json()
    assert [x["key"] for x in fam["series"]] == ["emotion.audience", "emotion.expressed"]
    assert fam["missing"] == ["nope"]
    assert fam["series"][1]["resolution_hz"] == 1.0

    cols = client.get(url, params={"keys": "emotion.audience", "columns": "fear"}).json()
    assert list(cols["series"][0]["values"]) == ["fear"] and cols["series"][0]["columns"] == [
        "fear"
    ]

    bad_params: list[dict[str, str | int]] = [
        {"keys": "audio.loudness", "from": 10, "to": 5},
        {"keys": "audio.loudness", "from": -1},
        {"keys": ""},
        {"keys": "audio.loudness", "resolution": 0},
    ]
    for params in bad_params:
        assert client.get(url, params=params).status_code == 422, params


@pytest.mark.db
def test_series_caching_headers(client: TestClient, movie_id: int, sf: sessionmaker[Session],
                                pipe_settings: Settings) -> None:  # fmt: skip
    url = f"/api/movies/{movie_id}/series"
    params: dict[str, str | int] = {"keys": "emotion.audience", "resolution": 4000}
    first = client.get(url, params=params, headers={"Accept-Encoding": "gzip"})
    assert first.status_code == 200
    assert first.headers["cache-control"] == "private, no-cache"
    assert first.headers["content-encoding"] == "gzip"  # httpx decodes it transparently
    etag = first.headers["etag"]
    again = client.get(url, params=params, headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    # a different window → a different tag
    other = client.get(url, params={**params, "from": 10})
    assert other.headers["etag"] != etag
    # rewriting the series (a rerun) invalidates the tag
    with sf() as s:
        t = np.arange(0, 3600, 0.5)
        sersvc.write_series(s, movie_dir(pipe_settings.amm_data_dir, movie_id), movie_id,
                            "emotion.audience", t, {"joy": t * 0 + 1}, 2.0, "2")  # fmt: skip
        s.commit()
    fresh = client.get(url, params=params, headers={"If-None-Match": etag})
    assert fresh.status_code == 200 and fresh.json()["series"][0]["columns"] == ["joy"]


@pytest.fixture
def seeded(sf: sessionmaker[Session], pipe_settings: Settings) -> int:
    with sf() as s:
        m = Movie(title="Segments Test", source_path="/nonexistent/y.mkv", duration_s=120.0)
        s.add(m)
        s.flush()
        mid = m.id
        for i in range(12):
            s.add(Shot(movie_id=mid, idx=i, start_s=i * 10.0, end_s=(i + 1) * 10.0,
                       shot_type="wide" if i % 2 else "close"))  # fmt: skip
        s.add(Scene(movie_id=mid, idx=0, start_s=0, end_s=60,
                    scene_types=[{"type": "hero_intro", "confidence": 0.9},
                                 {"type": "action", "confidence": 0.4}]))  # fmt: skip
        s.add(Scene(movie_id=mid, idx=1, start_s=60, end_s=120))
        s.add(Utterance(movie_id=mid, start_s=5, end_s=7, speaker_cluster="S1",
                        text_original="నమస్తే", text_en="Hello", language="te"))  # fmt: skip
        base = movie_dir(pipe_settings.amm_data_dir, mid)
        (base / "subtitles").mkdir(parents=True)
        (base / "subtitles" / "00_eng.vtt").write_text(
            "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nFirst\n\n"
            "00:01:00.000 --> 00:01:02.000\nSecond\n"
        )
        (base / "subtitles" / "01_hin.vtt").write_text(
            "WEBVTT\n\n00:00:03.000 --> 00:00:04.000\nPehla\n"
        )
        s.add(
            StageRun(
                movie_id=mid, stage="ingest", stage_version="1", config_hash="x", status="done",
                finished_at=datetime.now(UTC),
                outputs={
                    "chapters": [{"start_s": 0, "end_s": 60, "title": "Opening"},
                                 {"start_s": 60, "end_s": 120, "title": None}],
                    "subtitles": [
                        {"language": "eng", "kind": "text", "vtt": "subtitles/00_eng.vtt"},
                        {"language": "hin", "kind": "text", "vtt": "subtitles/01_hin.vtt",
                         "default": True},
                        {"language": "ara", "kind": "bitmap"},
                    ],
                },
            )
        )  # fmt: skip
        s.commit()
    return mid


@pytest.mark.db
def test_segments_kinds_and_window(client: TestClient, seeded: int) -> None:
    url = f"/api/movies/{seeded}/segments"
    res = client.get(url, params={"kinds": "shot,scene,utterance,song,chapter,subtitle"})
    assert res.status_code == 200, res.text
    k = res.json()["kinds"]
    assert k["shot"]["count"] == 12 and k["shot"]["items"][0] == {
        "id": "shot:0", "kind": "shot", "start_s": 0.0, "end_s": 10.0, "label": "Shot 1",
        "group": None, "data": {"idx": 0, "shot_type": "close", "camera_motion": None,
                                "motion_energy": None, "brightness": None, "saturation": None,
                                "transition_in": None, "confidence": None, "keyframes": [],
                                "visual": None},
    }  # fmt: skip
    assert [s["label"] for s in k["scene"]["items"]] == ["Hero intro", "Scene 2"]  # taxonomy label
    u = k["utterance"]["items"][0]
    assert u["label"] == "Hello" and u["group"] == "S1" and u["data"]["text_original"] == "నమస్తే"
    assert k["song"] == {"count": 0, "truncated": False, "items": [], "meta": {}}
    assert [c["label"] for c in k["chapter"]["items"]] == ["Opening", "Chapter 2"]
    # default subtitle track = the default text one (hin); the bitmap track is not listed
    sub = k["subtitle"]
    assert sub["meta"]["track"] == 1 and sub["meta"]["language"] == "hin"
    assert [t["index"] for t in sub["meta"]["tracks"]] == [0, 1]
    assert [s["label"] for s in sub["items"]] == ["Pehla"]

    eng = client.get(url, params={"kinds": "subtitle", "subtitle_track": 0}).json()
    assert [s["label"] for s in eng["kinds"]["subtitle"]["items"]] == ["First", "Second"]
    none = client.get(url, params={"kinds": "subtitle", "subtitle_track": 2}).json()
    assert (
        none["kinds"]["subtitle"]["items"] == []
        and none["kinds"]["subtitle"]["meta"]["track"] is None
    )

    # window: overlap semantics (end > from and start < to)
    win = client.get(url, params={"kinds": "shot,chapter", "from": 25, "to": 61}).json()["kinds"]
    assert [s["id"] for s in win["shot"]["items"]] == [f"shot:{i}" for i in range(2, 7)]
    assert [c["label"] for c in win["chapter"]["items"]] == ["Opening", "Chapter 2"]

    lim = client.get(url, params={"kinds": "shot", "limit": 5}).json()["kinds"]["shot"]
    assert lim["count"] == 5 and lim["truncated"] is True


@pytest.mark.db
def test_segments_errors_and_etag(client: TestClient, seeded: int) -> None:
    url = f"/api/movies/{seeded}/segments"
    bad = client.get(url, params={"kinds": "shot,bogus"})
    assert bad.status_code == 422 and "bogus" in bad.json()["detail"]
    assert client.get(url, params={"kinds": "shot", "from": 5, "to": 5}).status_code == 422
    assert client.get("/api/movies/999999/segments", params={"kinds": "shot"}).status_code == 404
    first = client.get(url, params={"kinds": "shot"})
    tag = first.headers["etag"]
    assert first.headers["cache-control"] == "private, no-cache"
    assert (
        client.get(url, params={"kinds": "shot"}, headers={"If-None-Match": tag}).status_code == 304
    )
    assert (
        client.get(url, params={"kinds": "scene"}, headers={"If-None-Match": tag}).status_code
        == 200
    )


def test_write_series_rejects_bad_input(tmp_path: Path) -> None:
    t = np.array([0.0, 1.0])

    class _NoSession:  # never reached: validation fails first
        def execute(self, *_: Any) -> None:
            raise AssertionError

    for cols, msg in (
        ({"t": t}, "reserved"),
        ({"v": np.array([1.0])}, "same length"),
    ):
        with pytest.raises(sersvc.SeriesFormatError, match=msg):
            sersvc.write_series(_NoSession(), tmp_path, 1, "k", t, cols, 1.0)  # type: ignore[arg-type]
    with pytest.raises(sersvc.SeriesFormatError, match="ascending"):
        sersvc.write_series(_NoSession(), tmp_path, 1, "k", t[::-1], {"v": t}, 1.0)  # type: ignore[arg-type]
    assert sersvc.series_relpath("emotion/aud ience") == "series/emotion_aud_ience.parquet"
