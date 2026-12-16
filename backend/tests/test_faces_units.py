"""P09 pure logic on synthetic data: pose/quality, the tracker, must-not-link clustering with the
variant re-merge, identity scoring and assignment, edit replay with anchors, transcript-mention
naming, characters and lead ranking. No models, no DB."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from amm.ml.faces import QualityParams, face_quality, head_pose, ramp, square_crop
from amm.services import face_identity as fi
from amm.services.characters import (
    CharacterParams,
    LeadParams,
    build_characters,
    people_series,
    rank_leads,
    subtract,
    union,
)
from amm.services.face_clustering import ClusterParams, cluster_tracks, remerge
from amm.services.face_tracking import (
    TrackerParams,
    cooccurring_pairs,
    iou_matrix,
    track_faces,
)
from amm.stages.faces import shot_index

RNG = np.random.default_rng(7)
FRONTAL = np.array([[38.3, 51.7], [73.5, 51.5], [56.0, 71.7], [41.5, 92.4], [70.7, 92.2]])


def unit(v: np.ndarray) -> np.ndarray:
    return np.asarray(v / np.linalg.norm(v, axis=-1, keepdims=True), dtype=np.float32)


def near(center: np.ndarray, n: int, noise: float = 0.35) -> np.ndarray:
    """n unit vectors around a centre (cosine to it ≈ 1 / sqrt(1 + noise² · 512 / 512))."""
    return unit(center[None, :] + noise * unit(RNG.normal(size=(n, 512))))


# --------------------------------------------------------------------------------------------
# pose + quality
# --------------------------------------------------------------------------------------------
def test_head_pose_frontal_turned_and_rolled() -> None:
    yaw, pitch, roll = head_pose(FRONTAL)
    assert abs(yaw) < 5 and abs(roll) < 2 and abs(pitch) < 15
    turned = FRONTAL.copy()
    turned[2, 0] += 14  # nose towards the right eye
    assert head_pose(turned)[0] > 25
    c, s = np.cos(np.radians(20)), np.sin(np.radians(20))
    rolled = (FRONTAL - FRONTAL.mean(0)) @ np.array([[c, s], [-s, c]]) + FRONTAL.mean(0)
    y2, _, r2 = head_pose(rolled)
    assert abs(r2 - 20) < 1 and abs(y2 - yaw) < 3  # de-rolled before yaw


def test_quality_factors_and_ramp() -> None:
    q = QualityParams()
    good = face_quality(0.9, 120, 200, 0, 0, q)
    assert 0.8 < good <= 1.0
    assert face_quality(0.9, 20, 200, 0, 0, q) < good / 3  # tiny
    assert face_quality(0.9, 120, 5, 0, 0, q) < good / 3  # blurred
    assert face_quality(0.9, 120, 200, 70, 0, q) < good / 3  # profile
    assert ramp(5, 0, 10) == 0.5 and ramp(-1, 0, 10) == 0 and ramp(11, 0, 10) == 1


def test_square_crop_pads_at_the_edge() -> None:
    img = np.full((100, 200, 3), 255, np.uint8)
    crop = square_crop(img, np.array([0, 0, 20, 40]), 1.6, 64)
    assert crop.shape == (64, 64, 3)
    assert crop[0, 0].tolist() == [16, 16, 20]  # outside the frame: a flat dark border…
    assert crop[48, 40].tolist() == [255, 255, 255]  # …the face itself is untouched


def test_shot_index() -> None:
    shots = [{"start_s": 0.0, "end_s": 2.0}, {"start_s": 2.0, "end_s": 5.0}]
    assert shot_index(shots, np.array([0.0, 1.99, 2.0, 4.9, 5.5])).tolist() == [0, 0, 1, 1, -1]


# --------------------------------------------------------------------------------------------
# tracker
# --------------------------------------------------------------------------------------------
def _dets(
    rows: list[dict[str, Any]], embs: list[np.ndarray]
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    cols = {k: np.asarray([r[k] for r in rows]) for k in rows[0]}
    cols.setdefault("quality", np.full(len(rows), 0.8))
    cols.setdefault("height_px", np.full(len(rows), 80.0))
    return cols, np.stack(embs).astype(np.float16) if embs else np.zeros((0, 512), np.float16)


def test_tracker_follows_identity_through_a_crossing_and_ends_at_a_cut() -> None:
    a, b = unit(RNG.normal(size=512)), unit(RNG.normal(size=512))
    rows: list[dict[str, float]] = []
    embs: list[np.ndarray] = []
    fps = 4.0
    for k in range(8):  # two faces cross paths in shot 0 (k < 6), then a cut
        shot = 0 if k < 6 else 1
        xa, xb = 0.1 + 0.1 * k, 0.8 - 0.1 * k
        for x, e in ((xa, a), (xb, b)):
            rows.append(
                {
                    "t": k / fps,
                    "frame": k,
                    "shot": shot,
                    "x0": x,
                    "y0": 0.3,
                    "x1": x + 0.1,
                    "y1": 0.5,
                    "score": 0.9,
                    "emb": len(embs),
                }
            )
            embs.append(e)
    det, emb = _dets(rows, embs)
    shots = [{"start_s": 0.0, "end_s": 1.5}, {"start_s": 1.5, "end_s": 3.0}]
    track_of, tracks = track_faces(det, emb, fps, shots, TrackerParams())
    assert len(tracks) == 4  # two per shot
    first = [t for t in tracks if t.shot == 0]
    for t in first:  # each track keeps one embedding (identity) through the crossing
        ids = {int(det["emb"][r]) % 2 for r in t.rows}
        assert len(ids) == 1 and t.n == 6
        assert t.embedding is not None and t.end_s == pytest.approx(1.5)
    assert (track_of >= 0).all()


def test_tracker_low_score_continues_but_never_starts() -> None:
    e = unit(RNG.normal(size=512))
    rows = [
        {
            "t": 0.0,
            "frame": 0,
            "shot": 0,
            "x0": 0.2,
            "y0": 0.2,
            "x1": 0.3,
            "y1": 0.4,
            "score": 0.9,
            "emb": 0,
        },
        {
            "t": 0.25,
            "frame": 1,
            "shot": 0,
            "x0": 0.21,
            "y0": 0.2,
            "x1": 0.31,
            "y1": 0.4,
            "score": 0.4,
            "emb": 1,
        },
        {
            "t": 0.25,
            "frame": 1,
            "shot": 0,
            "x0": 0.7,
            "y0": 0.2,
            "x1": 0.8,
            "y1": 0.4,
            "score": 0.4,
            "emb": 2,
        },
    ]
    det, emb = _dets(rows, [e, e, unit(RNG.normal(size=512))])
    track_of, tracks = track_faces(det, emb, 4.0, [{"start_s": 0, "end_s": 1}], TrackerParams())
    assert track_of.tolist() == [0, 0, -1] and len(tracks) == 1


def test_iou_and_cooccurrence() -> None:
    a = np.array([[0, 0, 1, 1.0]])
    b = np.array([[0, 0, 1, 1.0], [0.5, 0, 1.5, 1], [2, 2, 3, 3]])
    assert iou_matrix(a, b).round(3).tolist() == [[1.0, 0.333, 0.0]]
    pairs = cooccurring_pairs(np.array([0, 1, 2, 0, -1]), np.array([5, 5, 5, 6, 6]))
    assert pairs == {(0, 1), (0, 2), (1, 2)}


# --------------------------------------------------------------------------------------------
# clustering
# --------------------------------------------------------------------------------------------
def test_clusters_people_and_respects_must_not_link() -> None:
    centers = unit(RNG.normal(size=(3, 512)))
    emb = np.concatenate([near(centers[0], 8), near(centers[1], 6), near(centers[2], 4)])
    n = len(emb)
    q = np.full(n, 0.8)
    dur = np.full(n, 3.0)
    dur[:8] = 10.0  # person 0 has the most screen time → cluster 0
    res = cluster_tracks(emb, np.ones(n, bool), q, dur, set(), ClusterParams())
    assert res.labels[:8].tolist() == [0] * 8
    assert len(set(res.labels[8:14].tolist())) == 1 and len(set(res.labels[14:].tolist())) == 1
    assert len(set(res.labels.tolist())) == 3

    # two tracks of "person 1" share a frame → they cannot end up in one cluster
    res2 = cluster_tracks(emb, np.ones(n, bool), q, dur, {(8, 9)}, ClusterParams())
    assert res2.labels[8] != res2.labels[9]
    assert res2.stats["conflict_splits"] + res2.stats["clusters"] >= 4


def test_remerge_joins_a_variant_unless_they_share_a_frame() -> None:
    base = unit(RNG.normal(size=512))
    beard = unit(base + 0.9 * unit(RNG.normal(size=512)))  # same person, another look
    emb = np.concatenate([near(base, 5, 0.2), near(beard, 5, 0.2)])
    emb[9] = unit(0.6 * base + 0.4 * beard)  # one shot where the looks are close
    w = np.ones(10)
    groups = [list(range(5)), list(range(5, 10))]
    p = ClusterParams(remerge_sim=0.5)
    merged, log = remerge(groups, emb, w, {}, p)
    assert len(merged) == 1 and log and log[0]["linkage"] >= 0.5
    kept, log2 = remerge(groups, emb, w, {0: {5}, 5: {0}}, p)
    assert len(kept) == 2 and not log2


def test_low_quality_tracks_only_join_with_strict_similarity() -> None:
    c = unit(RNG.normal(size=512))
    emb = np.concatenate([near(c, 6, 0.2), unit(RNG.normal(size=(1, 512)))])
    q = np.array([0.8] * 6 + [0.05])
    res = cluster_tracks(emb, np.ones(7, bool), q, np.ones(7), set(), ClusterParams())
    assert res.labels[6] == -1 and res.stats["weak"] == 1


# --------------------------------------------------------------------------------------------
# identity
# --------------------------------------------------------------------------------------------
def _td(
    emb: np.ndarray,
    labels: list[int],
    spans: list[tuple[float, float]],
    cnl: set[tuple[int, int]] | None = None,
) -> fi.TrackData:
    n = len(labels)
    return fi.TrackData(
        track_id=np.arange(n),
        embedding=unit(emb),
        has_emb=np.ones(n, bool),
        quality=np.full(n, 0.8),
        start_s=np.array([a for a, _ in spans], float),
        end_s=np.array([b for _, b in spans], float),
        labels=np.array(labels),
        cannot_link=cnl or set(),
    )


def _photo(center: np.ndarray, k: int = 3) -> np.ndarray:
    return near(center, k, 0.9)  # press photos: same person, far from film frames


def test_unclustered_tracks_are_recovered_for_matched_people() -> None:
    a = unit(RNG.normal(size=512))
    # cluster 0 = person a (3 tracks); tracks 3-5 unclustered: a weak a, a weak a at the same
    # time as an a track (cannot be a), and a stranger
    weak = unit(a + 0.9 * unit(RNG.normal(size=512)))
    emb = np.concatenate([near(a, 3), weak[None], weak[None], unit(RNG.normal(size=(1, 512)))])
    spans = [(0.0, 10.0), (20.0, 30.0), (40.0, 50.0), (60.0, 66.0), (21.0, 25.0), (70.0, 80.0)]
    td = _td(emb, [0, 0, 0, -1, -1, -1], spans)
    refs = {11: _photo(a)}
    cast = [fi.CastMember(11, "Lead Actor", "Hero", 0, 2)]
    out, _ = fi.identify(td, refs, cast, [], [], fi.IdentityParams(), 90.0, {})
    hero = next(x for x in out if x.person_id == 11)
    assert hero.recovered == [3] and hero.screen_s == pytest.approx(36.0)
    assert "attached by similarity" in hero.rationale
    off = fi.IdentityParams(recover_sim=0.0)
    out, _ = fi.identify(td, refs, cast, [], [], off, 90.0, {})
    assert next(x for x in out if x.person_id == 11).screen_s == pytest.approx(30.0)


def test_low_quality_unnamed_cluster_is_an_extra() -> None:
    a, b = unit(RNG.normal(size=(2, 512)))
    td = _td(np.concatenate([near(a, 3), near(b, 3)]), [0, 0, 0, 1, 1, 1],
             [(i * 10.0, i * 10.0 + 8) for i in range(6)])  # fmt: skip
    td.quality[3:] = 0.04  # blurry crowd / a sign: 24 s on screen but junk
    out, _ = fi.identify(td, {}, [], [], [], fi.IdentityParams(), 60.0, {})
    by = {x.id: x for x in out}
    assert by[0].label == "Unknown #1" and not by[0].extra
    assert by[1].label == "Low-quality faces" and by[1].extra and "quality 0.04" in by[1].rationale
    # a person assigned by hand is kept whatever the quality
    edits: list[tuple[int, dict[str, Any]]] = [
        (1, {"op": "assign", "anchors": [3], "person_id": 7})
    ]
    out, _ = fi.identify(td, {}, [], [], edits, fi.IdentityParams(), 60.0, {7: "Someone"})
    assert {x.id: x for x in out}[1].label == "Someone"


def test_identity_matches_cast_and_keeps_strangers_unknown() -> None:
    hero, heroine, stranger = unit(RNG.normal(size=(3, 512)))
    emb = np.concatenate([near(hero, 4), near(heroine, 3), near(stranger, 3)])
    td = _td(emb, [0] * 4 + [1] * 3 + [2] * 3, [(i * 10.0, i * 10.0 + 8) for i in range(10)])
    cast = [
        fi.CastMember(101, "Hero Actor", "Veera", 0, 2),
        fi.CastMember(102, "Heroine Actor", "Leela", 1, 1),
    ]
    refs = {101: _photo(hero), 102: _photo(heroine)}
    out, _ = fi.identify(td, refs, cast, [], [], fi.IdentityParams(), 100.0)
    by = {c.id: c for c in out}
    assert by[0].person_id == 101 and by[0].character == "Veera"
    assert by[0].label == "Veera (Hero Actor)" and by[0].source == "auto"
    assert by[1].person_id == 102 and 0 < (by[1].confidence or 0) <= 1
    assert by[2].person_id is None and by[2].label == "Unknown #1"
    assert "Face similarity" in by[0].rationale and by[0].candidates[0]["person_id"] == 101


def test_two_clusters_sharing_a_frame_are_never_the_same_person() -> None:
    hero = unit(RNG.normal(size=512))
    emb = np.concatenate([near(hero, 3), near(hero, 3)])
    td = _td(emb, [0, 0, 0, 1, 1, 1], [(0, 5)] * 6, {(0, 3)})
    cast = [fi.CastMember(101, "Hero Actor", None, 0, 2)]
    out, _ = fi.identify(td, {101: _photo(hero)}, cast, [], [], fi.IdentityParams(), 60.0)
    assert sorted(c.person_id is not None for c in out) == [False, True]


def test_edits_replay_by_anchor_tracks() -> None:
    a, b, c = unit(RNG.normal(size=(3, 512)))
    emb = np.concatenate([near(a, 3), near(b, 3), near(c, 3)])
    td = _td(emb, [0, 0, 0, 1, 1, 1, 2, 2, 2], [(i * 4.0, i * 4.0 + 3) for i in range(9)])
    edits: list[tuple[int, dict[str, Any]]] = [
        (1, {"op": "merge", "anchors": [0, 1, 2], "merge_anchors": [[3, 4, 5]]}),
        (2, {"op": "split", "tracks": [2]}),  # → a new cluster 3
        (3, {"op": "assign", "anchors": [2], "person_id": 555}),
        (4, {"op": "rename", "anchors": [6, 7, 8], "name": "The Mentor"}),
        (5, {"op": "discard", "anchors": [99]}),  # unknown tracks → stale
    ]
    labels, ov, _disc, outs = fi.apply_edits(td, edits)
    assert labels.tolist() == [0, 0, 3, 0, 0, 0, 2, 2, 2]
    assert ov[3] == {"person_id": 555, "assigned": True} and ov[2]["character"] == "The Mentor"
    assert [o.applied for o in outs] == [True, True, True, True, False]
    assert outs[-1].reason.startswith("stale")  # type: ignore[union-attr]

    # cluster ids moved (a re-run renumbered them): anchors still find the right clusters
    td2 = _td(emb, [2, 2, 2, 0, 0, 0, 1, 1, 1], [(i * 4.0, i * 4.0 + 3) for i in range(9)])
    labels2, ov2, _, _ = fi.apply_edits(td2, edits)
    assert labels2[:6].tolist() == [2, 2, 3, 2, 2, 2] and ov2[1]["character"] == "The Mentor"

    out, _ = fi.identify(td, {}, [], [], edits, fi.IdentityParams(), 60.0, {555: "Someone"})
    by = {x.id: x for x in out}
    assert by[3].person_id == 555 and by[3].source == "manual" and by[3].confidence == 1.0
    assert by[2].label == "The Mentor" and by[2].name_source == "manual"


def test_name_variants() -> None:
    assert fi.name_variants("Athiveeran 'Veera'") == ["Athiveeran Veera", "Veera", "Athiveeran"]
    assert fi.name_variants("Opposition Chief") == ["Opposition Chief"]
    assert fi.name_variants("Young Veera") == ["Young Veera", "Veera"]


def test_transcript_mentions_name_a_cluster_and_find_its_actor() -> None:
    a, b = unit(RNG.normal(size=(2, 512)))
    emb = np.concatenate([near(a, 4), near(b, 4)])
    # cluster 1 is on screen 40-80 s only; "Leela" is said then (twice in romanized Tamil)
    spans: list[tuple[float, float]] = [
        (0, 20),
        (20, 40),
        (80, 90),
        (90, 100),
        (40, 50),
        (50, 60),
        (60, 70),
        (70, 80),
    ]
    td = _td(emb, [0] * 4 + [1] * 4, spans)
    cast = [
        fi.CastMember(101, "Hero Actor", "Veera", 0, 2),
        fi.CastMember(102, "Heroine Actor", "Leela", 1, 1),
    ]
    utts = [
        {"start_s": t, "end_s": t + 2, "text_en": e, "text_roman": r}
        for t, e, r in [
            (42, "Leela, come here", ""),
            (55, "", "līlāvukku teriyum"),
            (63, "Where is Leela?", ""),
            (75, "", "līlā!"),
            (5, "Hello", ""),
        ]
    ]
    out, _ = fi.identify(td, {101: _photo(a)}, cast, utts, [], fi.IdentityParams(), 100.0)
    by = {c.id: c for c in out}
    assert by[0].person_id == 101  # by photo
    assert by[1].person_id == 102 and by[1].source == "mention" and by[1].character == "Leela"
    # "līlāvukku" (Leela + a case suffix) is not counted: a 3-letter key only matches whole words
    assert by[1].mentions["with_cluster"] == 3 and "said while this face" in by[1].rationale
    assert (by[1].confidence or 1) <= 0.55


# --------------------------------------------------------------------------------------------
# characters + leads
# --------------------------------------------------------------------------------------------
def test_span_helpers() -> None:
    assert union([(0, 2), (1, 3), (5, 6)]) == [(0, 3), (5, 6)]
    assert subtract([(0, 10)], [(2, 3), (8, 20)]) == [(0, 2), (3, 8)]


def _cluster(
    cid: int, tracks: list[int], pid: int | None, label: str, **kw: Any
) -> fi.ClusterIdentity:
    return fi.ClusterIdentity(
        id=cid, tracks=tracks, screen_s=0, first_s=0, person_id=pid, label=label, **kw
    )


def test_characters_screen_time_scenes_dialogue_and_leads() -> None:
    spans = {
        0: (0.0, 60.0),
        1: (100.0, 160.0),
        2: (60.0, 90.0),
        3: (170.0, 200.0),
        4: (10.0, 20.0),
        5: (290.0, 300.0),
        6: (0.0, 2.0),
    }
    clusters = [
        _cluster(0, [0], 1, "Hero", character="Veera"),
        _cluster(1, [1], 1, "Hero (beard)"),  # a second look of the same person
        _cluster(2, [2, 3], 2, "Heroine"),
        _cluster(3, [4], None, "Unknown #1"),
        _cluster(4, [5], 3, "Ends in the credits"),
        _cluster(5, [6], None, "Extra", extra=True),
    ]
    cast = [
        fi.CastMember(1, "A", "Veera", 0, 2),
        fi.CastMember(2, "B", "Leela", 1, 1),
        fi.CastMember(3, "C", "Cameo", 5, 2),
    ]
    scenes = [{"idx": 0, "start_s": 0, "end_s": 95}, {"idx": 1, "start_s": 95, "end_s": 300}]
    utts = [
        {"start_s": 10, "end_s": 40, "speaker": "S1"},
        {"start_s": 175, "end_s": 195, "speaker": "S2"},
        {"start_s": 250, "end_s": 260, "speaker": "S3"},
    ]
    regions = [{"kind": "end_credits", "start_s": 280, "end_s": 300}]
    rows, summary = build_characters(
        clusters, spans, cast, {1: "A", 2: "B", 3: "C"}, scenes, utts, regions, CharacterParams()
    )
    by = {r.key: r for r in rows}
    assert set(by) == {"person:1", "person:2", "cluster:3"}  # extras + credits-only cameo out
    hero = by["person:1"]
    assert hero.screen_s == 120 and hero.clusters == [0, 1] and hero.scenes == [0, 1]
    assert hero.name == "Veera" and hero.dialogue_s == 30
    assert (
        summary["speaker_map"]["S2"]["character"] == "person:2"
        and "S3" not in summary["speaker_map"]
    )
    assert by["person:2"].screen_s == 60 and by["person:2"].first_s == 60
    assert hero.rank == 1 and hero.is_lead and hero.lead_role == "hero"
    assert by["person:2"].lead_role == "heroine" and by["cluster:3"].lead_role == "lead"
    assert "provisional hero" in hero.rationale
    assert [s["n_characters"] for s in summary["scenes"]] == [3, 2]
    assert hero.shot_s == hero.screen_s  # no shots given: same as face time

    # in-shot time: every shot the face is seen in, whole (credits still excluded)
    shots = [(0.0, 70.0), (70.0, 95.0), (95.0, 170.0), (170.0, 210.0), (210.0, 300.0)]
    rows, _ = build_characters(clusters, spans, cast, {1: "A", 2: "B", 3: "C"}, scenes, utts,
                               regions, CharacterParams(), shots)  # fmt: skip
    by = {r.key: r for r in rows}
    assert by["person:1"].shot_s == 145 and by["person:1"].screen_s == 120
    assert by["person:2"].shot_s == 135


def test_lead_ranking_weighs_billing_and_dialogue() -> None:
    from amm.services.characters import CharacterRow

    def row(
        key: str, screen: float, billing: int | None, dlg: float, g: int | None
    ) -> CharacterRow:
        return CharacterRow(
            key,
            [],
            [],
            None,
            None,
            key,
            None,
            [],
            screen_s=screen,
            billing_order=billing,
            dialogue_s=dlg,
            gender=g,
        )

    rows = [
        row("star", 900, 0, 300, 2),
        row("sidekick", 1000, 6, 60, 2),
        row("heroine", 500, 1, 200, 1),
        row("villain", 600, 2, 250, 2),
    ]
    rank_leads(rows, LeadParams(), have_dialogue=True)
    assert [r.key for r in rows][:2] == ["star", "villain"]
    roles = {r.key: r.lead_role for r in rows}
    assert roles == {"star": "hero", "heroine": "heroine", "villain": "lead", "sidekick": None}


def test_people_series() -> None:
    frames = np.array([0, 0, 1, 2, 2])
    tracks = np.array([10, 11, 10, 11, 12])
    all_frames = np.array([0, 0, 0, 1, 2, 2])  # one untracked face in frame 0
    out = people_series(frames, tracks, all_frames, {10: 1, 11: 2}, {1}, 4)
    assert out["faces"].tolist() == [3, 1, 2, 0]
    assert out["characters"].tolist() == [2, 1, 1, 0]
    assert out["leads"].tolist() == [1, 1, 0, 0]
