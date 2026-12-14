# AuraMovieMetrics

A "virtual audience" web app: it watches a movie (any format), measures emotions, scenes, people,
dialogue, songs and credits, replays the film with time-synced metrics, validates against
AuraSocialMediaService data, and exports features for AuraPredictor.

- Full plan: `docs/PLAN.md` · Build prompts: `docs/PROMPTS.md` · Status + hand-off: `docs/PROGRESS.md`
- Stack: Python 3.11 (uv) FastAPI backend in `backend/` (package `amm`); React + TS + Vite +
  Tailwind frontend in `frontend/`; shared Postgres `aura` DB, schema `movie_metrics`; per-movie
  artifacts in `$AMM_DATA_DIR`.

## Session Protocol (every build prompt)

1. Read `docs/PROGRESS.md` (status, decisions, hand-off notes) and the relevant sections of
   `docs/PLAN.md` before writing code. Check that the prompts this one depends on are done. If
   one is not, say so and stop.
2. Build what the prompt asks. Follow the existing structure and conventions. If you deviate from
   the plan, record why in the PROGRESS decisions log.
3. Verify: run `make test` / `make lint` (once they exist), and run the app to see the change
   working. Spot-check metrics on real media when the prompt asks, and record the results.
4. Update `docs/PROGRESS.md`: the status board row (status, date, commit), a hand-off block (built,
   key files, how to verify, deviations, known issues, recorded metrics), and any new decisions.
5. Commit on a branch named after the feature (e.g. `p05-shots-scenes`), then merge to main
   when it is green. Never commit `.env`, secrets, data dirs or model weights.

## Rules

- Never modify or move the user's source movie files. They are read only.
- Secrets only come from env/.env (`ANTHROPIC_API_KEY`, `TMDB_API_READ_ACCESS_TOKEN`, `HF_TOKEN`,
  `AURA_DB_URL`). Never print or log them.
- AuraSocialMediaService and AuraPredictor tables are **read-only** from this project.
- Stages are idempotent, resumable and versioned. Only one GPU-heavy model is loaded at a time
  (18 GB machine).
- Thresholds, weights, taxonomies and rubrics live in `backend/amm/taxonomy/*.yaml` or config, not code.
- Every score stores its inputs and a short rationale, so it is explainable in the UI.
- Tests never call live external APIs (TMDB, LLMs). Use recorded fixtures.
- UI: follow `docs/DESIGN.md` (created in P02). Dark "Screening Room" theme, WCAG AA, and
  keyboard-first.
