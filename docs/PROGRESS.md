# AuraMovieMetrics — Progress Tracker

> **Every session updates this file at the end of its prompt.** It is the hand-off between
> sessions: the next prompt reads only this file, `CLAUDE.md` and `docs/PLAN.md`, not the chat
> history.

## Status board

| # | Feature | Status | Date | Commit |
|---|---|---|---|---|
| P00 | Plan, prompts, tracker | ✅ done | 2026-12-13 | — |
| P01 | Foundation | ✅ done | 2026-12-14 | 11f948c |
| P02 | Design system + shell + Library | ✅ done | 2026-12-14 | 9f17f5f |
| P03 | Orchestrator + Ingest + Analysis Monitor | ✅ done | 2026-12-15 | f276583 |
| P04 | Screening Room v1 (player + timeline) | 🟨 in progress | 2026-12-15 | branch `p04-screening-room` (WIP) |
| P05 | Shots & scenes | ⬜ todo | | |
| P06 | Audio analysis | ⬜ todo | | |
| P07 | ASR / translation / diarization | ⬜ todo | | |
| P08 | Credits OCR + TMDB | ⬜ todo | | |
| P09 | Faces + identity + leads | ⬜ todo | | |
| P10 | Active speaker / named transcript | ⬜ todo | | |
| P11 | Emotion engine | ⬜ todo | | |
| P12 | Visual & cinematography | ⬜ todo | | |
| P13 | LLM scene understanding | ⬜ todo | | |
| P14 | Virtual Audience + scores + rubrics | ⬜ todo | | |
| P15 | Songs module | ⬜ todo | | |
| P16 | Screening Room v2 | ⬜ todo | | |
| P17 | Movie Report + explorer pages | ⬜ todo | | |
| P18 | Social validation | ⬜ todo | | |
| P19 | AuraPredictor export + Compare | ⬜ todo | | |
| P20 | Director Studio | ⬜ todo | | |
| P21 | Hardening & polish | ⬜ todo | | |

Legend: ⬜ todo · 🟨 in progress · ✅ done · ⚠️ done with caveats (see notes)

## Environment facts (verified 2026-12-13)

- Machine: Apple M3 Pro, 18 GB unified memory, arm64, macOS (Darwin 23.3).
- Available: Homebrew, `uv`, Node 24, `psql`, Ollama (`/usr/local/bin/ollama`).
  System Python is 3.14, so **pin 3.11 via uv** for ML wheels.
- ffmpeg 9.1 installed via Homebrew (2026-12-14, `/opt/homebrew/bin/ffmpeg`).
- Sibling projects in `../`: AuraPredictor (Python, FastAPI :8082, CatBoost, shared `aura` Postgres,
  `movie_prediction_features`), AuraSocialMediaService (Java; tables `x_posts`,
  `instagram_posts`, `reddit_posts`, `youtube_videos`, `youtube_comments`, `tracked_releases`,
  `managed_entities`, `entity_keywords`), AuraSentimentAnalyser, AuraService, aura-llm (Ollama
  wrapper).
- Target market: Indian films (Telugu/Tamil/Hindi/…), per AuraPredictor.

## Decisions log

| Date | Decision | Why |
|---|---|---|
| 2026-12-13 | Python 3.11 FastAPI backend + React/TS/Vite frontend; replace the Maven skeleton | The ML ecosystem is Python; the UI needs a custom timeline |
| 2026-12-13 | Shared `aura` Postgres, own schema `movie_metrics`; dense series in parquet | Integrates with AuraPredictor and the social data; keeps the DB lean |
| 2026-12-13 | Postgres-backed job queue (no Redis) | Fewer moving parts; resumable stages |
| 2026-12-13 | Expressed vs induced (audience) emotion kept separate; hierarchical taxonomy | Audience reaction ≠ on-screen emotion |
| 2026-12-13 | LLM provider abstraction: Claude (Sonnet 5.5 per scene, Opus 5.5 synthesis) + Ollama fallback | Quality + an offline path; cost-capped and cached |
| 2026-12-14 | Tables are declared without a schema; every connection sets `search_path = <AMM_DB_SCHEMA>, public` | Keeps the schema configurable (tests migrate into throwaway `amm_test_*` schemas). Foreign read-only tables must always be written `public.<table>` |
| 2026-12-14 | `AURA_DB_URL` / TMDB token fall back to `../AuraPredictor/config/secrets.properties` when unset | One source of truth for the shared DB URL; no secrets copied into this repo |
| 2026-12-14 | pgvector not installed on the local PG 14, so `face_tracks.embedding` is `real[]` (numpy similarity). Migration 0001 enables `vector` and converts the column automatically if the extension is available | P01 asks for graceful fallback. To switch later: `brew install pgvector`, then a new migration that `CREATE EXTENSION vector` + `ALTER … TYPE vector(512)` |
| 2026-12-14 | Alembic `include_object` only considers tables in our metadata | The shared `aura` DB holds other services' tables; autogenerate must never propose dropping them |
| 2026-12-14 | Frontend dev server on **127.0.0.1:5180** (not Vite's default 5173) | `aura-radix` already runs Vite on 127.0.0.1:5173 |
| 2026-12-14 | Tailwind 3.4 (JS config) rather than v4 | Matches PLAN §10's `tailwind.config.ts` layout; revisit in P02 if wanted |
| 2026-12-14 | torch is not a P01 dependency; `device` reports `cpu` + `mps_capable` until an ML prompt adds torch | Keeps the base install light |
| 2026-12-14 | Stay on Tailwind 3.4; tokens live in TS (`src/design/tokens.ts`, `emotions.ts`) and a Tailwind plugin emits them as CSS variables for `.dark` / `.light` | One source that tests can check for WCAG AA; alpha-capable `rgb(var(--x) / a)` tokens; no reason to migrate to v4 mid-build |
| 2026-12-14 | Emotion palette re-tuned per theme; `emotions.yaml` gains `color_light` (loader validates it). Joy moved off the UI accent (it was identical) and heroism got a deeper gold | One hex cannot pass on both near-black and paper. Searched + validated (Machado CVD, OKLab ΔE): adjacent pairs in a fixed `EMOTION_STACK_ORDER` ≥ 10.8 under protan/deutan, every color ≥ 3:1 on every surface. All-pairs separation is impossible with 12 hues, so color is always paired with icon + label (DESIGN.md §3) |
| 2026-12-14 | Library/job API contract defined in `docs/API.md` and served by MSW (dev only, MSW 3 Vite plugin in `worker-only` mode, `apply: 'serve'`) until P03 | Lets the UI be built and tested before the backend endpoints exist; `/api/health` still passes through to the real backend. P03 implements the same contract |
| 2026-12-14 | Mock seed library uses fictional titles | Never shows a real film next to invented scores |
| 2026-12-14 | Library filters/sort/view live in URL search params | Shareable, back-button friendly, testable |
| 2026-12-14 | Playwright runs against the installed Google Chrome (`channel: 'chrome'`); `PW_BUNDLED=1` uses Playwright's Chromium | Avoids a 150 MB browser download; Chrome is already on the machine |
| 2026-12-14 | ESLint: `_`-prefixed unused vars allowed; fast-refresh rule off in `components/ui` + `lib` (shadcn co-exports); non-null assertions allowed in tests | Conventional; keeps `make lint` at zero warnings |
| 2026-12-15 | The prompt's single "Ingest stage" is split into 5 versioned stages: `ingest` (validate, fast hash, ffprobe, subtitles/chapters) → `proxy` → `thumbnails`, and `ingest` → `audio` → `waveform` | Each output can be skipped, rerun and resumed on its own (e.g. a proxy setting change doesn't redo the WAVs), and the DAG has real parallel branches for the monitor |
| 2026-12-15 | Queue = `jobs` rows claimed with `FOR UPDATE SKIP LOCKED` (one active job per movie) + per-job heartbeat; a job whose worker pid is dead (same host) or whose heartbeat is older than `stale_after_s` is re-queued and resumes | No Redis; a crashed worker never strands a job |
| 2026-12-15 | "One gpu-heavy stage at a time" = a Postgres advisory lock (`crc32("amm:gpu-heavy:<schema>")`) held for the stage's run | Works across any number of worker processes; released automatically if a worker dies |
| 2026-12-15 | Skip rule: stage fingerprint = sha256(name, version, effective profile config, upstream fingerprints); skip when a done run has the same fingerprint and `outputs_ok` | A version bump or config change upstream cascades downstream automatically |
| 2026-12-15 | New table `job_events` (migration 0002) for the log/stage/job event stream; `stage_runs` gains `message`/`attempts` and a unique `(job_id, stage)`; `jobs.cancel_requested`; `movies.file_hash` becomes a unique partial index | SSE resume by event id; per-stage retries; dedup enforced by the DB |
| 2026-12-15 | Resume granularity is the stage (with in-stage checkpoints where a stage has sub-steps); an interrupted proxy encode restarts that encode | Chunked/segmented encoding adds complexity for a ~1 min step (14.8 min film at 13.7× realtime); revisit if long films make it painful |
| 2026-12-15 | Proxy = h264_videotoolbox (`-q:v`, profile-configurable) with libx264 CRF fallback; keyframe forced every 1 s; display-aspect-corrected, never upscaled, tv range + yuv420p | Hardware encoding is ~14× realtime on the M3 Pro; full-range MJPEG sources otherwise produce a yuvj420p file some browsers reject |
| 2026-12-15 | MSW mocks are **off by default** in `npm run dev` (opt-in `VITE_API_MOCKS=on`); Vitest and Playwright smoke still run on the mock | The real API now exists; UI tests stay fast and backend-free |
| 2026-12-15 | Test media: synthetic ffmpeg clips (generated) + Blender's *Sintel* (CC BY 3.0) downloaded by `scripts/fetch_test_media.sh` (trailer by default, the 1.18 GB film with `--full`) | Real-world container/subtitle/chapter variety with a redistributable license; never the user's personal files |
| 2026-12-15 | `amm worker --once` returns after one claim attempt even when the queue is empty | Makes the CLI testable and scriptable (cron/CI) |

## Hand-off notes (latest first)

<!-- Each prompt appends a block like this:
### P0X — <name> (YYYY-MM-DD)
- Built: …
- Key files: …
- How to run / verify: …
- Deviations from plan: …
- Known issues / TODO carried forward: …
- Metrics recorded (runtime, accuracy spot-checks, cost): …
-->

### P04 — Screening Room v1 (2026-12-15, IN PROGRESS: stopped at the usage limit)
- Branch `p04-screening-room` (WIP commit, **not merged**).
- Done + verified:
  - **Backend**: `amm/services/series.py` (parquet series format `t` + value columns, power-of-two
    ladder `bucket = native_dt·2^level` aligned to absolute multiples, min/max/mean downsampling,
    LRU read cache, `write_series()` + `metric_series` upsert for later stages),
    `amm/services/segments.py` (generic Segment over shot/scene/song/utterance/audio_event/bgm_cue/
    face_track + chapter/subtitle from ingest outputs, WebVTT parser), `amm/api/timeline.py`
    (`GET /movies/{id}/series/catalog`, `/series?keys=a,b,prefix.*&from&to&resolution&columns`,
    `/segments?kinds=…&from&to&subtitle_track&limit`; typed pydantic schemas; strong ETag + 304,
    `Cache-Control: private, no-cache`, gzip). `pyarrow` added. `tests/test_timeline.py` (13 tests).
    Backend: ruff + format + mypy strict clean, full pytest green (103).
  - **Frontend (typechecks, `tsc -b` clean)**: `features/timeline/math.ts` + `math.test.ts` (20 Vitest
    tests green: viewport zoom/pan/clamp to 2 s, ticks, interval index, frame snapping, J/K/L shuttle,
    ladder tiles, waveform mipmap, stream stacking); `lib/api/timeline.ts`; `features/player/`
    (`media.ts` SyntheticMedia, `clock.ts` single rAF clock with throttled subscribers,
    `controller.ts` transport/frame-accurate seek/reverse shuttle/boundary jumps, `context.tsx`
    `usePlaybackTime(hz)`, `overlays.tsx` canvas overlay registry, `subtitle-overlay.tsx`,
    `controls.tsx`, `player.tsx`, `timecode.ts`); `features/timeline/` (`registry.ts` track types +
    track defs, `series-cache.ts` tile cache + API/memory sources, `thumbnails.ts`, `layout-store.ts`,
    `engine.ts`, `ruler.ts`, `tracks/types.ts`, `timeline.tsx`); `components/ui/menu.tsx`;
    `features/screening-room/prefs.ts`.
- Left to do:
  1. Built-in track defs (waveform, filmstrip, subtitles, chapters, shots, scenes, generic series
     from the catalog) in `features/timeline/tracks/`.
  2. Right-rail dock system + panels (Current Scene, Emotion, On Screen, Transcript, Lyrics, Audio,
     Debug) in `features/screening-room/panels/`, each on `usePlaybackTime()` with empty states.
  3. Screening page (layout, theater, metrics-follow mini player keeping the same <video>,
     shortcuts: Space J K L , . ←/→ ⇧←/→ [ ] \ < > C W P ⇧F M ⇧M); swap `ScreeningPage` in the router;
     update the shortcuts dialog + DESIGN.md §7.
  4. `/dev/timeline` lab (synthetic 3 h film, 12 tracks, fps meter) for the 60 fps check.
  5. MSW handlers for series/segments + demo media script (`e2e/make-demo-media.mjs`, ffmpeg
     testsrc 160x90, cached + gitignored; a 15 min clip encodes in ~3 s, 2.5 h in ~30 s).
  6. Vitest for engine/controller/layout, Playwright test (seek → playhead sync), `make lint`,
     run on Sintel (movie 1), docs/API.md section, merge.
- Not run yet: ESLint/Prettier on the new frontend files; the UI has not been opened in a browser.

### P03 — Pipeline orchestrator + Ingest + Analysis Monitor (2026-12-15)
- Built:
  - **Orchestrator** (`backend/amm/pipeline/`): `Stage` base class (name, version, depends_on,
    pydantic config model, resource `gpu-heavy|cpu|io`, `run(ctx)` with progress/log/cancel,
    checkpoints, atomic outputs, safe paths that can never be the source file), DAG `Registry`,
    `profiles.yaml` (fast/standard/deep + pipeline settings: heartbeat, staleness, retry backoff,
    stage weights), Postgres queue (`SKIP LOCKED`, one active job per movie), `JobRunner` (skip
    when fingerprint unchanged, retries with exponential backoff, non-retryable errors, cancel
    within ~1 s incl. killing ffmpeg, graceful SIGINT/SIGTERM re-queue, crash resume with orphan
    reaping + stale-partial sweep, advisory-lock GPU slot, per-stage runtime/CPU/peak RSS
    (process + children)/realtime factor), `Worker` + CLI `amm worker [--once]`,
    `amm analyze`, `amm rerun --movie X --stage Y [--downstream]`, `amm cancel`, `amm jobs`.
  - **Stages** (`backend/amm/stages/`): `ingest` (validate, read-only checks, fast hash, ffprobe →
    `probe.json`, text subtitles → WebVTT + original, bitmap subs → .mks, chapters, hash-mismatch
    detection), `proxy` (H.264/AAC MP4, faststart, 1 s keyframes, 720p standard / 1080p deep,
    videotoolbox or x264), `audio` (16 kHz mono + 44.1 kHz stereo WAV), `thumbnails` (sprite sheets,
    1 thumb / 2 s, 10×10 tiles + `thumbs.vtt` with `#xywh`), `waveform` (audiowaveform-v2 JSON at
    50 and 2 peaks/s, numpy).
  - **API**: `POST/GET /api/movies`, `GET /api/movies/{id}` (+ `media` links), Range-enabled media
    endpoint confined to `AMM_DATA_DIR`, `POST /api/movies/{id}/rerun`, `GET /api/jobs[/{id}]`,
    `/logs`, SSE `/events` (snapshot/log/end, Last-Event-ID resume), cancel, retry,
    `GET /api/pipeline`. Contract in `docs/API.md`.
  - **Frontend**: Analyze dialog on the real API (409 duplicate → message + "Open it"; success →
    the movie's monitor), **Analysis Monitor** at `/analysis` (jobs rail + `?job=`) and
    `/movies/:id/analysis`: animated stage DAG (pending/running/done/skipped/failed/cancelled, flow
    animation, reduced-motion aware), overall progress + ETA + elapsed + live/polling indicator,
    per-stage bars with runtime/peak/tries/ETA, rerun menu (this stage / + downstream), two-step
    cancel, retry, rerun all, live log console (level filter, stage filter by selecting a node,
    follow/jump to latest), results preview (proxy player with subtitle tracks, thumbnails,
    chapters, waveform). Job indicator items link to the monitor. MSW mock mirrors all of it.
  - **Fixtures**: `backend/tests/fixtures/make_clips.py` (mkv/avi/mov/webm/silent + rejects),
    `scripts/fetch_test_media.sh` (Sintel CC BY 3.0, license in `backend/tests/fixtures/README.md`),
    `make fixtures`, `make worker`; `make dev` now also starts a worker.
- Key files: `backend/amm/pipeline/{stage,registry,profiles,profiles.yaml,queue,runner,worker}.py`,
  `backend/amm/stages/*.py`, `backend/amm/services/{media,movies,jobs}.py`,
  `backend/amm/core/storage.py`, `backend/amm/api/{movies,jobs,deps}.py`,
  `backend/amm/db/migrations/versions/0002_pipeline_queue.py`,
  `backend/tests/{test_orchestrator,test_ingest,test_api_pipeline,test_pipeline_units}.py`,
  `frontend/src/features/analysis/*`, `frontend/src/lib/api/jobs.ts`, `frontend/src/mocks/handlers.ts`.
- How to run / verify: `make migrate` (→ 0002), `make fixtures` (add `ARGS=--full` for the film),
  `make dev` (API + worker + UI), open http://127.0.0.1:5180 → Analyze new movie → absolute path.
  `make test`, `make lint`, `cd frontend && npm run e2e` (stop `make dev` first: Vite 8 allows one
  dev server per project).
- Verified 2026-12-15: `make lint` clean (ruff, format, mypy strict 54 files, eslint 0 warnings,
  tsc, prettier); backend **90** tests (orchestrator semantics: full run, skip, version bump,
  config change, missing outputs, retry, exhausted, non-retryable, cancel running/queued, crash +
  resume from checkpoint, stale heartbeat, graceful shutdown, SKIP LOCKED, one job per movie, GPU
  exclusivity, rerun ± downstream; ingest on mkv/avi/mov/webm/mp4 + rejects + dedup + hash
  mismatch + the real CC clip; API incl. Range/traversal/SSE); frontend **83** Vitest, Playwright
  smoke 5/5, `npm run build` OK.
- **Acceptance run (real UI, real worker), Sintel 1080p MKV (1.18 GB, 14:48, 10 subtitle
  tracks, 8 chapters), standard profile:**
  - Submitted from the Library dialog → redirected to the live monitor (SSE "Live").
  - `kill -9` of the worker mid-proxy (48%): job stayed `running`; restarting `amm worker`
    detected the dead pid, re-queued and resumed (attempt 2): ingest kept, the orphaned ffmpeg
    (still encoding) killed, proxy restarted, job **done**. Found + fixed: the killed encode left
    a `.proxy.*.partial.mp4`; resumes now sweep stale partials (regression test added).
  - Re-submitting the same path → 409 "Already in the library as “Sintel” (#1)" + "Open it".
  - Proxy plays in Chrome (seek to 5:00, 3 s of playback, 75 frames decoded, 10 subtitle
    tracks). Screenshot: `docs/screenshots/p03/analysis-monitor-sintel.jpg` (Sintel © Blender
    Foundation, CC BY 3.0).
  - Source file md5 unchanged after the run (`89b52d27…250f`).
- Deviations from plan: see the 2026-12-15 decisions (5 stages, job_events, advisory-lock GPU slot,
  stage-level resume for the proxy, mocks opt-in, `--once`).
- Known issues / TODO carried forward:
  - The proxy is large: 502 MB for 14:48 (~4.5 Mbit/s at 1688×720, videotoolbox q 62). Fine
    locally; lower `videotoolbox_quality` in `profiles.yaml` if disk gets tight (a 2.5 h film ≈
    5 GB proxy + 1.8 GB WAVs).
  - Interrupted proxy encodes restart from 0 (see decisions).
  - Orphan detection by pid only works on the same host; other hosts rely on the heartbeat
    timeout (`stale_after_s`, 30 s).
  - No GPU-heavy stage exists yet; the slot is exercised by tests only (first real one: P06/P07).
  - In a background browser tab Chrome defers media loading, so automated checks of the player
    need a focused or headless browser.
  - Bundle-size warning from P02 still stands (P21).
- Metrics recorded (Sintel 1080p, M3 Pro, standard profile): ingest 0.5 s (fast hash of 1.18 GB
  in 16 sampled chunks; peak 77 MB) · proxy 64.8 s = **13.7× realtime** (h264_videotoolbox,
  1688×720, peak 275 MB incl. ffmpeg) · audio 2.0 s (two WAVs, 181 MB) · thumbnails 5.8 s (444
  thumbs on 5 sheets) · waveform 0.02 s (44,402 + 1,777 peaks) · total artifacts 695 MB. Job wall
  time 1 m 56 s including the kill/restart.

### P02 — Design system + app shell + Library (2026-12-14)
- Built:
  - **Design system "Screening Room"** documented in `docs/DESIGN.md`. Tokens (surfaces, text,
    accent, status, borders, emotion palette with nuance shades, spacing, radii, shadows, motion,
    z-layers), a dark default plus a light theme (toggle, persisted, no flash on load). Fonts are
    self-hosted (Inter, JetBrains Mono, Fraunces display), and reduced motion works via the OS
    setting or an in-app toggle.
  - **Component library** in `src/components/ui` (Radix, shadcn-style): Button, IconButton, Input +
    Field, Select, Tabs, Tooltip, Popover, Dialog, Sheet, Toast/Toaster, Badge, EmotionChip
    (+ EmotionIcon), ScoreRing, Sparkline, Meter, Skeleton, EmptyState, Kbd, DataTable (sortable,
    virtualized, keyboard rows), Card, Timecode, Avatar. The gallery at **`/dev/ui`** renders every
    section in dark + light side by side.
  - **App shell**: a collapsible left nav (⌘B), a top bar with breadcrumbs (movie titles resolved),
    the global job indicator (polling, popover with progress/stage/ETA, a toast on completion), a
    theme toggle, the ⌘K command palette (pages, movies, actions), a `?` shortcuts dialog, "G then
    X" navigation, N = analyze, / = search, a skip link, and a 404 page. There are route skeletons
    for every PLAN §9 page: `/library`, `/analysis`, `/movies/:id/{screening,report,scenes,songs,
    cast,analysis}`, `/compare`, `/studio`, `/validation`, `/settings`, `/settings/health` (the P01
    health page moved here), and `/dev/ui` (code-split).
  - **Library**: a poster grid and list (DataTable) toggle, debounced search, status/language/year
    filters, sort + order, all stored in the URL. Cards show the poster (TMDB, or generated key art
    from the dominant emotions), title, year, runtime, languages, status, rating ring, verdict and
    an emotion mix. There are skeleton, empty, error and no-match states, plus the **Analyze new
    movie** dialog (absolute path, profile fast/standard/deep, language hint, optional TMDB id; with
    client- and server-side validation mapped onto fields, and a toast with an "Open monitor"
    action).
  - **Typed API client** (`src/lib/api`) and **MSW mocks** (`src/mocks`) for the contract in
    `docs/API.md`.
  - Backend: `emotions.yaml` has the new colors plus `color_light`, and the loader and tests are
    updated.
- Key files: `frontend/src/design/{tokens,emotions}.ts`, `frontend/tailwind.config.ts`,
  `frontend/src/styles/index.css`, `frontend/src/components/{ui,shell,layout}/`,
  `frontend/src/features/library/`, `frontend/src/pages/{planned-pages.tsx,dev-ui/}`,
  `frontend/src/app/{router.tsx,nav.ts}`, `frontend/src/lib/{api/,color.ts,store.ts,theme.tsx}`,
  `frontend/src/mocks/`, `frontend/e2e/`, `frontend/playwright.config.ts`, `docs/DESIGN.md`,
  `docs/API.md`.
- How to run / verify: `make dev`, then http://127.0.0.1:5180 (mocks are on in dev, and the job in
  the indicator advances live). `make test` (backend 30, frontend 75 Vitest tests: tokens AA,
  palette contrast/CVD/YAML sync, components, Library integration, shell/palette/shortcuts).
  `make lint`. `cd frontend && npm run e2e` (5 Playwright smoke tests, starting Vite on :5181) and
  `npm run screenshots` (writes `docs/screenshots/p02/*.jpg`).
- Verified 2026-12-14: `make test` green, `make lint` green (0 warnings), `npm run build` OK, and
  Playwright smoke 5/5 green. The screenshots in **`docs/screenshots/p02/`** were reviewed: Library
  grid at 1280/1440/1920 × dark/light, list view at 1440 × dark/light, the Analyze dialog, the
  command palette, and the full `/dev/ui` at 1920. Layout fixes made after review: toolbar fit at
  1280, list columns fit at 1440, 5/6/8 grid columns at 1280/1440/1920.
- Deviations from plan: see the 2026-12-14 decisions (palette re-tune + `color_light`, TS tokens,
  MSW contract, Chrome channel). The Analysis Monitor and movie pages are skeletons, as planned
  (their prompts are named on each page).
- Known issues / TODO carried forward:
  - **P03:** implement `GET/POST /api/movies` and `GET /api/jobs?status=active` per `docs/API.md`,
    then turn the mocks off (`VITE_API_MOCKS=off` or remove `enableMocks` in `src/main.tsx`). Also
    add `GET /api/movies/:id` (breadcrumbs currently resolve titles from the cached list).
  - The main JS bundle is 557 kB (179 kB gzip), above Vite's warning threshold; consider
    route-level code-splitting in P21.
  - Portaled overlays (tooltip/popover/dialog) in `/dev/ui` follow the app theme, not the gallery
    column.
  - TMDB posters are not wired yet (`poster_url` is always null in the mocks) → P08.
- Metrics recorded: palette validation (DESIGN.md §3). Worst adjacent CVD ΔE: 11.1 dark / 10.8
  light. Worst normal ΔE: 19.8. Lowest emotion contrast: 3.89:1 dark (fear), 3.05:1 light (joy).
  Text tokens ≥ 4.58:1.

### P01 — Foundation (2026-12-14)
- Built: Maven skeleton removed (and the IntelliJ `.idea/` files, now gitignored); Python/Node/data/
  model-cache `.gitignore`. `backend/` (uv, Python 3.11.18, ruff, mypy strict, pytest) with package
  `amm` in the PLAN §10 layout; FastAPI `/api/health` (versions, DB + migration + pgvector state,
  ffmpeg, device, disk, which secrets are present without their values); pydantic-settings config
  with `SecretStr` + a log filter that masks secrets; SQLAlchemy 2 models for all 20 PLAN §3 tables
  plus Alembic migration `0001`; typer CLI `amm serve | worker (stub) | db upgrade | doctor`; taxonomy
  `emotions.yaml` (12 families, 62 nuances, colors, valence/arousal priors, scope) and
  `scene_types.yaml` (24 scene types in 6 groups + 9 genres) with a strict pydantic loader.
  `frontend/`: Vite 8 + React 18 + TS strict (incl. `noUncheckedIndexedAccess`,
  `exactOptionalPropertyTypes`), Tailwind 3, TanStack Query/Router, Zustand, Vitest + Testing
  Library, ESLint 10 + Prettier, `/api` proxy to :8090, and a System health page. Root `Makefile`.
- Key files: `backend/amm/core/{config,db,system,logging}.py`, `backend/amm/api/health.py`,
  `backend/amm/db/{models,types}.py`, `backend/amm/db/migrations/versions/0001_initial_core_tables.py`,
  `backend/amm/cli.py`, `backend/amm/taxonomy/*`, `frontend/src/pages/HealthPage.tsx`,
  `frontend/vite.config.ts`, `Makefile`, `.env.example`.
- How to run / verify: `make setup && make migrate && make dev`, then open http://127.0.0.1:5180
  (API at http://127.0.0.1:8090/api/health). `make test`, `make lint`, `make doctor`.
- Verified 2026-12-14: `make setup`, `make migrate` (schema `movie_metrics` at `0001` in the
  shared `aura` DB), `make test` (backend 29 passed, including a real upgrade/insert/downgrade
  round-trip in a throwaway schema; frontend 4 passed), `make lint` clean, `npm run build` OK,
  `make dev` serves the page and `/api/health` through the Vite proxy. Health is **degraded only
  because ffmpeg is missing**. Doctor shows ✗ ffmpeg → `brew install ffmpeg`, ! pgvector (fallback),
  ! ANTHROPIC_API_KEY / HF_TOKEN missing, ✓ DB, migrations, TMDB token (via the AuraPredictor
  fallback), Apple Silicon, 71 GB free.
- Deviations from plan: see the 2026-12-14 decisions (search_path schema, port 5180, Tailwind 3,
  secrets fallback, pgvector fallback). Library versions: FastAPI 0.168, SQLAlchemy 2.1.10,
  Alembic 1.20, Pydantic 2.14, Vite 8, TypeScript 6, Vitest 5.
- Known issues / TODO carried forward:
  - ffmpeg 9.1 installed 2026-12-14 after the P01 commit: `make doctor` passes and `/api/health` is `ok`.
  - Add `ANTHROPIC_API_KEY` and `HF_TOKEN` to `.env` before P07/P13.
  - Optional: `brew install pgvector` + a conversion migration (see decisions).
  - Disk: 71 GB free, and doctor warns below 50 GB. A 2.5 h film with stems and a proxy needs about
    10–20 GB, so consider pointing `AMM_DATA_DIR` at a bigger volume.
  - `amm worker` is a stub (P03).
- Metrics recorded: n/a (no media yet).

### P00 — Planning (2026-12-13)
- Built: docs/PLAN.md (architecture, metrics catalog, UI design), docs/PROMPTS.md (P01–P21),
  this tracker, and CLAUDE.md (session protocol).
- Next: run **P01**. Before that, run `brew install ffmpeg` and have the `aura` DB URL, a TMDB
  token, a HuggingFace token (accept the pyannote model terms) and an Anthropic API key ready
  for `.env`.
