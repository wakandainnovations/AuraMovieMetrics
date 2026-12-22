# AuraMovieMetrics — Build Prompts

Give these to Claude Code **one at a time, in order**. Each prompt stands on its own: the session
reads `CLAUDE.md` automatically, and that file tells it to read `docs/PLAN.md` and
`docs/PROGRESS.md` first. You never need to paste history.

**Shortcut:** typing `Run prompt P07 from docs/PROMPTS.md` works just as well as pasting the full
text.

Every prompt implicitly includes the **Session Protocol** in `CLAUDE.md` (read the plan and
progress → build → test → update PROGRESS.md → commit).

| # | Feature | Depends on |
|---|---|---|
| P01 | Foundation: monorepo, backend + frontend skeletons, DB, config | — |
| P02 | Design system + app shell + Library page | P01 |
| P03 | Pipeline orchestrator + Ingest stage + Analysis Monitor | P01, P02 |
| P04 | Screening Room v1: player + multi-track timeline engine | P03 |
| P05 | Shots & scenes segmentation | P03 |
| P06 | Audio separation, audio classification & events, BGM cues | P03 |
| P07 | Transcription, translation, diarization | P06 |
| P08 | Credits OCR + TMDB cast & crew resolution | P03 |
| P09 | Faces: detect, track, cluster, identify, leads, screen time | P05, P08 |
| P10 | Active speaker → named transcript ("Zoom-style") | P07, P09 |
| P11 | Emotion engine: face, voice, text, fusion, taxonomy | P07, P09, P10 |
| P12 | Visual & cinematography features | P05 |
| P13 | LLM layer + scene understanding (types, genre, dialogue impact) | P05–P12 |
| P14 | Virtual Audience model + scene scores + rubrics | P13 |
| P15 | Songs module (audio, lyrics, video, placement, scores) | P06, P07, P12, P13 |
| P16 | Screening Room v2: all live panels, overlays, feedback | P04, P09–P15 |
| P17 | Movie Report, Scenes Explorer, Cast & Crew, Songs pages | P14, P15 |
| P18 | Social validation against AuraSocialMediaService | P14, P15 |
| P19 | AuraPredictor feature export + Compare page | P17 |
| P22 | Rating outlook (built 2026-12-22 from a direct request; no prompt text) | P14, P19 |
| P23 | Audience personas: data, traits, monthly rebuild | P18, P22 |
| P24 | Film archetypes + freshness (the "overdue type" effect) | P13, P23 |
| P25 | Persona rating: pick a persona, get its rating | P22, P23, P24 |
| P26 | Persona track record: monthly forward checks | P25 |
| P27 | Director Studio (clips, rubrics, benchmarks, A/B takes) | P14, P15, P19 |
| P28 | Hardening: full-film E2E run, performance, polish, docs | all |

---

## P01 — Foundation

```
Build prompt P01 (Foundation) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first (read docs/PLAN.md and docs/PROGRESS.md).

Goal: a clean monorepo with a working Python backend, React frontend, DB schema and dev tooling.

1. Remove the placeholder Maven skeleton (pom.xml, src/main/java/com/lit/fire/flame/App.java,
   src/test/..., .mvn/) – this project is Python + TypeScript per docs/PLAN.md §2.1. Update
   .gitignore for Python, Node, data dirs, .env, model caches.
2. backend/ with uv + Python 3.11 (pyproject, ruff, mypy, pytest). Package `amm` with the layout in
   PLAN.md §10. FastAPI app (`amm serve`, port 8090) with /api/health returning versions, DB status,
   ffmpeg availability, device (mps/cpu), and free disk in AMM_DATA_DIR.
3. Config via pydantic-settings reading .env (provide .env.example with AMM_DATA_DIR,
   AURA_DB_URL, AMM_DB_SCHEMA=movie_metrics, ANTHROPIC_API_KEY, TMDB_API_READ_ACCESS_TOKEN,
   HF_TOKEN, OLLAMA_BASE_URL, AMM_LLM_PROVIDER). Never log secrets. The DB is the shared `aura`
   Postgres (same one AuraPredictor uses: check ../AuraPredictor/config for the URL format, do not
   copy secrets into this repo); everything of ours lives in schema `movie_metrics`.
4. SQLAlchemy 2 models + Alembic initial migration for the core tables in PLAN.md §3 (movies,
   jobs, stage_runs, shots, scenes, people, credits, face_tracks, characters, utterances, songs,
   audio_events, bgm_cues, metric_series, movie_scorecards, predictor_features, social_links,
   validation_results, annotations, llm_calls). Enable pgvector if available (fall back gracefully
   and record that in PROGRESS.md).
5. `amm` CLI (typer): serve, worker (stub), db upgrade, doctor (checks ffmpeg, DB, tokens present,
   MPS, disk). If ffmpeg is missing, doctor prints `brew install ffmpeg`.
6. frontend/ with Vite + React 18 + TS (strict), Tailwind, TanStack Query/Router, Zustand,
   Vitest, ESLint/Prettier, a proxy to the backend, and a placeholder page that calls /api/health.
7. Root Makefile: setup, dev (backend + frontend concurrently), test, lint, fmt, migrate, doctor.
8. Taxonomy files: backend/amm/taxonomy/emotions.yaml and scene_types.yaml populated from
   PLAN.md §4.1 and §5.3, with a loader + tests validating them.

Acceptance: `make setup && make migrate && make dev` works; /api/health is green; `make test`
passes (backend + frontend); doctor output is clear. Update PROGRESS.md and commit.
```

---

## P02 — Design System, App Shell, Library

```
Build prompt P02 (Design system + app shell + Library) for AuraMovieMetrics. Follow the Session
Protocol in CLAUDE.md first.

Act as a senior product designer + front-end engineer. Implement the "Screening Room" design
language from docs/PLAN.md §9 and write docs/DESIGN.md documenting it.

1. Design tokens (CSS variables + Tailwind theme): surfaces, text, accent, the emotion palette
   (one color per emotion family, checked for AA contrast on dark and light surfaces and
   distinguishable under deuteranopia; generate shades for nuances), spacing, radii, shadows, motion
   durations/easings, z-layers. Dark default + light theme toggle. Fonts: Inter, JetBrains Mono
   (tabular numerics for timecodes), and one display serif for titles. Self-host them.
2. Component library (Radix-based, shadcn-style, in src/components/ui): Button, IconButton,
   Input, Select, Tabs, Tooltip, Popover, Dialog, Sheet, Toast, Badge, Chip (emotion chip with
   intensity bar), ScoreRing (animated 0–100), Sparkline, Meter, Skeleton, EmptyState, Kbd,
   DataTable (sortable, virtualized), Card, Timecode, Avatar (face thumb with lead badge +
   speaking pulse). Storybook-like gallery route /dev/ui to view all components.
3. App shell: collapsible left nav (Library, Analysis, Compare, Director Studio, Validation,
   Settings), a command palette (⌘K), a top bar with breadcrumbs, a global job indicator, and a
   theme toggle. Route skeletons for every page in PLAN.md §9.
4. Library page: poster grid + list toggle, search, filters (status, language, year), sort, cards
   showing poster/title/year/runtime/status/overall rating ring, and an "Analyze new movie"
   dialog (absolute file path, language hint, profile fast/standard/deep, optional TMDB id).
   Use typed API client + MSW mocks until P03 provides the real endpoints.
5. Micro-interactions: hover lift on cards, skeleton loading, toasts, reduced-motion support.

Acceptance: /dev/ui renders all components in both themes; Library looks production-grade at
1280, 1440 and 1920 widths; Vitest component tests; a Playwright smoke test. Update PROGRESS.md
(include screenshots path if captured) and commit.
```

---

## P03 — Pipeline Orchestrator, Ingest, Analysis Monitor

```
Build prompt P03 (Pipeline orchestrator + Ingest + Analysis Monitor) for AuraMovieMetrics. Follow
the Session Protocol in CLAUDE.md first.

1. Orchestrator (backend/amm/pipeline): Stage base class (name, version, depends_on, config
   model, resource class "gpu-heavy"|"cpu"|"io", run(ctx) with progress callback, outputs). DAG
   registry; per-movie job creation; Postgres queue with SKIP LOCKED; `amm worker` processes;
   at most one gpu-heavy stage at a time; checkpointing; retries with backoff; cancel; resume;
   `amm rerun --movie X --stage Y [--downstream]`; skip when stage_version + config_hash
   unchanged. Each stage records runtime and peak memory. Analysis profiles fast/standard/deep in
   config.
2. Progress streaming: SSE endpoint /api/jobs/{id}/events (stage status, %, ETA, log lines).
3. Ingest stage: validate the path (exists, readable, a real video, never write to the source),
   compute a fast hash (size + sampled chunks) for dedup, run ffprobe (all streams, chapters,
   embedded subtitles → keep them), then create a browser-safe proxy (H.264 720p/1080p CRF, AAC,
   faststart, keyframe every 1 s for precise seeking), a 16 kHz mono WAV + a 44.1 kHz stereo WAV,
   thumbnail sprite sheets (1 thumb/2 s) + WebVTT index, and waveform peaks JSON (audiowaveform
   or numpy). Use hardware encoding (videotoolbox) when available.
4. API: POST /api/movies (path, options) → movie + job; GET /api/movies, /api/movies/{id},
   media endpoints with HTTP Range (proxy, sprites, waveform, audio stems later). Path safety:
   only serve files inside AMM_DATA_DIR.
5. Frontend: wire the Library "Analyze" dialog to the real API. Build the Analysis Monitor page:
   an animated stage DAG/timeline (pending/running/done/failed/skipped), overall ETA, per-stage
   progress bars, live log console, and retry/rerun/cancel controls. Global job indicator in
   the top bar.
6. Test fixtures: script to generate synthetic test clips with ffmpeg (color bars + tone +
   TTS-free beeps, multiple formats: mkv/avi/mov/webm) + a tiny real CC-BY clip downloaded by a
   script (document its license). Tests for orchestrator semantics (resume, skip, retry, version
   bump) and ingest on all formats.

Acceptance: ingest a real movie file end-to-end from the UI; the proxy plays in the browser;
re-submitting the same file dedups; killing the worker mid-run then restarting resumes. Update
PROGRESS.md and commit.
```

---

## P04 — Screening Room v1 (Player + Timeline Engine)

```
Build prompt P04 (Screening Room v1) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first.

Build the core playback experience that every later metric plugs into.

1. Generic time-series API: GET /api/movies/{id}/series?keys=...&from=&to=&resolution= returning
   downsampled data (min/max/mean per bucket) from parquet via the metric_series index; GET
   /api/movies/{id}/segments?kinds=scene,shot,song,utterance,... for interval data. Typed
   response schemas; caching headers.
2. Player: custom controls on <video> (proxy), frame-accurate seek, J/K/L, ←/→ by shot (once
   shots exist), playback rate, fullscreen/theater mode, subtitle overlay slot, canvas overlay slot
   (for face boxes later), and a picture-in-picture-like "metrics follow" mode.
3. Timeline engine (src/features/timeline): zoomable (wheel/pinch, [ ]), pannable, virtualized
   multi-track canvas/SVG renderer with a playhead synced to video time (requestAnimationFrame,
   no React re-render per frame), click/drag to seek, hover thumbnail preview from the sprite
   sheet, and a track registry so later prompts just register a track type: "segments" (colored
   blocks with labels), "line/area" (series), "stream" (stacked emotion stream graph), "markers"
   (events), "lanes" (per-person presence). Tracks are reorderable, collapsible and toggleable;
   layout persists per user.
4. Right rail framework: a dockable panel system (Current Scene, Emotion, On Screen, Transcript,
   Lyrics, Audio, Debug), with each panel subscribing to a shared `usePlaybackTime()` store at a
   throttled rate. Panels show tasteful empty states until their data exists.
5. Initial tracks: waveform, thumbnail filmstrip, embedded-subtitle track if present.
6. Performance: 60 fps playhead with 10+ tracks on a 3 h film; memoized series windows.

Acceptance: open any ingested movie → smooth playback, scrubbing with thumbnail previews,
zooming from the full film down to 2 s windows, all shortcuts working. Vitest for timeline math;
Playwright test seeks and verifies playhead sync. Update PROGRESS.md and commit.
```

---

## P05 — Shots & Scenes

```
Build prompt P05 (Shot & scene segmentation) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first.

1. Stage `shots`: TransNetV2 (fallback: PySceneDetect AdaptiveDetector), handling fades/dissolves;
   pick 3 keyframes per shot (start/mid/sharpest) and save JPEG + small WebP; per-shot basic
   stats (duration, brightness, saturation). Store in `shots`.
2. Stage `shot_embeddings`: SigLIP/OpenCLIP image embeddings per keyframe (MPS), stored in
   pgvector/npz.
3. Stage `scenes`: group shots into scenes using visual similarity, temporal constraints, audio
   continuity (after P06 exists; design the hook now), and transcript continuity (after P07; hook).
   Tunable in config; output scene boundaries with a confidence. Later P13 will let the LLM
   review merges/splits, so leave an `refine_scenes` extension point.
4. Detect opening credits/title card and end credits regions (text density + dark background +
   scrolling detection) and mark them, because P08 uses them.
5. API + UI: shots and scenes tracks on the timeline (scene strip with alternating tones; shot
   ticks), ←/→ jump by shot, ⇧←/→ by scene, and a Current Scene panel showing index, timecodes,
   duration and keyframe strip. Human correction: split/merge scene at the playhead (writes to
   annotations and re-derives scenes).
6. Evaluation: script to compare against a hand-labeled boundary file (precision/recall @ ±1 s);
   create a labeling format in docs and a label file for the fixture clip.

Acceptance: a full movie produces plausible shots/scenes; navigation by shot/scene works;
tests pass. Record shot/scene counts and runtime in PROGRESS.md and commit.
```

---

## P06 — Audio: Separation, Classification, Events, BGM

```
Build prompt P06 (Audio analysis) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first.

1. Stage `audio_separation`: Demucs htdemucs_ft in overlapping chunks (memory-safe on 18 GB),
   producing stems vocals / drums / bass / other, plus derived "dialogue" (vocals in non-song
   regions) and "music" (sum of non-vocal stems). Save FLAC; register as servable media.
2. Stage `audio_segmentation`: per-frame class {speech, singing, music, speech-over-music, effects,
   silence} via inaSpeechSegmenter + PANNs/BEATs singing/music tags; smooth with an HMM/median
   filter; output segments.
3. Stage `audio_events`: PANNs/AST AudioSet tagging at 1 Hz on the mix and effects stem; keep a
   curated movie-relevant label map (explosion, gunshot, punch, crowd, cheering, whistle,
   applause, laughter, crying, scream, siren, vehicle, rain, thunder, temple bells, drums...).
4. Stage `audio_features`: loudness (LUFS short-term), dynamic range, spectral flux/onset rate,
   music energy, tempo track, silence ratio, dialogue intelligibility proxy (dialogue stem vs
   music stem SNR in speech regions). Store as series.
5. Stage `bgm_cues`: segment background score cues, embed them (CLAP/OpenL3), and cluster recurring
   motifs → theme_ids (hero theme / villain theme are assigned later when linked to characters in
   P11/P13). Mark "BGM drops" (sudden energy rise after a low).
6. UI: audio tracks (class segments, loudness line, music-energy area, event markers with icons,
   BGM cue lane with theme colors); an Audio panel with a stem solo/mute mixer (Web Audio,
   synchronized to the video) so you can listen to dialogue-only or music-only.

Acceptance: stems play in sync; songs are visibly separated from dialogue regions; event markers
align with obvious moments (spot-check 10 and record results). Tests + PROGRESS.md + commit.
```

---

## P07 — Transcription, Translation, Diarization

```
Build prompt P07 (Speech: ASR, translation, diarization) for AuraMovieMetrics. Follow the Session
Protocol in CLAUDE.md first.

1. Stage `asr`: mlx-whisper large-v3 (fallback faster-whisper) on the dialogue stem for speech
   regions, and separately on the vocals stem for singing regions (marked as lyrics, consumed by
   P15). Language detection per segment (Indian films: Telugu/Tamil/Hindi/Kannada/Malayalam +
   English code-mixing); word-level timestamps (WhisperX-style alignment where available);
   hallucination guards (no-speech prob, compression ratio, repetition filter, VAD gating).
   Keep the original-script text + romanized transliteration.
2. Stage `translate`: English translation per utterance (Whisper translate or LLM via the
   provider abstraction stub; if P13 is not built yet, implement a minimal provider interface now
   and record it in PROGRESS.md). Batch by scene for context; cache.
3. Stage `diarization`: pyannote 3.1 on the dialogue stem (HF_TOKEN), mapping speaker clusters onto
   utterances; handle overlaps; split utterances at speaker changes.
4. Embedded subtitles from ingest (if any) are used as a quality check / fallback (report WER-ish
   agreement).
5. Store in `utterances`. API: transcript endpoint with pagination by time.
6. UI: Transcript panel (auto-scroll, karaoke word highlight, original/English toggle, click a
   line to seek, search), a subtitle overlay on the player (original/English/off), and speaker
   lanes on the timeline (Speaker 1..N for now; P10 names them).

Acceptance: a full movie transcript with readable English; subtitles sync within ~300 ms;
speaker turns look right on a spot-checked scene. Tests + PROGRESS.md + commit.
```

---

## P08 — Credits OCR + TMDB Cast & Crew

```
Build prompt P08 (Credits + TMDB) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first.

1. Stage `credits_ocr`: in the opening/end credit regions from P05 (plus title cards throughout),
   sample frames (dedupe near-identical frames, handle scrolling credits by stitching), and OCR
   with Apple Vision via `ocrmac` (fallback PaddleOCR/EasyOCR for Indic scripts). Keep text with
   positions and timecodes.
2. Stage `credits_parse`: LLM-assisted (provider interface) structuring into roles: cast with
   billing order, director, producers, production house, music director/composer, lyricists,
   singers (per song where shown), cinematographer (DOP), editor, art director, choreographers,
   stunt/action directors, VFX, sound design, costume, writer/dialogue, distributors. Normalize
   names and merge OCR variants.
3. Stage `tmdb_enrich`: find the movie (title/year/language; or the user-given tmdb_id); fetch
   credits, posters, backdrops, genres, keywords, cast profile images (cache images locally); match
   OCR people to TMDB people (fuzzy + transliteration). Pull track-record features from
   AuraPredictor's DB tables (actors_data_collection / india_movies_data_collection) read-only.
   Respect TMDB rate limits; token from env only.
4. Store `people` + `credits` with a source and confidence for each, plus conflicts flagged for review.
5. UI: a Credits view (Cast & Crew page skeleton) showing role groups, photos, source badges
   (OCR/TMDB/manual), and inline edit/confirm; the Library card gets the TMDB poster.

Acceptance: a released film yields a correct director, music director, DOP and top-billed cast
(spot-check against TMDB and record results). Tests with recorded TMDB fixtures (no live calls in
tests). PROGRESS.md + commit.
```

---

## P09 — Faces: Detect, Track, Cluster, Identify, Leads

```
Build prompt P09 (Face pipeline + identity + leads) for AuraMovieMetrics. Follow the Session
Protocol in CLAUDE.md first.

1. Stage `faces`: InsightFace buffalo_l (RetinaFace + ArcFace) at the profile's fps (default 4),
   batched on MPS/CoreML; store boxes, landmarks, quality (blur, pose, size), and embeddings;
   bbox series to parquet.
2. Stage `face_tracks`: tracker (ByteTrack/IoU + embedding) within shots; track-level embeddings
   from the best-quality faces.
3. Stage `face_clusters`: cluster tracks movie-wide (HDBSCAN on normalized embeddings + must-not-
   link for co-occurring tracks); handle makeup/age/beard variants with a re-merge pass.
4. Stage `identity`: match clusters to cast from P08 using TMDB profile photos (multiple images
   per person when available) → person_id with a confidence; unmatched clusters stay
   "Unknown #n". Character names come from TMDB credits + transcript mentions (name said while a
   face is on screen).
5. Stage `characters`: screen time, scenes present, first appearance, number of actors per
   frame/scene, and lead ranking (screen time × billing order × dialogue time); is_lead for the
   top hero/heroine/villain (role assignment finalized in P13).
6. API + UI: the "On Screen" panel (face thumbs, names, lead badge, count of people); a face-box
   overlay toggle (F) drawn on the canvas overlay with names; character presence lanes on the
   timeline; on the Cast & Crew page, a cluster review UI (merge/split/rename/assign person,
   showing sample faces), writing annotations and re-running identity.

Acceptance: leads are identified correctly on a released film (spot-check screen time against
intuition and record it); overlay boxes track faces during playback; cluster corrections persist.
Tests + PROGRESS.md + commit.
```

---

## P10 — Active Speaker → Named, Zoom-style Transcript

```
Build prompt P10 (Who is speaking) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first.

1. Stage `active_speaker`: Light-ASD/TalkNet on face tracks overlapping speech segments (crop
   face tracks, sync with audio); output a speaking probability per track per frame. Fallback
   heuristic: mouth landmark motion × speech presence.
2. Stage `speaker_identity`: link diarization clusters to persons by accumulating active-speaker
   evidence across the movie (Hungarian assignment with confidence); handle off-screen speakers
   (voice-over / narration) by voice-embedding similarity to already-named speakers; mark
   unresolved ones.
3. Update `utterances` with person_id/character + confidence; an API for "who said what".
4. UI: transcript lines with avatar, name and character (Zoom-like), a "speaking now" pulse on
   the On Screen panel and the overlay box, a per-person dialogue-time stat, speaker lanes renamed
   to people, and click-to-reassign a speaker (annotation → propagate to the same diarization
   cluster).
5. Per-person metrics: dialogue time, number of lines, words per minute, longest monologue.

Acceptance: on 3 spot-checked scenes the named speaker is right for most lines (record accuracy);
tests; PROGRESS.md; commit.
```

---

## P11 — Emotion Engine

```
Build prompt P11 (Emotion engine) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first. Implement docs/PLAN.md §4 exactly.

1. Stage `facial_emotion`: HSEmotion enet_b2_8 on face crops (from P09) → 8-class probabilities +
   valence/arousal per face per sampled frame; quality-gated (skip tiny/blurred/profile faces).
2. Stage `speech_emotion`: emotion2vec+ large per utterance on the dialogue stem + prosody
   (pitch mean/range, energy, speech rate, pauses, jitter/shimmer via parselmouth).
3. Stage `text_emotion`: multilingual GoEmotions-style classifier on the original + English text.
4. Mapping layer: map each model's labels into the hierarchical taxonomy (emotions.yaml) with
   documented mapping tables; nuances are derived from combinations (e.g. joy + high arousal →
   excitement; joy + low arousal + calm music → contentment/bliss; sadness + love context →
   longing). Intensity 0–100 is calibrated per source.
5. Stage `emotion_fusion`: expressed emotion per frame (face-weighted by size/centrality/
   speaking), per utterance (face + voice + text), and per scene (time-integrated + music mood
   from P06 + visual mood hook for P12). Store series: family probabilities, top nuance,
   intensity, valence, arousal. Every fused value keeps per-source contributions for explainability.
6. UI: an Emotion panel with an animated radar of the families (click a family → sunburst/bar of
   its nuances with %), source breakdown (face/voice/text/music) and valence/arousal dot; an
   emotion stream graph track and a valence line track; emotion chips on transcript lines and per
   face in the overlay.

Acceptance: obviously emotional scenes (fight, comedy, tearful) read correctly; spot-check 10
scenes and record the results in PROGRESS.md. Unit tests for mapping/fusion math. Commit.
```

---

## P12 — Visual & Cinematography Features

```
Build prompt P12 (Visual/cinematography) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first.

1. Stage `visual_tags`: SigLIP zero-shot over a curated, versioned tag bank (taxonomy/visual_tags.
   yaml): location (village, city street, temple, palace, forest, beach, office, house interior,
   college, police station, market, factory, foreign locale…), time of day, weather, crowd size,
   vehicles, weapons, fire/explosion, rain, slow-motion feel, VFX/CGI, dance, celebration,
   religious ritual, etc. Per shot, with scores.
2. Stage `cinematography`: shot scale (extreme close-up … extreme wide, from face size + model),
   camera angle (low-angle hero shots!), camera motion (static/pan/tilt/zoom/handheld/drone, from
   optical flow), motion energy (RAFT/Farneback at 2 fps), cut rate, color (palette, temperature,
   saturation, contrast, grading consistency per scene), lighting key (high/low key), symmetry/
   composition (rule-of-thirds), aesthetics score (LAION aesthetic predictor), sharpness/noise.
3. Stage `pose_energy`: RTMPose/MediaPipe pose on people in song and fight scenes (detected from
   audio class or tags) → choreography energy, synchronization between dancers, fight
   choreography intensity.
4. Visual mood vector feeding emotion fusion (P11 hook).
5. UI: tracks for cut rate, motion energy, brightness/color strip (a "movie barcode" of dominant
   colors), and aesthetics; a Debug panel showing current-shot tags and cinematography labels.

Acceptance: the movie barcode looks right; hero slow-mo low-angle shots get tagged in a known
intro scene (record it). Tests + PROGRESS.md + commit.
```

---

## P13 — LLM Layer + Scene Understanding

```
Build prompt P13 (LLM scene understanding) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first. Use the claude-api skill for correct, current Anthropic SDK usage.

1. backend/amm/llm: a provider abstraction (Claude via the Anthropic SDK: claude-sonnet-5-5 per
   scene, claude-opus-5-5 for movie-level; Ollama fallback), structured outputs validated by
   Pydantic (JSON schema/tool-use), retries, rate limiting, a content-hash response cache on disk
   + llm_calls table (tokens, cost, latency), prompt caching for the shared system prompt/
   taxonomy, and a per-movie budget cap with a dry-run cost estimate shown in the UI before
   running. Prompts are versioned files in llm/prompts/.
2. Stage `scene_understanding`: for each scene send 4–8 keyframes (downscaled), the named
   transcript (original + English), the audio class/event summary, the BGM cue/theme, characters
   present + lead flags, and the fused emotion/visual signals as evidence. Return: scene_types
   (multi-label from scene_types.yaml + confidence), genre mix, location/time, a 1–2 line summary,
   narrative function (setup/payoff/escalation…), expressed vs induced audience emotion (family +
   nuance + intensity + why), dialogue impact per notable line (punch/mass, humor, quotable,
   threat, emotional weight, exposition), tonality, and setup/payoff links to earlier scenes
   (send a rolling movie-so-far summary for context).
3. Stage `refine_scenes`: LLM suggests merges/splits where boundaries look wrong; apply above a
   confidence threshold and log the changes.
4. Stage `roles`: decide the hero, heroine, villain(s), and comic/supporting roles from the
   evidence; link BGM themes to characters (hero theme / villain theme); identify key segments:
   hero intro, hero build-up moments, villain intro, interval block, pre-climax, climax, songs.
5. Stage `movie_synthesis` (Opus): plot summary, act structure, themes, genre, tone, target
   audience, and a draft "what worked/what didn't".
6. UI: the Current Scene card shows type badges, genre mix bar, summary, narrative function, and
   impact chips on transcript lines; a scene-type track on the timeline; a cost dashboard in
   Settings.

Acceptance: on a released film the hero intro, interval and climax are found (record timecodes);
total LLM cost for a full film is recorded in PROGRESS.md. Tests use recorded LLM fixtures (no
live calls). Commit.
```

---

## P14 — Virtual Audience Model, Scene Scores, Rubrics

```
Build prompt P14 (Virtual Audience + scoring) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first. Implement docs/PLAN.md §6.

1. taxonomy/rubrics/*.yaml: one rubric per key scene type (hero intro, hero build-up, villain
   intro, villain build-up, interval block, climax, fight, song, comedy, emotional, romance, twist,
   opening). Each criterion has a weight, the signals it reads, and a target/benchmark range (e.g.
   hero intro: reveal delay, low-angle/slow-mo share, theme BGM drop, crowd reaction shots, punch
   line present, peak audience arousal, whistle probability).
2. Stage `audience_model`: per-second engagement (0–100) with fatigue/recovery dynamics,
   attention-drop risk, reaction probabilities (laugh, whistle/cheer, applause, gasp, tears,
   cringe, boredom), and an induced emotion series (fusing the LLM per-scene judgment with numeric
   signals).
3. Stage `scene_scores`: the headline emotion score (0–100) per scene, craft scores (pacing vs
   type norm, cinematography, BGM fit, sound, performance intensity, dialogue), rubric score for
   its type(s), memorability, drag flag and skippable probability, novelty vs benchmark
   (embedding distance), each with a short rationale and its contributing inputs.
4. Benchmark library scaffold: a table + CLI to mark analyzed movies as references (hit/average/
   flop from AuraPredictor data) so rubric targets can be learned later (P18/P27).
5. UI: the engagement curve track with reaction markers (icons), a score ring on the Current
   Scene card (animates as scenes change), an expandable "Why this score" breakdown, and "👍 / ✏️"
   feedback on each score (annotations).

Acceptance: engagement dips on obvious drag sections and peaks at mass/emotional moments
(record a spot-check); every score is explainable in the UI. Tests + PROGRESS.md + commit.
```

---

## P15 — Songs Module

```
Build prompt P15 (Songs) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md first.
Implement docs/PLAN.md §5.4.

1. Stage `songs_detect`: song segments from singing/music regions + scene types + lyrics
   presence; merge into full songs (handle songs interrupted by dialogue); background songs vs
   on-screen performance. Titles/singers/lyricist from credits, TMDB, and the LLM matching lyrics
   to known songs.
2. Stage `song_audio`: on the full mix and stems → tempo, key/mode, energy, danceability, valence,
   mood/genre tags (Essentia models), instrumentation, vocal timbre, structure (intro/verse/
   chorus/bridge via self-similarity), hook detection + time-to-hook + hook repetition count,
   melodic memorability proxy, mix loudness/clarity, CLAP embedding for similarity to the
   benchmark song library.
3. Stage `song_lyrics`: lyrics from the vocals-stem ASR (P07), cleaned + line-segmented +
   translated + transliterated; LLM analysis: theme, imagery, rhyme density, emotional arc,
   singability/chant-ability, quotable lines, cultural resonance.
4. Stage `song_video`: aesthetics, location diversity, color palette, choreography energy +
   beat-cut alignment (cuts vs beat grid), dancer sync, lead presence %, scale (crowd/sets), VFX.
5. Stage `song_scores`: audio / lyrics / video / placement (narrative fit, engagement before
   vs after = speed-breaker risk) → overall + "why it works / what to fix" + predicted virality.
6. UI: the Songs page (a card per song with 4 sub-score rings, a play button that jumps the player,
   lyrics with translation, music features radar, a structure bar with the hook highlighted), a
   Lyrics panel in the Screening Room with karaoke lines during songs, and a songs lane on the
   timeline.

Acceptance: all songs of a test film found with correct boundaries (±5 s; record it); scores
differ meaningfully between a chartbuster and a weak song. Tests + PROGRESS.md + commit.
```

---

## P16 — Screening Room v2

```
Build prompt P16 (Screening Room v2: the full live experience) for AuraMovieMetrics. Follow the
Session Protocol in CLAUDE.md first. Act as an expert product designer: this is the flagship screen.

1. Integrate every panel and track from P05–P15 into a cohesive layout with presets: "Watch"
   (minimal: video + slim emotion ribbon + subtitles), "Analyze" (full rail + timeline), "Audio"
   (audio-centric tracks + mixer), "Songs" (lyrics + song metrics), "Faces" (overlay + people).
   Smooth transitions between presets.
2. Live HUD option over the video: a small, elegant emotion score ring + top nuance + speaking
   person, auto-hiding.
3. Event "moments" feed: reaction peaks, punch lines, BGM drops, scene-type entries, with
   jump-to buttons.
4. Feedback mode: rate the current scene's emotion yourself (quick 1–5 + emotion picker) to
   build ground truth; show model vs your rating; an annotations list with export.
5. Deep links (?t=, scene, song), shareable timestamps, a keyboard-shortcut help overlay (?),
   and remembered layout.
6. Visual QA pass: spacing, typography, color consistency, empty/loading/error states, 60 fps
   checks with all tracks on a 3 h film, responsive down to 1280 px, and a11y audit (axe).

Acceptance: watching a film in the Screening Room feels polished and every metric is visible
and in sync; Playwright visual snapshots for each preset. PROGRESS.md + commit.
```

---

## P17 — Movie Report & Explorer Pages

```
Build prompt P17 (Movie Report, Scenes Explorer, Cast & Crew, Songs pages) for AuraMovieMetrics.
Follow the Session Protocol in CLAUDE.md first.

1. Stage `movie_scorecard`: the movie-level metrics from PLAN.md §5.6: emotional arc + six-shape
   classification, peaks, variety index, first-act grip, sagging middle, second-half drop,
   interval hook strength, climax payoff, lead/hero–villain balance, elevation/whistle moment
   counts, song placement map, craft averages, certification risk, repeat value, and the overall
   virtual-audience rating (0–10) with rationale, what worked/what didn't, and segment rubric cards.
2. Movie Report page: an editorial hero header (backdrop, poster, rating ring, verdict line),
   arc chart with annotated peaks, act structure, segment rubric cards, songs summary, cast &
   crew strength with track records, and comparable films (nearest neighbours once 2+ movies
   exist). Export to PDF (print stylesheet or server-side render).
3. Scenes Explorer: a virtualized table/grid with filters (type, emotion family/nuance, score
   range, character, song/fight/comedy), sorting, and a mini player preview on hover/select.
4. Cast & Crew page: completed (people, roles, screen/dialogue time, emotional range, presence
   timeline, track record) including the cluster review from P09.
5. Use the dataviz skill for all charts so they read as one system.

Acceptance: the report reads like an expert's screening notes and every number links back to
the moment in the film. Tests + PROGRESS.md + commit.
```

---

## P18 — Social Validation

```
Build prompt P18 (Validation against AuraSocialMediaService) for AuraMovieMetrics. Follow the
Session Protocol in CLAUDE.md first. Implement docs/PLAN.md §7.

1. Inspect the AuraSocialMediaService schema in the shared `aura` DB (x_posts, instagram_posts,
   reddit_posts, youtube_videos, youtube_comments, tracked_releases, managed_entities,
   entity_keywords) and ../AuraSocialMediaService/db/migration. Access read-only; document the
   mapping in docs/FEATURES.md.
2. Link our movie to tracked_releases / managed_entities (title, year, TMDB id).
3. Stage/job `social_link`: link posts to movie / song / scene / character / dialogue targets
   (song titles + lyric quotes with transliteration-aware fuzzy match, dialogue quotes, YouTube
   comment timestamps on song/trailer videos, character names, embedding similarity to scene
   summaries, LLM disambiguation for ambiguous ones) with confidence; batch + cache; cost-capped.
4. Reception metrics per target: sentiment (reuse the formula in the AuraSocialMediaService
   README and check ../AuraSentimentAnalyser for an existing approach), volume, emotion mix,
   engagement-weighted score, and time profile.
5. Comparison: predicted vs observed (Spearman/Kendall, calibration, biggest misses) at movie
   (across movies), song and scene level; store validation_results; a tuner that refits fusion and
   audience-model weights on the annotations + validation data, with versioning and a
   before/after report.
6. Validation page: a scatter of predicted vs observed with hover → open in Screening Room, rank
   correlation cards, the misses list with sample linked posts, and the model version history.

Acceptance: a real released film with social data shows linked posts per song and the top scenes,
plus correlation numbers (record them in PROGRESS.md). Tests with fixture rows. Commit.
```

---

## P19 — AuraPredictor Export + Compare

```
Build prompt P19 (AuraPredictor integration + Compare page) for AuraMovieMetrics. Follow the
Session Protocol in CLAUDE.md first. Implement docs/PLAN.md §8.

1. Read ../AuraPredictor (README, aurapredictor/features/build_features.py, api/README.md) to
   align names and units. Define a versioned feature schema (content, music, star/crew, craft,
   audience-model, social [post-release only, flagged]) and write docs/FEATURES.md with every
   feature: definition, unit, range, source stage, pre/post-release availability.
2. Stage `predictor_export`: write predictor_features (JSONB + flattened view), plus scene-level
   and song-level feature tables; JSON/CSV/parquet export; API GET /api/movies/{id}/features.
3. "Send to AuraPredictor": map to /v1/predict/upcoming inputs (genre, lead actor, supporting
   actors, director, music director, runtime, language, release date/budget entered by the user)
   and show the returned revenue band per rating, using our virtual-audience rating to pick the
   band.
4. Compare page: select 2–4 movies → overlaid emotional arcs, engagement curves, scorecard deltas,
   song score comparison, and feature diff table.

Acceptance: a feature export for an analyzed film validates against the schema; AuraPredictor
call works when its server runs (graceful when it doesn't). Tests + PROGRESS.md + commit.
```

---

## Audience Personas (P23–P26)

A **persona** is a regional audience, such as Tamil, Telugu or South Indian. Inside each persona
are **sub-audiences** (mass, family, young urban and diaspora), which can disagree about the same
film. A persona predicts two things: the **rating** and the **chance of a hit**. They are
different targets, because a mass entertainer can be a blockbuster at 6/10. P26 checks each
persona every month against films released after it was built. A persona is built from two
sources:

- what that audience rated well and badly among films released in the **last 3 years**
  (AuraPredictor's tables)
- what its genuine posts say (AuraSocialMediaService's tables)

The user picks a persona, and the movie gets the rating *that audience* would likely give.
Personas are rebuilt every month, because the 3-year window moves. Earlier versions are kept, so
an old rating can always be explained.

**Enabled now:** South Indian, Tamil, Telugu, Kannada, Malayalam. **Defined but disabled until
there is test data:** Bollywood (Hindi) and North Indian.

**Data as of 2026-12-22 (all read-only):**

- **Rated films released 2023-12-22 to 2026-12-22** (`india_movies_data_collection`): Tamil 55
  (39 with ≥ 1000 votes), Telugu 75 (52), Kannada 53 (16) and Malayalam 71 (51).
  - Every film has its genre, its five lead actors, director, music director and a hit/avg/flop
    label.
  - Older films (2005 onward) are in `india_prev_movies_data_collection`. The freshness model in
    P24 needs that longer history.
- **Posts:** about 320k across the `*_all` tables (X, YouTube, Reddit, Instagram), 2009–2026,
  about 140 tracked films.
  - Posts carry `content_intent`, `author_type`, `sentiment_score`, `topic_category`,
    `predicted_region` and `language`. There is also `film_audience_feedback`, with aspect,
    polarity and share.
- **Coverage gap:** most posts are about films tracked from November 2026 on. Only about 3 of
  those films match a rated film by title.
  - So the "likes and dislikes" learned from ratings come mostly from the films.
  - Posts mainly supply hero, crew and genre support, emotional vocabulary and the current mood.
  - Each persona reports this coverage instead of hiding it.
- **Other inputs already in the tables:**
  - hype: trailer, teaser and song views and comments; views in the last 7 days before release
  - money: budget, revenue, revenue/budget and number_of_screens
  - context: release_event (festivals) and release dates (for clashes)
  - supporting cast: the billing order in `actors_data_collection`
  - who is talking: `language_audience` (super_spreader, viral_seed, brand_evangelist)
- **Not available:** age and gender. No table records them, so personas are not split by them.

**The rule for the freshness idea.** In roulette, a number that has not come up is *not* more
likely next round: every spin is independent. Film audiences are different, because they have
memory: they tire of a type that floods the market and reward one that is overdue, as with KGF
(hero-glorifying mass action), Baahubali (period kingdom epic) and Kanchana (horror-comedy).
P24 therefore treats freshness as a hypothesis to **measure on 20 years of releases**: it gets a
bonus, a cap and a saturation penalty, and is switched off for a persona where the history does
not support it. It never outweighs craft. A fresh idea that is badly made does not get the
bonus.

---

## P23 — Personas: Data, Traits, Monthly Rebuild

```
Build prompt P23 (Audience personas: data, traits, monthly rebuild) for AuraMovieMetrics. Follow
the Session Protocol in CLAUDE.md first. Read "Audience Personas (P23–P26)" in docs/PROMPTS.md,
the P18 and P22 hand-offs in docs/PROGRESS.md, and services/social_source.py, track_record.py
and aura_history.py.

1. Persona definitions in backend/amm/taxonomy/personas.yaml (pydantic-validated, versioned):
   - id, label, `enabled`, the languages (as the lowercase values used in
     india_movies_data_collection and the post tables), and the post regions (`predicted_region`:
     tamil_nadu, andhra_telangana, karnataka, kerala, diaspora_international).
   - Composite personas: South Indian = Tamil + Telugu + Kannada + Malayalam, weighted by
     `language_market_size` (configurable; equal weights as the fallback). Bollywood and North
     Indian are defined but `enabled: false`.
   - The window is 3 years before the build date, and the rebuild cadence is monthly.
   - Minimum counts: below them a trait is shown as "not enough data", never invented.
   - The "genuine post" filter:
     - Opinion posts: content_intent organic_opinion, by general_public.
     - Fan posts: fan_page and fan_amplified_promo, counted separately as fandom strength,
       never as opinion.
     - Excluded: official promo, press, trade, marketplace, irrelevant, bot_spam and
       is_promotional rows.
     - Rows with sentiment_category 'invalid' are dropped.
   - Sub-audiences inside each persona, defined in YAML from signals the posts carry:
     - mass: YouTube comments and X posts by general_public, high fandom share
     - young urban / critical: Reddit, and longer X posts about story_screenplay and
       direction_technical_craft
     - family: posts about family, children, festivals and "clean" content (LLM-tagged, cached,
       with recorded fixtures in tests)
     - diaspora: predicted_region diaspora_international
     A post can belong to more than one. Each sub-audience has its own minimum counts.
   - Recency weighting inside the 3-year window: an exponential decay with a half-life in YAML
     (default 12 months). Every trait stores both the weighted and the flat value.
2. Data layer (READ ONLY, always `public.<table>`, a READ ONLY transaction like social_source):
   - Films in the window, joined with their ratings. Truth order follows P22: IMDb truths, then
     rating_10 with ≥ 1000 votes, then hit_flop_avg.
   - Posts per language or region, linked to films, people and genres.
     - Link through `entity` ↔ tracked_releases, and through names of actors, directors and
       music directors in the text. Use the transliteration folding already in
       social_link / names.
     - Link a genre through the linked film's genre.
   - Supporting cast: from `actors_data_collection` billing (beyond the five leads), with
     comedians and character actors flagged by their role history.
   - Cross-language films: films from another language that this persona's audience watched and
     talked about (pan-India and dubbed releases), found through the posts' `language` and region
     against the film's language.
3. Fan wars and review bombing (run before any trait is computed):
   - Rival-fandom negativity: negative posts about hero A by authors whose other posts are fan
     posts for a rival hero B. Count them separately as "rival fan negativity", never as genuine
     dislike.
   - Coordinated bursts: many near-duplicate negative or positive posts in a short window, by
     new or low-history authors. Flag them and drop them from opinion counts.
   - Rating-side bombing: a film whose rating_10 is far below what its revenue, hit label and
     genuine sentiment suggest, with an unusual vote count for its size. Flag it, and give it
     lower weight in rating traits (the weight is in YAML).
   - Every flag stores its evidence and is shown on the persona page. Thresholds live in YAML.
4. Traits per persona. Each one stores its inputs, n and a short rationale (CLAUDE.md):
   - Rating base rate and spread for the window; the hit, average and flop shares. Hit and
     rating are separate targets: every like or dislike below is computed for both, and the
     persona page shows where they disagree ("rewarded at the box office, not in ratings").
   - Genre likes and dislikes:
     - The mean rating and hit rate per genre, relative to the persona's base rate, with
       shrinkage toward 0 for small n.
     - Positive and negative post counts and the share per genre.
     - The genre's release volume in the window, which shows saturation.
   - Hero support, for every lead actor with films or posts in the window: films, mean rating,
     hit rate, opinion-post volume, positive and negative counts, net sentiment, fandom-post
     volume, and the trend (last 12 months against earlier).
     - The same for directors and music directors.
     - Supporting cast and comedians: the same measures, with a lower minimum n.
     - Rival fan negativity (from step 3) is shown beside each hero, never mixed into net
       sentiment.
   - Cross-language taste: how this persona rates and talks about films from other languages,
     per source language. Example: Tamil audience on big Telugu releases.
   - Sensitive themes: politics, religion, caste, regional pride, violence, vulgarity and
     family-friendliness.
     - From post topics, an LLM theme tagger over genuine posts (cached; fixtures in tests), and
       cbfc_rating.
     - For each theme: whether this audience rewards or punishes it, with post counts and
       example posts.
     - The text states what the audience reacts to, not what it "is". No stereotypes, and no
       claim without counts.
   - Emotions and aspects: what this audience talks about and rewards. Use the topic_category
     mix (cast_performance, story_screenplay, music_songs, direction_technical_craft) and the
     film_audience_feedback aspects by polarity.
     - Use emotion words in genuine posts, mapped to our emotions.yaml taxonomy, through
       recorded LLM fixtures in tests.
   - Format preferences: runtime, songs, certificate (cbfc_rating), remakes against originals,
     and release timing (festivals), each relative to the base rate.
   - Release context: how clashes affect rating and hit rate for this persona. A clash is
     another big film (budget or screens above a YAML threshold) in the same language within
     ±7 days.
   - Each sub-audience gets its own genre likes, hero support, themes and emotions. The traits
     record where sub-audiences agree and where they split.
   - A short LLM-written profile: who this audience is, what it loves and what it punishes.
     - It is generated only from the computed traits, and cites them.
     - It is cached per persona version.
   - A coverage report: films, rated films, posts and genuine posts, the share of films with
     posts, posts per sub-audience, and how many posts the fan-war filter dropped.
5. Leakage guard: every trait can be computed `before=<date>` (as track_record does), so P25
   can fit on past films using only what was known before each release.
6. Versioned, immutable snapshots:
   - Store each build in persona_versions: id, persona_id, version stamp, window_start and
     window_end, traits JSON, coverage, the input hashes (personas.yaml and data counts),
     built_at and status.
   - Add an Alembic migration.
   - A rebuild never edits an old version. It records the diff from the previous one (for
     example: "horror-comedy +0.4", "hero X support down 12%").
7. Monthly rebuild:
   - `amm persona rebuild [--persona tamil] [--as-of YYYY-MM-DD]` builds personas.
   - A scheduler builds every enabled persona when the newest version is older than the
     cadence. It runs on backend start-up and then daily, as a P03 job, so it shows in the
     Analysis Monitor and is idempotent.
   - Also `amm persona list`, `amm persona show <id>` and `amm persona diff <id>`.
8. API: GET /personas, GET /personas/{id} (the latest version, or ?version=),
   GET /personas/{id}/versions, POST /personas/{id}/rebuild. Sub-audiences use
   ?segment=<id>. Document them in docs/API.md.
9. UI: a Personas page that lists the persona cards, plus a persona detail page showing:
   - the profile, and likes and dislikes as two ranked lists with the evidence
   - the hero, director and music director support tables, which can be sorted
   - genre trends, emotions and aspects, and coverage
   - a sub-audience switch (all, mass, young urban, family, diaspora) and a "where they split"
     panel
   - rating against hit: likes that differ between the two targets
   - cross-language taste, sensitive themes, release-clash effect, and supporting cast
   - fan-war and review-bombing flags, with their evidence
   - a "changed this month" panel
   Follow docs/DESIGN.md, and make it keyboard-first with WCAG AA contrast.
10. Tests:
   - Use a fixture schema for the post and film tables (social.yaml `source.schema` override),
     and recorded LLM fixtures.
   - Cover trait maths, shrinkage, the genuine filter, composite weighting, the `before=`
     leakage guard, version immutability, the scheduler deciding to rebuild or not, the API and
     the UI.
   - Also cover sub-audience assignment, recency weighting, fan-war and bombing detection,
     clash detection, cross-language linking, and rating against hit traits.

Acceptance: `amm persona rebuild` builds the 5 enabled personas on the real DB. PROGRESS
records, for each one:
- its top 5 likes and dislikes, for rating and for hit
- its top 5 supported heroes
- the biggest sub-audience split
- the number of posts the fan-war filter dropped, with 3 examples a person checks
- its coverage
A person checks that they are plausible. A second rebuild the same month is a no-op
unless --force is given. Tests + PROGRESS.md + commit.
```

---

## P24 — Film Archetypes and Freshness (the "overdue type" effect)

```
Build prompt P24 (Film archetypes and freshness) for AuraMovieMetrics. Follow the Session
Protocol in CLAUDE.md first. Read "Audience Personas (P23–P26)" in docs/PROMPTS.md and the P23
hand-off.

1. Archetype taxonomy in backend/amm/taxonomy/archetypes.yaml.
   - Archetypes are finer than genre. Examples:
     - hero-glorifying mass action, period or kingdom epic, mythological
     - horror-comedy, village or rural drama, gangster saga, investigative thriller
     - family entertainer, romantic comedy, sports underdog, social-message drama
     - sci-fi or fantasy, biopic, anthology
   - Each archetype has a definition, positive and negative cues, and example films.
   - A film can have up to 3 archetypes, each with a weight.
2. Tag historical films (2005 to today, enabled persona languages) from
   india_movies_data_collection and india_prev_movies_data_collection.
   - Use genre plus TMDB overview and keywords (the existing tmdb service, cached; recorded
     fixtures in tests), then the LLM layer with the taxonomy.
   - Store the archetype, its confidence and a one-line reason.
   - Cache by film and taxonomy version, so a re-run costs nothing.
   - Record the LLM cost in PROGRESS.
   - Also provide a manual override, like the other overrides.
3. Tag analysed films (ours) from the P13 scene understanding and movie synthesis, which is
   richer than metadata, through the same taxonomy.
4. Freshness per persona and archetype, as of a date:
   - Count the months since the last *successful* film of that archetype, and the release count
     in the last 12 and 36 months (saturation).
   - The freshness index rises with the gap and is capped.
   - Saturation lowers it: copies after a hit wear the novelty off.
   - All curve parameters live in YAML.
5. Validate on history, which is the core of this prompt:
   - For each past film, compute freshness from earlier films only.
   - Test whether it predicts the rating residual (the rating minus the persona's base rate)
     and the hit rate, per persona. Report the effect size, the CI and n.
   - If the effect is not credible for a persona, the freshness weight for that persona is set
     to 0 and the UI says so.
   - Spot-check the user's examples with the films as of their release: KGF, Baahubali and
     Kanchana. Record whether the model rated each one "overdue".
6. Hero image against archetype: for each lead actor, the archetypes of their films in the
   window and earlier. Measure how this persona (and each sub-audience) rates the actor's films
   *outside* their usual archetype, against inside it. Example: a mass hero in a quiet drama.
   - Store it as an "image break" trait per hero, shrunk for small n.
   - P25 uses it when a film puts its hero in an unusual archetype.
7. Persona traits gain an "Overdue / Saturated" board: archetypes ranked by freshness, each with
   its last hit, the gap and the recent volume. This goes into the next persona version.
8. API (GET /personas/{id}/freshness, GET /movies/{id}/archetypes) and UI: the board on the
   persona page, the hero image-break table, and the archetype chips on the movie page with
   their reasons.
9. Tests cover tagging with fixtures, the freshness maths, the leakage-free validation, the
   weight switching off when the effect is not credible, and the image-break trait.

Acceptance: archetypes are tagged for the enabled languages. PROGRESS records the validation
table (effect, CI and n per persona, for rating and for hit), the three spot-checks, and the 5
strongest image-break effects. Tests + PROGRESS.md + commit.
```

---

## P25 — Persona Rating: Select a Persona, Get Its Rating

```
Build prompt P25 (Persona rating) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first. Read "Audience Personas (P23–P26)" in docs/PROMPTS.md and the P22, P23 and P24 hand-offs.

1. Two outputs per persona, each built from the terms below, with their own weights:
   - the **rating** (IMDb-style, 1–10)
   - the **hit chance** (the probability of hit, average or flop, through the hit_flop_avg
     labels)
   The rating is the headline. The hit chance is shown beside it, and the UI explains when they
   disagree.
   The persona rating of a movie (services/persona_rating.py; weights and caps in
   taxonomy/persona_rating.yaml). It is a sum of explainable terms:
   - Base: the persona's base rate (P23).
   - Craft and quality: P22's mapped virtual-audience rating (acting, direction,
     cinematography, music, engagement, structure). Use P22's calibration when one is active,
     else its provisional mapping, and label it.
   - Taste fit: the match to the persona's genre and archetype likes and dislikes, its emotion
     and aspect preferences against our measured emotion arc and scene mix, and format
     (runtime, songs, certificate, remake).
   - Support: hero, director, music director and supporting cast or comedian support, from the
     persona's ratings and genuine posts, shrunk for small n. Rival fan negativity does not
     count against the hero.
   - Image break: P24's trait when the film puts its hero in an unusual archetype, as a bonus
     or a penalty.
   - Themes: the film's sensitive themes (from our scene understanding and synthesis) against
     the persona's rewards and punishments.
   - Cross-language: for a film in another language, the persona's cross-language taste for
     that source language.
   - Buzz: the movie's own pre-release posts for this persona (volume, positive and negative
     share). It is used only when the release date is in the future, or by passing
     `before=release`. Post-release posts are used for validation only (PLAN §7).
   - Hype and expectation: trailer, teaser and song views and comments, budget, the hero's
     scale, and the buzz volume set an expected level.
     - When craft falls short of that level, a disappointment penalty applies. This is fitted
       on history: does high hype with an average film lose rating?
     - When craft beats a low expectation, a sleeper bonus applies.
     - The penalty affects the rating more than the hit chance, because opening weekends are
       driven by hype.
   - Release context: a clash term when another big film releases within ±7 days, using the
     persona's clash trait, and festival timing.
   - Freshness: P24's overdue or saturated term for the movie's archetypes, with the
     persona-specific weight (0 when not validated).
   - Quality gate: support, buzz and freshness are scaled by a quality factor that comes from
     the craft term.
     - A badly made film does not get the full boost for a big hero or a fresh idea.
     - A well made fresh film gets all of it.
   - Sub-audiences: the same terms per sub-audience with their own traits. Combine them into
     the persona rating by their share of the persona's genuine posts (YAML can override).
2. Fit the weights per persona:
   - The base, taste, support and freshness terms need only metadata, so fit them now on every
     rated film in the persona's window, with traits computed `before` each release (no
     leakage). Use leave-one-out MAE against the base rate alone.
   - Fit the hit chance on the same films. Use log loss and accuracy against the persona's
     hit/avg/flop base shares.
   - Give films flagged for review bombing (P23) a lower weight.
   - Accept a weight set only when it beats the base rate. Otherwise keep the YAML defaults
     and say so.
   - The craft term's weight is fitted once enough analysed films have real ratings (P22
     calibration).
   - Fits are stored as model_versions (kind persona_rating), with activate and rollback as
     in P22.
3. Output for the selected persona:
   - the rating and its interval, the percentile within the persona, and the hit chance
   - per sub-audience: the rating, and where they split ("mass 7.4, young urban 6.1: the
     second half's pace")
   - hype: the expected level, the craft level, and the disappointment or sleeper term
   - similar films: the 3 films this persona rated highest and the 3 it rated lowest that are
     closest to this one (archetype, genre, hero scale, themes and runtime). Reuse
     services/comparables.py where it fits. Each one shows its real rating and why it is similar.
   - a breakdown of every term in points, with reasons
   - what this audience will love, what it will dislike, and what is missing *for this
     audience*: P22's improvements re-ranked by this persona's preferences
   - the persona version and the model version it was computed with
   Store each result with its inputs.
4. API:
   - GET /movies/{id}/outlook?persona=<id> (no persona is P22's language default)
   - GET /movies/{id}/personas, which gives the rating under every enabled persona
   - GET /personas/{id}/calibration
5. UI:
   - A persona selector on the Outlook tab (keyboard-accessible combobox; it remembers the last
     choice; it defaults to the movie's language persona).
   - The headline rating and breakdown update for the chosen persona.
   - A "Across audiences" panel shows the same film under all 5 personas side by side, with
     the terms that make them differ.
   - A sub-audience strip under the headline, the rating and hit chance side by side, a hype
     gauge (expected against delivered), and a similar-films row (posters, real ratings, why
     similar).
   - The persona chip links to the persona page (P23).
   - The Compare page gains a persona option.
6. Tests cover each term, the quality gate (a high-support, low-craft film is capped), leakage
   (no post or trait after the release), the fit accept and reject paths, the API and the UI.
   They also cover the hype penalty (high hype with average craft loses rating), the clash
   term, sub-audience combining, the hit chance, and similar-film selection.
   Use fixtures only.

Acceptance:
- Satyavan Savitri has a rating under all 5 personas, with readable breakdowns.
- PROGRESS records the per-persona leave-one-out MAE of the metadata terms against the base
  rate on the 3-year films, and the hit-chance log loss and accuracy against the base shares.
- PROGRESS records the 5 films with the biggest hype penalty, as a sanity check.
- The Outlook tab switches personas with the keyboard.

Tests + PROGRESS.md + commit.
```

---

## P26 — Persona Track Record: Monthly Forward Checks

```
Build prompt P26 (Persona track record) for AuraMovieMetrics. Follow the Session Protocol in
CLAUDE.md first. Read "Audience Personas (P23–P26)" in docs/PROMPTS.md and the P23–P25
hand-offs.

The question is whether each persona predicts films released *after* it was built. Back-tests
(P25) can overfit. Forward checks cannot.

1. Forward predictions:
   - On every monthly rebuild (P23 scheduler), each enabled persona predicts every film in its
     languages that releases in the next 60 days (from tracked_releases and
     india_movies_data_collection with future release dates).
   - Unanalysed films get the metadata-only terms (base, taste, support, freshness, hype and
     context). Films we have analysed also get craft.
   - Store each prediction as frozen in persona_predictions: persona and model versions, the
     film, the rating, the interval, the hit chance, the terms and predicted_at. Add a
     migration.
   - A prediction is never edited after release.
2. Scoring:
   - A daily job matches released films to real outcomes once they qualify. The rating needs
     the votes threshold from outlook.yaml. The hit label needs hit_flop_avg to be filled.
   - Each prediction is scored for absolute error, whether the interval covered the result,
     the hit-chance log loss and the hit accuracy.
   - Results are compared against a naive baseline (the persona's base rate and base shares)
     on the same films.
3. Track record per persona and sub-audience:
   - MAE, interval coverage, log loss and accuracy, per month and rolling over 6 months, plus
     the gain over the naive baseline.
   - The biggest hits and misses, each with the terms that drove them.
   - Drift alerts: when the rolling MAE gets worse for 2 months in a row, or the gain over the
     baseline turns negative, the persona page and the Analysis Monitor say so.
   - The P25 fit is then re-run with `--include-forward`, so forward-scored films join the
     training set. A new weight set is proposed, never auto-activated.
4. Reports from the persona the rating used:
   - The Outlook tab's persona chip shows "Persona accuracy: ±0.6 over 14 forward films".
   - "Not enough forward films yet" is shown until there are 8.
5. API (GET /personas/{id}/track-record, GET /personas/{id}/predictions) and UI:
   - a Track record section on the persona page: an accuracy chart over months against the
     baseline, a predictions table (predicted, actual, error, and the terms on expand), and
     the misses list
   - follow docs/DESIGN.md
6. CLI: `amm persona predict [--persona tamil]`, `amm persona score`,
   `amm persona track-record <id>`.
7. Tests cover freezing (no edits after release), the scoring maths, the baseline comparison,
   drift detection, the forward fit proposal, the API and the UI. Use fixtures only.

Acceptance:
- A rebuild writes forward predictions for the next 60 days of South Indian releases.
- Scoring works on a fixture film whose outcome arrives later.
- PROGRESS records how many forward films each persona has pending, and when the first ones
  can be scored.

Tests + PROGRESS.md + commit.
```

---

## P27 — Director Studio

```
Build prompt P27 (Director Studio) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md
first.

1. Clip mode pipeline: analyze a single take/scene/song/BGM/audio-only file quickly (the "fast"
   profile, reusing the stages; skip movie-wide stages; identity uses a project cast list or the
   faces the user tags).
2. Project concept: a director's project (in-production movie) groups clips with a declared
   scene type, intended emotion, and cast; clips can be versions/takes of the same scene.
3. Rubric scoring vs the benchmark library: for the declared scene type, compare to the
   reference scenes from hit films (P14 benchmark), showing percentile per criterion and the
   closest reference scenes (playable side by side).
4. Actionable feedback via the LLM: "BGM drop lands 1.2 s after the reveal; benchmarks land within
   0.3 s", "the punch line is masked by music (intelligibility 0.41)", "the low-angle share is
   low for a hero intro". Each item is tied to a timecode.
5. A/B takes: compare 2+ takes side by side (synced players, metric deltas, a recommended take
   with reasons). Also audio-only mode for hero/villain intro BGM and songs (audio + lyrics
   scoring).
6. Director Studio UI: drop zone/path input, project sidebar, clip cards, results view, and A/B view.

Acceptance: analyze a 2–4 minute clip in a few minutes with rubric feedback; an A/B comparison of
two clips works. Tests + PROGRESS.md + commit.
```

---

## P28 — Hardening & Polish

```
Build prompt P28 (Hardening) for AuraMovieMetrics. Follow the Session Protocol in CLAUDE.md first.

1. Full end-to-end run on 2–3 complete films (different languages); record per-stage runtime,
   memory, disk, LLM cost, and accuracy spot-checks in PROGRESS.md; tune profiles to meet the
   budget in PLAN.md §2.2.
2. Robustness: odd formats (VFR, interlaced, 10-bit HDR → tone-map for proxy, multiple audio
   tracks with a language pick, 5.1 downmix), corrupt segments, very long films, disk-full and
   OOM handling, and worker crash recovery.
3. Performance: profile the slow stages, batch sizes, MPS/CoreML conversion where it helps,
   parallelize the CPU stages, and incremental re-runs.
4. UX polish pass on every page; empty/error states; onboarding (first-run checklist: ffmpeg,
   tokens, models download with progress); Settings complete.
5. Docs: README (setup, models and licenses, hardware notes), docs/API.md (OpenAPI export),
   docs/FEATURES.md final, and a troubleshooting guide.
6. CI-ready: lint, type-check, unit, API contract and Playwright smoke tests in a single `make ci`.

Acceptance: `make ci` passes; a fresh-clone setup following the README works; PROGRESS.md marks
v1.0 complete with a known-issues list and next-steps (e.g. cloud GPU worker, multi-user auth
via AuraService, trailer-alignment feature). Commit.
```
