from __future__ import annotations

from amm.db.models import ALL_TABLES
from amm.db.types import Embedding

PLAN_TABLES = {
    "movies", "jobs", "stage_runs", "shots", "scenes", "people", "credits", "face_tracks",
    "characters", "utterances", "songs", "audio_events", "bgm_cues", "metric_series",
    "movie_scorecards", "predictor_features", "social_links", "validation_results",
    "annotations", "llm_calls",
}  # fmt: skip
PIPELINE_TABLES = {
    "job_events",  # P03: append-only job log streamed over SSE
    "regions",  # P05: opening/end credits and title card spans (used by P08)
    "audio_segments",  # P06: per-frame audio class runs (speech / singing / music / ...)
    "benchmarks",  # P14: analysed movies marked as references (hit / average / flop)
    "social_posts",  # P18: snapshots of the read-only social posts a movie's links use
    "model_versions",  # P18: tuned-weight versions (proposed / active / retired)
    "predictor_scene_features",  # P19: scene-level AuraPredictor features
    "predictor_song_features",  # P19: song-level AuraPredictor features
    "predictor_feature_catalog",  # P19: predictor.yaml as rows, joined by the flat view
    "whistle_scores",  # P25: whistle-site scores, the target of every rating
    "rating_truths",  # P22: real IMDb ratings, the rating-outlook calibration target
}


def test_all_plan_tables_modelled() -> None:
    assert set(ALL_TABLES) == PLAN_TABLES | PIPELINE_TABLES


def test_embedding_parses_both_storage_forms() -> None:
    e = Embedding()
    assert e.process_result_value("[0.5,1,-2]", None) == [0.5, 1.0, -2.0]
    assert e.process_result_value([1, 2], None) == [1.0, 2.0]
    assert e.process_result_value(None, None) is None
    assert e.process_bind_param((1, 2), None) == [1.0, 2.0]
