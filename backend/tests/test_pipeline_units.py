"""Pure unit tests (no DB): registry/DAG, profiles + fingerprints, storage path safety, media
helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from amm.core.storage import UnsafePathError, atomic_output, ensure_not_source, safe_child
from amm.pipeline import Stage, StageContext, default_registry
from amm.pipeline.profiles import PROFILE_NAMES, PipelineConfig, load_pipeline_config
from amm.pipeline.registry import Registry, RegistryError
from amm.services.media import (
    SourcePathError,
    fast_hash,
    parse_rate,
    title_from_path,
    validate_source_path,
)


def _stage(name: str, deps: tuple[str, ...] = (), version: str = "1") -> type[Stage]:
    def run(self: Stage, ctx: StageContext) -> dict[str, Any]:
        return {}

    return type(
        f"S_{name}", (Stage,), {"name": name, "version": version, "depends_on": deps, "run": run}
    )


def test_registry_plan_and_closure() -> None:
    r = Registry()
    for n, d in [("a", ()), ("b", ("a",)), ("c", ("b",)), ("d", ("a",)), ("e", ("c", "d"))]:
        r.register(_stage(n, d))
    assert r.names == ["a", "b", "c", "d", "e"]
    assert r.downstream("b") == {"c", "e"}
    assert r.upstream("e") == {"a", "b", "c", "d"}
    assert r.plan(["c"]) == ["a", "b", "c"]
    assert r.plan(["b"], downstream=True) == ["a", "b", "c", "d", "e"]
    assert ("a", "b") in r.edges()


def test_registry_rejects_unknown_deps_and_duplicates() -> None:
    r = Registry()
    with pytest.raises(RegistryError, match="unregistered"):
        r.register(_stage("b", ("a",)))
    r.register(_stage("a"))
    with pytest.raises(RegistryError, match="twice"):
        r.register(_stage("a"))
    with pytest.raises(RegistryError, match="unknown"):
        r.plan(["zzz"])


def test_builtin_dag_and_profiles_validate() -> None:
    reg = default_registry()
    assert reg.names == [
        "ingest", "proxy", "audio", "thumbnails", "waveform",
        "audio_separation", "audio_segmentation", "audio_events", "audio_features", "bgm_cues",
        "asr", "diarization", "shots", "shot_embeddings", "credit_regions", "scenes",
        "translate", "transcript_qc", "credits_ocr", "credits_parse", "tmdb_enrich",
        "faces", "face_tracks", "face_clusters", "identity", "active_speaker", "speaker_identity",
        "refine_scenes", "characters", "visual_tags", "cinematography", "facial_emotion",
        "speech_emotion", "text_emotion", "emotion_fusion", "pose_energy",
        "scene_understanding", "roles", "movie_synthesis",  # P13
        "film_archetypes",  # P24
        "audience_model", "scene_scores", "film_judgement",  # P14
        "songs_detect", "song_audio", "song_lyrics", "song_video", "song_scores",  # P15
        "movie_scorecard",  # P17
        "social_link", "social_validation",  # P18
        "predictor_export",  # P19
    ]  # fmt: skip
    cfg = load_pipeline_config()
    cfg.validate(reg)
    assert set(PROFILE_NAMES) <= set(cfg.data.profiles)
    assert cfg.stage_config(reg, "proxy", "deep").height == 1080
    assert cfg.stage_config(reg, "proxy", "standard").height == 720
    assert cfg.stage_config(reg, "thumbnails", "fast").interval_s == 2.0
    assert {reg.get(n).resource for n in reg.names} <= {"gpu-heavy", "cpu", "io"}


def test_speed_settings_do_not_change_fingerprints() -> None:
    """Tuning how fast a stage runs must not make finished films run it again."""
    reg, a, b = default_registry(), load_pipeline_config(), load_pipeline_config()
    b.data.stages = {**b.data.stages, "faces": {**b.data.stages["faces"], "detect_threads": 5}}
    assert a.fingerprints(reg, "standard") == b.fingerprints(reg, "standard")
    b.data.stages["faces"]["fps"] = 9.0
    assert a.fingerprints(reg, "standard") != b.fingerprints(reg, "standard")


def test_fingerprints_cascade_downstream() -> None:
    cfg = load_pipeline_config()
    reg1 = default_registry()
    base = cfg.fingerprints(reg1, "standard")
    deep = cfg.fingerprints(reg1, "deep")
    # deep changes the proxy, faces and the separation model → they and everything downstream change
    assert {n for n in base if base[n] != deep[n]} == {
        "audio_separation", "audio_segmentation", "audio_events", "audio_features", "bgm_cues",
        "asr", "diarization", "speech_emotion",  # P28: htdemucs_ft in deep only
        "proxy", "thumbnails", "shots", "shot_embeddings", "credit_regions", "scenes",
        "translate", "transcript_qc",  # translate reads scenes
        "credits_ocr", "credits_parse", "tmdb_enrich",  # credits_ocr sizes frames by the proxy
        "faces", "face_tracks", "face_clusters", "identity", "active_speaker", "speaker_identity",
        "characters",  # deep faces config
        "facial_emotion", "text_emotion", "emotion_fusion",  # faces; text reads translate
        "visual_tags", "cinematography", "pose_energy",  # scenes / the proxy
        "refine_scenes", "scene_understanding", "roles", "movie_synthesis",  # P13: scenes
        "film_archetypes",  # P24
        "audience_model", "scene_scores", "film_judgement",  # P14: read everything above
        "songs_detect", "song_audio", "song_lyrics", "song_video", "song_scores",  # P15
        "movie_scorecard",  # P17
        "social_link", "social_validation",  # P18: downstream of the scorecard
        "predictor_export",  # P19
    }  # fmt: skip

    reg2 = Registry()
    for n in reg1.names:
        cls = reg1.get(n)
        if n == "audio":
            cls = type("AudioV2", (cls,), {"version": "99"})
        reg2.register(cls)
    bumped = cfg.fingerprints(reg2, "standard")
    audio_family = {"audio_separation", "audio_segmentation", "audio_events", "audio_features",
                    "bgm_cues", "scenes", "asr", "diarization", "translate",
                    "transcript_qc",
                    "identity", "active_speaker", "speaker_identity",  # who speaks
                    "characters",  # names from the transcript
                    "speech_emotion", "text_emotion", "emotion_fusion",
                    "visual_tags", "cinematography",  # scene spans
                    "pose_energy",  # song regions
                    "refine_scenes", "scene_understanding", "roles",
                    "movie_synthesis",  # P13
        "film_archetypes",  # P24
                    "audience_model", "scene_scores", "film_judgement",  # P14
                    "songs_detect", "song_audio", "song_lyrics", "song_video",
                    "song_scores",  # P15
                    "movie_scorecard",  # P17
                    "social_link", "social_validation",  # P18
                    "predictor_export"}  # P19  # fmt: skip
    assert {n for n in base if base[n] != bumped[n]} == {"audio", "waveform"} | audio_family


def test_unknown_config_keys_fail_loud(tmp_path: Path) -> None:
    text = (Path(__file__).parents[1] / "amm/pipeline/profiles.yaml").read_text()
    bad = tmp_path / "p.yaml"
    bad.write_text(text.replace("x264_crf: 23", "x264_crf: 23\n    x264_crff: 1"))
    cfg = load_pipeline_config(bad)
    with pytest.raises(ValueError, match="x264_crff"):
        cfg.validate(default_registry())


def test_retry_backoff_is_exponential_and_capped() -> None:
    retry = load_pipeline_config().settings.retry
    assert [retry.delay(i) for i in (1, 2, 3)] == [2.0, 4.0, 8.0]
    assert retry.delay(20) == retry.backoff_max_s


def test_pipeline_config_requires_all_profiles(tmp_path: Path) -> None:
    text = (Path(__file__).parents[1] / "amm/pipeline/profiles.yaml").read_text()
    bad = tmp_path / "p.yaml"
    bad.write_text(text.split("  deep:")[0])
    with pytest.raises(ValueError, match="deep"):
        load_pipeline_config(bad)
    assert isinstance(load_pipeline_config(), PipelineConfig)


# -- storage --------------------------------------------------------------------------------------
def test_safe_child_blocks_escapes(tmp_path: Path) -> None:
    base = tmp_path / "data" / "7"
    base.mkdir(parents=True)
    assert safe_child(base, "sprites/a.jpg") == (base / "sprites/a.jpg").resolve()
    for bad in ("../8/proxy.mp4", "/etc/passwd", "sprites/../../x"):
        with pytest.raises(UnsafePathError):
            safe_child(base, bad)
    (base / "link").symlink_to(tmp_path)
    with pytest.raises(UnsafePathError):
        safe_child(base, "link/escape.txt")


def test_never_write_to_source(tmp_path: Path) -> None:
    src = tmp_path / "movie.mkv"
    src.write_bytes(b"x")
    with pytest.raises(UnsafePathError):
        ensure_not_source(tmp_path / "movie.mkv", src)
    hard = tmp_path / "hardlink.mkv"
    os.link(src, hard)
    with pytest.raises(UnsafePathError):
        ensure_not_source(hard, src)


def test_atomic_output_only_renames_on_success(tmp_path: Path) -> None:
    target = tmp_path / "out" / "proxy.mp4"
    with pytest.raises(RuntimeError), atomic_output(target) as tmp:
        tmp.write_text("partial")
        raise RuntimeError("killed")
    assert not target.exists() and list(target.parent.iterdir()) == []
    with atomic_output(target) as tmp:
        tmp.write_text("whole")
    assert target.read_text() == "whole"


# -- media helpers --------------------------------------------------------------------------------
def test_fast_hash_content_based(tmp_path: Path) -> None:
    a, b, c = tmp_path / "a.bin", tmp_path / "b.bin", tmp_path / "c.bin"
    data = os.urandom(40 * 1024 * 1024 + 123)
    a.write_bytes(data)
    b.write_bytes(data)
    c.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))  # last byte differs (last chunk is sampled)
    small = tmp_path / "s.bin"
    small.write_bytes(b"tiny")
    assert fast_hash(a) == fast_hash(b)
    assert fast_hash(a) != fast_hash(c)
    assert fast_hash(a).startswith(f"fh1:{len(data)}:")
    assert fast_hash(small) != fast_hash(a)


@pytest.mark.parametrize(
    ("name", "title", "year"),
    [
        ("Sintel.2010.1080p.mkv", "Sintel", 2010),
        ("kaala_samudram_2025_1080p_x264.mkv", "Kaala Samudram", 2025),
        ("The Last Monsoon (2024) [BluRay].mp4", "The Last Monsoon", 2024),
        ("bars.webm", "Bars", None),
        ("2001.A.Space.Odyssey.1968.mkv", "2001 A Space Odyssey", 1968),
        ("Movie.WEB-DL.mkv", "Movie", None),
    ],
)
def test_title_from_path(name: str, title: str, year: int | None) -> None:
    assert title_from_path(Path(name)) == (title, year)


def test_parse_rate() -> None:
    assert parse_rate("24000/1001") == pytest.approx(23.976, abs=1e-3)
    assert parse_rate("0/0") is None and parse_rate(None) is None


def test_validate_source_path(tmp_path: Path) -> None:
    f = tmp_path / "m.mkv"
    f.write_bytes(b"data")
    assert validate_source_path(str(f)) == f
    empty = tmp_path / "e.mkv"
    empty.touch()
    data_dir = tmp_path / "data"
    (data_dir / "1").mkdir(parents=True)
    ours = data_dir / "1" / "proxy.mp4"
    ours.write_bytes(b"x")
    for raw, msg in [
        ("", "full path"),
        ("m.mkv", "absolute"),
        (str(tmp_path / "nope.mkv"), "not found"),
        (str(tmp_path), "folder"),
        (str(empty), "empty"),
    ]:
        with pytest.raises(SourcePathError, match=msg):
            validate_source_path(raw)
    with pytest.raises(SourcePathError, match="generated"):
        validate_source_path(str(ours), data_dir)


def test_taxonomy_inputs_refingerprint_only_the_audio_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editing audio.yaml (thresholds) re-runs the stages that read it and their dependents;
    stages without extra inputs keep their fingerprints (no needless proxy re-encodes)."""
    from amm.taxonomy import loader

    cfg = load_pipeline_config()
    reg = default_registry()
    base = cfg.fingerprints(reg, "standard")
    monkeypatch.setattr(loader, "audio_taxonomy_hash", lambda: "changed")
    after = cfg.fingerprints(reg, "standard")
    assert {n for n in base if base[n] != after[n]} == {
        "audio_segmentation", "audio_events", "audio_features", "bgm_cues", "scenes",
        "asr", "diarization", "translate", "transcript_qc",  # all read the dialogue stem
        "identity", "characters",  # names and dialogue time come from the transcript
        "active_speaker", "speaker_identity",  # speech segments and voices
        "speech_emotion", "text_emotion", "emotion_fusion",  # lines and music
        "visual_tags", "cinematography", "pose_energy",  # scenes, song regions
        "refine_scenes", "scene_understanding", "roles", "movie_synthesis",  # P13
        "film_archetypes",  # P24
        "audience_model", "scene_scores", "film_judgement",  # P14
        "songs_detect", "song_audio", "song_lyrics", "song_video", "song_scores",  # P15
        "movie_scorecard",  # P17
        "social_link", "social_validation",  # P18: downstream of the scorecard
        "predictor_export",  # P19
    }  # fmt: skip
