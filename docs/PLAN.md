# AuraMovieMetrics — Master Plan

> A "virtual audience" that watches a movie, measures everything an audience would feel,
> and turns it into metrics for the AuraPredictor (box-office prediction) and for directors
> (pre-release feedback on scenes, songs, BGM and the whole film).

Companion files: [`PROMPTS.md`](PROMPTS.md) (one build prompt per feature) and
[`PROGRESS.md`](PROGRESS.md) (live status + hand-off notes). `CLAUDE.md` at the repo root is
the short version that every session loads automatically.

---

## 1. Goals

1. **Watch like an audience.** Given a path to a movie file (any container/codec ffmpeg reads),
   analyze every frame, every line of dialogue and every note of music.
2. **Two kinds of emotion, kept separate:**
   - **Expressed emotion**: what the characters on screen show (faces, voice, words).
   - **Induced (audience) emotion**: what the audience is predicted to *feel* (a villain's rage
     on screen can make the audience feel *fear* or *anticipation of the hero's payback*).
   Both use a **hierarchical taxonomy** (family → nuance, e.g. Joy → excitement / delight /
   bliss), each with an **intensity of 0–100%**.
3. **Know who is on screen and who is talking**, like a Zoom call: faces → identities (from the
   credits and TMDB), speaker diarization, and active-speaker detection give a transcript
   that names each speaker.
4. **Understand scenes cinematically**: scene type (hero intro, hero build-up, villain intro,
   interval block, climax, song, fight, comedy track, emotional/sentiment, flashback, twist),
   genre/mood, dialogue impact ("whistle-worthy punch line"), pacing, craft quality.
5. **Songs as first-class objects**: audio, music, lyrics and video are analyzed and scored
   separately, then combined ("this song will work because of the hook and the visuals; the
   lyrics are weak").
6. **Credits → cast and crew graph**: OCR the credits, resolve each person with TMDB, and attach
   their track record (for the predictor).
7. **Replay with metrics**: an elegant Screening Room where the movie plays alongside live,
   time-synced metrics, so a human can see whether the numbers are right, and correct them.
8. **Validate against reality**: for already-released films, compare our scene/song/movie scores
   with audience reaction collected by **AuraSocialMediaService**, and calibrate.
9. **Feed AuraPredictor**: export a versioned, documented feature vector per movie, per song
   and per scene.
10. **Director Studio**: analyze a single take, scene, song or BGM cue during production, score it
    against a scene-type rubric and a benchmark library of hit films, and compare takes A/B.

Non-goals (for now): piracy/DRM handling (the user supplies files they are entitled to analyze),
real-time live-camera analysis, multi-user auth (single-user local app first; auth can be
added later through AuraService).

---

## 2. Architecture

```
                         ┌──────────────────────────── frontend/ (React + TS + Vite) ─────────────────────────────┐
                         │ Library · Analysis Monitor · Screening Room · Movie Report · Scenes · Songs · Cast&Crew │
                         │ Validation · Compare · Director Studio · Settings                                       │
                         └──────────────▲───────────────────────────────────────▲─────────────────────────────────┘
                                        │ REST + SSE (job progress)            │ HTTP range (video proxy, sprites, stems)
┌───────────────────────────────────────┴───────────────────────────────────────┴─────────────────────────────────┐
│ backend/ (Python 3.11, FastAPI)  —  api/  services/  pipeline/  models/  db/                                    │
│                                                                                                                  │
│  Orchestrator (Postgres-backed job queue, resumable DAG of stages, per-stage checkpoints & versions)             │
│   ingest → shots → scenes ─┬─ audio_separation → audio_events → speech/music segmentation                        │
│                            ├─ asr(+translate) → diarization ─┐                                                   │
│                            ├─ faces(detect/track/embed) → identity(credits+TMDB) ─┴→ active_speaker → transcript │
│                            ├─ credits_ocr → tmdb_enrich                                                          │
│                            ├─ facial_emotion · speech_emotion · text_emotion → emotion_fusion                    │
│                            ├─ visual_features (CLIP/SigLIP tags, color, motion, shot type, aesthetics)           │
│                            ├─ songs (segment, music features, lyrics, song video) → song_scores                  │
│                            └─ llm_scene_understanding → audience_model → scorecards → predictor_export           │
│  Workers: `amm worker` processes (CPU/MPS), 1 GPU-heavy stage at a time (18 GB unified memory budget)            │
└──────────────┬───────────────────────────────┬──────────────────────────────┬────────────────────────────────────┘
               │                               │                              │
     Postgres `aura` DB                Data dir ($AMM_DATA_DIR)          External
     schema `movie_metrics`            per-movie artifacts:              TMDB API · Claude API / Ollama
     (+ read-only access to            proxy.mp4, sprites, stems,        AuraPredictor (:8082)
     AuraSocialMediaService            parquet time-series,              AuraSocialMediaService tables
     tables & AuraPredictor tables)    embeddings, model caches          (x_posts, youtube_comments, …)
```

### 2.1 Tech stack (decided)

| Layer | Choice | Why |
|---|---|---|
| Backend | **Python 3.11** (via `uv`), FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic, psycopg 3 | The ML ecosystem (torch, whisper, insightface, pyannote) lives in Python. Python 3.14 (system) lacks wheels for much of it, so pin 3.11. |
| Job queue | Postgres tables `jobs` / `stage_runs` with `SELECT … FOR UPDATE SKIP LOCKED` | Uses the DB we already have (no Redis). Resumable, inspectable. |
| Media | ffmpeg / ffprobe (`brew install ffmpeg`), PyAV, decord / OpenCV | Reads any format. Every movie gets a browser-safe H.264/AAC proxy. |
| Time-series storage | Parquet (pyarrow/polars) per movie + summary rows in Postgres | Per-frame data is millions of rows. Keep it out of the DB and serve it downsampled. |
| Vector search | `pgvector` extension (face + CLIP embeddings), with a numpy fallback | Face clustering and identity, similar-scene search, benchmark matching. |
| Frontend | React 18 + TypeScript + Vite, Tailwind CSS, Radix primitives (shadcn/ui style), Framer Motion, TanStack Query + Router, Zustand, visx/D3 for the custom timeline, ECharts for standard charts | Full control over a custom NLE-style timeline; fast and polished. |
| Tests | pytest (+ golden fixture clips), Vitest + Testing Library, Playwright for E2E | |
| LLM | Provider abstraction: **Claude** (`claude-sonnet-5-5` for per-scene work, `claude-opus-5-5` for movie-level synthesis; vision for keyframes) with an **Ollama** fallback (local, free) | Quality where it matters; keeps a local/offline path. Responses are cached by content hash, and cost is tracked. |

### 2.2 ML model shortlist (Apple Silicon M3 Pro, 18 GB; use MPS/CoreML where possible)

| Task | Primary | Fallback / notes |
|---|---|---|
| Shot boundaries | TransNetV2 | PySceneDetect (AdaptiveDetector) |
| Scene grouping | Shot embeddings (SigLIP) + audio continuity + transcript continuity → constrained clustering, then LLM merge/split review | |
| Source separation | Demucs `htdemucs_ft` (vocals / drums / bass / other), plus a dialogue-vs-music-vs-effects split | Run on chunks to bound memory |
| Speech/music/song segmentation | inaSpeechSegmenter + PANNs/BEATs music & singing tags | |
| Audio events | PANNs CNN14 / AST (AudioSet 527 classes: explosion, gunshot, crowd, applause, whistle, cheering, laughter, crying, car, siren…) | |
| ASR | `mlx-whisper` large-v3 (Apple Silicon) with word timestamps; WhisperX alignment | faster-whisper (CPU). Indian languages: Whisper large-v3; optional AI4Bharat IndicConformer for Telugu/Tamil/Hindi |
| Translation | Whisper translate or LLM translation of segments (keep the original + English) | |
| Diarization | pyannote/speaker-diarization-3.1 (HF token) | NeMo |
| Face detect + embed | InsightFace `buffalo_l` (RetinaFace + ArcFace) | MediaPipe |
| Face tracking | ByteTrack / IoU + embedding tracker | |
| Identity | Cluster tracks (HDBSCAN) → match to TMDB cast profile photos plus reference frames → human confirm in UI | |
| Active speaker | Light-ASD / TalkNet (audio-visual sync) | Lip-motion energy × diarization overlap heuristic |
| Facial emotion | HSEmotion `enet_b2_8` (8 classes + valence/arousal) | DeepFace / FER |
| Speech emotion | emotion2vec+ large; prosody via librosa/parselmouth (pitch, energy, rate, jitter) | |
| Text emotion | GoEmotions (28 labels) multilingual model + LLM nuance | |
| Visual semantics | SigLIP / OpenCLIP zero-shot tag bank (location, time of day, crowd, rain, fire, slow-motion, VFX, etc.) | |
| Aesthetics | LAION aesthetic predictor v2 on CLIP embeddings; NIMA | |
| Motion | RAFT / Farneback optical flow magnitude, camera-motion classification | |
| Pose / dance energy | RTMPose / MediaPipe Pose (song choreography, fight choreography) | |
| Music features | Essentia + TF models (tempo, key, danceability, mood, genre, voice/instrumental), librosa, CLAP for text-music similarity | |
| OCR (credits) | **Apple Vision** via `ocrmac` (excellent, native) | PaddleOCR / EasyOCR (Indic scripts) |
| Celebrity / people DB | TMDB API (token already used by AuraPredictor; read it from config, never hard-code) | |

**Processing budget:** the target is ≤ 1.5× runtime end-to-end for a 2.5 h film on the M3 Pro
(≈ 4 h), with a "fast preview" profile at ≤ 0.5×. The sampling defaults are faces at 4 fps,
emotion at 4 fps, CLIP on 3 keyframes per shot, and optical flow at 2 fps. All of these can be
set per profile (`fast`, `standard`, `deep`).

---

## 3. Data model (Postgres schema `movie_metrics`)

Core tables (Alembic-managed; JSONB for evolving detail; parquet paths for dense series):

- `movies`: id, title, original_title, language(s), year, source_path (read-only), file_hash,
  duration_s, fps, resolution, codec info, tmdb_id, status, analysis_profile, created_at
- `jobs` / `stage_runs`: queue + per-stage status, progress %, started/finished, error,
  `stage_version` + `config_hash` (re-run only the stages whose code or config changed), metrics
  (runtime, memory)
- `shots`: movie_id, idx, start_s, end_s, keyframes[], shot_type, camera_motion, motion_energy,
  brightness, saturation, color_palette, aesthetic_score, clip_tags JSONB
- `scenes`: movie_id, idx, start_s, end_s, shot_ids, location, time_of_day, **scene_types[]**
  (with confidence), genre_mix JSONB, summary, llm_analysis JSONB, expressed_emotion JSONB,
  audience_emotion JSONB, engagement, scores JSONB, human_feedback JSONB
- `people`: tmdb_id, name, known_for, profile photo, popularity, track record JSONB
- `credits`: movie_id, person_id, role (actor / director / music director / cinematographer /
  editor / producer / lyricist / singer / choreographer / stunt / VFX / production house…),
  character, billing_order, source (ocr / tmdb / manual), confidence
- `face_tracks`: movie_id, track_id, start_s, end_s, cluster_id, person_id, embedding (pgvector),
  bbox series path
- `characters`: movie_id, cluster_id, person_id, character_name, screen_time_s, is_lead,
  lead_rank, first_appearance_s
- `utterances`: movie_id, start_s, end_s, speaker_cluster, person_id, character, text_original,
  text_en, language, words JSONB, speech_emotion JSONB, prosody JSONB, text_emotion JSONB,
  impact JSONB (punch line, humor, threat, quotable, whistle-worthy…)
- `songs`: movie_id, start_s, end_s, title (from credits/TMDB/LLM), singers, lyricist, composer,
  audio_features JSONB, lyrics JSONB, video_features JSONB, scores JSONB
- `audio_events`: movie_id, start_s, end_s, label, confidence
- `bgm_cues`: movie_id, start_s, end_s, theme_id (recurring-motif cluster), associated character
  (hero / villain theme), energy, mood
- `metric_series` (index): movie_id, series_key, resolution_hz, parquet_path, summary stats
- `movie_scorecards`: movie_id, version, movie-level metrics JSONB, segment rubrics JSONB, overall
  rating + rationale
- `predictor_features`: movie_id, schema_version, feature vector JSONB (+ flattened view)
- `social_links` / `validation_results`: social post id + source table → movie / scene / song,
  link confidence, the audience sentiment we derived, and our predicted score
- `annotations`: human corrections (identity fixes, scene-type fixes, emotion ratings); these
  become ground truth for calibration
- `llm_calls`: provider, model, prompt hash, tokens, cost, latency (cache + cost dashboard)

Read-only foreign sources: AuraSocialMediaService tables in the same DB (`x_posts`,
`instagram_posts`, `reddit_posts`, `youtube_videos`, `youtube_comments`, `tracked_releases`,
`managed_entities`, `entity_keywords`), plus AuraPredictor's `movie_prediction_features`,
`india_movies_data_collection` and `actors_data_collection`.

Per-movie data dir `$AMM_DATA_DIR/<movie_id>/`: `proxy.mp4`, `sprites/`, `waveform.json`,
`audio/{mix_16k.wav, stems/*.wav}`, `series/*.parquet`, `faces/`, `keyframes/`, `credits/`,
`llm/` (cached responses), `exports/`.

---

## 4. Emotion model

### 4.1 Taxonomy (families → nuances), versioned in `backend/amm/taxonomy/emotions.yaml`

| Family | Nuances |
|---|---|
| Joy | amusement, delight, excitement, elation, bliss, contentment, pride, triumph, relief, playfulness |
| Love | romance, affection, tenderness, longing, devotion, compassion |
| Sadness | melancholy, grief, heartbreak, loneliness, disappointment, despair, nostalgia |
| Fear | anxiety, nervousness, dread, terror, suspense, panic |
| Anger | irritation, frustration, indignation, rage, vengeance, contempt |
| Surprise | astonishment, shock, awe, amazement, realization (twist) |
| Disgust | aversion, revulsion, moral disgust |
| Heroism / Elevation (Indian-cinema "mass") | goosebumps, adulation, swagger, defiance, inspiration, patriotism |
| Tension | anticipation, urgency, unease, conflict |
| Calm | serenity, peace, reflection |
| Devotion / Spiritual | reverence, bhakti, transcendence |
| Boredom (audience only) | disengagement, restlessness, confusion |

Every emotion reading = `{family, nuance, intensity 0–100, confidence 0–1, source}`, where
source is one of face / voice / text / music / visual / llm / fused. Valence (−1..1) and
arousal (0..1) are kept alongside.

### 4.2 Fusion

- **Per frame (expressed):** a per-face emotion vector, weighted by face size, centrality and
  whether that face is speaking. The frame score is the screen-time-weighted mix.
- **Per utterance:** voice + text + speaker's face, fused late with learned/calibrated weights.
- **Per scene (expressed + induced):** the time-integrated signals plus music mood plus visual
  mood plus LLM reasoning over the full scene context. The LLM produces the *induced* audience
  emotion with a justification, constrained by the numeric signals given to it as evidence.
- **Calibration:** human annotations and social-validation data tune the fusion weights
  (logistic/isotonic) per signal. The reliability of each signal is reported.

---

## 5. Metrics catalog ("capture everything")

The metrics are grouped by entity. ★ marks metrics beyond the original request that I recommend
for prediction.

### 5.1 Per frame / per second (time series)
- Expressed emotion vector (family + nuance + intensity), valence, arousal
- Number of faces, identities on screen, lead present (y/n), face sizes / close-up ratio
- Speaking person, speech/music/song/silence/effects class, loudness (LUFS), dynamic range
- Audio event tags (explosion, crowd, whistles, applause, laughter…), BGM energy, tempo
- Motion energy, camera motion, cut rate, brightness, saturation, color temperature, dominant palette
- ★ **Predicted audience engagement (0–100)** and **attention-drop risk** ("phone-check moments")
- ★ Predicted audience reactions: laugh, whistle/cheer, applause, gasp, tears, cringe
- ★ Visual complexity / clutter, text-on-screen, subtitle presence

### 5.2 Per utterance (dialogue)
- Speaker (person + character), original text, English translation, language and
  ★ code-mixing ratio
- Speech emotion + prosody (pitch, energy, speech rate, pauses), text emotion
- ★ **Impact**: punch-line / mass-dialogue score, humor score, quotability (likely to become a
  meme or reel), threat/menace, emotional weight, exposition-dump flag, clarity (intelligibility
  vs BGM masking)
- ★ Callback detection (references to an earlier line, i.e. a setup/payoff pair)

### 5.3 Per scene
- Start/end, duration, location, time of day, characters present, leads present, number of actors
- **Scene types** (multi-label + confidence): hero intro, hero build-up/elevation, villain intro,
  villain build-up, heroine intro, interval block, pre-interval bang, climax, pre-climax, fight,
  chase, song, item number, comedy track, romance, family/sentiment, emotional breakdown,
  flashback, twist/reveal, exposition, montage, transition/filler, opening, end-credits tag
- Genre mix (action, drama, comedy, romance, thriller, horror, family, mythological,
  social-message…)
- Expressed emotion profile and **audience emotion profile** (family + nuance + %)
- **Emotion score** (headline 0–100 shown in the player) + intensity curve within the scene
- ★ Craft scores: pacing (vs the norm for its scene type), dialogue density, cut rate,
  cinematography (aesthetics, composition, lighting), BGM fit (music mood vs scene emotion), sound
  design impact, performance intensity of leads, VFX quality flag
- ★ **Scene-type rubric score** (e.g. hero intro: delay before reveal, slow-mo/low-angle use,
  BGM theme drop, crowd reaction shots, punch dialogue, whistle-moment probability)
- ★ Engagement mean/min, drag flag ("scene is 40% longer than benchmark with falling
  engagement"), "skippable" probability, memorability score
- ★ Narrative function: setup, payoff, conflict escalation, character-arc beat
- ★ Novelty vs cliché (embedding distance to the benchmark library of similar scenes)

### 5.4 Per song
- **Audio:** tempo, key, mode, energy, danceability, valence, instrumentation, voice timbre,
  ★ hook strength (repetition, melodic memorability), ★ chorus timing (seconds to the hook),
  ★ similarity to past chartbusters (embedding), mix quality (loudness, clarity), originality
- **Lyrics:** transcribed + translated, theme, imagery, rhyme density, emotional arc,
  ★ singability / chant-ability, ★ quotable lines, explicitness flag
- **Video:** aesthetics, location diversity, color, choreography energy and sync to beat (★ beat-cut
  alignment), lead star presence %, costume/scale (crowd size, set grandeur), VFX
- **Context:** placement in the narrative (situational vs forced), ★ "speed-breaker" risk
  (engagement before/after), song type (intro song, duet, item, sad, montage, celebration)
- **Scores:** audio / lyrics / video / placement → overall song score + "why it works"
- ★ Predicted streaming / reel virality potential

### 5.5 Per character / person
- Screen time, dialogue time, number of scenes, first appearance time, lead rank
- Emotional range (distinct nuances expressed), performance intensity, ★ charisma/"screen
  presence" proxy (audience-emotion lift when on screen)
- Hero vs villain role, ★ villain strength (a strong villain raises hero payoff)
- Credits role(s), TMDB popularity, track record (from AuraPredictor tables)

### 5.6 Per movie
- Runtime, scene count, song count + placement map, fight count, comedy minutes
- **Emotional arc** (★ classified into the six arc shapes: rags-to-riches, tragedy, man-in-a-hole,
  Icarus, Cinderella, Oedipus), peak count, ★ emotional variety index
- **Interval hook strength**, **climax payoff**, ★ first-act grip (first 20 min engagement),
  ★ second-half drop, ★ sagging-middle detection
- Lead screen time %, hero–villain balance, ★ heroine agency/screen time
- Dialogue density, language mix, ★ star "elevation moments" count, ★ whistle moments count
- Craft: cinematography, editing pace, BGM, sound design, VFX averages
- ★ Family-friendliness / certification risk (violence, gore, language, sensuality), ★ repeat-value
- ★ Comparable films (nearest neighbours in the feature space) with their box office
- Overall **virtual audience rating (0–10)** + rationale + what worked / what didn't
- Cast & crew from credits with TMDB resolution and track records

### 5.7 Other recommended signals (prediction value)
- ★ **Trailer/teaser alignment:** if a trailer is supplied, which scenes it promised vs what the
  film delivers (expectation gap is a big predictor of word of mouth)
- ★ Release context (via AuraPredictor): competition, holiday, language/market
- ★ Pre-release social buzz (from AuraSocialMediaService) as a separate feature group
- ★ Regional appeal signals: dialect, local references, cultural/religious elements
- ★ Rewatch/meme potential: number of quotable lines, reel-worthy 30 s windows
- ★ Technical quality: audio clarity, dialogue intelligibility under BGM, color consistency, shot
  stability

---

## 6. Virtual Audience model

A fused model that maps the multimodal signals to *predicted audience response*:

1. **Heuristic v1:** a weighted combination of arousal, emotional change rate, star presence,
   novelty, music energy, dialogue impact, and pacing vs the scene-type norm, plus fatigue
   (engagement decays over long low-arousal stretches and recovers on peaks).
2. **LLM-judge v1:** per scene, Claude receives keyframes, the transcript, audio tags and the numeric
   signals, and returns the induced emotion, predicted reactions and a rubric score, with reasons.
3. **Calibrated v2:** with social-validation and human-annotation data, train a gradient-boosted
   model (CatBoost, consistent with AuraPredictor) on scene/song features → observed audience
   reception. Report Spearman ρ against held-out movies.

Outputs: engagement curve, reaction probabilities, per-scene/song/movie scores with
explanations, plus a "what worked / what didn't" narrative.

---

## 7. Social validation loop (AuraSocialMediaService)

1. Pick a released movie that is present in `tracked_releases`. Gather its posts from `x_posts`,
   `instagram_posts`, `reddit_posts` and `youtube_comments` (the release window and later).
2. **Link posts to targets** (movie / song / scene / character / dialogue): song titles and lyric
   quotes (fuzzy plus transliteration), dialogue quotes, YouTube comment timestamps on song or
   trailer videos, character names, scene descriptions matched by embedding, and LLM
   disambiguation. Each link carries a confidence.
3. **Audience reception per target:** sentiment (reuse the AuraSentimentAnalyser approach and the
   formula in the AuraSocialMediaService README), volume, emotion mix, and engagement (likes,
   views).
4. **Compare:** predicted vs observed rank correlation (movie level across films, song level,
   scene level within a film), calibration plots, and the biggest misses. The fusion weights and
   the audience model are tuned with these.

---

## 8. AuraPredictor integration

- `predictor_features` table + `GET /api/movies/{id}/features` + a JSON export, with a versioned
  schema documented in `docs/FEATURES.md`.
- Feature groups: content (scene/emotion/arc), music, star and crew (people + track records),
  craft, audience-model outputs, and social (post-release only; flagged so it is never used as a
  pre-release feature).
- Expose the mapping to AuraPredictor's `/v1/predict/upcoming` inputs (genre, leadActor,
  director, musicDirector, runtime…) so a single click sends a movie to AuraPredictor and shows
  its revenue band.

---

## 9. UX / UI design

**Design language: "Screening Room".** A dark, cinematic, calm interface where the film is the hero
and the data is there, elegant and legible, when you want it.

- **Theme:** near-black warm graphite (`#0B0B0F` base, layered surfaces `#13131A` / `#1B1B24`),
  a single warm accent (amber-gold `#F5B841`) for focus, and an emotion palette that holds up
  in dark mode and for color-blind users (joy amber, love rose, sadness blue, fear violet, anger
  red, surprise cyan, disgust olive, heroism gold, tension orange, calm teal, boredom grey).
  A light theme is also provided.
- **Type:** Inter (UI) + JetBrains Mono (timecodes/numbers, tabular), plus one display face for
  titles (e.g. "Fraunces" or "Instrument Serif"). An 8-pt spacing grid, generous negative space,
  soft 12–16 px radii, subtle glass and blur only on overlays.
- **Motion:** 150–250 ms ease-out, values animate smoothly (number tickers, morphing radar), and
  `prefers-reduced-motion` is respected.
- **Accessibility:** WCAG AA contrast, full keyboard control, focus rings, no meaning carried by
  color alone (icons + labels).

### Pages
1. **Library:** poster grid (TMDB art), analysis status, headline scores, search/filter, and
   "Analyze new movie" (path input + profile + language hint).
2. **Analysis Monitor:** live stage DAG with progress, ETA, logs and per-stage results preview;
   resume/retry/re-run stage.
3. **Screening Room (core):**
   - The center is the video player (proxy), with an optional overlay of face boxes + names +
     per-face emotion chips and a subtitle overlay (original or English).
   - The right rail has live panels: the **Current Scene card** (type badges, genre, emotion score
     ring, audience vs expressed emotion), the **Emotion Radar** (families, with nuances shown as
     a sunburst when you drill in), **On Screen** (face thumbnails, lead badge, speaking
     indicator), the **Live Transcript** (Zoom-style speaker avatars, karaoke-highlighted words,
     impact chips), and **Lyrics** during songs.
   - The bottom is a multi-track timeline like an editor (zoomable, scrubbable, click to seek):
     scene strip colored by dominant emotion, emotion stream graph, engagement curve with
     predicted reaction markers, speaker lanes, character presence lanes, song/BGM lanes, audio
     event markers, cut-rate and motion sparkline, and a thumbnail filmstrip on hover.
   - **Feedback:** on any metric, "👍 looks right / ✏️ correct it" writes to `annotations`.
   - **Shortcuts:** space, J/K/L, ←/→ shot, ⇧←/→ scene, [ ] zoom, T transcript, F faces, M metrics.
4. **Movie Report:** hero header (poster, rating ring, verdict), emotional arc, act structure,
   key-segment rubric cards (hero intro, interval, climax…), what worked / what didn't, songs
   summary, cast & crew strength, comparable films, and a predictor-ready feature summary.
   Export to PDF.
5. **Scenes Explorer:** filterable table/grid by type, emotion, score, character, with a
   side-by-side mini player.
6. **Songs:** a card per song with four sub-scores (audio/lyrics/video/placement), a lyrics view,
   a music features radar, and a play-the-song button.
7. **Cast & Crew:** people from credits + TMDB, screen time, emotional range, track record, and
   identity correction (merge/split clusters, rename).
8. **Validation:** predicted vs social reception (scatter, rank correlation, biggest misses), and
   post samples linked to scenes/songs.
9. **Compare:** two or more movies with overlaid arcs and feature deltas.
10. **Director Studio:** drop a clip / song / BGM, pick a scene type, get a rubric score vs the
    benchmark library, and compare takes A/B.
11. **Settings:** data dir, models, LLM provider/keys (stored securely and never echoed), profiles,
    cost dashboard.

---

## 10. Repository layout (target)

```
AuraMovieMetrics/
  CLAUDE.md                     # auto-loaded context for every Claude Code session
  docs/  PLAN.md  PROMPTS.md  PROGRESS.md  FEATURES.md  API.md  DESIGN.md
  backend/
    pyproject.toml  uv.lock  alembic.ini
    amm/
      api/          # FastAPI routers
      core/         # config, logging, db session, storage paths
      db/           # SQLAlchemy models, alembic migrations
      pipeline/     # orchestrator, stage base class, registry
      stages/       # one module per stage (ingest, shots, scenes, asr, faces, …)
      ml/           # model loaders/wrappers (lazy, device-aware, cached)
      llm/          # provider abstraction, prompts/, cache, cost tracking
      services/     # tmdb, social, predictor, media
      taxonomy/     # emotions.yaml, scene_types.yaml, rubrics/*.yaml
      cli.py        # `amm` CLI: serve, worker, analyze, rerun-stage, export
    tests/  fixtures/ (tiny CC-licensed clips, generated test media)
  frontend/
    package.json  vite.config.ts  tailwind.config.ts
    src/ app/ pages/ components/ features/ (screening-room, timeline, …) lib/ styles/
  scripts/   Makefile   .env.example
```

---

## 11. Engineering principles

- **Never modify the source movie file.** Read only, and record the hash.
- **Every stage is idempotent, resumable and versioned** (`stage_version` + `config_hash`). Change one
  stage and re-run only what depends on it.
- **Lazy-load and unload models.** Only one heavy model is in memory at a time (18 GB budget).
- **All thresholds and weights live in config/taxonomy files**, not code.
- **Explainability:** every score stores its inputs and a short rationale.
- **Secrets** come from `.env` / env vars (`AMM_*`, `ANTHROPIC_API_KEY`, `TMDB_API_READ_ACCESS_TOKEN`,
  `HF_TOKEN`, `AURA_DB_URL`). Never commit them and never log them.
- **Tests:** unit tests per stage on synthetic or tiny fixture media, contract tests for the API,
  and Playwright smoke tests for key pages.
- **Docs are kept current:** `PROGRESS.md` is updated at the end of every prompt.
