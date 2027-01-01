# AuraMovieMetrics API contract

Base path `/api` (FastAPI on :8090, proxied by Vite in dev). JSON everywhere. Errors use FastAPI's
shape: `{"detail": "message"}` or, for validation (422), `{"detail": [{"loc": [...], "msg": "..."}]}`.

Status: **everything below is live in FastAPI (P03)**: `backend/amm/api/{movies,jobs}.py`. The
MSW mock (`frontend/src/mocks/handlers.ts`) mirrors the same contract for offline UI work and
tests. The machine-readable version is [`openapi.json`](openapi.json), exported by `make openapi`.
Contract tests keep this page, the export, the backend and the mock in step. The mock is **off by default** and turned on with `VITE_API_MOCKS=on` (Vitest and the Playwright
smoke tests always use it). Types: `frontend/src/lib/api/types.ts`.

## GET /api/health (P01)

Versions, DB/migrations/pgvector, ffmpeg, device, disk, LLM provider, and which secrets are present
(booleans only). See `frontend/src/lib/api/health.ts`.

## Set-up (P28)

### GET /api/setup

The first-run checklist and every model.

```json
{ "ready": true, "complete": false, "downloading": false,
  "items": [{ "id": "ffmpeg", "title": "ffmpeg", "required": true, "ok": true,
              "detail": "Version 9.1", "fix": null }],
  "models": [{ "id": "panns", "title": "PANNs CNN14", "used_for": "Sound events…",
               "licence": "CC BY 4.0 (weights), MIT (code)", "commercial": true, "size_mb": 327,
               "profiles": ["fast", "standard", "deep"], "status": "missing",
               "progress": null, "error": null }] }
```

`ready`: every required item (ffmpeg, database, disk) is ok. `complete`: everything except the
optional Hugging Face token. `items[].fix` is what to run or change. Model `status`: `ready |
missing | queued | downloading | failed`; `progress` (0–1) while downloading; `error` when failed.

### POST /api/setup/models → 202 · DELETE /api/setup/models → 204

`{"ids": ["panns"]}`, or `{"profile": "standard"}` for every missing model of a profile →
`{"queued": [...]}`. One downloads at a time, in a child process; poll `GET /api/setup`. DELETE
stops. 422 for an unknown id or profile, 507 when the disk is too full.

### GET /api/setup/config

`{paths: {data, models}, llm_provider, secrets_present, profiles: [{id, description}], pipeline:
{parallel_stages, max_crashes}}`. Never a secret's value.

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
| `partial` | `{ analysed_s, full_s, share, why }` \| null | set when only a part of the film was analysed (a download cut short); such a film teaches the learning nothing. `partial_film` in `taxonomy/learning.yaml` |
| `status` | `new\|queued\|analyzing\|analyzed\|failed` | `movies.status` |
| `analysis_profile` | `fast\|standard\|deep` | `movies.analysis_profile` |
| `tmdb_id` | int \| null | `movies.tmdb_id` |
| `poster_url` | str \| null | TMDB poster, `/api/images/tmdb/w342/<file>` once `tmdb_enrich` has run (null → the UI generates key art) |
| `overall_rating` | 0–10 \| null | the virtual audience's rating, latest `movie_scorecards` |
| `main_rating` | `{ value, low, high, persona_id, persona_label }` \| null | the rating (0–10) by the persona of the film's main language, as on its Outlook page; null when not analyzed, the language is unknown or the persona is not built. `sort=rating` uses it, else `overall_rating` |
| `verdict` | str \| null | one-line verdict from the scorecard |
| `progress` | 0–1 \| null | active job progress while queued/analyzing |
| `top_emotions` | `[{family, share}]` | dominant audience emotion shares over runtime (top 3) |
| `created_at`, `updated_at` | ISO-8601 | `movies` |

## POST /api/movies (analyze a new movie)

```json
{ "source_path": "/Volumes/Films/Movie.2025.mkv", "profile": "standard",
  "language_hint": "te", "tmdb_id": 1084736 }
```

`language_hint`, `tmdb_id` and `audio_stream` (P28: the ffprobe index of the track to analyse) are
optional. Without `audio_stream` the server picks the track in the hinted language, else the
default one, else the first; commentary and audio description only when there is nothing else.
A 422 can name `audio_stream` (no such track) or `disk` (not enough room). Server rules (the mock implements them too):
`source_path` must be absolute, must exist and must be a video file. It is opened **read only**
and is never modified or moved. `profile` ∈ fast/standard/deep, and `tmdb_id` is a positive
integer. Errors are 422 with `loc: ["body", "<field>"]` (e.g. "File not found", "That is a
folder…", "No video stream…"). The server also runs ffprobe, so a renamed `.txt` or a still image is
rejected.

**Dedup:** the server computes a fast hash (`fh1:<size>:<sha256 of 16 × 1 MiB sampled chunks>`). If
another movie has the same hash, it returns **409** `{ "detail": "Already in the library as …",
"movie_id": 7 }`. The match is on content, not path, so a renamed copy is a duplicate too. The UI
shows `detail` under the field with an "Open it" link.

`201` → `{ "movie": MovieSummary, "job": Job }`. The movie starts as `queued`, and the job runs
every registered stage with the chosen profile.

### POST /api/movies/inspect (P28)

`{source_path, language_hint?}` → what the file holds, before adding it; nothing is stored:
`{title, duration_s, width, height, audio: [{index, label, language, channels, commentary}],
picked_audio, notes: ["HDR10 (PQ) picture: …"], disk: {free_gb, need_gb: {fast, standard, deep}}}`.
Same 422 on `source_path` as `POST /api/movies`.

## GET /api/movies/{id}

A `MovieSummary` plus `source_path`, `source_available` (whether the file is still there),
`file_size_bytes`, `fps`, `width`, `height`, `codec_info` (ffprobe summary), `jobs: [Job]` (newest
first), `latest_job_id`, `stages: {name: {done: bool}}` (whether each stage has a finished run)
and `media`:

```json
{ "proxy": "/api/movies/1/media/proxy.mp4",
  "proxy_info": { "width": 1688, "height": 720, "fps": 24.0, "encoder": "h264_videotoolbox", "bytes": 526448246 },
  "thumbnails_vtt": "/api/movies/1/media/sprites/thumbs.vtt",
  "thumbnails": { "count": 444, "interval_s": 2.0, "tile_width": 160, "tile_height": 68 },
  "waveform": [{ "file": "waveform.json", "url": "…", "length": 44402, "peaks_per_s": 50, "samples_per_pixel": 320 },
               { "file": "waveform_overview.json", "url": "…", "length": 1777, "peaks_per_s": 2, "samples_per_pixel": 8000 }],
  "audio": { "mono_16k": "…/audio/mix_16k.wav", "stereo_44k": "…/audio/mix_44k_stereo.wav" },
  "subtitles": [{ "language": "eng", "title": null, "kind": "text", "default": false, "forced": false, "url": "…/subtitles/01_eng.vtt" }],
  "chapters": [{ "start_s": 0.0, "end_s": 103.125, "title": "Chapter 01" }] }
```

Any field is `null` (or an empty list) until its stage has finished.

## GET|HEAD /api/movies/{id}/media/{path}

Serves generated artifacts from `$AMM_DATA_DIR/<id>/` with **HTTP Range** (`206`, suffix ranges
`bytes=-N`, `416` when the range is out of bounds) and `Cache-Control: no-cache`. Path safety: dot
segments, dotfiles (`.checkpoints`, partials), absolute paths and symlinks that escape the movie
dir all give 404. The source movie is never served.

`.flac` is served as `audio/flac`. The stems are listed on `GET /api/movies/{id}` as
`media.stems = { sample_rate, model, approximate, items: [{ name, url }] }` (`null` before
`audio_separation`). Names: `dialogue music vocals drums bass other`. `approximate` is true for
the `hpss` fallback separator. The FLACs have no seek table, so a seek reads from the nearest
frame header (fast enough on localhost).

## POST /api/movies/{id}/rerun

`{ "stage": "proxy", "downstream": true }` → `201 Job` (kind `rerun_stage`, priority over new
analyses). The named stage, plus everything downstream when `downstream` is true, runs even if
it is up to date. Finished upstream stages are kept, even when their settings or code changed since
(P28), so re-running one late stage takes minutes; `"refresh_upstream": true` runs those again too. If the movie already has an active
job the response is `409 { detail, job_id }`. An unknown stage gives `422`.

## GET /api/jobs?status=active|all|queued|running|done|failed|cancelled&movie_id=&limit=

`{ "items": [Job] }`. `active` (the default) means queued plus running, running first. Other
values return newest first. The global job indicator polls `active` every 2 s while anything is
active and every 15 s otherwise.

### Job

`{ id, movie_id, movie_title, kind: analyze|rerun_stage|export|studio, status:
queued|running|done|failed|cancelled, progress: 0–1, stage: str|null, eta_s: int|null, error:
str|null, created_at }`

`progress` is weighted by stage (`profiles.yaml → pipeline.weights`; the proxy dominates).
`eta_s` comes from the running stage's progress rate, or from the median past realtime factor
before progress starts, plus the pending stages' historical cost.

## GET /api/jobs/{id} → JobDetail

A `Job` plus `profile`, `params`, `attempts` (1 + resumes), `worker_id`, `cancel_requested`,
`started_at`, `finished_at`, `heartbeat_at`, `movie_duration_s`, `last_event_id`, `edges:
[[from, to]]` and `stages: [StageState]`:

`{ name, label, description, resource: gpu-heavy|cpu|io, depends_on, version, status:
pending|running|done|skipped|failed|cancelled, progress, message, attempts, forced, started_at,
finished_at, runtime_s, peak_rss_mb, eta_s, error, metrics, outputs }`

`skipped` means the outputs were already up to date: same stage version, same config hash
(the effective profile config plus the upstream fingerprints) and the files are present.

## GET /api/jobs/{id}/logs?after=<event id>&limit=500

`{ "items": [JobEvent], "last_id": 42 }`, where a JobEvent is `{ id, ts, kind: log|stage|job,
level: debug|info|warning|error, stage, message, data }`.

## GET /api/jobs/{id}/events (Server-Sent Events)

- `event: snapshot`: a JobDetail, sent on connect and whenever anything changes (polled every
  0.5 s server-side).
- `event: log`: a JobEvent, with `id:` set so the browser's automatic reconnect resumes after
  `Last-Event-ID` (no duplicates, no gaps).
- `event: end`: the job is terminal; the stream closes after a final snapshot.
- Pings every 15 s. The UI falls back to polling the two endpoints above if EventSource fails.

## POST /api/jobs/{id}/cancel · POST /api/jobs/{id}/retry

`cancel` → `Job`. A queued job is cancelled at once. For a running job, `cancel_requested` is set,
and the worker stops the stage (terminating ffmpeg) within about 1 s. `retry` (only for
failed/cancelled jobs) → `201 Job`: a new job with the same plan, where finished stages are skipped.
If the job is still active, `409`.

## GET /api/pipeline

`{ stages: [{ name, label, description, resource, depends_on, version, weight }], edges: [[from, to]],
profiles: {name: description} }`: the registered DAG.

## Timeline data (P04)

Both endpoints send a strong `ETag` (the file signature / segment rows plus the query) with
`Cache-Control: private, no-cache` and `Vary: Accept-Encoding`. `If-None-Match` gives a 304, and
bodies of 2 KB or more are gzipped when the client accepts it. `422` covers a bad window
(`to <= from`, outside the film), an unknown kind, or a resolution outside 1–20000.

### GET /api/movies/{id}/series/catalog

`{ movie_id, items: [SeriesCatalogItem] }`. One item per `metric_series` row: `{ key, resolution_hz,
columns, stage_version, summary }`. `summary` holds `{ n, t_start, t_end, columns, stats: {col: {min,
max, mean}} }`.

### GET /api/movies/{id}/series?keys=a,b,prefix.*&from=&to=&resolution=1000&columns=

The downsampled windows of dense series (`series/<key>.parquet`: a `t` column + numeric columns).
`from`/`to` default to the whole film (`start`/`end` are accepted as aliases). `keys` accepts
`prefix.*` wildcards, and `columns` limits the value columns.

- **Ladder.** `bucket_s = native_dt · 2^level`, where `level` is the smallest k that keeps
  `span / bucket_s ≤ resolution`. Level 0 returns the native samples.
- **Alignment.** Buckets are aligned to absolute multiples of `bucket_s`, so the same bucket always
  has the same bounds. The client caches fixed tiles of 512 buckets.

```
{ movie_id, from_s, to_s, resolution,
  series: [{ key, resolution_hz, bucket_s, level, columns,
             t: [bucket start], count: [samples],
             values: { col: { min: [], max: [], mean: [] } } }],   // NaN → null
  missing: ["key with no series yet"] }
```

Stages write series with `amm.services.series.write_series(session, movie_dir, movie_id, key, t,
columns, resolution_hz, stage_version)`. It writes the parquet atomically and upserts the
`metric_series` summary.

### GET /api/movies/{id}/segments?kinds=scene,shot,...&from=&to=&subtitle_track=&limit=20000

Interval data, keyed by kind. Kinds stored in the DB: `shot scene region song utterance audio_event
audio_class bgm_cue bgm_drop face_track`. Kinds read from ingest outputs: `chapter subtitle`. A kind with no data (yet) returns an
empty list.

```
{ movie_id, from_s, to_s,
  kinds: { <kind>: { count, truncated, meta: {...},
                     items: [{ id, kind, start_s, end_s, label, group, data }] } } }
```

`group` is the lane key: the speaker, person or track. `data` carries kind-specific fields, for
example `dominant_emotion` and `scene_types` for scenes. For subtitles, `meta` reports `{ track,
language, tracks: [...] }`. The track used is `subtitle_track` if given, otherwise the default text
track, otherwise the first text track.

P05 data fields:

- **shot**: `idx, transition_in (start|cut|dissolve|fade), confidence, brightness, saturation,
  keyframes: [{kind: start|mid|sharpest, t, webp, jpg}]`. The keyframe paths are relative to the
  movie dir, so serve them with `GET /api/movies/{id}/media/{path}`.
- **scene**: `idx, confidence, source (auto|human), region, shot_count, rationale,
  boundary_source (start|score|forced|max_split|human), signals: {visual, transition, audio,
  transcript, …}` (the scores at the scene's opening boundary), plus the P13 fields as they arrive.
  A credits scene is labelled with its region (for example "End credits").
- **region**: `group` = `kind` (`opening_credits | title_card | end_credits`), and `data = {kind,
  confidence, source, evidence}`. The evidence holds the cue statistics that support the region.
  Opening credits that the search window cut off also carry `evidence.window_end` (seconds); their
  end is uncertain and their confidence is halved.

P06 data fields:

- **audio_class**: `label` = the class (`speech | speech_over_music | singing | music | effects |
  silence`, ids and order from `taxonomy/audio.yaml`), and `data = {scores, evidence, rationale}`.
  `scores` are the mean fused class scores over the segment. `evidence` holds the inputs: the
  inaSpeechSegmenter shares, the AudioSet tag means and the stem activities.
- **audio_event**: `group` = the event group (`action crowd human alarm nature music`), `label` =
  the display name, and `data = {category, display, group, icon, peak, mean, peak_s, source
  (mix|music|both), per_source, audioset_top: [{label, p}], rationale}`.
- **bgm_cue**: `label` = `Theme N` (`group` = theme id), and `data = {theme_id, energy, mood,
  confidence, recurring, theme_size, drops: [{t, low, high, rise}], windows, split_reason,
  rationale}`. A theme is recurring when two or more cues share it.
- **bgm_drop**: a point (`start_s == end_s` = the steepest rise), expanded from the cues'
  `drops`. `group` = theme id, and `data = {t, low, high, rise, theme_id, cue_id}`.

P06 series (`/series`): `audio.class` (per-class probabilities), `audio.events` (per-category
scores, 1 Hz), `audio.loudness` (`short_term`, `momentary` LUFS, 10 Hz), `audio.music_energy`,
`audio.flux`, `audio.dynamics` (`dynamic_range` dB), `audio.rhythm` (`onset_rate`, `tempo`,
`tempo_strength`), `audio.silence`, and `audio.intelligibility` (`snr_db`, dialogue vs music stem,
NaN outside speech).

P07 data fields:

- **utterance**: `label` = the English line (or the original when there is no translation), and
  `group` = the speaker lane: the character P10 named, else the diarization cluster (`S1…SN`,
  numbered by talk time). Lyrics have no speaker. `data = {idx, kind (dialogue|lyrics),
  speaker_cluster, person_id, character, language, text_original, text_roman, text_en,
  confidence, overlap, source (asr|subtitle), speaker_key, speaker_source, speaker_confidence}`.
  Word timings are only in `/transcript`.

P07 scene features: the `diarization` stage writes `speech/scene_features.parquet` (per second:
speech density, top speakers' shares, top languages' shares). The `scenes` stage reads it as its
`transcript` signal.

## Transcript (P07)

### GET /api/movies/{id}/transcript?from=&to=&kind=all|dialogue|lyrics&speaker=&who=&q=&limit=2000&cursor=

Utterances in time order, with words, translation and speaker. Pagination works by time.

- `from` / `to` (seconds) select the utterances that overlap the window.
- `limit` caps a page (at most 10 000). `next_cursor` continues the same query (pass it back as
  `cursor`), and `next_from_s` is where the next page starts. Both are `null` on the last page.
- `speaker` filters by voice cluster (`S2`).
- `who` (P10, "who said what"): a character key (`person:12`, `cluster:3`, `name:the-narrator`) or
  a character id; `who=unresolved` lists the dialogue lines nobody is named for.
- `q` searches the original, romanized and English text. The match ignores case and Latin
  diacritics, so `vanakkam` finds `vaṇakkam`. Indic text is matched as written. Each hit lists the
  fields that matched in `match`.

```
{ movie_id, from_s, to_s, count, next_cursor, next_from_s,
  items: [{ id, idx, start_s, end_s, kind, speaker, person_id, character,
            speaker_key, character_id, speaker_label, speaker_confidence,
            speaker_source (visual|voice|line|manual|none), speaker_rationale, language,
            text_original, text_roman, text_en, words: [[start_s, end_s, word, prob]],
            confidence, overlap, source, translation: {source, provider, model, …},
            code_mix: {ratio, own_script}, flags: [...], match }],
  speakers: [{ id, talk_s, lines, first_s }],          // voice clusters (P07)
  people: [{ key, label, character_id, name, actor, thumb_url, photo_url, rank, is_lead,
             dialogue_s, lines, words, wpm, longest_monologue: {start_s, end_s, duration_s,
             talk_s, lines}, clusters }],               // P10, most dialogue first
  resolved_share,                                       // P10: share of dialogue time named
  languages: { <code>: share }, film_language,
  asr_backend, diarization_backend, translation_provider,
  subtitle_check: [{ track, language, compared (text_original|text_en), wer, cues, matched,
                     cue_time_covered, line_time_covered, start_offset_s: {median, median_abs,
                     p90_abs}, end_offset_s }] }
```

Every line explains itself:

- `confidence` is the mean word probability × (1 − ½ × the no-speech probability).
- `flags` record what the guards did: `repeats_collapsed`, `edge_word_outside_vad`,
  `start_snapped_to_speech`, `split_at_speaker_change`.
- `translation.source` is one of `whisper | llm | original | none`, plus the provider and model
  for LLM translations.
- The raw ASR scores (`avg_logprob`, `no_speech_prob`, `compression_ratio`, `temperature`) and the
  language posterior are kept in `data.asr` and `data.lang_probs` on the row. Rejected segments,
  and the guard that rejected each one, are in `speech/asr.json`.

P10 fills `person_id`, `character` (the character name, else its label) and the `speaker_*`
fields; the evidence (top faces seen and their P(speaking), face coverage of the line) is kept in
`data.speaker_id` on the row.

`subtitle_check` stays empty when no embedded track is comparable. It is also empty when the
transcript was built from the subtitles themselves (the ASR fallback). Responses carry an ETag
(`304` on `If-None-Match`).

## Scene corrections (P05)

A person corrects scenes by splitting or merging them. Each edit is saved as an annotation
(`target_type = scene`, `field = boundary`), and the scenes are re-derived from the saved plan
(`scenes/plan.json`) without running models again. Edits survive a re-run of the `scenes` stage.

### GET /api/movies/{id}/scenes/edits

`{ movie_id, items: [SceneEdit] }`, oldest first. `SceneEdit = { id, op: split|merge, at_s, note,
created_at, applied_s, snapped }`. `applied_s` is where the edit took effect, and `null` when it
had no effect (for example a merge whose boundary another edit already removed).

### POST /api/movies/{id}/scenes/edits `{ op: split|merge, at_s, note? }` → 201

- **split** cuts the scene at `at_s`. It snaps to the nearest shot cut within `snap_s` (1 s) and
  sets `snapped: true` when it does.
- **merge** removes the scene boundary nearest `at_s`, within max(`snap_s`, 0.5 s). Send the
  current scene's start to merge it with the previous scene, or its end to merge it with the next.

Returns `{ edit: SceneEdit, scenes: <count>, scene: {idx, start_s, end_s, source, confidence} }`.
Errors: `409` when the scenes stage has not run yet, `422` when there is nothing to split or merge
there (nothing is saved).

### DELETE /api/movies/{id}/scenes/edits/{edit_id}

Undoes one edit and re-derives the scenes. Returns the remaining edits, like GET.

## Cast & crew (P08)

### GET /api/movies/{id}/credits

```json
{ "movie": { "id": 5, "title": "Maamannan", "tmdb_id": 906223, "poster_url": "/api/images/tmdb/w342/….jpg",
             "backdrop_url": "…", "release_date": "2023-06-29", "original_title": "…", "original_language": "ta",
             "genres": ["Drama", "Thriller"], "keywords": ["…"], "overview": "…",
             "match": { "status": "ok", "method": "search|given", "score": 0.85, "parts": {…}, "candidates": […] } },
  "roles":  [{ "id": "director", "label": "Director", "group": "direction" }, …],
  "groups": [{ "id": "cast", "label": "Cast", "credits": [Credit, …] }, …],
  "counts": { "total": 49, "auto": 45, "conflict": 2, "unverified": 0, "confirmed": 2, "rejected": 0 } }
```

Groups and roles follow `taxonomy/credits.yaml`. Within a group credits are ordered by role, billing
order, status and confidence. A **Credit**:

| field | |
|---|---|
| `id, role, department, name, raw_name, character, billing_order, song` | `name` is TMDB's spelling when matched, else the cleaned OCR reading |
| `source` | `ocr` \| `tmdb` \| `ocr+tmdb` \| `manual` |
| `sources` | badges: any of `ocr`, `tmdb`, `manual` |
| `status` | `auto` \| `conflict` (a key role where cards and TMDB name different people) \| `unverified` (OCR-only, end crawl, not on TMDB) \| `confirmed` \| `rejected` |
| `confidence, rationale, match_score` | the explanation shown under "Why" |
| `conflict` | `{role, ocr: [names], tmdb: [names], note}` or null |
| `ocr` | `{evidence: [{card, t, text, label, parser, conf, frame, frame_url}], raw, variants, parsers, span, first_t}` |
| `tmdb` | `[{job, character, order}]` |
| `person` | `{id, tmdb_id, name, original_name, known_for, popularity, photo_url, aliases}` |
| `track_record` | AuraPredictor history **before** this film's release: `{acting, as_lead, director, music_director: {career, prior}, before, source}` |

### PATCH /api/movies/{id}/credits/{credit_id}

`{action: confirm|reject|restore|edit, name?, role?, character?, billing_order?, note?}` → the
updated Credit. `edit` makes the credit `source: manual`, `status: confirmed` and remembers what it
replaced, so a re-run of `tmdb_enrich` does not add the old reading back. Every call writes an
`annotations` row (`target_type: credit`). Unknown role → 422; unknown credit → 404.

### POST /api/movies/{id}/credits

`{name, role, character?, billing_order?, note?}` → 201 with the new manual Credit.

### GET|HEAD /api/images/tmdb/{size}/{file}

A TMDB image cached by `tmdb_enrich` under `$AMM_DATA_DIR/_cache/tmdb/images/` (sizes w185, w342,
w780…). Only cached files are served (no proxying to TMDB); anything else is 404.

## Faces & characters (P09)

Faces are detected (`faces`), tracked within shots (`face_tracks`), clustered movie-wide
(`face_clusters`), matched to the cast's TMDB photos (`identity`) and summed into characters with a
lead ranking (`characters`). Face boxes are fractions of the video frame `[x0, y0, x1, y1]`. They
can run slightly outside 0–1 for faces cut by the frame edge.

### GET /api/movies/{id}/characters

`{ movie_id, ready, characters: [Character], scenes: [ScenePresence], speaker_map,
dialogue_source }`. `dialogue_source` is `speaker_identity` (P10) or `provisional` (before it). Characters are
ordered by `lead_rank`. `ready: false` with empty lists before the `characters` stage has run.

| Character field | |
|---|---|
| `id, key, label, name` | `key` is stable across re-derives (`person:<id>` \| `cluster:<id>`); `label` is `"Character (Actor)"`, the actor, or `"Unknown #n"`; `name` is the character name (credits, dialogue mention or manual) |
| `person` | `{id, name, tmdb_id, photo_url, gender}` or null |
| `thumb_url` | the best face crop |
| `screen_time_s, screen_share, first_appearance_s, scenes` | presence (end-credit regions excluded) |
| `dialogue_s, speakers, dialogue` | talk time of the lines attributed to them (P10), the voice clusters (`{speaker, source, confidence, talk_s}`) and `dialogue = {lines, words, wpm, longest_monologue, clusters, first_s}`. Before P10: the provisional on-screen overlap map |
| `lead_rank, is_lead, lead_role` | `lead_role`: `hero` \| `heroine` \| `lead` (story roles are settled in P13) |
| `score, score_parts, rationale` | lead score = screen^w · billing^w · dialogue^w, with its inputs |
| `confidence, source, clusters, billing_order` | identity: `auto` (photo match) \| `mention` \| `manual` \| `none` |

`ScenePresence = {idx, start_s, end_s, characters: [{id, key, screen_s}], n_characters, max_faces,
mean_faces}`.

### GET /api/movies/{id}/faces/boxes?from=&to=

Face boxes per sample (default 4/s) in `[from, to)`, at most 600 s, columnar:
`{from, to, fps, t: [s], track: [id], box: [[x0,y0,x1,y1]], speaking: [p | null], tracks: {"<id>":
{character_id, cluster_id, start_s, end_s}}}`. `speaking` (P10) is each sample's P(speaking) from
the active-speaker stage (mean over the sample's 1/fps), `null` where it was not scored (no
dialogue, a face under `min_face_px`). The player fetches 60 s chunks and interpolates between
samples; `speaking ≥ 0.5` draws the "speaking now" pulse. `emotion` (P11) is each sample's
expressed face emotion `{family, nuance, intensity 0–100, neutral}` (the nearest reading of the
same track within 0.75 s), `null` where the face was not read (small, blurred, profile).

### GET /api/movies/{id}/faces/clusters?extras=false&samples=8

The face clusters to review, by screen time: `{movie_id, clusters: [FaceCluster], counts: {clusters,
shown, extras, matched, edits, stale_edits}}`. `FaceCluster = {id, label, person, character,
source, name_source, confidence, score, rationale, candidates: [{person_id, name, score,
photo_url}], mentions, screen_s, first_s, n_tracks, discarded, extra, samples: [{track_id, t,
start_s, end_s, quality, thumb_url}]}`. Tiny unnamed clusters (`extra`) are hidden unless
`extras=true`. `409` before the `identity` stage has run.

### GET /api/movies/{id}/faces/clusters/{cluster_id}

One cluster with all of its tracks (`tracks: [{track_id, start_s, end_s, quality, n, thumb_url}]`),
for splitting.

### GET /api/movies/{id}/faces/edits · POST → 201 · DELETE /api/movies/{id}/faces/edits/{edit_id}

Cluster corrections, saved as annotations (`target_type = face_cluster`, `field = identity`).
Identity and characters are re-derived at once from the saved plans, with no models. Each edit
stores the tracks of the clusters it names (anchors), so it still applies after `face_clusters`
re-runs and renumbers the clusters. An edit whose tracks are gone is reported as stale.

POST body: `{op, cluster?, clusters?, tracks?, into?, person_id?, person_name?, name?, note?}`

- **merge** `cluster` + `clusters`: one person.
- **split** `tracks` (+ `into`: another cluster; omit for a new one).
- **discard** `cluster`: not a person (a poster, a statue).
- **assign** `cluster` + `person_id` (null: nobody in the cast) or `person_name` (a new person).
- **rename** `cluster` + `name`: the character name.

Returns `{edit: FaceEdit, cluster}`. `FaceEdit = {id, op, cluster, summary, note, created_at,
applied, reason}`. Errors: `404` for an unknown cluster, `422` for bad tracks or person, `409` when
the faces stages have not run yet.

## Who said what (P10)

### GET /api/movies/{id}/speakers

The voice clusters and who they are: `{movie_id, ready, method (light_asd | mouth_motion),
voice_backend, resolved_share, talk_by_source: {visual|voice|line|manual|none: s},
lines_overridden, clusters: [VoiceCluster], people: [SpeakerPerson], edits: [SpeakerEdit]}`.
`ready: false` (empty lists) before `speaker_identity` has run.

`VoiceCluster = {id (S1…), talk_s, lines, assigned: {key, label, character_id, name, actor,
thumb_url, photo_url, rank, is_lead} | null, source (visual | voice | manual | none), confidence,
rationale, candidates: [{key, label, character_id, speak_s, silent_s, rate, share, score}],
voice: {key, sim, second, rejected?}, coverage, offscreen, unresolved}`.

- `candidates` are the evidence: `speak_s` = seconds the person's face is seen speaking during the
  cluster's lines, `rate` = how much they talk while on screen during them, `share` = the share
  of the cluster's talk they cover, `score = √(rate · share)`.
- `voice` is the voice-embedding match used for off-screen voices (cosine to the nearest named
  person's lines, and the runner-up), or why a second cluster was not merged.
- `offscreen`: unresolved, and faces are on screen for less than 30 % of its lines
  (voice-over / narration).

`SpeakerPerson` = the transcript's `people` entry (dialogue metrics) plus the avatar fields.

### GET /api/movies/{id}/speakers/edits · POST → 201 · DELETE /api/movies/{id}/speakers/edits/{edit_id}

Reassign who is speaking, saved as annotations (`target_type = speaker`, `field = speaker`).
The speakers and the characters (dialogue time feeds the lead ranking) are re-derived at once,
with no models. An edit is anchored by the line's time, so it survives a re-diarization that
renumbers the clusters and replaces the utterance rows; later edits win.

POST body: `{utterance_id, scope: cluster | line, character_id | key | person_id | name |
unresolved: true, note?}` (exactly one target).

- `scope: cluster` (default): every line of the line's voice cluster; `line`: this line only.
- `character_id` / `key`: an existing character. `person_id`: a cast member without a face (an
  off-screen voice). `name`: a new name (`name:<slug>` key). `unresolved`: nobody.

Returns `{edit: SpeakerEdit}`; `SpeakerEdit = {id, utterance_id, at_s, scope, summary, note,
created_at, applied, lines, reason}`. Errors: `404` unknown utterance, `422` a lyrics line, a
bad target or an edit that cannot apply, `409` before `speaker_identity` has run.

## Expressed emotion (P11)

The `emotion_fusion` stage fuses faces (HSEmotion), voices (emotion2vec+ with prosody), words
(GoEmotions on the English and the original line), the score (BGM cue moods) and sound events
into the taxonomy's families and nuances. Mapping tables, calibration and weights:
`backend/amm/taxonomy/emotion_mapping.yaml` and `profiles.yaml` (`emotion_fusion`). Every fused
value keeps each source's share (weight × confidence, normalised), its own reading and a
one-line rationale. Families include `neutral`. Intensity is 0–100, calibrated per source;
valence is −1…1 and arousal 0…1.

Series (see the catalog): `emotion.expressed` (one column per expressed family, 2 Hz, smoothed)
and `emotion.affect` (`valence`, `arousal`, `intensity`).

### GET /api/movies/{id}/emotion?from=&to=

The fused reading per step (0.5 s) in `[from, to)`, at most 600 s, columnar:
`{from, to, status: ok | missing, step_s, mapping_version, families: [id… , "neutral"],
nuances: [id], nuance_family: [family index per nuance], sources: [face, voice, text, music,
events], t: [s], probs: [[p per family]], nuance_shares: [[share within its family]],
family: [index | null], nuance: [index | null], intensity, valence, arousal, confidence:
[v | null], by_source: {src: {share, intensity, family (index | null), neutral}: [per step]}}`.

- `family = null` (and `intensity = null`): no evidence at that step (no face, line, cue or event).
- The top family skips `neutral` and the audience-only `boredom`. The top nuance is the top share
  within the top family.
- `status: missing` (no steps) before the stage has run. `422` for a window over 600 s.
- Cached with an ETag on the steps file's mtime and the window.

### GET /api/movies/{id}/emotion/summary

`{status, summary, scenes: [{idx, start_s, end_s, emotion: Reading | null}]}`. `summary` holds:
- the film mix (intensity-weighted), coverage, mean intensity and valence, and the source share;
- `calibration`: the p10/p50/p90/p95 of each source's top-family probability, which the
  intensity ramps are set from;
- line and scene counts and the dominant family per scene;
- the visual mood hook's status (P12 registers the `cinematography` provider).

`Reading` (also on transcript lines and in the scene segments' `expressed_emotion`) =
`{family, nuance, intensity, neutral, confidence, valence, arousal, rationale, families
(top 4), sources: {src: {share, family, intensity, neutral}}, peak?}`. A scene reading is
time-integrated (duration × confidence × (0.25 + 0.75 · intensity / 100), so a scene's emotional
moments count more than its flat stretches) and has a `peak: {t, intensity, family, nuance}`.

Elsewhere:
- **Transcript** lines carry `emotion: Reading | null` (their speaker's face + voice + words).
- **Segments**: scenes carry `expressed_emotion` (with `families`, `nuances` and per-source
  `intensity`). `dominant_emotion` falls back to its family when no audience emotion is set.
- **Face boxes** carry `emotion` per sample (above).


## Visual & cinematography (P12)

Three stages:

- **`visual_tags`**: SigLIP 2 zero-shot over the shot keyframe embeddings, using the tag bank in
  `backend/amm/taxonomy/visual_tags.yaml`. *Single* groups choose one tag per shot (location,
  time of day, crowd, shot scale, camera angle, mood). Each answer is a share after a film-prior
  correction, and a catch-all never wins. *Multi* groups switch tags ON (weather, vehicles,
  weapons, action, activity, style such as slow motion, VFX, aerial or hero pose). A tag is ON
  only if both its probability and its z-score within the film clear the thresholds.
- **`cinematography`**: decodes the picture area (letterbox bars cropped) at `decode_fps`. It
  measures Farneback optical flow on frame pairs within a shot (a similarity model gives pan,
  tilt, zoom and roll; what is left is subject motion) and the colour of every frame. It then
  labels each shot:
  - shot scale (main-face height, else SigLIP), camera angle, and camera motion
    (static / pan / tilt / zoom in / zoom out / handheld / drone / tracking);
  - motion energy, lighting key, palette, warmth, saturation and contrast;
  - composition (rule of thirds, centre, symmetry), sharpness and noise;
  - the LAION aesthetic score (1–10, ViT-L/14);
  - slow motion, hero shot, and a visual mood vector (the P11 `@visual_mood` hook).
- **`pose_energy`**: RTMO poses in song and fight spans. For songs it gives choreography energy
  and dancer synchronisation; for fights, intensity from strikes, proximity and audio hits.

Thresholds are in `profiles.yaml`. Every label is `{label | score, …inputs, rationale}`.

Series (see the catalog):

| Key | Columns | Rate | Notes |
|---|---|---|---|
| `visual.color` | `r g b` (sRGB 0–1), `warmth` (−1 cool … +1 warm) | 2 Hz | The movie barcode |
| `visual.motion` | `energy` (0–1), `camera`, `subject` | 2 Hz | `camera` and `subject` in frame widths/s |
| `visual.cut_rate` | `cuts_per_min` | 1 Hz | Gaussian-smoothed, sigma 15 s |
| `visual.aesthetic` | `aesthetic` (1–10), `hero` (0–1) | 1 Hz | Per shot, stepped |
| `visual.pose` | `energy`, `sync`, `people` | `fps` | Only inside song and fight spans; NaN elsewhere |

### GET /api/movies/{id}/visual/summary

`{status: ok | partial | missing, tags: {available, reason, model, metrics}, cinematography:
{letterbox: [top, bottom], aesthetic_model, metrics}, pose: {available, reason, spans: [{kind:
song | fight, start_s, end_s, samples, energy, sync?, intensity?, strikes?, proximity?,
audio_events?, people_median, with_people, rationale}]}, hero_shots: [{idx, start_s, end_s, score, slow_motion,
rationale, on_screen: [character name…], lead_on_screen}], catalog: {version, groups: [{id, label, mode, tags: [{id, label}]}]}}`.

`on_screen` lists the named characters whose P09 face tracks overlap the shot, most overlap
first. `lead_on_screen` is true when the P09 lead (rank 1) is among them. Both are read at
request time. A hero shot is a camera treatment (a low angle, played slow or posed, with someone
on screen); it says nothing about who that person is.

When the shot embeddings are the colour-histogram fallback, `tags.available` is `false`: there is
no text tower to score against, so no tags are guessed.

### GET /api/movies/{id}/visual/shots/{idx}

The full record of one shot: `{idx, start_s, end_s, tags: {v, single: {group: {tag, share, top:
[[tag, p]…]}}, on: {tag: p}}, cinematography: {scale, angle, camera, motion, color, lighting,
composition, quality, aesthetic, slow_motion, hero, mood}}`. Returns `404` for an unknown shot.
`slow_motion.native = {p90, jitter, frames, fps, slow}` is present on shots that went through
the native-frame-rate check (see `profiles.yaml` `slow_motion.native_*`). `hero.person` is
false when nobody is on screen.

Elsewhere:
- **Segments**: shots carry `data.visual = {tags: {group: tag}, on: [tag…], scale, angle, camera,
  lighting, energy, aesthetic, slow_motion, hero, hero_on, warmth, palette: [hex…]}` (null before
  the stages run).
- **Segments**: scenes carry `data.visual = {tags, on: {tag: time share}, cut_rate, grading,
  aesthetic, hero_shots, palette, scale_mix, mood}`.
- **Scenes** also get `location` (a label) and `time_of_day` from the tag votes. P13's LLM refines
  them.

## LLM & story (P13)

Four stages call an LLM (`backend/amm/llm`; Claude via the Anthropic SDK, else Ollama when no
key is set): `refine_scenes` (Sonnet, merge/split review of scene boundaries), `scene_understanding`
(Sonnet, per scene), `roles` (Opus) and `movie_synthesis` (Opus). Prompts are versioned files in
`llm/prompts/`; vocabularies in `taxonomy/story.yaml` and `scene_types.yaml`. Every call is logged
in `llm_calls`; answers are cached by request hash under `<movie>/llm/<purpose>/`, so a re-run only
pays for requests that changed.

Per-scene and per-line results ride on existing payloads:

- scene segments: `data.scene_types[] = {type, confidence, why, source: llm | roles, label, group}`,
  `data.genre_mix = {genre: weight}` (sums to 1), `data.llm = {summary, narrative_function,
  narrative_secondary, narrative_why, expressed, induced ({family, nuance, intensity, why}),
  tonality, key_characters, links [{scene (1-based), kind, why}], open_threads, model, prompt}`
  (`null` before the stage ran);
- utterance segments `data.impact` and transcript lines `impact`: `{kinds: {punch | humor |
  quotable | threat | emotional_weight | exposition: 0–1}, top, why, scene, source, prompt}`.

### GET /api/movies/{id}/llm/estimate?profile=

Dry run, no API call: `{movie_id, scenes, exact, stages: [{stage, provider, model, calls,
cached_calls, input_tokens, output_tokens, images, cost_usd, note}], total_usd, spent_usd,
budget_usd, budget_default_usd, within_budget, note, llm_key_set}`. Cached requests cost 0.
Before scenes exist it is a rough figure from the runtime (`exact: false`).

### PUT /api/movies/{id}/llm/budget

Body `{budget_usd: number | null}` (null = the default from `llm/models.yaml`, $10). Returns
`{movie_id, budget_usd, custom, spent_usd}`. The budget caps the movie's cumulative Claude spend.

### POST /api/movies/{id}/llm/run

Body `{max_cost_usd?: number, profile?: string}`. Queues a job (`kind: "llm"`) up to
`movie_synthesis`; stale upstream stages run too, fresh ones are skipped. `201 {job, estimate}`;
`402` if the estimate would pass the budget; `409` if the estimate rose more than 5% above
`max_cost_usd`, or a job is already active (`job_id`).

### GET /api/movies/{id}/story

`{movie_id, stages: {refine_scenes | scene_understanding | roles | movie_synthesis: {done,
metrics}}, characters: [{id, name, story_role, story: {confidence, why, key}, lead_rank,
screen_time_s, actor}], roles, themes: [{theme, role, character, confidence, why}],
key_segments: [{kind, start_scene, end_scene (0-based), start_s, end_s, confidence, why}],
synthesis: {logline, plot_summary, acts, themes, genre, tone, target_audience, what_worked,
what_didnt, meta} | null}`.

### GET /api/llm/costs?days=30&recent=50

The cost dashboard: `{days, totals: {calls, cached_calls, errors, cost_usd, input_tokens,
output_tokens, cache_read_tokens, cache_write_tokens, images, cache_hit_rate, latency_p50_ms,
latency_p90_ms}, by_movie: [{movie_id, title, budget_usd, …}], by_purpose, by_model, by_day,
recent: [{id, at, movie_id, title, provider, model, purpose, stage, tokens…, cost_usd,
latency_ms, cached, error}], budget_default_usd, purposes}`.

## Virtual audience & scores (P14)

Two stages, no LLM calls: `audience_model` (per-second engagement 0–100 with attention /
fatigue dynamics, attention-drop windows, reaction probabilities and an induced-emotion mix that
fuses P13's per-scene judgment with numeric signals) and `scene_scores` (per-scene emotion score,
craft scores, rubric score for the scene's key type, memorability, drag, skippable, novelty).
Weights, norms and reaction models live in `taxonomy/audience.yaml`; one rubric per key scene type
in `taxonomy/rubrics/*.yaml`. Every score is `{value (0–100 or null when its inputs are missing),
inputs, rationale}`.

Series (via `/series`): `audience.engagement` (1 Hz: `engagement, attention, fatigue, risk`),
`audience.reactions` (1 Hz: one probability column per reaction), `audience.induced` (1 Hz: one
share column per emotion family).

Segments: kind `reaction`: points (`start_s == end_s`) with `group` = `laugh | whistle |
applause | gasp | tears | cringe | boredom` and `data = {p, scene, why}`; attention-drop windows
are spans with `group: "drop"` and `data = {risk, scene, why}`.

Scene segments gain `data.engagement = {mean, min, max, p90, slope_per_min, drop_risk_share,
peak, dip}`, `data.audience = {family, nuance, intensity, families, rationale}` and
`data.scores = {emotion, craft, rubric: {id, label, value}, memorability, skippable, novelty,
drag}` (each `null` until the stage ran).

### GET /api/movies/{id}/audience

`{movie_id, available, summary}`: film engagement stats (`mean, median, p10, p90, first_20_min,
drop_seconds, interval_reset_s`), marker counts per reaction, drop windows, missing inputs.

### GET /api/movies/{id}/scenes/{idx}/scores

One scene's full breakdown: `{movie_id, scene, available, scores: {version, taxonomy, emotion,
craft: {pacing, cinematography, bgm_fit, sound, performance, dialogue}, craft_overall, rubrics:
[{id, label, version, type, type_confidence, value, coverage, benchmark, criteria: [{id, label,
signal, params, value, target, mode: range|up|down, score, weight, detail, why}], rationale}],
rubric, memorability, drag (+flag), skippable, novelty (+basis library|film, nearest[])},
engagement, audience_emotion, feedback[]}`.

### GET · POST /api/movies/{id}/scores/feedback · DELETE /api/movies/{id}/scores/feedback/{fid}

👍 / ✏️ on a score, stored as an annotation (`target_type: "scene_score"`). Body `{scene_idx,
score, verdict: confirm | correct, value? (0–100, required for correct), note?}`; `score` is
`emotion | craft_overall | memorability | drag | skippable | novelty | engagement |
audience_emotion | craft.<name> | rubric:<id>` (else 422). POST → 201 `{id, scene_idx, score,
verdict, model_value, value, note, created_at}` (`model_value` = the score when the feedback was
given). GET lists them (`?scene_idx=`); DELETE undoes one.

### GET /api/benchmarks

The benchmark library: `{items: [{movie_id, title, year, label: hit | average | flop, source,
outcome, note, active, scored, created_at}]}` (`scored` = the movie has scene scores). Managed with `amm benchmark add --movie ID [--label] [--note]`,
`remove`, `list`; without `--label` the outcome is read (read-only) from AuraPredictor
(`india_movies_data_collection.hit_flop_avg`, else `movie_prediction_features.performance_tier`).

## Songs (P15)

Songs are also the `song` segment kind (`data`: idx, singers, song_type, composer, kind, overall,
hook occurrence times, structure sections).

### GET /api/movies/{id}/songs
Every song in film order: span, title / singers / lyricist / composer with `sources` (credits,
llm, manual), `song_type`, `presentation` (performance | background | mixed), `kind` (song | bit),
`scores` {overall, audio, lyrics, video, placement, virality} (0-100 or null), `why_it_works` /
`what_to_fix`, `radar` (7 axes, 0-1 or null), `music` (tempo, key, mode, moods, genres,
instruments, loudness, vocal clarity), `structure` (sections in film time), `hook` (source audio |
lyrics, strength, repetitions, time_to_hook_s, occurrences_s), `theme`, `placement` (engagement
before / during / after, speed_breaker_risk, rationale), `video` briefs. No lyric lines.

### GET /api/movies/{id}/songs/{idx}
One song in full: the brief plus `lines` (n, start_s, end_s, text, roman, en, words
[[start, end, word]]), `audio_features`, `video_features`, `lyrics` (analysis, rhyme, repetition),
`score_detail` (each sub-score's criteria with value, target, mode, score, weight, why) and
`detection` (evidence, interruptions, rationale). 404 for an unknown idx.

### GET /api/movies/{id}/songs/lyrics
`{songs: [{idx, title, start_s, end_s, language, lines}]}` for the karaoke panel.

## Screening Room (P16)

Thresholds live in `taxonomy/screening.yaml` (version in every response).

### GET /api/movies/{id}/moments
The moments feed, time-sorted: `{movie_id, version, preroll_s, counts: {reaction, line, bgm_drop,
scene, song}, items: [{t, end_s, category, kind, label, strength (0–1), why, scene_idx, ref,
data}]}`. Sources: P14 reaction markers (p ≥ `reactions.min_p`) and attention-drop windows, P13
dialogue impact (a line's top kind in `lines.kinds` at or above its `min`; `data.text`,
`data.speaker`), P06 BGM drops (rise ≥ `bgm_drops.min_rise`, then the strongest
`max_per_hour` × film hours), P13 scene-type entries (top type in `scene_types.types` with
confidence ≥ `min_confidence`) and P15 song starts. Moments of the same category and kind within
`merge_within_s` keep the stronger. The UI jumps to `t − preroll_s` (scene and song starts jump
exactly).

### GET · POST /api/movies/{id}/ratings · DELETE /api/movies/{id}/ratings/{rid}
Your own rating of a scene's emotion (feedback mode), stored as an annotation
(`target_type: "scene_emotion"`, `field: "rating"`). One per scene: a second POST for the same
scene replaces it. Body `{scene_idx, intensity (1–5), family, nuance?, note?}`; an unknown family
or a nuance outside the family is 422, an unknown scene 404. POST → 201 the rating: `{id,
scene_idx, at_s (scene midpoint), start_s, end_s, intensity, family, nuance, note, model, agree,
created_at}`. `model` is a snapshot of the model's reading when you rated (`score`, `band` 1–5 by
`ratings.bands`, `expressed` and `audience` family / nuance / intensity, `scores_version`);
`agree = {intensity (|delta| ≤ intensity_tolerance), delta (yours − model band), family (yours is
the expressed or audience family)}`. GET → `{movie_id, version, bands, labels, summary: {n,
intensity_mae, intensity_bias, intensity_agreement, family_agreement}, items}`.

### GET /api/movies/{id}/annotations?format=json|csv&target_type=
Every annotation of the film (scene edits, score feedback, ratings, …). JSON → `{movie_id, title,
counts (per target_type), items: [{id, target_type, target_id, scene_idx, at_s, field, verdict,
old_value, new_value, note, author, created_at}]}`. CSV is an attachment
(`movie-<id>-annotations.csv`) with the same columns; dict cells are JSON-encoded.

## Movie Report (P17)

Every threshold and weight lives in `taxonomy/scorecard.yaml` (its version is `scorecard.taxonomy`).
Each metric has the shape `{value, unit, band, inputs, rationale, moments: [{t, scene (0-based),
label}], score?, flag?}`, so the UI can explain any number and link it to the film.

### GET /api/movies/{id}/report
Response: `{movie, ready, computed_at, scorecard, synthesis, cast, crew, comparables}`.

- `movie`: title, poster and backdrop URLs, genres, overview and TMDB vote.
- `scorecard`: the `movie_scorecard` stage's output without `features`, or null before the stage has
  run:
  - `stats`, `arc` (`t`, `engagement` and its smoothed curve, `fortune` with z-scores, `shape` with
    fits and template, `peaks`, `median`, `mean`, `p90`, `story_span`)
  - `acts` (LLM acts, else quarters)
  - `metrics`: judged_story, judged_direction, judged_supporting, judged_emotion, judged_visuals,
    judged_action, judged_comedy, judged_villain (absent without a film judgement; the last three have
    `value: null` and the reason in `rationale` when the film has too little of them), first_act_grip, sagging_middle, second_half_drop, first_half, second_half, pacing, interval_hook, climax_payoff,
    variety, repeat_value, whistle_moments, elevation_moments, lead_screen_share,
    hero_villain_balance, heroine_screen_share, certification (+ `dimensions`), songs (+ placement
    `map`), craft (+ `parts`), stats
    - `first_half` and `second_half`: the mean of the half's story and emotion as judged and its engagement
      (`inputs.parts`); engagement alone without a film judgement. Not rating components.
  - `segments` (rubric cards), `characters` (emotional range and presence)
  - `rating` (`value` 0–10 or null when there is no audience curve, `exact` (unrounded, what ratings are computed from), `components`, `penalties`,
    `verdict`, `verdict_line`, `rationale`)
  - `what_worked` / `what_didnt` (`source` is `model` or `llm`), `top_emotions`
- `cast`: characters with a story role or lead rank, each with its actor's `PersonCard`.
- `crew`: director, music director, cinematographer, editor and writer cards.
  - A `PersonCard` has a `track_record` summary: films before this one, lead films, mean rating,
    hit rate and recent films (AuraPredictor tables, read-only).
- `comparables`: `{ready, scored_movies, needed, items: [{movie_id, title, year, poster_url,
  similarity, closest_on, rating, verdict, arc_shape, outcome}], basis}`.
  - Nearest neighbours by z-scored scorecard features, computed at request time.
  - `ready` is false until `comparables.min_movies` films have a rating.
  - `outcome` comes from the benchmark library, else AuraPredictor. Revenue carries no currency.

### GET /api/movies/{id}/scenes/table
Scenes Explorer rows: `{movie_id, rows, facets}`.

- Each row has: `idx`, `start_s`, `end_s`, `duration_s`, `types` (label and confidence), `summary`,
  `location`, `time_of_day`, `narrative`, `expressed` and `audience` emotion, `engagement` (mean,
  peak, min), `characters` and `song_idx`.
- `scores`: emotion, rubric (+ id and label), craft, memorability, novelty, skippable and drag.
- `flags`:
  - `song`: song type ≥ 0.4 or an overlapping song.
  - `fight`: fight type ≥ 0.4.
  - `comedy`: comedy type ≥ 0.4.
- `facets`: `types`, `families`, `nuances` by family, and `characters` with their scene counts.
- Filters, sorting and selection live in the URL (`?type&fam&nu&side&char&flag&score&min&max&q
  &sort&dir&view&sel`). `sel` is 1-based.

### GET /api/movies/{id}/people
`{movie_id, duration_s, ready, scorecard, dialogue_source, characters}`.

- `characters` are the P09/P10 characters merged with:
  - `story_role` / `story_why` (P13 roles)
  - `emotional_range` (face nuances ≥ 3% of readings: counts, entropy, top nuances)
  - `presence` (on-screen share in 160 slices of the film)
  - `credit` (`PersonCard` with track record)

## Validation (P18)

Social validation against AuraSocialMediaService (read-only). Sources, link methods, reception
and the tuner are documented in docs/FEATURES.md. Thresholds and weights live in
`taxonomy/social.yaml`.

### GET /api/movies/{id}/social
The film's match and reception: `{status, match, candidates, manual, linked_at, corpus, links,
ready, link_stats, videos, film, songs, top_scenes, characters, segments, aspects, lines}`.

- `status`: `not_run`, `none` (no candidate), `candidates` (none confident enough), `unmatched`
  (cleared by hand) or `linked`.
- `match` / `candidates`: `{tracked_release_id, managed_entity_id, entity_name, title,
  original_title, tmdb_id, release_date, language, keywords, context_terms, confidence, method,
  evidence}`.
- `corpus`: rows per table, `labelled`, `with_text` (0 when only history rows exist), `videos`,
  `feedback`, `rescored`.
- Each reception entry: `{type, key, id, label, start_s, end_s, posts, labelled (count with a
  sentiment), labelled_weight, weighted, buzz, approval (shrunk), approval_raw, readme_score,
  pct_positive, counts, emotions, platforms, methods, time, samples}`. `samples` are up to 4
  linked posts, `{key, platform, kind, posted_at, text, author, permalink, intent, weight,
  engagement, sentiment, link: {method, confidence, evidence}, data}`.
- `songs` are in film order and `top_scenes` by weighted volume (top 10).

### GET /api/movies/{id}/social/posts?target=song:12&limit=20&offset=0
The linked posts of one target, most confident first: `{target, total, offset, items}`.
`target` is `<type>:<key>` and the type is one of movie, segment, aspect, scene, song,
character or utterance (422 otherwise).

### PUT /api/movies/{id}/social/match
Body `{release_id?, entity_id?, clear?}` picks one of `candidates` (422 otherwise) or clears the
match. The choice is marked `manual` and kept by later runs. Re-link afterwards with `POST
/api/movies/{id}/rerun {stage: "social_link", downstream: true}` (the page's Refresh, or `amm
validate link --movie`).

### GET /api/movies/{id}/validation
`{movie_id, title, ready, model_version, release_date, match, film, levels}`.

Each level is `{level, metric, observed, predictor, points, stats, calibration, misses}`:
- `points`: `{type, key, id, label, start_s, end_s, predicted, observed, n_posts, rank_pred,
  rank_obs, miss}`.
- `stats`: `{n, spearman, spearman_p, spearman_ci90, kendall, kendall_p, pearson, pearson_p}`, or
  `{n, spearman: null, note}`.
- `calibration`: `{bins: [{pred, obs, n, pred_range}], slope, intercept, mae}` for approval.
- `misses`: points with a rank gap ≥ 25, plus `direction` (`over-predicted` /
  `under-predicted`) and `samples`.

### GET /api/validation
`{films, across, models}`.

- `films`: one row per film with a match or validation: `{movie_id, title, year, status, entity,
  ready, posts, approval, readme_score, model_version, levels: {"song.approval": {n, spearman,
  kendall, note}, …}}`.
- `across[metric]`: the movie level across films, `{points, stats, calibration}`.
- `models`: `{active: {kind: version}, baselines, versions: [{id, kind, version, status, weights,
  baseline, n_samples, note, created_at, activated_at, report}]}`.

### POST /api/validation/tune · POST /api/validation/versions/{vid}/activate · POST /api/validation/rollback
- `tune`: body `{kinds?: ["scene_emotion", "audience_stimulus"], note?}` → 201 with `models` plus
  `proposed` (ids). Each version's `report` has `status` (`improves`, `no_gain` or
  `insufficient`), `rationale`, `gain_loo`, `changes`, `before`, `after` and `movies`.
- `activate` → `models`. It returns 409 for an `insufficient` proposal and retires the kind's
  previous active version.
- `rollback`: body `{kind}` → `models`, back to the YAML weights.

## Predictor (P19)

AuraPredictor features (schema in `backend/amm/taxonomy/predictor.yaml`, documented feature by
feature in docs/FEATURES.md), "Send to AuraPredictor", and Compare. Code: `amm/api/predictor.py`.

### GET /api/predictor/schema?level=movie|scene|song&format=summary|jsonschema
- `summary` (default): `{version, hash, groups: {id: {label, description}}, levels: {movie|scene|song:
  [{key, group, type, unit, range, values, avail (pre|post), source, aura, definition}]}}`.
- `jsonschema`: a draft 2020-12 JSON Schema for one record of `level` (every key required, null
  allowed, `additionalProperties: false`, ranges as `minimum` / `maximum`, `x-availability`,
  `x-unit`, `x-group`, `x-source-stage`, `x-aurapredictor`).

### GET /api/movies/{id}/features?format=json|csv|parquet&level=movie|scene|song&pre_release_only=false
- JSON, movie level: `{schema_version, schema_hash, movie_id, title, computed_at, pre_release_only,
  post_release_keys, stored, features, provenance: {key: {source, rationale?, clamped_from?}},
  validation: {valid, errors, scene_errors, song_errors, coverage: {filled, total, by_group}},
  scenes, songs, prediction}`.
- `stored: false`: `predictor_export` has not run for this schema version, so the record was
  computed on request (same code).
- CSV and parquet: one level per file, as an attachment (`movie-<id>-<features|scenes|songs>[-pre]-v<version>.<ext>`).
  The leading columns are `movie_id, movie_title, schema_version`, then the schema keys in order.
  Lists are JSON in CSV and `list<string>` in parquet. Parquet metadata: `amm_schema_version`,
  `amm_level`.
- `pre_release_only`: JSON drops the post-release keys. CSV and parquet keep the columns blank, so
  files stay concatenable.
- 404 for an unknown movie.

### GET /api/movies/{id}/predictor
`{movie_id, inputs, sources, missing, user_keys, required, ratings, rating_ceiling, rating, verdict,
request_fields, endpoint, budget_unit, last}`.

- `inputs`: `title, release_date, language, budget, runtime_min, genre, cbfc_rating,
  production_company, lead_actor, supporting_actors, director, music_director`, derived from the
  features and TMDB.
  - People are in AuraPredictor's spelling where its data has them, because it matches names
    exactly. Otherwise they are as credited, and AuraPredictor treats them as unknown.
  - `cbfc_rating` is our indicative band mapped to U / UA / A.
- `sources`: where each input came from, including how a name was matched.
- `required`: AuraPredictor's required fields (`title, release_date, language, budget,
  runtime_min`). `missing` lists those that are still empty, or a non-positive budget or runtime.
- `ratings`: the assumed ratings that will be scored: AuraPredictor's defaults 4, 6 and 8, plus our
  virtual-audience rating (one decimal).
- `rating_ceiling`: AuraPredictor scores every rating above it the same (8.05).
- `budget_unit`: `USD`, the units of `india_movies_data_collection`.
- `request_fields`: the request body field → input mapping (predictor.yaml `aura_predictor.request`).
- `last`: the last successful prediction, or null.

### POST /api/movies/{id}/predictor/predict
Body `{release_date?: "YYYY-MM-DD", budget?: number > 0, overrides?: {input: value}}`. The user's
values win over the derived ones. It is 422 for a bad date, a budget of 0 or less, or an unknown
input.

It sends AuraPredictor's `POST /v1/predict/upcoming`. The contract is AuraPredictor's
`aurapredictor/api/README.md`, recorded in `backend/tests/fixtures/aurapredictor/`. The camelCase
body is `movieName, releaseDate, language, budget, runtime, genre, cbfcRating, productionCompany,
leadActor, supportingActors (≤ 4), director, musicDirector, ratings`.

It always answers 200, with
`{status, message, url, request, rating, bands, chosen, why, notes, model_version, currency,
sources, elapsed_ms?, http_status?}`:

- `status`:
  - `ok`
  - `unavailable`: AuraPredictor is down or timed out, or answered 503 because its model is not
    trained
  - `error`: a 422 (its field errors are in `message`), another HTTP error, a non-JSON body, or no
    predictions
  - `incomplete`: `missing` lists what to fill in, and nothing is sent
- `bands`: AuraPredictor's `predictions` as `[{rating, revenue, low, high, currency}]`, sorted by
  rating. `revenue` is the predicted gross; `low` / `high` are its out-of-sample error band.
- `chosen`: the index of our own rating, which AuraPredictor scored. `why` says so, and notes the
  ceiling when our rating is above it.
- `notes`: AuraPredictor's notes on every value it assumed or approximated. `model_version` is its
  `modelVersion`.
- Only an `ok` result is stored, in `predictor_features.prediction`. It survives stage re-runs.

The server is `AURA_PREDICTOR_URL`, else predictor.yaml `base_url` (`http://127.0.0.1:8082`).

### GET /api/predictor/health
`{reachable, url, status, model_loaded}`, from AuraPredictor's `GET /healthz`, or
`{reachable: false, url, error}`.

### GET /api/compare?ids=1,2[,3,4]
`{schema_version, movies, arcs, scorecard, songs, features, groups}`. The first id is the baseline
for every delta.

- `movies`: `[{id, title, year, poster_url, ready, rating, verdict, arc_shape, runtime_min}]`.
- `arcs`: `{x: [0…1] (101 points), series: [{movie_id, engagement, fortune}]}`. Each series is
  resampled onto the share of the story span. It is null when the film has no scorecard.
- `scorecard`: `[{key, label, unit, better: up|down, values, deltas}]`. The rows are in
  predictor.yaml `compare.scorecard`.
- `songs`: `[{movie_id, songs: [{idx, title, start_s, duration_s, song_type, presentation, overall,
  audio_score, lyrics_score, video_score, placement_score, virality}]}]`.
- `features`: every movie feature, `{key, group, type, unit, avail, definition, values, deltas,
  spread}`. `spread` is (max − min) / the schema range, or 0 / 1 for categories. Rows are sorted
  by spread, largest first.
- Errors: 422 unless there are 2–4 integer ids; 404 for an unknown movie.

## Outlook (P22)

An IMDb-style audience rating for a film and what to change to raise it
(`backend/amm/services/rating_outlook.py`, rules in `taxonomy/outlook.yaml`).

### GET /api/movies/{id}/outlook
Computed on request. `estimate` {value, low, high, status provisional|calibrated, model_version,
va_rating, base_rate, percentile, why, vs_truth?} (null with `why` when the scorecard has not run);
`truth` {best, candidates[]} (Whistle › imdb entered › AuraPredictor rating_10 › TMDB, each `usable` or not);
`readiness` {rated_films, needed, still_needed, calibration}; `strengths[]`; `improvements[]`
{rank, id, kind component|penalty, title, area, current, target, suggestion, moments[],
impact_va, impact_rating}; `potential`; `expectations` {genre, items[], missing[]};
`critic` {what_worked, what_didnt}.

### PUT /api/movies/{id}/outlook/truth
Body `{imdb_rating: 1–10 | null, imdb_votes?, imdb_id? (tt…), note?}`; null clears it. Returns the
outlook. 422 on out-of-range values.

### GET /api/outlook/calibration · POST /api/outlook/calibration
Status (active version, recent versions, rated films, films needed) · fit a proposed
`audience_rating` version (`insufficient` below the minimum; `report.status` improves|no_gain).

### POST /api/outlook/calibration/{vid}/activate · POST /api/outlook/calibration/rollback
409 when the version is `insufficient`. Rollback returns to the provisional mapping.

### GET /api/outlook/candidates?language=tamil&per_band=3
Released films with ≥ 1000 votes in AuraPredictor's data, the most recent per rating band.


## Personas (P23)

Audience personas built from AuraSocialMediaService posts and the film tables (all read-only,
`public.<table>`). The definitions, minimum counts, filters, weights and thresholds live in
`taxonomy/personas.yaml`. Each build is an immutable row of `persona_versions`; a rebuild only
ever adds a version. Every trait carries its count `n`, a flat and a recency-weighted value, and a
short `rationale`; a trait below its minimum counts has `status: "not_enough_data"` and no value.

### GET /api/personas
Every persona in personas.yaml, enabled or not: `{items, segments, taxonomy_version, cadence,
window_years, active_job}`. Each item: `{id, label, enabled, languages, regions, composite,
latest, rebuild_due, rebuild_reason, alerts}` (`alerts`: P26 drift alerts `{kind, text}`). `latest` is the newest ready version's summary (below) or
null. `segments` are the sub-audiences `{id, label, description}`. `active_job` is the queued or
running rebuild `{id, status, personas}` or null.

### GET /api/personas/{id}?version=2026-12&segment=mass
One version (the newest ready one by default): `{persona, version, traits, segment,
segment_traits?}`. 404 for an unknown persona or version, a persona that was never built, or an
unknown segment. With `segment` (`mass`, `young_urban`, `family`, `diaspora`), `segment_traits` is
that sub-audience's block; `all` (the default) returns none.

A version summary: `{id, persona_id, version, status, as_of, window_start, window_end, built_at,
taxonomy_version, input_hashes, diff, error, job_id, headline}`. `headline`: `{rated_films,
genuine_opinion_posts, rating_base, hit_rate, top_like, top_hero, summary}`. `diff`:
`{from_version, summary, items: [{key, label, target, from, to, change, text}]}`, e.g.
`"Horror +0.40"`, `"hero X support down 12%"`, `"new top rating like: Horror"`.

`traits`:
- `persona`, `version`, `as_of`, `window {start, end}`, `recency_half_life_months`.
- `base`: `rating {n, flat, weighted, sd, median, p25, p75, sources, bombing_downweighted}`,
  `hit {n, flat, weighted, counts, shares}`, `sentiment {n, flat, weighted}`, `rationale`.
- `likes` / `dislikes`: `{rating: [...], hit: [...]}`, the top items by the shrunk, weighted
  delta: `{key, label, kind, target, n, mean, base, delta, delta_flat, evidence}`.
- `rating_vs_hit`: traits where the two targets disagree `{key, label, kind, text, rating, hit}`.
- `genres`: `{key, genre, films, rating, hit, posts, volume {films, share, last_12m, earlier},
  rationale}`; `genre_pairs` (e.g. `pair:comedy-horror`).
- `format`: `runtime`, `songs`, `certificate`, `remake`, `release_timing`, each
  `{label, levels: [{key, level, films, rating, hit, rationale}]}`.
- `release_context`: release clashes `{definition, levels, films}`.
- `people`: `heroes`, `directors`, `music_directors`, `supporting`, each `{rows, top, top_rule,
  shown, with_data, not_enough_data}`. A row: `{key, name, films, titles, mean_rating, hit_rate,
  rating, hit, sentiment, opinion_posts, positive, negative, net_sentiment, fandom_posts, support,
  components, trend, rival_fan_negativity, rival_fandoms, rationale}` (+ `flags`, `billing`,
  `role_history` for supporting cast). Fan posts and rival-fan negativity are never in
  `net_sentiment`.
- `cross_language`: `{languages, dubbed_releases, dubbed_summary}`.
- `themes`: `{id, key, label, verdict (rewards / punishes / neutral / not_enough_data), posts,
  net, delta, evidence_sources, certificate, examples, rationale}`.
- `emotions`, `aspects {topics, feedback}`.
- `reception` (absent before 2026-12-24): `films[] {film, liked, disliked, net, praise[], criticism[],
  fan_posts, other_posts, fan_net, other_net, gap, driver}` (`driver`: `fans`, `critics`, `everyone`,
  `not_enough_data`), `aspects[] {key, label, status, films, net, liked_in, disliked_in, praise[],
  criticism[]}` (each film counts once) and `fan_gap {films, mean, fan_driven}`.
- `fanbase` (same): `rows[] {name, roles, gender, fan_posts, accounts, films}`, `with_fans`.
- `segments` (per sub-audience: post stats + `genres`, `heroes`, `themes`, `emotions`),
  `segment_splits`, `segment_agreements` (`{key, label, gap, text, segments {id: {n, net}}}`).
- `flags`: `rival_fan {rule, posts, by_hero}`, `bursts {rule, posts, clusters, items}`,
  `rating_bombing {rule, films}`; each with its evidence and example posts.
- `coverage`: films, rated films, candidate / genuine opinion / fan posts, films with posts,
  posts per sub-audience, fan-war and burst drops, exclusions, language weights, LLM tagger use.
- `freshness`, `image_break` (P24; absent in versions built before it): see "Archetypes and
  freshness" below.
- `profile`: `{method: llm | template, summary, loves, punishes}`; each claim `{text, cites}`
  names the trait keys it rests on.

### GET /api/personas/{id}/versions
Every version (ready, building, failed), newest first, as version summaries.

### POST /api/personas/{id}/rebuild
Body `{force?: false, as_of?: "YYYY-MM-DD"}`. Queues a `persona_rebuild` job (it runs on the
worker and shows in the Analysis Monitor with `label: "Persona rebuild: <id>"`): 202 `{job_id,
personas, ...}`. 409 `{detail, job_id}` while a rebuild is queued or running, 422 for a disabled
persona. Without `force` the job skips a persona already built this month.

The scheduler (`AMM_PERSONA_SCHEDULER`, on by default) checks on backend start-up and then daily.
It queues one rebuild job for every enabled persona whose newest version is older than the
cadence; otherwise, when the last text-signal capture is older than personas.yaml
`capture.every_hours`, a capture job (`params.capture_only`, label "Persona text-signal
capture and track record"). AuraSocialMediaService deletes post text after 28 days and keeps labels and metadata,
so names, keyword themes / emotions, sub-audience cues, LLM tags and burst membership are
captured into `persona_post_signals` while the text exists (never the text itself) and read back
by later builds. `coverage.text_signals` = `{with_text, from_capture, text_lost_uncaptured}`.
A worker must run for jobs to execute.
CLI: `amm persona rebuild [--persona tamil] [--as-of YYYY-MM-DD] [--force] [--no-llm]`,
`amm persona list`, `amm persona show <id> [--version] [--segment]`, `amm persona diff <id>`,
`amm persona schedule`, `amm persona capture [--no-llm]`.


## Archetypes and freshness (P24)

What kind of film the audience would call it, finer than genre (`taxonomy/archetypes.yaml`: 26
archetypes, the freshness curve, the validation rules and the image-break settings).

### GET /api/movies/{id}/archetypes
`{movie_id, taxonomy_version, status (tagged | override | not_tagged), archetypes, automatic, note,
model, tagged_at, why, options, max_archetypes, freshness}`. `archetypes`: up to 3 `{id, label,
weight (sums to 1), confidence, reason, used}`; `used: false` = too unsure to count for freshness.
`automatic` is the LLM's answer, kept beside a manual one. `options` are the choices for an
override. `freshness`: per persona with a P24 version `{persona, label, version, as_of, active,
archetypes: [{id, label, status, index, rationale}]}`; `active: false` = information only.

### PUT /api/movies/{id}/archetypes
Body `{archetypes: [{id, weight}] | null, note?}`. Weights are normalised; `[]` = none fits; `null`
goes back to the automatic tag. An override wins over every tag, survives a re-tag and is used by
the next persona build. Returns the GET body. 422 for an unknown or repeated archetype, or over 3.

### GET /api/personas/{id}/freshness?version=2026-12.4
`{persona, version, available, why, freshness, image_break}` (`available: false` for a version
built before P24).
- `freshness`: `{status, note, active, weight {rating, hit}, center, rule, history, board,
  validation, spot_checks}`.
  - `board` rows, freshest first: `{id, label, status (overdue | saturated | neutral | unproven),
    index (0..1, null = no hit on record), gap_months, gap_score, saturation, releases_12m,
    releases_36m, share_12m, usual_share, films, last_hit, by_language?, rationale}`.
  - `validation` per target: `{status, n, effect (freshness 1 vs 0), ci_low, ci_high,
    adjusted_effect, credible, weight, reason}`. Not credible = weight 0.
  - `spot_checks`: named past films scored as of their own release.
- `image_break`: `{status, rule, leads, leads_with_image, with_data, rows}`; a row `{name, films,
  usual, rating, hit, outside_films, segments, rationale}`, each effect `{status, n_outside,
  n_inside, raw_delta, delta (shrunk)}`.

CLI: `amm archetypes tag [--movie ID] [--limit N] [--retag KEYS] [--force]`,
`amm archetypes override <film> --set id:weight,... | --clear [--note]`,
`amm archetypes validate [--persona] [--top]`.


## Persona rating (P25)

A film's rating under one audience persona, judged against its Whistle (below). Terms, caps and acceptance rules:
`taxonomy/persona_rating.yaml`. Every result is stored in `persona_ratings` with its inputs.

### GET /api/movies/{id}/outlook?persona=tamil&before=release&refresh=true
Without `persona`: the P22 outlook. With it: the same body plus `persona_rating`. `before=release`
uses the persona as it was before the release day. Nothing shown to an audience (trailers, teasers,
posts about the film) is ever an input. `refresh` recomputes. 404 unknown film or persona; 409 with a reason when it cannot be rated.
`persona_rating`:
- `rating` {value, low, high, base, announced, watched, learned, total, scale, percentile, films}.
  `base` + `announced` (known without watching) + `watched` (what our analysis changed) + `learned` (what the other watched films taught, 0 without lessons; `model.learned` {films, why}) = `total`. `scale` = `whistle` (base and
  percentile rest on Whistle scores) or `imdb` (no Whistle calibration is active).
- `breakdown[]` {id, label, status (ok | no_data | off), points, weight, gate, why,
  parts[] {label, points, why, audience_share}}. `rating.base` + the points = `rating.total`.
- `gate`, `hype` {expected, delivered, delivered_known, verdict, components[], missing[]},
  `segments[]`, `split`, `similar` {loved[], disliked[], rule}, `loves[]`, `dislikes[]`,
  `improvements[]` (P22's, re-ranked: `persona_impact`, `persona_why`; `lesson` when audiences taught something about the score), `missing[]`.
- `persona` (with version), `model` {version, status whistle | fitted | default, note, mae, craft},
  `basis` {mode newest | release, why, as_of}.

### GET /api/movies/{id}/personas?before=release
Every enabled persona side by side: `{movie_id, default, language, items[], differences[]}`. An item
is `ok` or `not_ratable` with `why`; `differences` are the terms, widest spread first.

### GET /api/personas/{id}/calibration
The active weights, recent versions and their reports (leave-one-out errors, hype effect).
`POST /api/personas/{id}/calibration/{version_id}/activate` and
`POST /api/personas/{id}/calibration/rollback` switch them.

### Whistle: GET /api/whistle
Whistle is whistle-site's audience score in percent; / 10 it is the film's real rating and the target
of every prediction. It is the first source in the outlook's `truth`, only from the release day on,
and never an input: a film's own score is left out of its own prediction. Returns:
- `watched` {n, needed, mae, range, films[] {movie_id, title, language, whistle, predicted, plain, miss, imdb,
  imdb_miss}}: the accuracy. `imdb` is null with too few votes. `n`, `mae` and `range` are
  Whistle's; `imdb_n` and `imdb_mae` are the same for IMDb. `whistle` and `miss` are null for a film with
  only an IMDb rating. Only films we analysed count. `range` (half the likely range) is null until `needed` films.
- `synced_at, films, scored, new_since_fit, calibration {id, version, status, created_at, report}`: the
  starting level, tested on films **not watched here**; not an accuracy. `report` has `mae`,
`within_1`, `loo_mae` {average, level, plain, default, fitted}, `languages`, `gain`, `why` and
`films[]` {title, language, release, whistle, predicted, miss}, each guessed from all the others.

- `learning[]` (newest first) {version, created_at, films, new_mae, active_mae, adopted, why, fanbase}:
  each automatic fit against the version in use, on the same films. A worse one is never adopted.

- `watched_learning` (null before the first lesson) {version, learned_at, films, kind none | level | craft |
  parts, why, mae, steps[], replayed, scores, points}: what the watched films taught (P26e). `steps[]` rates each film
  with only the lessons before it (`plain` = without learning). `scores` {score: {shift, films, agreed, why}} comes
  from the audience summaries. `points` {films, compared, said, opposite, missed, often_missed[]} counts the
  audience's clear points we had already made. Rules: `taxonomy/learning.yaml`. Films under its `leave_out`
  and partial films teach nothing and are named in `why`; their own pages stay.

### GET /api/movies/{id}/direction-appeal
How much of the audience will praise the direction, predicted from other films' summaries and our own direction score;
the film's own summary is never used. `{status: "not_judged", why}` or `{status: "ok", value (%), liked, liked_from,
score (strict, 0-100), usual (%), usual_films, average_score, films, learned, errors {usual, set, learned?}, why,
criteria[] {id, label, score, weight, why, scenes}}`. Rules: `taxonomy/direction_appeal.yaml`.

### GET /api/movies/{id}/audience-check
Our scores against what the film's real audience said (AuraSocialMediaService's summary). It checks
the rating and never feeds it. `{status: "not_released" | "no_summary", why}` or `{status: "ok", analysed_at, posts,
liked, disliked, net, fans, compared, agreed, good_at, aspects[] {aspect, label, liked, disliked,
audience, score, verdict, agree, praise[], criticism[]}, points}`. `agree` is null when either side is unclear.
`points` (null until compared) {method llm | scores, items[] {aspect, status said | opposite | missed | unknown, ours,
why}, compared, said, opposite, missed, ours}: whether our strengths and fixes had said it. `ours` counts all our
points; the ones a summary does not mention are not errors.
An item without `ours` takes its status from the aspect's current score, on every read.

CLI: `amm whistle learn [--force]` (the starting level, then the watched films), `amm whistle sync [--feed]` (also daily with the persona scheduler; `AMM_WHISTLE_FEED`),
`amm whistle fit [--activate]`, `amm whistle status`, `amm whistle activate <id>`,
`amm whistle rollback`. Rules: `taxonomy/whistle.yaml`.

CLI: `amm persona rate --movie 1 --persona tamil [--before-release] [--refresh]`,
`amm persona fit [--persona] [--as-of] [--activate]`, `amm persona activate <id>`,
`amm persona rollback <persona>`.

## Track record (P26)

Ratings frozen before a film's release, scored against its Whistle / 10. Rules: `taxonomy/forward.yaml`.
A rebuild predicts every film in the persona's languages releasing in the next 60 days; the daily
job adds newly announced films, scores released ones, checks for drift and, after 5 newly scored
films, proposes a weight fit (never activated). `persona_predictions` rows cannot be updated or
deleted (trigger) nor written on or after the release day in India (CHECK); scores are kept apart in
`persona_prediction_scores` and follow the Whistle as it moves (`first_actual` is the first one).
A film counts once per persona: its last prediction before release.

### GET /api/personas/{id}/track-record
- `accuracy` {basis, status ok | not_enough, n, needed, mae, text}: the Outlook line. `basis: watched`
  counts only films analysed before release (`outlook_basis` in forward.yaml).
- `groups[]` (all | watched | announced), `segments[]`, `months[]` (+ `rolling` over `rolling_months`):
  each {n, mae, bias, coverage, baseline_mae, gain}. The baseline is the audience's average Whistle on
  the prediction day; `gain` > 0 means the persona is the better guess. Sub-audiences are compared
  with the whole film's Whistle.
- `pending` {upcoming, waiting, next_release, last_release}, `hits[]`, `misses[]` (predictions),
  `alerts[]` {kind drift | below_baseline, text}, `proposal` {id, version, status, forward_films, why} or null.

### GET /api/personas/{id}/predictions?status=pending|waiting|scored
`{items[]}`, newest release first: `{id, title, language, release_date, status, watched, movie_id,
predicted, low, high, baseline, actual, first_actual, error, covered, predicted_at, persona_version,
model_version, earlier_predictions, segments[], terms[], drivers[]}`. `error` is predicted minus actual.

CLI: `amm persona predict [--persona tamil] [--no-llm]`, `amm persona score [--no-sync]`,
`amm persona track-record <id>`, `amm persona fit --include-forward` (a proposal only: it refuses
`--activate`).

## Director Studio (P27)

Takes, songs and score cues of a film in production, scored against reference scenes. A clip is a
`movies` row with `kind = 'clip'` plus a `studio_clips` row, so jobs, media, faces and series work
with its `movie_id`; film lists, personas, training data and tuning leave clips out. Rules:
`taxonomy/studio.yaml`. Validation errors are 422 with the field name in `loc`.

### GET /api/studio/meta
`scene_types[]` {id, label, rubric}, `song_types[]`, `emotions[]`, `roles[]`, `limits` {min_s, max_s,
upload_max_bytes, video_ext[], audio_ext[]}.

### GET|POST /api/studio/projects · GET|PATCH|DELETE /api/studio/projects/{id}
Body: `title`, `language`, `notes`, `cast[]` {person_id?, name, character, role}. GET by id adds
`items[]` (clip cards). DELETE answers 409 while the project has clips.

### POST /api/studio/uploads?name=take1.mov
Raw file as the body → `{path, name, bytes}` under `$AMM_DATA_DIR/_studio/uploads`. Use `path` as a
clip's `source_path`. Only these copies are ever deleted with a clip.

### POST /api/studio/projects/{id}/clips
`{source_path, content: scene|song|bgm, scene_type, scene_name, intended_emotion, notes}` → 201 clip
card with its `job`. Clips with the same `scene_name` are takes. Audio files take `song` or `bgm`.

### GET|PATCH|DELETE /api/studio/clips/{id} · POST /api/studio/clips/{id}/rerun
GET adds `review`: `overall`, `groups[]` {kind, score, percentile, refs {basis hits | benchmarks |
library | none, n, films, thin}, criteria[] (+ `ref_median`, `percentile`, `n_refs`), closest[]
(+ `play_url`)}, `findings[]`, `key_moment`, `curve`, `drops`, `reads_as`, `assumptions`, `feedback`
{source llm | rules, summary, items[] {kind, title, text, fix, t, end_s}}; and `cast_stale`, `takes[]`.
PATCH re-runs only what the change affects. Rerun body: `{what: review|cast|all}`.

### GET|POST /api/studio/clips/{id}/faces
Face clusters and the project's cast; POST `{cluster, person_id | null}` names a face and re-reviews
the clip. Several faces can be named in a row. 409 while the clip's faces are still being found.

### GET /api/studio/compare?clips=1,2[,3,4]
`criteria[]` {group, id, values {clip id: {value, score, percentile, detail}}, best, spread}, `marks`
(score on the `shared` criteria only), `recommendation` {clip_id or null when too close, margin, text,
reasons[], cautions[]}. 409 until every clip has a review; 422 for mixed scene types.
