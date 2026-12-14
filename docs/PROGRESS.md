# AuraMovieMetrics — Progress Tracker

> **Every session updates this file at the end of its prompt.** It is the hand-off between
> sessions: the next prompt reads only this file, `CLAUDE.md` and `docs/PLAN.md`, not the chat
> history.

## Status board

| # | Feature | Status | Date | Commit |
|---|---|---|---|---|
| P00 | Plan, prompts, tracker | ✅ done | 2026-12-13 | — |
| P01 | Foundation | ⚠️ done (ffmpeg not yet installed) | 2026-12-14 | 11f948c |
| P02 | Design system + shell + Library | ⬜ todo | | |
| P03 | Orchestrator + Ingest + Analysis Monitor | ⬜ todo | | |
| P04 | Screening Room v1 (player + timeline) | ⬜ todo | | |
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
- **Missing: ffmpeg.** Run `brew install ffmpeg` (P01 doctor checks this).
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
  - Run `brew install ffmpeg` (required from P03 on); health turns green after that.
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
