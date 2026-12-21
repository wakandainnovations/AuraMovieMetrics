"""P18 units: transliteration folding, lexicon sentiment, the post linker on fixture posts (songs,
lyrics, YouTube timestamps, dialogue, names, scene descriptions, feedback summaries), reception,
rank comparison and the weight tuner. Pure: no DB, no models, no LLM."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from amm.services import social_compare as sc
from amm.services import social_link as sl
from amm.services import social_reception as sr
from amm.services import social_text as st
from amm.services import tuning as tu
from amm.services.social_segments import build_segments
from amm.services.social_source import RawFeedback, RawPost, RawVideo
from amm.taxonomy.social import load_social

TAX = load_social()
T = datetime(2026, 11, 21, 10)


def fold(s: str) -> str:
    return st.fold_key(s, TAX.fold)


# --------------------------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------------------------
def test_fold_spellings_and_scripts_agree() -> None:
    assert fold("Sathyavan Savithiri") == fold("Satyavan Savitri") == fold("சத்தியவான் சாவித்திரி")
    assert fold("Mysskin") == fold("Myshkin")
    assert fold("Sakkarai Penne") == fold("Sakarai Pennae")
    # Tamil script does not mark voicing: an English title's d/g/b meet the lyric's t/k/p
    assert fold("Koodinge") == fold("கூடிங்கே") == fold("kūṭiṅkē")
    assert fold("Koodinge") != fold("Maayavi")


def _pol(text: str) -> float:
    r = st.lexicon_sentiment(text, TAX.sentiment)
    assert r is not None
    return r.polarity


def test_lexicon_sentiment_and_timestamps() -> None:
    assert _pol("not bad at all") > 0
    assert _pol("second half drags, boring") < 0
    assert _pol("mass bgm vera level") > 0
    ts = st.timestamps("2:35 goosebumps and 1:02:10 too", TAX.link.timestamp.pattern, 7200)
    assert 155.0 in ts and 3730.0 in ts


# --------------------------------------------------------------------------------------------
# The film and its posts
# --------------------------------------------------------------------------------------------
def film() -> sl.Film:
    songs = [
        sl.SongT(
            1,
            0,
            900,
            1140,
            "Sakkarai Penne",
            [],
            "sakkarai penne en kannae",
            [
                sl.LyricLine(0, "சக்கரை பெண்ணே", "sakkarai penne en kannae", "sugar girl, my dear"),
                sl.LyricLine(155, "நிலவே வா", "nilave vaa nilave vaa", "come, moon"),
            ],
        ),
        sl.SongT(
            2, 1, 3000, 3200, None, [], None, [sl.LyricLine(0, "மாயாவி", "maayavi maayavi nee")]
        ),
    ]
    scenes = [
        sl.SceneT(
            10, 0, 0, 600, "Savithri and her family at a temple festival", ["family"], "temple"
        ),
        sl.SceneT(
            11,
            1,
            600,
            900,
            "Savithri argues with the prosecutor in the courtroom",
            ["courtroom", "confrontation"],
            "court",
        ),
        sl.SceneT(
            12,
            2,
            1500,
            1800,
            "A flashback of young Savithri",
            ["flashback"],
            None,
            ["black and white, monochrome"],
        ),
        sl.SceneT(13, 3, 4000, 4500, "The final confrontation in the rain", ["climax", "fight"]),
    ]
    chars = [
        sl.CharT(1, "Savithri", "Keerthy Suresh", "heroine", 1),
        sl.CharT(2, "Inspector Kali", "Mysskin", "villain", 2),
    ]
    lines = [
        sl.LineT(77, 700, 11, ["நீதி தூங்காது", "neethi thoongaathu", "justice never sleeps"], 0.9)
    ]
    segs = build_segments(scenes, songs, {}, 2400, 4600, TAX)
    return sl.Film(
        "Sathyavan Savithiri",
        date(2026, 11, 20),
        songs,
        scenes,
        chars,
        lines,
        segs,
        ["Sathyavan Savithiri"],
    )


def raw(
    i: int, text: str, label: str | None = None, score: int | None = None, **kw: Any
) -> RawPost:
    return RawPost(
        "x_posts_all",
        str(i),
        "x",
        "post",
        T,
        text,
        label=label,
        label_score=score,
        mention_id=i,
        **kw,
    )


RAWS = [
    raw(1, "Sakkarai Penne song is on loop, what a melody", "POSITIVE", 90),
    raw(2, '"nilave vaa nilave vaa" stuck in my head all day', "POSITIVE", 85),
    raw(3, "Myshkin as the villain was chilling. Brilliant performance", "POSITIVE", 92),
    raw(4, "Neethi thoongaathu dialogue gave goosebumps", "POSITIVE", 88),
    raw(5, "The courtroom argument scenes were gripping", "POSITIVE", 80),
    raw(6, "First half good but second half drags badly", "NEGATIVE", 30),
    raw(7, "the black and white flashback was beautiful", "POSITIVE", 86),
    raw(8, "Keerthy Suresh carried the film", "POSITIVE", 90),
    raw(9, "Sathyavan Savithiri promo out now", None, None, promo=True),
    RawPost(
        "youtube_comments_all",
        "c1",
        "youtube",
        "comment",
        T,
        "2:35 goosebumps",
        video_id="v1",
        video_title="Sakkarai Penne Lyrical Video",
    ),
    RawPost(
        "youtube_comments_all",
        "c2",
        "youtube",
        "comment",
        T,
        "Maayavi maayavi nee on repeat",
        video_id="v2",
        video_title="Maayavi Audio | Sathyavan Savithiri",
    ),
]
VIDEOS = [
    RawVideo(
        "1",
        "v1",
        "Sakkarai Penne Lyrical Video | Sathyavan Savithiri",
        "Sony",
        T,
        None,
        {"views": 1000, "likes": 50},
    ),
    RawVideo("2", "v2", "Maayavi Audio | Sathyavan Savithiri", "Sony", T, None, {"views": 300}),
    RawVideo("3", "v3", "Sathyavan Savithiri Official Trailer", "Sony", T, None, {"views": 5000}),
]
FEEDBACK = [
    RawFeedback(
        1, "liked", "villain_performance", "Mysskin", "Mysskin's villain role", 12, 10, 4.0, [3], T
    ),
    RawFeedback(2, "disliked", "second_half", None, "the second half drags", 6, 6, 2.0, [6], T),
    RawFeedback(
        3,
        "liked",
        "scene",
        "courtroom scenes",
        "The courtroom face-offs are powerful",
        8,
        7,
        3.0,
        [],
        T,
    ),
    RawFeedback(
        4,
        "liked",
        "song",
        "Sakkarai Penne",
        "The song Sakkarai Penne was well-received",
        5,
        5,
        2.0,
        [],
        T,
    ),
]


def linked(**kw: Any) -> tuple[sl.Film, dict[str, sl.Post], list[sl.Link], list[sl.Ambiguity]]:
    f = film()
    posts = sl.prepare_posts(RAWS, TAX) + sl.video_posts(VIDEOS, TAX)
    posts += sl.feedback_posts(FEEDBACK, TAX, {"liked": 0.8, "disliked": -0.6}, {1: 1, 2: 1})
    vmap = sl.match_videos(VIDEOS, f, TAX)
    links, amb, _ = sl.link_posts(
        posts,
        f,
        TAX,
        video_map=vmap,
        embedder=sl.TfidfEmbedder(TAX),
        mention_feedback={3: ["film_audience_feedback:1"], 6: ["film_audience_feedback:2"]},
    )
    return f, {p.key: p for p in posts}, links, amb


def targets(links: list[sl.Link], key: str) -> dict[tuple[str, str], str]:
    return {(lk.target_type, lk.target_key): lk.method for lk in links if lk.post_key == key}


def test_videos_match_songs_by_title_and_by_lyrics() -> None:
    vmap = sl.match_videos(VIDEOS, film(), TAX)
    assert vmap["v1"]["kind"] == "song" and vmap["v1"]["song_id"] == 1
    assert vmap["v2"]["song_id"] == 2 and "lyrics" in vmap["v2"]["basis"]  # untitled song
    assert vmap["v3"]["kind"] == "trailer"


def test_linker_methods() -> None:
    _, posts, links, amb = linked()
    assert all(0 < lk.confidence <= 1 for lk in links)
    assert targets(links, "x_posts_all:1")[("song", "1")] == "song_title"
    assert targets(links, "x_posts_all:2")[("song", "1")] == "lyric_quote"
    assert targets(links, "x_posts_all:3")[("character", "2")] == "name"  # Myshkin = Mysskin
    assert targets(links, "x_posts_all:4")[("utterance", "77")] == "dialogue_quote"
    assert targets(links, "x_posts_all:5")[("scene", "11")] == "description"
    assert targets(links, "x_posts_all:7")[("scene", "12")] == "description"  # the B&W cue
    assert targets(links, "x_posts_all:8")[("character", "1")] == "name"
    yt = [
        lk for lk in links if lk.post_key == "youtube_comments_all:c1" and lk.target_type == "song"
    ]
    ev = yt[0].evidence
    assert ev.get("video_t") == 155.0 and ev.get("line") == "nilave vaa nilave vaa"
    assert "yt_timestamp" in ev["also"] or yt[0].method == "yt_timestamp"
    assert targets(links, "youtube_comments_all:c2")[("song", "2")]
    # the film's own title is not its heroine's name
    assert ("character", "1") not in targets(links, "x_posts_all:9")
    assert ("character", "1") not in targets(links, "youtube_videos:3")
    # clause sentiment: the post's two halves get opposite polarities
    six = {(lk.target_type, lk.target_key): lk for lk in links if lk.post_key == "x_posts_all:6"}
    assert ("segment", "second_half") in six and ("segment", "first_half") in six
    first = six[("segment", "first_half")].sentiment or {}
    assert first.get("polarity", 0) > 0
    # feedback summaries and their sample posts
    assert targets(links, "film_audience_feedback:1")[("character", "2")] == "feedback"
    assert targets(links, "film_audience_feedback:3")[("scene", "11")] == "feedback"
    assert targets(links, "film_audience_feedback:4")[("song", "1")] == "feedback"
    assert targets(links, "x_posts_all:6")[("segment", "second_half")]
    # every post links to the film
    assert {lk.post_key for lk in links if lk.target_type == "movie"} >= set(posts) - {
        k for k, p in posts.items() if p.kind == "feedback"
    }
    assert any(a.kind == "scene" for a in amb)  # weak description links go to the LLM


def test_promo_and_engagement_weights() -> None:
    posts = {p.key: p for p in sl.prepare_posts(RAWS, TAX)}
    assert posts["x_posts_all:9"].weight < posts["x_posts_all:1"].weight
    lo = sl.engagement_weight({"likes": 0}, TAX, 8.0)
    hi = sl.engagement_weight({"likes": 5000, "shares": 900}, TAX, 8.0)
    assert lo == pytest.approx(1.0) and 1.0 < hi <= 8.0


def test_resolve_ambiguous_with_an_injected_llm() -> None:
    f, posts, _links, amb = linked()
    seen: list[list[dict[str, Any]]] = []

    def ask(title: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen.append(items)
        out = []
        for it in items:
            pick = next((c["id"] for c in it["candidates"] if "courtroom" in c["what"]), None)
            out.append(
                {
                    "post": it["post"],
                    "choice": pick,
                    "confidence": 0.9 if pick else 0.2,
                    "reason": "courtroom" if pick else "not about a scene",
                }
            )
        return out

    add, drop, stats = sl.resolve_ambiguous(amb, posts, f, TAX, ask)
    assert seen and stats["asked"] == len(amb) and stats["decided"] >= 1
    assert all(a.method == "llm" and a.target_key == "11" for a in add)
    assert {(d.post_key, d.target_key) for d in drop} >= {(a.post_key, a.target_key) for a in add}
    assert sl.resolve_ambiguous(amb, posts, f, TAX, None)[2]["skipped"] == len(amb)


# --------------------------------------------------------------------------------------------
# Reception and comparison
# --------------------------------------------------------------------------------------------
def test_reception_per_target() -> None:
    f, posts, links, _ = linked()
    rec = sr.aggregate(links, posts, TAX, f.release_date, {})
    film_r, song = rec["movie:film"], rec["song:1"]
    assert film_r["volume"]["posts"] >= 10 and film_r["sentiment"]["readme_score"] is not None
    s = film_r["sentiment"]
    # the README formula: % positive x mean positive score / 100
    assert s["readme_score"] == pytest.approx(
        s["pct_positive"] * s["mean_positive_score"] / 100, abs=0.2
    )
    assert song["sentiment"]["approval_raw"] > 60 and song["volume"]["buzz"] > 0
    assert rec["segment:second_half"]["sentiment"]["approval_raw"] < 50
    assert film_r["time"]["phases"] and film_r["platforms"]["x"]
    samples = sr.samples(links, posts, ("song", "1"), 3)
    assert samples and samples[0]["link"]["method"]


def test_rank_stats_and_misses() -> None:
    s = sc.rank_stats([1, 2, 3, 4, 5, 6], [10, 20, 30, 40, 50, 60])
    assert s["spearman"] == 1.0 and s["kendall"] == 1.0 and s["n"] == 6
    s = sc.rank_stats([1, 2, 3, 4, 5, 6], [60, 50, 40, 30, 20, 10])
    assert s["spearman"] == -1.0
    cal = sc.calibration([10, 20, 30, 40, 50, 60], [15, 25, 35, 45, 55, 65], 3)
    assert cal["slope"] == pytest.approx(1.0) and cal["mae"] == pytest.approx(5.0)

    pred = {("scene", str(i)): float(i * 10) for i in range(8)}
    rec = {
        f"scene:{i}": {
            "type": "scene",
            "key": str(i),
            "volume": {"posts": 5, "labelled_n": 5, "buzz": 0.1},
            "sentiment": {"approval": float(i * 10 if i != 7 else 5)},
        }
        for i in range(8)
    }
    tg = {
        ("scene", str(i)): sc.TargetInfo("scene", str(i), i, f"S{i + 1}", i * 60.0, i * 60 + 60, i)
        for i in range(8)
    }
    res = sc.compare_level("scene", "approval", "approval", pred, rec, tg, TAX)
    assert res["stats"]["n"] == 8 and 0 < res["stats"]["spearman"] < 1
    assert res["misses"][0]["key"] == "7" and res["misses"][0]["start_s"] == 420.0


# --------------------------------------------------------------------------------------------
# The tuner
# --------------------------------------------------------------------------------------------
def _samples(n: int, seed: int = 0) -> list[tu.Sample]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        a, b, c = rng.random(3)
        out.append(
            tu.Sample(
                f"1:scene:{i}",
                {"induced_intensity": a, "engagement_p90": b, "reaction_peak": c},
                {"approval": a + 0.1 * rng.random()},
            )
        )
    return out


BASE = {"induced_intensity": 0.4, "engagement_p90": 0.35, "reaction_peak": 0.25}


def test_tuner_moves_weight_towards_the_informative_feature() -> None:
    kw: dict[str, Any] = {"target_weights": {"approval": 1.0}, "l2": 0.05, "max_ratio": 4.0}
    w = tu.fit_weights(_samples(30), BASE, tu.weighted_mean_model, **kw)
    assert w["induced_intensity"] > BASE["induced_intensity"]
    assert sum(w.values()) == pytest.approx(sum(BASE.values()), abs=1e-2)
    assert max(w[k] / BASE[k] for k in w) <= 4.0 + 1e-6
    rep = tu.propose(
        "scene_emotion",
        _samples(30),
        BASE,
        tu.weighted_mean_model,
        accept_gain=0.02,
        min_samples=6,
        **kw,
    )
    assert rep["status"] == "improves" and rep["gain_loo"] >= 0.02
    assert rep["after"]["mean_rho_loo"] > rep["before"]["mean_rho"]
    few = tu.propose(
        "scene_emotion",
        _samples(3),
        BASE,
        tu.weighted_mean_model,
        accept_gain=0.02,
        min_samples=6,
        **kw,
    )
    assert few["status"] == "insufficient" and few["weights"] == BASE


def test_active_overlay_round_trip(tmp_path: Path) -> None:
    assert tu.active_weights("scene_emotion", tmp_path) is None
    assert tu.active_hash("scene_emotion", tmp_path) == "baseline"
    tu.write_active("scene_emotion", "v1", {"induced_intensity": 0.6}, tmp_path)
    assert tu.active_weights("scene_emotion", tmp_path) == {"induced_intensity": 0.6}
    assert tu.active_version("scene_emotion", tmp_path) == "v1"
    h = tu.active_hash("scene_emotion", tmp_path)
    assert h != "baseline"
    tu.write_active("scene_emotion", None, None, tmp_path)
    assert tu.active_hash("scene_emotion", tmp_path) == "baseline"


def test_description_skips_end_credit_cards_and_empty_scenes() -> None:
    """A short B&W end-credit card (and a zero-length tail scene) would out-score the real B&W
    sequence on TF-IDF; neither is something viewers describe."""
    from dataclasses import replace

    f = film()
    card = sl.SceneT(
        14, 4, 4500, 4530, None, [], None, ["black and white, monochrome"], region="end_credits"
    )
    tail = sl.SceneT(15, 5, 4530, 4530, None, [], None, ["black and white, monochrome"])
    f = replace(f, scenes=[*f.scenes, card, tail])
    posts = sl.prepare_posts([raw(7, "the black and white flashback was beautiful")], TAX)
    out = sl._description_links(posts, f, TAX, sl.TfidfEmbedder(TAX))
    keys = {lk.target_key for lk in out.get(posts[0].key, [])}
    assert "12" in keys
    assert not keys & {"14", "15"}


def test_black_and_white_posts_only_match_measured_black_and_white_scenes() -> None:
    """When the picture says which scenes are B&W, a post naming the look links only to them,
    even if a colour scene's summary shares more words (the heroine's name)."""
    from dataclasses import replace

    bw = TAX.link.visual_cues.bw_words
    f = film()
    scenes = [
        replace(s, visual=[bw]) if s.id == 12 else s for s in f.scenes
    ]  # the measured cue, as load_film writes it
    f = replace(f, scenes=scenes)
    posts = sl.prepare_posts(
        [raw(7, "The black & white Savithri sequence with her family at the temple was nice")], TAX
    )
    out = sl._description_links(posts, f, TAX, sl.TfidfEmbedder(TAX))
    links = out.get(posts[0].key, [])
    assert links and {lk.target_key for lk in links} == {"12"}
    assert links[0].evidence["visual_cue"] == "black and white"
