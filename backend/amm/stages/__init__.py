"""Built-in stages. Importing this package registers them in DAG order (a stage's dependencies
must be registered before it, so keep this order):

    ingest ─┬─ proxy ─┬─ thumbnails
            │         └─ shots ─┬─ shot_embeddings ─┐
            │                   ├─ credit_regions ──┴─ scenes ◄─┐
            └─ audio ─┬─ waveform                               │
                      └─ audio_separation ─ audio_segmentation ─┬─ audio_events
                                                                ├─ audio_features ─ bgm_cues
                                                                └─ asr ─ diarization
    (scenes also depends on audio_features and diarization: its audio and transcript continuity
    signals), then  scenes + diarization ─ translate ─ transcript_qc

    credit_regions ─ credits_ocr ─ credits_parse ─ tmdb_enrich   (P08)

    proxy + shots ─ faces ─ face_tracks ─ face_clusters ─┐                         (P09)
                    tmdb_enrich + translate ──────── identity ─ characters
    (characters also reads scenes and diarization)

    face_tracks + diarization ─ active_speaker ─┐                                    (P10)
                     identity ─────────── speaker_identity ─ characters
    (characters uses speaker_identity's dialogue time; utterances get person + character)

    proxy + face_tracks ─ facial_emotion ─┐                                          (P11)
    audio_segmentation + diarization ─ speech_emotion ─┤
    diarization + translate ─ text_emotion ────────────┴─ emotion_fusion
    (emotion_fusion also reads active_speaker, characters, bgm_cues, audio_events, scenes)

    shots + shot_embeddings + scenes ─ visual_tags ─┐                                (P12)
    proxy + faces ─────────────────── cinematography ─ emotion_fusion (visual mood hook)
    proxy + shots + visual_tags + audio_segmentation + audio_events ─ pose_energy

    scenes + translate + speaker_identity ─ refine_scenes ─ (characters, visual_tags,   (P13)
        cinematography, emotion_fusion: every per-scene stage reads the refined scenes)
    refine_scenes + characters + emotion_fusion + cinematography + visual_tags + bgm_cues +
        audio_events ─ scene_understanding ─ roles ─ movie_synthesis ─ film_archetypes (P24)

    emotion_fusion + cinematography + audio_events + audio_features + bgm_cues +     (P14)
        characters + shot_embeddings + roles ─ audience_model ─ scene_scores

    audio_segmentation + translate + tmdb_enrich + pose_energy + roles ─ songs_detect ─┬─ (P15)
        song_audio (+ audio_separation, audio_features, bgm_cues) ─────────────────────┤
        song_lyrics (+ diarization, translate; the LLM) ────────────────────────────────┤
        song_video (+ song_audio's beats, cinematography, visual_tags, characters) ─────┤
        audience_model ─────────────────────────────────────────────────── song_scores ┘

    movie_synthesis + scene_scores ─ film_judgement (the LLM)
    scene_scores + song_scores + film_judgement ─ movie_scorecard                  (P17)
    movie_scorecard ─ social_link ─ social_validation                              (P18)
    movie_scorecard + social_validation ─ predictor_export                         (P19)
"""

# isort: off
from amm.stages import ingest  # noqa: F401
from amm.stages import proxy  # noqa: F401
from amm.stages import audio  # noqa: F401
from amm.stages import thumbnails  # noqa: F401
from amm.stages import waveform  # noqa: F401
from amm.stages import audio_separation  # noqa: F401
from amm.stages import audio_segmentation  # noqa: F401
from amm.stages import audio_events  # noqa: F401
from amm.stages import audio_features  # noqa: F401
from amm.stages import bgm_cues  # noqa: F401
from amm.stages import asr  # noqa: F401
from amm.stages import diarization  # noqa: F401
from amm.stages import shots  # noqa: F401
from amm.stages import shot_embeddings  # noqa: F401
from amm.stages import credit_regions  # noqa: F401
from amm.stages import scenes  # noqa: F401
from amm.stages import translate  # noqa: F401
from amm.stages import transcript_qc  # noqa: F401
from amm.stages import credits_ocr  # noqa: F401
from amm.stages import credits_parse  # noqa: F401
from amm.stages import tmdb_enrich  # noqa: F401
from amm.stages import faces  # noqa: F401
from amm.stages import face_tracks  # noqa: F401
from amm.stages import face_clusters  # noqa: F401
from amm.stages import identity  # noqa: F401
from amm.stages import active_speaker  # noqa: F401
from amm.stages import speaker_identity  # noqa: F401
from amm.stages import refine_scenes  # noqa: F401
from amm.stages import characters  # noqa: F401
from amm.stages import visual_tags  # noqa: F401
from amm.stages import cinematography  # noqa: F401
from amm.stages import facial_emotion  # noqa: F401
from amm.stages import speech_emotion  # noqa: F401
from amm.stages import text_emotion  # noqa: F401
from amm.stages import emotion_fusion  # noqa: F401
from amm.stages import pose_energy  # noqa: F401
from amm.stages import story  # noqa: F401
from amm.stages import film_archetypes  # noqa: F401
from amm.stages import audience_model  # noqa: F401
from amm.stages import scene_scores  # noqa: F401
from amm.stages import film_judgement  # noqa: F401
from amm.stages import songs_detect  # noqa: F401
from amm.stages import song_audio  # noqa: F401
from amm.stages import song_lyrics  # noqa: F401
from amm.stages import song_video  # noqa: F401
from amm.stages import song_scores  # noqa: F401
from amm.stages import movie_scorecard  # noqa: F401
from amm.stages import social  # noqa: F401
from amm.stages import predictor_export  # noqa: F401

# isort: on
