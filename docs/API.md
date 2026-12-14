# AuraMovieMetrics API contract

Base path `/api` (FastAPI on :8090, proxied by Vite in dev). JSON everywhere. Errors use FastAPI's
shape: `{"detail": "message"}` or, for validation (422), `{"detail": [{"loc": [...], "msg": "..."}]}`.

Status: **`/api/health` is live (P01).** The Library and job endpoints below were defined in P02 and
are served by the **MSW mock** (`frontend/src/mocks/handlers.ts`, enabled in `npm run dev`).
**P03 implements them in FastAPI**, then sets `VITE_API_MOCKS=off` (or removes the mock bootstrap in
`src/main.tsx`). Types: `frontend/src/lib/api/types.ts`.

## GET /api/health (P01)

Versions, DB/migrations/pgvector, ffmpeg, device, disk, LLM provider, and which secrets are present
(booleans only). See `frontend/src/lib/api/health.ts`.

## GET /api/movies

Query params (all optional): `q` (title/original-title substring, case-insensitive), `status`
(`new|queued|analyzing|analyzed|failed`), `language` (ISO 639-1, matches any of the movie's
languages), `year`, `sort` (`recent` (default) | `title` | `year` | `rating` | `runtime`), `order`
(`asc|desc`; the default is `asc` for title and `desc` otherwise; nulls sort last).

```json
{
  "items": [MovieSummary],
  "total": 14,
  "facets": { "languages": ["hi", "ta", "te"], "years": [2026, 2025] }
}
```

`facets` describe the whole library (not just the filtered page), for the filter menus.

### MovieSummary

| Field | Type | Source |
|---|---|---|
| `id` | int | `movies.id` |
| `title`, `original_title` | str, str \| null | `movies` (TMDB title once resolved) |
| `year` | int \| null | `movies.year` |
| `languages` | str[] | `movies.languages` |
| `duration_s` | float \| null | `movies.duration_s` (null until ingest) |
| `status` | `new\|queued\|analyzing\|analyzed\|failed` | `movies.status` |
| `analysis_profile` | `fast\|standard\|deep` | `movies.analysis_profile` |
| `tmdb_id` | int \| null | `movies.tmdb_id` |
| `poster_url` | str \| null | TMDB poster (null → the UI generates key art) |
| `overall_rating` | 0–100 \| null | latest `movie_scorecards` |
| `verdict` | str \| null | one-line verdict from the scorecard |
| `progress` | 0–1 \| null | active job progress while queued/analyzing |
| `top_emotions` | `[{family, share}]` | dominant audience emotion shares over runtime (top 3) |
| `created_at`, `updated_at` | ISO-8601 | `movies` |

## POST /api/movies (analyze a new movie)

```json
{ "source_path": "/Volumes/Films/Movie.2025.mkv", "profile": "standard",
  "language_hint": "te", "tmdb_id": 1084736 }
```

`language_hint` and `tmdb_id` are optional. Server rules (the mock implements them too):
`source_path` must be absolute, must exist and must be a video file. It is opened **read only**
and is never modified or moved. `profile` ∈ fast/standard/deep, and `tmdb_id` is a positive
integer. Errors are 422 with `loc: ["body", "<field>"]`. A duplicate gives a 422 on `source_path`
(P03 may use 409 with `{detail, movie_id}`; the UI shows `detail` in either case).

`201` → `{ "movie": MovieSummary, "job": Job }`. The movie starts as `queued`.

## GET /api/jobs?status=active

`{ "items": [Job] }` for queued and running jobs. The global job indicator polls it every 2 s while
anything is active and every 15 s otherwise.

### Job

`{ id, movie_id, movie_title, kind: analyze|rerun_stage|export|studio, status:
queued|running|done|failed|cancelled, progress: 0–1, stage: str|null, eta_s: int|null, error:
str|null, created_at }`

Mock behavior: one job runs at a time (the one-heavy-model rule), and a mock analysis takes 90 s,
passing through `ingest → shots → audio → asr → faces → emotion → scenes → audience`.
