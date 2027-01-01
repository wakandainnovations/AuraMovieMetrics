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
| P04 | Screening Room v1 (player + timeline) | ✅ done | 2026-12-15 | branch `p04-screening-room` → main (`dd41783`) |
| P05 | Shots & scenes | ✅ done | 2026-12-15 | branch `p05-shots-scenes` → main (`a85a2af`) |
| P06 | Audio analysis | ✅ done | 2026-12-16 | branch `p06-audio` → main (`dd73265`); follow-up `p06-nota-fixes` → main (`cb089c1`) |
| P07 | ASR / translation / diarization | ✅ done | 2026-12-16 | `7baf082` |
| P08 | Credits OCR + TMDB | ✅ done | 2026-12-16 | branch `p08-credits-tmdb` → main (`72c87f1`) |
| P09 | Faces + identity + leads | ✅ done | 2026-12-16 | branch `p09-faces` → main (`34bc33f`) |
| P10 | Active speaker / named transcript | ✅ done | 2026-12-18 | branch `p10-active-speaker` → main (`c367656`) |
| P11 | Emotion engine | ✅ done | 2026-12-18 | branch `p11-emotion` → main (`47d182f`) |
| P12 | Visual & cinematography | ✅ done | 2026-12-19 | branch `p12-visual` → main (`f89777e`) |
| P13 | LLM scene understanding | ✅ done | 2026-12-19 | branch `p13-llm-scenes` → main (`e45aa17`) |
| P14 | Virtual Audience + scores + rubrics | ✅ done | 2026-12-19 | branch `p14-audience` → main (`1571ab5`) |
| P15 | Songs module | ✅ done | 2026-12-19 | branch `p15-songs` → main (`5a76174`) |
| P16 | Screening Room v2 | ✅ done | 2026-12-20 | branch `p16-screening-room-v2` → main (`8ce7fc4`) |
| P17 | Movie Report + explorer pages | ✅ done | 2026-12-20 | branch `p17-movie-report` → main (`3c8cd6e`) |
| P18 | Social validation | ✅ done | 2026-12-21 | `88d3ae7` |
| P19 | AuraPredictor export + Compare | ✅ done | 2026-12-22 | `de8d122`; aligned with the AuraPredictor source in `fe678f8` |
| P22 | Rating outlook (IMDb-style rating, fixes, missing elements) | ⚠️ done, uncalibrated | 2026-12-22 | branch `p22-rating-outlook` → main (`bc22c56`) |
| P23 | Audience personas: data, traits, monthly rebuild | ⚠️ done, thin post coverage | 2026-12-22 | branch `p23-personas` → main (`fd765fa`) |
| P24 | Film archetypes + freshness | ✅ done (freshness weight on for Telugu ratings only) | 2026-12-23 | branch `p24-archetypes-freshness` → main (`458a702`) |
| P25 | Persona rating (persona selector) | ⚠️ done, craft uncalibrated; fits accepted for 4 of 5 personas | 2026-12-23 | branch `p25-persona-rating` → main (`73b76d8`); pre-showcase inputs only: `0ceda97`; Whistle target: branch `p25c-whistle-target` (`1436a13`); accuracy on watched films only: `f5636a7` |
| P26 | Persona track record (monthly forward checks) | ✅ done, 27 films pending, none scored yet | 2026-12-23 | branch `p26-track-record` → main (`30766aa`) |
| P26c | Unreleased films first; accuracy against Whistle and IMDb | ✅ done | 2026-12-24 | branch `p26c-validate-imdb` → main |
| P26b | Personas learn from audience summaries and fanbases; guarded learning from Whistle; Analysis Monitor fix | ✅ done, fanbase not predictive yet | 2026-12-24 | branches `fix-persona-job-monitor`, `p26b-persona-learning` → main |
| P26d | Training data for a future rating model | ✅ done, 1 of 100 films captured | 2026-12-24 | branch `p26d-training-data` → main |
| P26e | Learn from every watched film: Whistle misses and audience summaries | ✅ done, 2 films learned from | 2026-12-25 | branch `p26e-learn-from-watched` → main |
| P27 | Director Studio (was P20) | ⚠️ done, no hit films in the benchmark library yet | 2026-12-28 | branch `p27-director-studio` → main |
| P28 | Hardening & polish (was P21) | ✅ done: **v1.0 complete** | 2026-12-29 | branch `p28-hardening` → main |

Legend: ⬜ todo · 🟨 in progress · ✅ done · ⚠️ done with caveats (see notes)

## Environment facts (verified 2026-12-13)

- Machine: **Apple M1 Pro, 16 GB** unified memory, arm64, macOS (Darwin 24.6; checked 2026-12-28 with
  `sysctl`). Older notes say "M3 Pro, 18 GB": wrong, read them as this machine.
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
| 2026-12-15 | Series API = a power-of-two ladder (`bucket = native_dt·2^level`) with buckets aligned to absolute multiples. The client caches fixed 512-bucket tiles (LRU) and draws from a coarser cached level while a finer tile loads | A pan reuses tiles, so most frames fetch nothing. min/max/mean per bucket keeps peaks visible at any zoom. One format serves every later per-second metric |
| 2026-12-15 | Timeline responses use a strong ETag + `Cache-Control: private, no-cache`, not `max-age` | Re-running a stage rewrites the parquet or rows. Revalidating costs a 304 and never shows stale metrics |
| 2026-12-15 | Subtitles and chapters are served as **segments**, parsed on the server from the ingest outputs (`subtitles/*.vtt`, `chapters.json`) | One interval API for every kind. The transcript panel can use subtitles until P07's utterances exist |
| 2026-12-15 | The playhead is DOM (`transform`) driven by one rAF `PlaybackClock`. Tracks are per-row canvases, redrawn only when stale. React never re-renders per frame. Panels subscribe at a throttled rate (`usePlaybackTime(hz)`) | Meets 60 fps with 12 tracks (measured below). Data changes stay in React and time stays outside it |
| 2026-12-15 | Seeks land mid-frame (`(n+0.5)/fps`). Reverse J shuttle is emulated with seeks from the clock loop | Browsers' `currentTime` lands ambiguously on frame edges. `<video>` cannot play backwards |
| 2026-12-15 | Keys: ←/→ fall back to ±5 s and ⇧←/→ to ±30 s until P05 shots and scenes exist. P = metrics follow, W = theater, ⇧F = fullscreen, F = face overlay, M = rail, ⇧M = mute, C = subtitles, T = transcript | The prompt names J/K/L, ←/→ and `[` `]`; the rest follow common NLE conventions while keeping single letters free for the most used toggles |
| 2026-12-15 | Extension points are registries: `registerTrack` / `registerTrackType`, `registerPanel`, `registerOverlay`. Layouts persist in localStorage (`amm-timeline-<ns>`, `amm-panels`, `amm-screening`) | Later prompts plug in tracks, panels and overlays without editing the page. There are no user accounts yet, so "per user" means per browser |
| 2026-12-15 | ESLint: `no-non-null-assertion` and the fast-refresh rule are off in `features/timeline/**` and `features/player/**`. Fast refresh is also off in `features/screening-room/**` | The draw loops index typed arrays checked by bounds; `!` there is clearer and faster than guards. Those modules co-export registries with components |
| 2026-12-15 | The `<video>` element attaches to the controller in an effect, not a ref callback. On unmount the clock is detached and the engine stopped, not destroyed | StrictMode's mount → unmount → mount otherwise left the controller without media. The dev build showed a frozen spinner and seeks that did nothing |
| 2026-12-15 | E2E for the Screening Room runs on the MSW mock with generated demo media (`e2e/make-demo-media.mjs`: a 9240 s, 160×90 test pattern with sprites and peaks; ~30 s once, cached in gitignored `e2e/media/`). Mock movie #1 points there, and its segments and series are synthetic | Deterministic and offline. No real film in the repo or CI. The real-backend check on Sintel is a manual step, recorded below |
| 2026-12-15 | P05 split into 4 stages: `shots` (gpu-heavy: detection, keyframes, per-shot stats), `shot_embeddings` (gpu-heavy), `credit_regions` (cpu), `scenes` (cpu) | Each reruns on its own. Re-tuning scenes or credits takes < 1 s and never re-decodes the film |
| 2026-12-15 | torch pinned `>=2.10,<2.15` (2.14.1). Device choice goes through a subprocess MPS probe (`amm/ml/device.py`) | torch 2.15's MPS kernels call a macOS 15 API, so on this machine's macOS 14.3 they abort the whole process (an NSException, not a Python error). The probe keeps a future regression from killing a worker |
| 2026-12-15 | TransNetV2 via `transnetv2-pytorch` (bundled weights). Its separable Conv3d + BatchNorm3d are rewritten as conv2d + a folded affine op (`fast_convs`) | Exact (max Δ 6e-7) and MPS-safe. Detection speed: CPU 120 fps originally, 165 fps rewritten, 463–665 fps on MPS |
| 2026-12-15 | Shot boundaries use the single-frame head at threshold **0.4** (paper: 0.5). Slow dissolves the single head misses are taken from the many-hot head (peak ≥ 0.6, ≥ 8 frames). Transition extent = the many-hot run, which also absorbs adjacent near-black frames. A gradual extent with dark frames is a fade, otherwise a dissolve | On the hand-labelled Sintel trailer, recall at ±1 s went from 0.667 (0.5, single head) to 0.889 with precision 0.94. On the full film, the 12 extra boundaries that 0.4 adds were checked by eye: 10 are real cuts or dissolves |
| 2026-12-15 | The `fast` profile detects shots with PySceneDetect AdaptiveDetector (downscale 8, ~1300 fps on CPU) instead of TransNetV2 | The prompt's named fallback. Also used automatically if TransNetV2 cannot load |
| 2026-12-15 | Keyframes: start (+0.25 s or 15%), mid and sharpest (Laplacian variance over a 4 fps sample pass) per shot. Each is saved as JPEG 640 px plus WebP 224 px in `keyframes/`, with paths in `shots.keyframe_files` | The UI strip uses WebP. Embeddings and later LLM prompts use the JPEG |
| 2026-12-15 | Shot embeddings are SigLIP2 ViT-B-16-256 (open_clip, 768-d, float16) in `embeddings/shots.npz`, not pgvector. `color_hist` is the offline fallback (and is what tests use) | pgvector is not installed (see 2026-12-14). Scene grouping needs only neighbouring shots. The colour fallback keeps tests offline and fast |
| 2026-12-15 | New `regions` table (migration 0003) for opening credits, title card and end credits. Shot and scene columns added for transitions, confidence, boundary evidence, source and region | P08 needs the credit spans. Every scene boundary stores its signals and a rationale (CLAUDE.md rule) |
| 2026-12-15 | Credit regions come from per-sample cues (text density via gradient blobs, dark fraction, upward scroll via phase correlation), smoothed and joined. A title card next to opening credits must be 1–3 big lines on near-black | Sintel has its credits over the opening landscape and its title at the end. A looser rule found false title cards in dark story scenes |
| 2026-12-15 | Scene grouping is a weighted sum of signals in a registry (`@scene_signal`): visual (SigLIP link similarity over a window, quantile-normalised), transition (fade 1 > dark gap > dissolve > cut), audio and transcript. Region edges are forced boundaries. Greedy selection runs with `min_scene_s` 8, then long scenes are split at `max_scene_s` 420. All of it is in `profiles.yaml` | The audio (P06) and transcript (P07) hooks read `outputs.scene_features.{audio,transcript}` parquet (`t, value`). Until those exist they report themselves unavailable and their weight is dropped |
| 2026-12-15 | `refine_scenes` extension point = a refiner registry (`@scene_refiner`, `scenes.refiners: []` in config) applied to the plan before persisting | P13's LLM merge/split review plugs in without editing the stage |
| 2026-12-15 | Human scene corrections are annotations (`target_type=scene`, `field=boundary`, `{op, at_s}`). The scenes are re-derived by replaying the saved plan (`scenes/plan.json`) with all edits, so a correction takes ms and survives a `scenes` rerun. Later-stage columns are kept for spans an edit did not change | Corrections double as ground truth for calibration, and undo is just deleting the annotation |
| 2026-12-15 | Keys S / ⇧S split the scene at the playhead and merge it with the nearer neighbour. ←/→ and ⇧←/→ now land on the first frame at or after the boundary | An e2e test caught that mid-frame snapping could land one frame *before* a boundary that is not frame-aligned, so the panel showed the previous scene |
| 2026-12-15 | Tests use `Registry.subset(...)` to run only the stages they need, and `ctx.db()` gives a stage a transaction. `deep_merge` lets a profile override one nested key | The ingest/API tests stay fast now that the default DAG includes GPU stages |
| 2026-12-15 | Audio ML runs in the main uv env: Demucs (`htdemucs_ft`, `shifts=0` for determinism), PANNs Cnn14_DecisionLevelMax (vendored model code + AudioSet label CSV, weights under `AMM_MODEL_DIR`), CLAP `laion/clap-htsat-unfused` (transformers). inaSpeechSegmenter 0.7.6 runs in a **subprocess** with small shims (TF/keras API drift) | ina pins old TF/numpy; isolating it keeps the main env current. PLAN suggested OpenL3 or CLAP: the unfused CLAP checkpoint loads cleanly in transformers and also gives the mood prompts |
| 2026-12-15 | MPS: 1-D convolutions with output > 65536 samples are split into blocks (`ml/separation.py`) | They fail on MPS; tests compare the block path to torch on CPU |
| 2026-12-15 | Separation runs in overlapping chunks (`chunk_s`, `context_s`, equal-power crossfade), writes FLAC parts and resumes from a checkpoint that records the stage fingerprint and chunk count. A skipped stage clears its checkpoint and calls the new `Stage.discard_partial` hook | An interrupted run once left 20 orphan part files after a later job reused the earlier result; a resume with other chunk settings would have stitched mismatched parts |
| 2026-12-15 | The "effects stem" for events is the Demucs **music** stem (non-vocal sum). Events take the max over `mix` and `music` and record the source. The **dialogue** stem (vocals outside song regions) is written by `audio_segmentation`, because it needs the song regions | Demucs has no effects stem: effects land in drums/other. The ordering avoids a cycle |
| 2026-12-15 | Audio class fusion: ina shares + AudioSet tags + stem activity, with a **relative** level floor (`max(-70, p95(mix dB) − 40)`), an ina-active silence discount, a `sqrt(vocal activity)·vocal share` gate, and singing = gate × max(tag singing, 0.8 · ina music). Viterbi smoothing with per-class min durations. All weights in `profiles.yaml` | An absolute floor called 52 % of Sintel (quiet mix, −23.8 LUFS) silence. Tag singing alone missed the aria; ina music + strong vocals catches it |
| 2026-12-15 | The ina-music → singing rule is now gated: it counts only where the tagger hears music (`tag_music` ramp 0.10→0.25) and not speech (veto ramp 0.10→0.25). `profiles.yaml` `ina_singing_music_tag`, `ina_singing_speech_veto` | On a 2 h feature film, ina labelled shouting crowds and fights "music". With loud vocals that made them "singing", and 4 of its 5 song regions were such scenes, so "Dialogue only" muted them. Real songs had `tag_music` ≥ 0.40 and `tag_speech` ≤ 0.04; the false ones had `tag_music` ≤ 0.24 or `tag_speech` ≥ 0.21. After the fix: 0 false regions; the Sintel credits song and the aria (59–121 s) are unchanged |
| 2026-12-15 | Song regions also join across an instrumental break: a gap up to `music_gap_s` (25 s) joins when everything in it is music or singing; `merge_gap_s` (6 s) still joins any gap. `audio_segmentation` v2 | On a second feature film both songs came out as three pieces each: their instrumental breaks (9–21 s, all "music") were longer than 6 s, so a sung bit inside a break went to the dialogue stem. A spoken line in the gap still keeps two songs apart |
| 2026-12-15 | Text density leaves out *persistent text*: grid cells (64×36) holding a text box in ≥ 30 % of 120 frames spread over 5–95 % of the runtime (a channel logo, watermark or burned-in subtitle band). The mask is stored in `shots.json`. `shots` v2 | A channel logo on every frame was itself above `text_min`, so on a dark film almost every frame read as "text on dark" and the opening credits ran to the 600 s window edge. The logo is detected in only ~50 % of frames (it vanishes on bright ones), hence 30 %. The same mask catches burned-in subtitles: the first feature film's opening credits went from 242.6 s to 190.6 s (real end ≈ 165 s). Credits fill a few percent of frames at most, so they never reach the share |
| 2026-12-15 | Opening credits whose chain the head window cut off (a credit-like run past the window starts within `opening_max_gap_s` of the chain's end) keep their span but get confidence × `window_end_confidence` (0.5) and `data.window_end`. `credit_regions` v2 | The gradient text detector cannot tell credits from dark, textured story frames (lamps, highlights, newspapers): on the second feature film credit-like runs continue through the whole first 15 min, and on Tears of Steel the opening region runs to 125.5 s though the title at ~70 s is the last card. Reading the letters is the real fix (P08 OCR); until then the UI can show these spans as uncertain |
| 2026-12-15 | Title cards are **not** looked for with a second, coarse "big lettering" pass yet | Tried: the brightest channel at 160 px finds big, soft or coloured titles (the second film's dark-red blurred title), but on story frames it adds 3–5 % "text" everywhere, and on near-black frames it cannot tell a title from a studio logo or a "presents" card (Tears of Steel). P08 should find the title card where OCR reads the film's TMDB title |
| 2026-12-15 | Event thresholds are calibrated for **frame-level** PANNs output (transients 0.15 open / 0.07 release; ambient beds 0.25–0.35 with min durations); taxonomy v1.1.0 | Frame-level probabilities under a film mix sit well below clip-level ones (gunfire 0.15–0.25) |
| 2026-12-15 | `Stage.fingerprint_inputs()` adds file hashes to a stage's fingerprint (only when non-empty, so other fingerprints are unchanged). The audio family uses the `audio.yaml` hash; the loader cache is keyed by it | Editing the taxonomy now re-runs exactly the audio stages, and workers no longer serve a stale taxonomy |
| 2026-12-15 | BGM drops are only kept inside music cues; rises outside are counted in the log | The music stem also carries effects, so explosions looked like "drops" |
| 2026-12-15 | Tempo peak uses parabolic interpolation of the autocorrelation | Integer lags quantise BPM in ~2 % steps (ToS read 139.5 / 142.9) |
| 2026-12-15 | `fast` profile / tests: `hpss` separator (marked `approximate`), heuristic tagger (`heuristic_v2`), no ina, chroma embedder | Weight-free and seconds-fast; the soundtrack fixture checks every stage end to end |
| 2026-12-15 | Stem mixer: Web Audio gain per stem, video routed through its own gain node, stems slaved to the video with rate nudging (deadband 12 ms, max ±5 %) and a hard seek past 250 ms. Stems load lazily (only audible ones). `PlayerController.setExternalAudio` hands volume/mute to the mixer | Keeps one clock (the video). Measured 6–8 ms steady drift on real Sintel stems |
| 2026-12-15 | FLAC stems are served without a SEEKTABLE | libsndfile doesn't write one; seeks on localhost were not noticeably slower (seek → in sync within the 6 s check) |
| 2026-12-15 | BGM theme colours: an 8-hue cycle; a theme heard once is muted grey. Neighbours ≥ 15 ΔE (≥ 8 CVD); ≥ 12 from muted | 15 from muted was not reachable with 8 hues that also clear 3:1 on all surfaces in light mode; "appears once" is also in the hover text |
| 2026-12-15 | Test media for audio: Tears of Steel 720p (CC BY 3.0), "Votre Toast" by the USAF Singing Sergeants (public domain) and `songmix.mp4` built from Sintel + the aria + ToS (`scripts/make_songmix.sh`, `fetch_test_media.sh --audio`) | A known song over picture with known dialogue/battle sections gives a ground truth for class separation |
| 2026-12-16 | Speech is four stages: `asr` (gpu-heavy, after the audio family) → `diarization` (gpu-heavy; writes the `utterances` rows and the transcript scene features) → `scenes` (now depends on diarization) → `translate` (batched by scene) → `transcript_qc` | The diarization result changes the lines (splits at speaker changes), so it owns the rows. Translation needs scenes to batch by, and the scenes need the transcript signal, so translate runs after scenes |
| 2026-12-16 | ASR: mlx-whisper **large-v3** (fallback faster-whisper on CPU int8, then the subtitle track) on **Silero VAD** chunks (≤ 28 s, joined across gaps ≤ 1.5 s) of the dialogue stem. Lyrics: song regions ∩ VAD on the vocals stem (`kind = lyrics`). `condition_on_previous_text = False`. Per-chunk language ID with priors (declared language ×3, film majority ×2) over te/ta/hi/kn/ml/en | P06 under-calls speech (Sintel 3 %), so ASR uses its own VAD. Measured on a Tamil film: large-v3 at 1.76× realtime; **turbo** is 5× but its language ID called Tamil "en 0.52" and produced English nonsense, so the `fast` profile uses turbo for decoding and large-v3 only for language ID (`lang_model`) |
| 2026-12-16 | Whisper's compression-ratio threshold is **per script** (`taxonomy/speech.yaml`: Latin 2.4, Indic/other 3.6), and temperatures stop at 0.4 | Indic UTF-8 compresses to 2.2–3.0, so the default 2.4 sent clean Tamil into temperature fallback: 0.56× realtime and English garbage. With 3.6: 1.76× realtime and clean Tamil |
| 2026-12-16 | Hallucination guards (all in `speech.yaml`, each rejection kept with its reason in `speech/asr.json`): no-speech (prob > 0.6 with logprob < −1), avg logprob < −1.2, compression ratio, chars/s > 28 on lines ≥ 24 chars (rate over the wider of the word and segment spans), VAD overlap < 0.3, foreign script (< 50 % own script + Latin), known phrases ("thank you for watching"…) when no-speech ≥ 0.2 or VAD overlap < 0.8. Repeat loops are collapsed to 2 (not rejected); edge words outside VAD are trimmed | Each guard maps to a failure seen in the probes. The chars/s guard first rejected Sintel's "Goodnight, scales." (DTW squeezed 2 words into 0.6 s), hence the minimum length |
| 2026-12-16 | Silero runs in **15 s blocks** (`vad_block_s`) | On Sintel, whole-file/120 s blocks found 12/26 subtitle cues and 15 s blocks 17/26 (subtitle WER 0.55 → 0.23). Silero's LSTM state drifts over long scored stretches |
| 2026-12-16 | No WhisperX/wav2vec2 forced alignment. Word times come from Whisper's cross-attention DTW (`word_timestamps`), trimmed to VAD at the edges | No multilingual CTC aligner covers te/ta/kn/ml well enough to be worth a third model. Measured sync is well inside the 300 ms bar (overlay 16–22 ms after the line start in e2e; real-film offsets below). Revisit if karaoke drift shows up on songs (P15) |
| 2026-12-16 | A word may not start before the **speech onset** of its VAD region (region start + the VAD pad). Lines carry `start_snapped_to_speech` when this moved a word. `asr` v2 | Whisper's DTW puts a chunk's first word at the start of the audio it was given: the chunk and VAD pads made every chunk-initial line 0.40 s early, over the 300 ms bar. The P07 e2e test only measured the UI's render latency (16 ms), so it could not see this; the check is now against Silero onsets on real films |
| 2026-12-16 | The Whisper output is a **keyed cache**, not a temp file: `speech/asr_raw.jsonl` + `asr_raw.meta.json` (language-ID key = model + chunk plan; decode key = + decided languages, temperatures, beam, per-script compression limits, no-speech threshold). A run with the same decode key re-applies the guards in seconds, and an interrupted run resumes at its first missing chunk. `amm rerun` (forced) decodes fresh | A guard fix on Maamannan would otherwise cost a 40-minute re-decode. The guards (`speech.yaml`) are the part that gets tuned; the decode inputs rarely change |
| 2026-12-16 | The rate guard counts **letters and digits** (Unicode L*/N*), not code points | An Indic syllable is a letter plus vowel signs and a virama, so Tamil counted about twice its spoken rate: 54 real Maamannan lines (logprob −0.15 to −0.44) were rejected as "too fast" |
| 2026-12-16 | MLX's buffer cache is capped at 512 MB and emptied after each chunk | Each chunk has its own length, so freed GPU buffers rarely fit again and the cache only grew: the full-film resume reached a 12 GB footprint and swapped the machine to a halt (5 chunks in 78 min). With the cap: flat at 2.9 GB active / 3.8 GB peak over 30 mixed-length chunks |
| 2026-12-16 | **Loop repair:** a chunk whose decode loops at every temperature (compression above the script's limit) is decoded again in its VAD regions / ≤ 10 s slices, and a slice that loops again is halved (two levels, ≥ 3 s). The raw record keeps the looped output (`looped`) and a repair version (`split_v`), so a cached decode is repaired without a full re-decode. A collapsed repeat no longer escapes the compression guard when the ratio is over 2× the limit | Whisper returns its last (looping) attempt when every temperature fails, and the loop hides the real speech under it: Maamannan 709 s (one phrase ×6 over 19 s, burying "How can you vacate after three years…") and 724 s (8 s of one phrase over four real lines). 12 of 381 chunks looped |
| 2026-12-16 | Whisper-translate output: consecutive repeated segments are dropped before mapping English to lines, and a sentence repeated back to back inside a line is dropped | The translate task says a sentence twice more often than transcribe does. Mapped by time, the copies landed on neighbouring lines ("I need my life and my wife's life." twice) |
| 2026-12-16 | Romanization: ISO 15919 per word (`indic_transliteration`); Latin words pass through. Code-mix ratio = share of words not in the language's own script | Search finds a line by its romanization (`vanakkam` finds `vaṇakkam`), and P13 can use code-mixing |
| 2026-12-16 | Diarization: **pyannote 3.1** when `HF_TOKEN` is set and the terms are accepted. Otherwise the open **WeSpeaker ResNet34** embeds each ASR **line** (not sliding windows): lines ≥ 1.2 s are clustered (average-linkage cosine, threshold 0.8), shorter ones join the nearest centroid, clusters under 2 s of talk fold in, and lines ≥ 4 s are scanned for an internal speaker change. MFCC statistics are the weight-free fallback. Speakers are renamed S1…SN by talk time | `HF_TOKEN` is empty here, so pyannote is gated. On Tears of Steel, 1.5 s windows gave 15 clusters with one catch-all; line embeddings gave 6–8 coherent clusters (Celia and Tom each stay in one). Embeddings must use the line's own length: zero-padding short lines to the batch length collapsed everything into 2 clusters |
| 2026-12-16 | Overlap flags only come from backends that can see overlap (pyannote). Every line keeps its diarization margin (best − second centroid similarity) | The embedding backends assign one speaker per span; a "no overlap" claim from them would be made up |
| 2026-12-16 | Translation: `auto` = Claude (Sonnet 5.5, structured JSON output, one call per scene ≤ 60 lines with the last 6 translated lines as context, cached on disk by request hash, every call logged in `llm_calls` with tokens and cost) when `ANTHROPIC_API_KEY` is set, else **Whisper translate** on the original audio (utterances of a scene joined ≤ 28 s with 0.8 s gaps, words mapped back by midpoint; an utterance left empty is retried alone). `ollama` and `passthrough` are selectable | No API key on this machine. Whisper translate read naturally on the Tamil probe at ~6× realtime. The cache key includes the prompt version, so changing the prompt re-translates |
| 2026-12-16 | A **minimal LLM provider interface** now (`amm/llm/provider.py`): `LLMProvider.complete_json(system, user, schema)`, Claude / Ollama / Fixture providers, `call_json` (disk cache + `llm_calls` row), prices in `llm/models.yaml`. Claude calls send the server-side refusal fallback (`fallbacks: "default"`) and a cached system prompt | P07 asks for one if P13 is not built. P13 should extend it (budgets, batching, per-scene prompts) rather than replace it. Tests replay recorded fixtures (`tests/fixtures/llm/<hash>.json`), never the live API |
| 2026-12-16 | Embedded subtitles are a **check**, not an input: `transcript_qc` compares every text track in the transcript's language (vs the original) or English (vs `text_en`): windowed WER, cue/line time coverage, start/end offsets of matched pairs. If no ASR model can load, `asr` falls back to the subtitle track (`source = subtitle`) and QC then reports that there is nothing independent to check | Comparing a transcript built from subtitles with the same subtitles gave a meaningless WER (found by the pipeline test) |
| 2026-12-16 | `utterances` gained `idx, kind (dialogue or lyrics), text_roman, source, confidence, overlap, data` (migration 0005, index on movie/kind/start). Per-line evidence (ASR scores, language posterior, guard flags, diarization margin, translation source) lives in `data` | The PLAN table had no place for lyrics, romanization or the "explain this line" inputs |
| 2026-12-16 | UI: the subtitle overlay shows the **transcript** (English by default, or the original), with embedded tracks still in the menu; prefs `subtitleSource`, `transcriptLang`, `transcriptFollow`. Speaker lanes are a `lanes` track over utterance segments grouped by speaker (no new table); speaker colours reuse the BGM theme cycle | Keeps one source of truth (`utterances`), and P10 only has to fill `character` for the lanes and the transcript to show names |

| 2026-12-16 | P08 is three stages: `credits_ocr` (frames → cards), `credits_parse` (cards → role/name), `tmdb_enrich` (find the film, merge, photos, track records, store) | OCR is the slow part (2 min on a feature); parsing rules and TMDB matching are what gets tuned, and re-run in seconds from `credits/ocr.json` |
| 2026-12-16 | OCR is **Apple Vision** via pyobjc (`ocrmac` helpers) with language correction **off**. EasyOCR for Indic scripts is an optional extra (`uv sync --extra indic`), loaded lazily; without it, frames with text Vision could not read are counted (`unread_frames`) | Vision has no Indic scripts on macOS 14.3. Language correction "fixed" names into dictionary words. EasyOCR pulls `opencv-python-headless`, which overwrites our `cv2` |
| 2026-12-16 | Credit cards: a frame is read only when it changed (downscaled diff) or every 2 s; still cards group by confident-word Jaccard; crawls are stitched by phase-correlation offset into content coordinates. Text under P05's persistent-text mask, foreign-script Vision guesses and lines < 0.3 confidence are dropped | NOTA went from 938 noisy cards to 277; one card per title card instead of one per frame |
| 2026-12-16 | **Logo filter:** text seen in ≥ 3 separate 10-minute buckets and ≥ 20 % of cards is a channel/production logo, dropped with partial readings near its box | "Thamizh Padam" (NOTA) and "KYRA TALKIES" (Maamannan) were read as people on every card |
| 2026-12-16 | Parsing: rules first (labels from `credits.yaml` incl. fuzzy misreads, label above/below/same-row, two-column crawls, "A … FILM", "… PRESENTS", CAST pairs, helper prefixes like ASSOCIATE/ASSISTANT ignored); the LLM (provider interface) is optional and its names must appear on the card (partial ratio ≥ 88). `auto` = Claude when the key is set, else rules | No `ANTHROPIC_API_KEY` here; the rules alone get every acceptance role right on both films. The on-card check keeps an LLM from inventing credits |
| 2026-12-16 | Names on cards without a label (lead cast on opening cards, "THENI ESWAR") are kept as `unlabeled` and take their role from TMDB when matched; unmatched ones are dropped | Tamil films credit stars by name alone; guessing "actor" would mislabel crew |
| 2026-12-16 | Movie search score = title .45, year .15, language .15, **people** .25 where people = min(1, found / 5) (not a share); accept ≥ 0.55 with a 0.08 margin, else unresolved (OCR-only credits). A user-given `tmdb_id` skips the search | A share was diluted by OCR noise: NOTA was "ambiguous" (0.656 vs 0.60) against a same-titled film; with the count it resolves at 0.85 |
| 2026-12-16 | Person match: fuzzy (token-sort/ratio) + phonetic key (aa→a, th→t, zh→l, w→v, doubled letters) + transliteration of Indic script, −15 when initials differ; a one-word TMDB name (≥ 6 letters) matches a token of a longer reading (honorifics: "VAIGAI PUYAL VADIVELU") | "THENI ESWAR"→Theni Eashwar, "SAM -CS"→Sam C S, while "C Raja" ≠ "K Raja" |
| 2026-12-16 | Status: `unverified` = OCR-only from the end crawl and not on TMDB (hidden by default in the UI); `conflict` = a key role (director, music director, DOP, editor, producer, writer, composer) where the cards and TMDB name different people and TMDB's person is read nowhere on the cards | End crawls list dozens of unit/department heads with misreads; flagging all of them as conflicts would bury real disagreements. Neither film shows a false conflict |
| 2026-12-16 | Human decisions win: re-running `tmdb_enrich` keeps `manual`, `confirmed` and `rejected` credits, and an edited credit also suppresses the reading it replaced (`data.replaces`) | Corrections are ground truth (annotations) and must survive re-analysis |
| 2026-12-16 | TMDB client: v3 with the read token (env only), 20 req/s limiter, retries 429/5xx with Retry-After, every GET cached as JSON (30-day TTL) and images under `$AMM_DATA_DIR/_cache/tmdb/` (shared across movies), served by `/api/images/tmdb/…` (cached files only). Tests use an offline client over recorded responses (`tests/fixtures/tmdb/api/`) | No live calls in tests; posters and photos work offline once fetched |
| 2026-12-16 | Track records come from AuraPredictor's `actors_data_collection` (by TMDB person id) and `india_movies_data_collection` (by letters-only name key), read-only, limited to films released **before** this one (`career` unlimited). Skipped with a warning when the tables are absent | Avoids leaking the film's own result into P18 features |
| 2026-12-16 | Schema (migration 0006): `movies.tmdb` JSONB (poster/backdrop files, genres, keywords, match note), `people.original_name/data`, `credits.sources/status/department/data` + index (movie_id, role). The title card found by OCR is stored as a `title_card` region (source `ocr`) | The PLAN tables had no room for provenance, conflicts or evidence |
| 2026-12-16 | P09 is five stages: `faces` (detect + embed, gpu-heavy), `face_tracks` (tracker + thumbnails), `face_clusters` (movie-wide), `identity` (cast photos, gpu-heavy), `characters` (screen time, leads). Detection is resumable in 600 s parts (`faces/parts/`) | Detection is the only slow part (≈13 min for a 2 h film at 4 fps); tracking, clustering, naming and lead ranking re-run in seconds |
| 2026-12-16 | Faces: **InsightFace buffalo_l** via ONNX Runtime with the **CoreML** provider (SCRFD det_10g at 640², ArcFace w600k_r50 batched). M3 Pro: detection 88 fps (CPU 12.7), embeddings ≈570 faces/s (CPU 25); CoreML embeddings match CPU (min cosine 0.997). `backend: insightface \| none`; a model that cannot load fails the stage (no weight-free fallback: this OpenCV wheel ships no Haar cascades). Weights ~330 MB in `~/.cache/amm/models/insightface` | **Licence: InsightFace's pretrained models are for non-commercial research only.** A commercial deployment needs licensed or retrained weights |
| 2026-12-16 | Tracker: ByteTrack-style two passes per frame (high-score detections by IoU + ArcFace similarity, then low-score by IoU only), Hungarian assignment, tracks never cross a shot cut. A track's embedding is the quality-weighted mean of its best faces | Cuts are where identity switches happen; embedding gating stops two people swapping tracks in a crossing |
| 2026-12-16 | Clustering: sklearn **HDBSCAN** on normalized track embeddings (tracks with quality ≥ 0.25), then must-not-link splits (tracks sharing a frame are different people), noise attach, a **re-merge pass** (top-k linkage ≥ 0.45 between clusters that never co-occur, for beard/makeup/age variants), and weak-track attach | 184 re-merges on Maamannan; no lead is split across two Unknowns. No extra `hdbscan` package |
| 2026-12-16 | Identity: references are ArcFace embeddings of the TMDB profile photo plus up to 5 top-voted `/person/{id}/images` (h632). Score = mean of the top-5 track-to-best-photo similarities; greedy assignment with accept 0.3, margin 0.05 (or ≥ 0.45). Several clusters can be one person only if they never share a frame. Confidence ramps from 0.5 at `accept_sim` to 1.0 at `full_confidence_sim` (0.6) times a margin factor | Real matches score 0.45–0.78 against runners-up ≤ 0.31. Ramping to `strong_sim` saturated every match at 1.0 |
| 2026-12-16 | Unnamed clusters whose screen-weighted face quality < `min_cluster_quality` (0.08) are "Low-quality faces" extras, not characters | Blur, crowds and false detections (a dog, a sign, the KYRA logo) formed a 143 s "Unknown #3" on Maamannan. Every real cluster on both films is ≥ 0.145 |
| 2026-12-16 | Character names: TMDB/credits character for matched people; else a cast character name said in the transcript (romanized or English, phonetic key, inflected forms only for keys ≥ `prefix_min_len`) while the cluster is on screen, far above its screen share (lift), names the cluster, and gives it the actor when that actor matched nothing | Prompt asks for names from transcript mentions; the lift test stops frequent names sticking to whoever is on screen most |
| 2026-12-16 | Leads: score = screen^1 · billing^0.6 · dialogue^0.6 (billing = 1/(1 + order/3); dialogue from a **provisional** speaker→character map by on-screen overlap). Among the top 6, hero = best male (TMDB gender 2), heroine = best female (gender 1), then fill to 3 leads (`lead`, the likely villain). Story roles are settled in P13 | P10 replaces the provisional dialogue map with active-speaker detection |
| 2026-12-16 | Cluster corrections follow the scenes pattern: annotations (`face_cluster` / `identity`) replayed over saved plans by `rederive` without models. Each edit stores **anchor tracks**, and a cluster is resolved by majority vote of its anchors, so corrections survive a `face_clusters` re-run that renumbers clusters (tested) | Cluster ids are not stable across runs; track ids are (same detections → same tracks) |
| 2026-12-16 | Schema (migration 0007): `face_tracks.shot_idx, n_dets, data` (thumb, best box, quality detail) + indexes (movie_id, start_s) and (movie_id, character_id). Face boxes stay in `faces/tracks.parquet` (served by `/faces/boxes`, 4 samples/s) and are interpolated in the player | Millions of box rows would bloat Postgres; the overlay reads 60 s chunks |
| 2026-12-16 | **Screen-time recall (P09 follow-up):** after people are matched, each *unclustered* track joins the closest matched person when similarity to that person's centroid is ≥ `recover_sim` 0.40 and beats the next person by `recover_margin` 0.10, never while that person is already on screen in another track. Recovered tracks keep label −1, so edits don't anchor on them | On Maamannan 61% of detected faces were never clustered (low quality: small, profile, blurred, dark faces, mean quality 0.09). By contact sheet the ≥ 0.40 band is ~85–90% right and the 0.30–0.40 band ~50%. Recovery added 745 tracks: Vadivelu +5.1 min, Udhayanidhi +3.7, Fahadh +2.0, Keerthy +1.9 |
| 2026-12-16 | Two screen times per character: `screen_time_s` = face visible (detected samples); `shot_time_s` = every shot the face is seen in, counted whole (end credits excluded from both). Leads rank by face time | Face time alone undercounts a lead who turns away or is occluded within a shot. Filling gaps between sightings within a shot changed < 1%; scenes (avg 2.5 min) are too coarse (Vadivelu "in scenes" 101 min) |
| 2026-12-18 | P10 is two stages after `identity`: `active_speaker` (gpu-heavy, resumable in `part_s` parts under `speaker/parts/`) → `speaker_identity` (voices + assignment); `characters` (v3) now depends on `speaker_identity` and takes dialogue time from it | Scoring faces is the only slow step (≈14 min on a 2 h film); naming, edits and characters re-derive in seconds |
| 2026-12-18 | Active speaker: **Light-ASD** (MIT, Junhua-Liao/Light-ASD), the architecture ported into `amm/ml/active_speaker.py` with the TalkSet-finetuned weights pinned by commit + sha256, downloaded once to `~/.cache/amm/models/light_asd/` (1 MB) and loaded `weights_only`. Input as in the repo: grey 112² mouth-centred crops at 25 fps (median-smoothed boxes, crop scale 0.4) + 13 MFCC at 100 Hz from the **dialogue stem**; scores averaged over 1/2/4 s pieces. MPS ≈ 2× CPU with identical scores | TalkNet is heavier (15 M params) for similar accuracy; Light-ASD is 1 M params and runs at ≈250 face-frames/s here |
| 2026-12-18 | Only face segments that overlap speech (±0.25 s) are scored, and faces under `min_face_px` 40 are skipped | Maamannan planned 184 face-minutes; the filter removes 3,958 tiny/crowd tracks and brings it to 138 min. A 40 px face is below what Light-ASD can read anyway |
| 2026-12-18 | Fallback `backend: heuristic` (also `auto` when the weights cannot load): mouth-region motion − 0.8 × eye-region motion in the same box-relative crop, × speech presence. **Deviation:** the prompt says mouth *landmarks*; P09 stores boxes, not landmarks, so the heuristic uses fixed mouth/eye regions of the aligned crop | No landmark model is loaded; the eye term cancels head motion and camera shake |
| 2026-12-18 | Speaker identity: evidence per (voice cluster, character) = seconds the face is seen speaking (P ≥ 0.5) during the cluster's lines, rate = speaking ÷ on screen, share = speaking ÷ the cluster's talk, score = √(rate · share). **Hungarian** one-to-one assignment with floors (1.5 s, rate 0.5, score 0.25); a second cluster joins an assigned person only with visual score ≥ 0.4 **and** voice cosine ≥ 0.5 to that person's lines; off-screen clusters take the nearest *confidently named* voice (WeSpeaker cosine ≥ 0.55, margin 0.05, anchors with confidence ≥ 0.7); the rest are unresolved (`offscreen` when faces cover < 30 % of their lines). Single lines move to another face seen clearly speaking them (P ≥ 0.8 over ≥ half the line, margin 0.3) | Diarization over-splits and mixes voices; per-line overrides fix interjections, the voice gates stop a wrong merge. Without the anchor floor, Maamannan's largest (mixed) cluster S1 (220 lines) was matched by voice to a weakly named Unknown — the error chains |
| 2026-12-18 | Reassigning a speaker is an annotation (`target_type = speaker`), anchored by the line's time, scope `cluster` (default: every line of that diarization cluster) or `line`; replayed over the saved plan with no models, then characters re-derive (dialogue feeds the lead score) | Same pattern as scene and face edits; utterance ids and cluster labels change when ASR/diarization re-run, line times do not |
| 2026-12-18 | Voice embeddings per line are computed once (`speaker/voices.npz`, the P07 diarization embedder: WeSpeaker, else MFCC) | Reused by re-derives and later by P13/P14 |
| 2026-12-18 | UI "speaking now": a face counts as speaking at P ≥ 0.5; while the current line is attributed to someone on screen, any other face needs P ≥ 0.9 (overlapping speech) | Light-ASD flags reacting faces (Thom while Celia talks); the attributed line is better evidence |
| 2026-12-18 | Face emotion: HSEmotion ONNX `enet_b2_8` (8 classes) **plus** `enet_b0_8_va_mtl` for valence/arousal, pinned commit + sha256, on **CPU** (`device: cpu`). **Deviation:** the prompt names only enet_b2_8, which has no VA head | CoreML split the graph into 7 partitions and ran 2.4× slower (35 vs 84 faces/s for b2), and one probe hung; CPU and CoreML agree to 1e-6 |
| 2026-12-18 | Face gate: height ≥ 40 px, Laplacian blur ≥ 20, \|yaw\| ≤ 60° (was 45), \|pitch\| ≤ 40°, detector score ≥ 0.6; the best-quality face per (track, 0.5 s slot) (`track_hz 2`, `fast` 1) | Yaw 45 dropped 772 of 2,049 ToS faces as profile; HSEmotion reads 3/4 views fine. Reading every detection is redundant (4 Hz samples of the same expression) |
| 2026-12-18 | Per-character **baseline correction** of face classes: p'(c) ∝ p(c) / mean_character(c)^0.5 (film mean below 30 readings) | HSEmotion reads resting film faces (stubble, low-key light, squints) as anger/disgust: ToS 35% anger / 20% disgust whatever the crop margin (0.9–1.4). A label-shift prior keeps changes of expression and drops the actor's resting face |
| 2026-12-18 | Voice: emotion2vec+ large (funasr) per dialogue line on the dialogue stem; `other`/`unk` mass lowers confidence instead of being renormalised away; per-speaker baseline (α 0.5, ≥ 12 lines); lines in languages outside `[en, zh]` count **0.4×** (confidence) | ToS radio chatter is 70% `unk`. On Tamil the model is near-certain and erratic (one speaker's press meet flips fearful 1.0 → happy 1.0 → happy 0.89 on "a schoolman has died" / "Why?" / "Order them shot"); before the fix NOTA read joy in 41 of 94 scenes |
| 2026-12-18 | Prosody via parselmouth (pitch mean/median/range/SD in semitones, energy, pauses, rate, jitter, shimmer, HNR); prosodic arousal = z-scores against **the speaker's own lines** (≥ 8), blended 0.4 into the voice reading's arousal | Raw pitch/energy differ by speaker and mix; only a deviation from the speaker's own delivery says "aroused" |
| 2026-12-18 | Text: GoEmotions — `SamLowe/roberta-base-go_emotions` on `text_en`, `AnasAlokla/multilingual_go_emotions` on the original; the original counts 0.5 of the text reading in its training languages (ar, en, fr, es, nl, tr), 0.15 otherwise. **Deviation:** the prompt asks for one multilingual classifier | No GoEmotions model covers Tamil/Telugu/Hindi; the English translation carries the meaning, the original adds a little where it is noisy |
| 2026-12-18 | Mapping layer in `taxonomy/emotion_mapping.yaml` (validated against emotions.yaml at load): per source label → family spreads, nuance hints, intensity ramp `(p − floor)/(ceil − floor)^γ` from each source's p50/p95, VA priors; 62 nuance rules (e.g. joy + arousal ≥ 0.65 → excitement; joy + low arousal + calm music → contentment/bliss; sadness + love → longing) | Every model is mapped by documented tables, not code; the hash is part of `emotion_fusion`'s fingerprint, so editing the mapping re-fuses |
| 2026-12-18 | Fusion = late fusion by weight × confidence, keeping each source's share and reading (rationale string). Steps 0.5 s (face weighted by size/centrality/speaking, 1 s smoothing), lines (the speaker's own face + voice + words), scenes (time-integrated, weighted by duration × confidence × (0.25 + 0.75 · intensity), so the emotional moments count). **Additions:** sound events (P06) are a 5th source; music weight 0.2 per step / 0.4 per scene | Events (explosion, applause, laughter) are strong cues. At 0.35, music was 48% of ToS's evidence (long score-only stretches) |
| 2026-12-18 | Visual mood (P12) is a registry hook `@visual_mood(name)`: no provider yet, so scenes report `visual: no provider (P12)`; P12 registers one and its family vector joins the scene fusion (weight 0.5) | Keeps P11 complete without P12's models |
| 2026-12-18 | Line emotion is stored in `utterances.data.emotion` (JSONB merge), raw model outputs in `speech_emotion` / `text_emotion` / `prosody` columns; scenes in `scenes.expressed_emotion`; steps in `emotion/steps.parquet` + series `emotion.expressed` / `emotion.affect`; faces in `emotion/faces.parquet` | No migration needed; the raw outputs stay reusable when the mapping changes |
| 2026-12-19 | Visual tags = SigLIP 2 zero-shot over the **existing** P05 keyframe embeddings (`embeddings/shots.npz`, 3 per shot). Only the text tower is loaded, and the prompt vectors are cached per (model, prompts) under `$AMM_DATA_DIR/_cache/visual_tags/`. With colour-histogram embeddings the stage reports `available: false` instead of guessing | No second image pass; the whole film tags in about 15 s |
| 2026-12-19 | Tag bank `taxonomy/visual_tags.yaml` (versioned; its hash is in the fingerprint of `visual_tags` and `cinematography`). Single groups: softmax, then a film-prior correction p' ∝ p / mean_film(p)^α (α per group), catch-all `fallback` tags that never win, and a `min_share`. Multi groups: sigmoid(scale·cos + bias) ≥ threshold (0.01) **and** a within-film z-score ≥ 2 | Raw SigLIP probabilities are tiny (p99 0.002–0.03) and biased per prompt: on Maamannan "tense" won 1,956 of 2,219 shots and "police station" 760. Ranking inside the film is reliable (the top fire, blood, gun, convoy and riot shots were right by eye) |
| 2026-12-19 | Camera motion and motion energy use **Farneback only** (no RAFT): pairs 1/`decode_fps` s apart within one shot, on the cropped picture at 256 px. A robust least-squares similarity model gives pan / tilt / zoom / roll; the residual is subject motion; units are frame widths per second. Series aggregate to 2 Hz | RAFT would cost about 30× on MPS for labels this coarse. Synthetic checks: pan, tilt and zoom are recovered about 20% low, with the sign and the axis right |
| 2026-12-19 | Letterbox crop: median row luma of mid keyframes ≤ `letterbox_luma` → bars, cropped before flow, colour and composition | Maamannan's 2.39:1 inside 16:9 (rows 0.139–0.861). Black bars would turn every palette dark and fake a static camera |
| 2026-12-19 | The decode (the slow part) is a **keyed cache** `visual/flow/<key>/part_NNNN.npz`. The key covers the proxy size and mtime, the crop/fps filter, flow params, part length and shot starts. Aesthetic scores are cached the same way (`visual/aesthetic.npz`). `discard_partial` keeps both | An interrupted run resumes at the first missing part, and re-tuning a label threshold re-runs in seconds instead of minutes (same idea as P07's ASR raw cache) |
| 2026-12-19 | Aesthetics = LAION improved aesthetic predictor v2 (MIT; `sac+logos+ava1-l14-linearMSE.pth`, sha256-pinned) on **OpenAI CLIP ViT-L/14 with QuickGELU** (`ViT-L-14-quickgelu`), mean of the mid and sharpest keyframes. A heuristic fallback (sharpness, contrast, colourfulness, thirds; correlation 0.17 with LAION) is used when the weights are missing | The head was trained on OpenAI CLIP features; open_clip's plain `ViT-L-14` with `openai` weights uses GELU and shifts the embedding |
| 2026-12-19 | Shot scale from the **main face's height** (P09 detections, fraction of the picture height) when a face is seen in ≥ 30% of samples, otherwise the SigLIP shot-scale group. Camera angle comes from SigLIP. Bank 1.1.0 adds ground-level and "looking up from below" low-angle prompts | Face size is the film-school definition. The two-prompt low-angle bank missed the stylised camera-on-the-floor hero framings |
| 2026-12-19 | Slow motion = 0.6 × SigLIP tag (z ramp 1.5–3) + 0.4 × a flow cue (subjects keep moving, slowly and evenly), or the geometric mean when both agree; ON ≥ 0.5, so **flow alone can never fire it**. Hero shot = low-angle share × max(slow-mo, hero-pose tag, 0.5 · a single subject) | Ungated, the flow cue fired on 24% of Maamannan's shots (every calm dialogue shot); gated it is 2.3% |
| 2026-12-19 | Slow motion gets a **native-frame-rate check** on its candidates: 1.5 s mid-shot of consecutive frames at the proxy's own rate. Slow-mo score × (0.2 + 0.8 · slow), where slow = (1 − ramp(p90 speed, 0.25, 0.45)) × (1 − ramp(jitter, 0.3, 0.5)) | On NOTA the 6 fps cue passed real-time dancing (Farneback at 1/6 s underestimates fast limbs) and SigLIP fired on splashing water. Re-reading only candidates costs 8–13 s per film |
| 2026-12-19 | Hero shot = 0 with nobody on screen (no P09 face and SigLIP crowd "none"). Who is on screen and whether the lead is are added **at request time** in the API, not in the stage | NOTA's 74:11 hero shot was a gate. Identity comes from P09, which users edit, and depending on `characters` would pull the speaker chain into cinematography |
| 2026-12-19 | Pose = **RTMO-s** (one-stage, Apache-2.0, ONNX via onnxruntime, CPU or CoreML, sha256-pinned) instead of RTMPose (needs a detector) or MediaPipe (single person). It runs only in song regions (P06) and fight spans (fight audio events plus shots with the fight/weapon tags ON). Synchronisation = mirror-invariant limb-angle similarity between dancers; fight intensity = 0.4 energy + 0.25 strikes + 0.15 proximity + 0.2 audio hits | One model finds and poses every dancer; 49 ms per frame on CoreML |
| 2026-12-19 | Visual mood provider `@visual_mood("cinematography")`: per shot, the mood tag through `mood_families` plus cues (low key → fear/tension, warm saturated → joy, hero shot → heroism, high motion → excitement…) and tag cues (fire → tension), duration-weighted per scene. `emotion_fusion` → v2, depending on `cinematography` | Closes the P11 hook. SigLIP's mood is weak, so it stays a modest nudge (scene weight 0.5) |
| 2026-12-19 | Migration 0008: `shots.cinematography` and `scenes.visual` JSONB. Existing columns are filled too (`shot_type`, `camera_motion`, `motion_energy`, `color_palette`, `aesthetic_score`, `clip_tags`, `scenes.location`, `scenes.time_of_day`) | The full records with rationale need a home; the flat columns keep simple queries simple |
| 2026-12-19 | **`refine_scenes` runs before scene understanding**, right after `translate` + `speaker_identity`. `characters`, `visual_tags`, `cinematography` and `emotion_fusion` now depend on it (not on `scenes`) | The prompt numbers it after scene understanding. Running it first means every per-scene result (and every LLM call) uses the final boundaries, so nothing is paid for twice |
| 2026-12-19 | LLM merges/splits are stored in `scenes/refinements.json`, keyed by the plan (`plan_key`), and reapplied on every derive (the scenes stage and the human-edit `rederive`), before human edits. Only decisions with confidence ≥ `apply_threshold` (0.75) are applied; the rest are logged as `below_threshold` | A human edit or a scenes rerun must not lose them, and a changed plan must not reuse stale ones. Humans still have the last word |
| 2026-12-19 | **An LLM stage never reads its own downstream.** `refine_scenes` sees only the transcript speakers, plan signals and frames (no character rows or face identities; `FilmEvidence(with_characters=False)`); scene understanding does not see BGM theme roles; roles does not see the key-segment scene types it wrote | Found live: refine read the character table that `characters` rewrites after every refine, so each rerun asked differently, decided differently and re-ran scene understanding for $1.3. Now a second run of the whole chain is all cache hits ($0, verified on Maamannan and in `test_story_pipeline`) |
| 2026-12-19 | "Story so far" = every earlier scene's one-line `S# time [types] summary` plus the most recent open threads, built from this run's answers; the calls are sequential | Deterministic and cache-friendly; an LLM-rewritten running summary would add calls and drift |
| 2026-12-19 | Models: Sonnet 5.5 for refine and per-scene (effort medium), Opus 5.5 for roles and synthesis (effort high). Structured outputs (`output_config.format` json_schema, `strict_schema` strips unsupported keywords); Pydantic validates, clamps and drops out-of-vocabulary labels; one retry with the validation error. Server-side refusal fallback on (`fallbacks: "default"`). System prompt + taxonomy cached (`cache_control` ephemeral) | Opus for the two film-level judgements; Sonnet is ~half the price per scene. Cache reads were 90% of scene-understanding input tokens on Maamannan |
| 2026-12-19 | **Budget = cumulative per-movie spend cap**: default $10 (`llm/models.yaml`), per-movie override `movies.llm_budget_usd`. Only Claude calls count. A call that would pass it raises `BudgetExceeded` (refine degrades to "no changes", the other stages fail non-retryably). `POST /llm/run` refuses with 402 past the budget and 409 when the estimate rose >5% above the amount the user confirmed | The user sees and confirms a dollar figure before anything is sent |
| 2026-12-19 | The dry-run estimate is **offline** (tokens from character counts and image size w×h/750, output = mean of ≥3 earlier calls of that purpose, else the yaml default) and detects cached requests exactly by hashing what would be sent | No API call (count_tokens) just to show a number; it computes in ~3 s. On Maamannan it said $2.70 before the first run (real: $1.73); output defaults were then lowered |
| 2026-12-19 | Key segments have rubric descriptions in `taxonomy/story.yaml` (1.1.0), rendered into the roles prompt (v2). The interval block must run through its cliffhanger to the last scene before the break; a deciding fight is part of the climax | Roles v1 stopped the interval one scene early (72:41 vs the 78:54 break) and called the climax fight "pre-climax" |
| 2026-12-19 | Tests replay recorded Claude answers (`tests/fixtures/llm/p13/`, by request hash) through `FixtureProvider`. `AMM_LLM_RECORD=1` records only missing fixtures through `RecordingProvider` | No live calls in tests (CLAUDE.md), and re-recording after a prompt change only pays for what changed |
| 2026-12-19 | P14 adds **no LLM calls**: the induced emotion fuses P13's per-scene `induced` judgment (weight 0.5) with numeric signals (0.3) and reaction probabilities (0.2); reactions and rubric scores are numeric models, not an LLM judge | Cost $0 per film, deterministic and testable; the PLAN's optional LLM-judge pass can be added later behind the same score shape |
| 2026-12-19 | P15 Essentia runs in an **isolated uv env** (`essentia-tensorflow` needs numpy<2) as a child process; librosa fallback. Its models are **CC BY-NC-SA 4.0 (non-commercial)** | The main env is numpy 2; a commercial deployment needs an Essentia licence or the librosa path |
| 2026-12-19 | P15 a song needs **vocals-stem evidence** (vocals ≥ −48 dB and ≥ 6 dB over the dialogue stem, P06 puts speech in both stems alike) | The P06 singing classifier fires on instrumental score with a lead line: NOTA had 2 such false "songs", Maamannan 2 |
| 2026-12-19 | P15 intro / outro extension stops at P05 scene boundaries and at the nearest strong music change (mel+chroma novelty on the music stem) | A background song over a longer score cue otherwise swallows 30 s of score |
| 2026-12-19 | P15 the LLM title / singer match lives in `song_lyrics` (one call per song, names fuzzy-matched to credits, a credited title kept only by its most confident song), not in `songs_detect` | Detection stays cheap and LLM-free; titles need the lyrics |
| 2026-12-19 | P15 presentation (performance vs background) from pose dance share + face share, LLM has the last word; not from ASD | ASD (P10) only scores dialogue |
| 2026-12-19 | P15 `song_lyrics` transcribes songs P07 left without lyrics (Whisper on the vocals stem); `song_video` poses songs P12 did not cover | Song features should not depend on whether P07/P12 happened to cover the span |
| 2026-12-19 | P15 song criteria targets and virality weights are **heuristic** (`taxonomy/songs.yaml`, `benchmark.source: heuristic`) until fit to streaming / social data (P18) | No labelled song library yet |
| 2026-12-19 | Engagement = attention/fatigue dynamics over a stimulus that is a power mean (p=2) of 10 features (arousal, change, star, novelty, music, dialogue, events, spectacle, sound, **feeling**), blended 50/50 with its film-relative rank (`contrast: 0.5`) | The absolute mix was too compressed (p10–p90 ≈ 45–60); emotional scenes scored as dull until a "feeling" feature (P13 induced intensity + valence swing) was added; quiet singing now counts as music |
| 2026-12-19 | Rubric targets are **heuristic** (`benchmark.source: heuristic, n_films: 0`), one YAML per key type with weighted criteria over named signals (`services/scene_signals.py`, `@signal` registry, `mode: range|up|down`); a missing input makes a criterion `n/a` and lowers `coverage` instead of the score | Learned targets need the benchmark library (P18/P27); explainable now |
| 2026-12-19 | Novelty = 1 − nearest cosine of the scene's mean shot embedding against the benchmark library (same type first), after **centring** on the pool mean; falls back to the rest of the film when the library has < 3 refs | Raw SigLIP cosines were > 0.97 everywhere, so novelty was ~0 |
| 2026-12-19 | Drag flag = overrun of the type's pacing norm with a non-rising curve, **or** "sagging" (drop-risk share ≥ 0.3 and mean below the film median) | Long family/villain build-ups fell under the norm but plainly sag |
| 2026-12-19 | Benchmarks: a `benchmarks` table (one row per movie) + `amm benchmark add/remove/list`. Labels from AuraPredictor (read-only): `hit_flop_avg` hit/avg/flop → hit/average/flop, else `performance_tier` blockbuster→hit | A shared hit/average/flop vocabulary for later rubric learning |
| 2026-12-19 | Score feedback (👍 confirm / ✏️ correct) is an `annotations` row (`target_type: scene_score`, `field` = score key, `old_value` = model value + scores version) | Reuses the P02 annotations table; later calibration can read model vs human values |
| 2026-12-20 | P16 **layout presets** (Watch / Analyze / Audio / Songs / Faces) each remember their own view in `screening.prefs.presetPrefs` and their own panel layout (`usePanelLayout` v2: `saved[preset]`, migrated from the v1 layout into Analyze) and timeline layout (namespace `screening-<preset>`; Analyze keeps `screening`) | Switching presets must not lose a hand-tuned layout, and existing users keep theirs as Analyze |
| 2026-12-20 | P16 **moments are computed in the backend** (`GET /moments`, `services/moments.py`, thresholds in `taxonomy/screening.yaml`), not in the browser | One definition shared by the UI, exports and later reports; thresholds stay in YAML |
| 2026-12-20 | P16 BGM drops in the feed: floor `min_rise: 0.3` plus the strongest `max_per_hour: 8` per film hour | P06 already keeps rises ≥ 0.3, so a feature had 51–94 drops (one every 1–3 min) and they swamped the feed; capped: Maamannan 94 → 18, NOTA 51 → 20 |
| 2026-12-20 | P16 **your ratings are annotations** (`target_type: scene_emotion`, `field: rating`), one per scene (a re-rate replaces it), `old_value` = a snapshot of the model's reading at rating time (score, 1–5 band, expressed + audience family / nuance) | Ground truth sits with the other human feedback, and "model vs you" stays fair when scores are recomputed later |
| 2026-12-20 | P16 deep links number scenes and songs **from 1** (`?scene=7` is the 7th scene, as the UI shows), `?t=` in seconds; scene / song links land on the first frame at or after the start (`player.seekStart`) | Shared links must match what people see; a plain frame-snapped seek could land in the previous scene |
| 2026-12-20 | P16 accessible names come from visible text (moment rows, `SpeakerChip`: no `aria-label`, sr-only joiners; the speaker name is `text-ink`, the voice colour stays on the avatar ring) | axe `label-content-name-mismatch` (WCAG 2.5.3) and a light-theme contrast failure on the coloured name |
| 2026-12-20 | The canvas overlay repaints on its data's arrival (`OverlayDef.subscribe`, used by face boxes) as well as on clock ticks | Paused, the clock is quiet, so face boxes that loaded after a seek or after pressing F never appeared until play |
| 2026-12-20 | P17 **rating is 0–10** (`rating.value`, one decimal); the Library and report `ScoreRing` take `max={10}` | The prompt asks for a 0–10 virtual-audience rating; the ring keeps 0–100 for every other score |
| 2026-12-20 | P17 rating = weighted mean of 8 components (engagement .22, climax .16, craft .14, repeat .14, first act .10, interval .10, songs .08, variety .06), minus penalties (sag 0.4, second-half drop 0.4, drag up to 0.6 at 40% of story); verdict bands Must-watch ≥8, Strong ≥6.8, Mixed ≥5, Uneven ≥3.8, Weak. All in `taxonomy/scorecard.yaml`, heuristic until calibrated against social reception | P14 over-flags emotional scenes as drag, so a full 1.0 drag penalty pushed Maamannan to 4.7 "Uneven"; softened penalty + bands give 5.3 Mixed |
| 2026-12-20 | P17 films with no audience curve (no `audience_model`) are **unrated** (`rating.value = null`) and excluded from comparables | They scored 0.0 and would have dragged comparables down |
| 2026-12-20 | P17 arc "fortune" = the induced (audience) valence: Σ family share × valence prior, smoothed and resampled to 100 points; the six Reagan shapes are matched by Pearson r (unclear below `min_fit` 0.35) | Audience valence is the closest measurable to the protagonist's fortune without per-character sentiment |
| 2026-12-20 | P17 LLM synthesis acts and points cite **1-based** scenes (converted −1); `key_segments` are 0-based; every moment in the scorecard is 0-based and the UI shows `S{n+1}` | Matches what P13 stores |
| 2026-12-20 | P17 comparables are computed at request time (z-scored scorecard features across rated films, similarity 1/(1+RMS)), not stored | They change whenever another film is scored; it is cheap with a handful of films |
| 2026-12-20 | P17 PDF export = the browser print dialog with a print stylesheet (`@media print`, `print:` utilities, the page switches to the light theme on `beforeprint`), not a server-side render | No headless browser dependency; the same page, links and charts |
| 2026-12-20 | P17 certification band is **indicative only** (violence / language / sensuality / disturbing from scene types, audio events, a word list and the audience mix; no gore or nudity detector) | Stated in the rationale so the UI never presents it as a rating |
| 2026-12-21 | P18 polarity comes from AuraSentimentAnalyser's labels in `mentions` (joined by platform + post id), not the raw tables' `sentiment_category` / `sentiment_score` | The raw columns are a topic label and an unbucketed score (AuraService says the same) |
| 2026-12-21 | P18 `film_audience_feedback` rows are weighted "feedback posts" (weight = `post_count` − samples already counted) linked by aspect/subject; their sample mentions inherit the targets | The summary table is the only text-level signal for films whose posts are all history rows (text NULL) |
| 2026-12-21 | P18 song videos match songs by video title (song part before `|`), else by the title phrase in the song's lyrics; all their comments link to the song | Untitled songs (no credits / LLM) still get their lyric videos |
| 2026-12-21 | P18 the film's own title spellings are removed before character-name matching | "Sathyavan Savithiri" otherwise linked every title mention to the heroine Savithri |
| 2026-12-21 | P18 comparisons gate on the **count** of posts with a sentiment (`labelled_n` ≥ 3), not the weighted sum | Weighted sums of a few low-confidence links never reached 3 (song 1 of the real film: 52 posts, weight 0.86) |
| 2026-12-21 | P18 LLM disambiguation uses Haiku 5.5 at `effort: low` (Ollama `gemma4:e2b` fallback), batched 12, cached, ≤ 240 posts and $1 per run; an LLM error keeps the matcher's links instead of failing | Short classification at volume; validation must never block on the LLM |
| 2026-12-21 | P18 voiced stops fold to unvoiced (d→t, g→k, b→p) in `fold.rules` | Tamil script does not mark voicing: "Koodinge" = கூடிங்கே "kūṭiṅkē"; without it the real film's second lyric video found no song |
| 2026-12-21 | P18 description matching skips end-credit scenes and scenes under 1 s (`embedding.exclude_regions`, `min_scene_s`); opening credits stay | A B&W end-credit card and a zero-length tail scene out-scored the real B&W prologue on TF-IDF |
| 2026-12-21 | Ollama requests set `num_ctx` to the estimated prompt + output budget (cap `ollama_max_ctx`, 32,768) | The server default (4,096) refused image prompts with a 16k output budget (HTTP 400 "Failed to tokenize prompt") |
| 2026-12-21 | P18 a post that names the black-and-white look only matches scenes measured as B&W (shot saturation), when the film has any (`visual_cues.require_match`) | With the cast named, colour scenes that mention "Savithiri" out-ranked the B&W prologue for "Black & White Savithri Sequence" |
| 2026-12-21 | P18 tuned weights never edit YAML: an activated `model_versions` row writes `$AMM_DATA_DIR/tuning/active.json`; `scene_scores` / `audience_model` read it and add its hash to their fingerprints only when active | Versioned and reversible; existing fingerprints are unchanged on the baseline |
| 2026-12-21 | P18 scatter: hover / focus shows the point and click / Enter opens the Screening Room (the prompt says "hover opens") | Navigating away on hover would make the chart unreadable and is not keyboard-equivalent |
| 2026-12-21 | `.gitignore` `data/` → `/data/` | The bare pattern hid the tracked `backend/amm/ml/data/audioset_labels.csv`; a fresh clone's worker crashed without it |
| 2026-12-21 | ~~P19 was built without the AuraPredictor source~~ **Superseded 2026-12-22.** The repo was not on this machine on 2026-12-21, so the names came from its DB tables and the request/response were guessed into config. Once the repo was available (`/work/space/AuraPredictor/AuraPredictor`, commit `eab813d`), the contract was replaced by the real one (see the 2026-12-22 rows) | Kept as history |
| 2026-12-21 | ~~`*_last3` from `india_movies_data_collection.hit_flop_avg` verdicts, ratio hits / max(flops, 1)~~ **Superseded 2026-12-22.** The ratio formula was right, but the hits and flops were not AuraPredictor's: it tiers by revenue / budget over an `actors_data_collection` filmography | Kept as history |
| 2026-12-21 | The feature schema (`taxonomy/predictor.yaml`, v1.0.0) is the single source: features, units, ranges, pre/post availability, source stage, AuraPredictor name, the request mapping and the Compare scorecard rows. docs/FEATURES.md "Predictor features" is generated from it (`amm features doc`; a test fails on drift). The rows go into `predictor_feature_catalog` so the SQL view `predictor_features_flat` is self-describing | One place to change, and documentation that cannot go stale |
| 2026-12-21 | Migration 0013: `predictor_features` gains `stage_version`, `provenance`, `validation`, `prediction`, `updated_at`. New tables `predictor_scene_features`, `predictor_song_features`, `predictor_feature_catalog`, and the view `predictor_features_flat` (one row per movie × feature, `value_num` / `value_text`, group, availability, unit) | The PLAN's table had only a JSONB. A long view needs no change when the schema adds features |
| 2026-12-21 | Feature values are not silently clamped. At movie level, a clamp is recorded in `provenance.clamped_from`; at scene and song level there is no clamp, and a schema error is reported. A record that fails validation is still written, with its errors, and the stage logs a warning | Scene intensities turned out to be 0–100, not 0–1. A clamp would have hidden that the schema unit was wrong |
| 2026-12-21 | `predictor_export` depends on `movie_scorecard` and `social_validation`. Social features are post-release only: `pre_release_only` exports drop them, or blank them in CSV / parquet | PLAN §8: social is never a pre-release feature |
| 2026-12-21 | `POST …/predictor/predict` always answers 200 with a `status` (ok, unavailable, error, incomplete). Only `ok` results are stored | "Graceful when it doesn't run": the UI shows why, and a failed call never erases the last good band |
| 2026-12-21 | The features API computes the record on request when `predictor_export` has not run for the current schema version (`stored: false`) | Compare and the Features tab work for every analysed film without a pipeline run |
| 2026-12-21 | Compare colours: a new 4-slot categorical series palette (`design/series.ts`, DESIGN §3a), validated with the dataviz validator, plus a dash pattern per slot and direct end labels | The design system had no categorical palette. Emotion and status colours carry meaning |
| 2026-12-21 | `jsonschema` added as a backend dev dependency | The acceptance test validates exports with an independent JSON Schema validator, not only our own checker |
| 2026-12-22 | **AuraPredictor alignment from its source** (`AuraPredictor@eab813d`): `services/aura_history.py` ports its `build_features.py` + `history.py` + `handlers.person_movie_count_as_of`. The filmography is `actors_data_collection` joined to `india_movies_data_collection` on (normalised title, year), Indian languages only; a director's comes from the first `directors` entry. Tiers are revenue / budget: above 3 blockbuster, above 2 hit, else flop; blockbusters count as hits. The last 3 prior films count; ratio = hits / flops, hits when there is no flop, null when neither; a named person with no filmography is a debut (0, no ratio). `*_movie_count` is new, from the table's `<slot>_movie_count` columns. Thresholds are in `predictor.yaml aura_predictor.history` | Features with AuraPredictor's names must hold its numbers. **Cross-checked against AuraPredictor's own code on current data: 5,690 person histories over 2,884 films, 0 mismatches** |
| 2026-12-22 | Feature schema **1.1.0**. `aura:` now names only what AuraPredictor's code uses: `movie_prediction_features` columns, model features (`dataset.py`) or request fields. The `factor_definitions` keys were dropped: no AuraPredictor code reads that table. New features: `*_aura_name` (its spelling, or null), `*_movie_count`, `supporting_actors_aura`, `supporting_actors_known`, `production_companies`, `track_record_as_of`. `lead_actor_prior_hit_rate` / `director_prior_hit_rate` / `ensemble_avg_prior_hit_rate` stay as **our** verdict-based measures, without AuraPredictor names | A shared name has to mean a shared definition |
| 2026-12-22 | Names are sent in AuraPredictor's spelling: by TMDB id in `actors_data_collection`, then exact, then letters only, against its people columns. A person it does not have is sent as credited, and the UI says it will treat them as unknown | AuraPredictor matches names exactly; a misspelt star scores as an unknown |
| 2026-12-22 | `/v1/predict/upcoming` uses its real contract: `budget` (> 0, **US dollars**, as `india_movies_data_collection` stores money) and `runtime` are required; `cbfcRating` (our indicative band → U / UA / A, labelled an estimate), `productionCompany` (TMDB) and `ratings` are sent. **`ratings` = its defaults 4 / 6 / 8 plus our virtual-audience rating**, so AuraPredictor scores our rating itself instead of us picking the nearest band. The response is `predictions[{rating, revenue, low, high}]`, `notes`, `modelVersion`; health is `/healthz`; a 503 (untrained model) is `unavailable`. The shape-guessing parser was removed | Verified by sending our real request through AuraPredictor's own FastAPI app (`UpcomingMovieRequest` / `UpcomingMovieResponse`, model stubbed): every field reached its handler under the right name |
| 2026-12-22 | **P22 Rating outlook** (outside PLAN.md; asked for directly): an IMDb-style audience rating = the language **base rate** (median-ish mean of AuraPredictor `rating_10` for films with ≥ 1000 votes; Tamil 6.82 over 170 films) + a mapping of our virtual-audience rating. Until a calibration is active the mapping is **provisional** (outlook.yaml: 0.5 point per VA point around 6.0) and labelled so, with an interval as wide as the base rate's own error (± 1.25 × MAE) | The VA rating is on its own scale (5.2 for a film whose language median is 7.0). A number that claims calibration it does not have would mislead |
| 2026-12-22 | **Personas (P23–P25)** added to PROMPTS.md from a direct request (outside PLAN.md). Only South Indian, Tamil, Telugu, Kannada and Malayalam are enabled; Bollywood and North Indian are defined but disabled. Taste comes mostly from the 3-year rated films. Posts supply hero, crew and genre support, emotions and mood, because collected posts are mostly for films tracked since 2026-11 (about 3 overlap with rated films by title). Freshness ("overdue type") is a hypothesis validated per persona on 2005+ releases, capped, with a saturation penalty, gated by craft and set to 0 where not credible | Posts and ratings cover different films today. Roulette spins are independent, so the effect must be shown on the data, not assumed |
| 2026-12-22 | Persona prompts extended (P23–P26). Each persona has sub-audiences (mass, young urban, family, diaspora) and predicts rating and hit chance as separate targets. Added: fan-war and review-bombing filters, 12-month recency half-life, supporting cast, cross-language taste, sensitive themes, release clashes, hero image break (P24), hype and disappointment, and similar films (P25). P26 adds frozen forward predictions scored against later outcomes. Age and gender are out of scope: no table records them | The user asked for all suggested additions. Forward checks are the only validation that cannot overfit |
| 2026-12-22 | **Renumbered:** Director Studio P20 → **P27** and Hardening P21 → **P28**, so the persona prompts P23–P26 run first. Older hand-offs that say "P20"/"P21" as history are left as written; forward references now say P27/P28 | The user asked to work on them after P23–P26; hardening stays last |
| 2026-12-22 | Ground truth, best first: an **entered IMDb rating** (new table `rating_truths`, migration 0014), then AuraPredictor `rating_10` (vote band ≥ 100), then TMDB vote average (≥ 50 votes). `rating_10` is TMDB / Sacnilk, not strictly IMDb | No IMDb API or dataset is used (no external call); the user enters IMDb ratings, the others are read-only fallbacks |
| 2026-12-22 | Calibration is a `model_versions` kind `audience_rating`, fitted by `amm rating calibrate`: affine on the VA rating (≥ 8 rated films, shrunk towards the provisional map with 4 films' weight) and ridge over the 8 components + 3 penalties (≥ 30 films). It is proposed only as "improves" when its leave-one-out MAE beats both the base rate and the provisional map by 0.05; activation is explicit. The P18 tuner ignores this kind (its list and activate are restricted to its own kinds) | Few films: a fit must prove itself out of sample before it replaces a judgement |
| 2026-12-22 | Improvements are **counterfactuals of the scorecard's own rating formula** (one component raised to 65, or one penalty removed), mapped through the same estimate, so each fix's gain is in IMDb-style points and sums are honest (the "potential" is computed jointly, not added). Evidence scenes and timecodes per fix; texts in outlook.yaml. "Missing" is a genre checklist (outlook.yaml `expectations`) against scene types, key segments, story roles and scorecard metrics | Explainable, no new LLM call, and every number traces to the scorecard |
| 2026-12-22 | **P23 personas** are built in memory from one read-only load (`services/persona_source.py`, `SET TRANSACTION READ ONLY`, every foreign table as `public.<table>` or `source.schema` in tests) and stored as immutable `persona_versions` rows (migration 0015). A plpgsql trigger refuses UPDATE / DELETE of a `ready` row, so the database, not just the code, keeps old versions intact. Versions are stamped `YYYY-MM`, then `YYYY-MM.2`… for forced rebuilds | "A rebuild never edits an old version" holds even for a hand-written SQL statement |
| 2026-12-22 | South Indian is a composite of the four language personas weighted by `language_market_size` in personas.yaml (Telugu .36, Tamil .32, Malayalam .17, Kannada .15). These shares are **a judgement** (rough box-office market sizes), not measured; equal weights when a language is missing | No table records market size; the weights are in YAML so they can be changed without code |
| 2026-12-22 | Person names in posts are matched by `names.phonetic_key` tokens, not the lyric fold: a single name needs ≥ 5 key letters and must not be in `people.ambiguous_single_names`; multi-word names need ≥ 7; short acronym aliases (VJS, NTR) match only in capitals or as #/@ handles; matched tokens are consumed so "Preethi Asrani" is not also "Asrani" | The fold matched "Vidhu" in "with", "Sithara" in "star" and "Siddharth" in "start", giving one heroine 3,106 false posts |
| 2026-12-22 | Fan posts (fan_page authors and fan_amplified_promo, even when `is_promotional`) are classified **before** the promo exclusion and count only as fandom strength. Rival-fan negativity works at **hero and film level** (`fan_war.film_level`): a loyal fan (≥ 2 fan posts for a hero or film, fan of at most `max_fandoms` 2 targets) posting a negative opinion about another hero or film, without touching their own, is taken out of opinion and counted beside the target. Coordinated bursts are dropped the same way. Both show evidence, readable posts first | Most fan_amplified_promo rows are flagged promotional; excluding them first would erase fandom strength. Hero-only matching dropped **0** posts on real data: rivals name the rival *film* ("Alias Rukmini >>>> vrushakarma"), rarely its hero. The `max_fandoms` cap keeps multi-film promo accounts out |
| 2026-12-22 | Persona rebuilds are system jobs (`kind persona_rebuild`, `movie_id` NULL, no StageRuns) on the same Postgres queue; the worker dispatches them by kind. Jobs gain a `label` so the Analysis Monitor names them. The scheduler (`DailyScheduler`, `AMM_PERSONA_SCHEDULER`) queues at most one job, on start-up and daily | One queue and one monitor; the job is idempotent because a same-month build is skipped unless forced |
| 2026-12-22 | LLM post tags (themes, emotions, family) are cached per post in `$AMM_DATA_DIR/personas/post_tags.jsonl`, keyed by prompt hash + post id + text, with their own cost cap (`llm.budget_usd` 3.0, `tag_max_posts` 4000). Keyword tags are the fallback. The profile is written from a compact copy of the computed traits; claims citing a trait key that does not exist are dropped, and a failed call falls back to a fixed-sentence template | Monthly rebuilds re-tag only new posts; the profile can never cite a number the traits do not hold |
| 2026-12-22 | Genre, person and theme effects are shrunk towards the persona base (`shrinkage.films_k` 5, `posts_k` 30) and ranked by the recency-weighted delta (half-life 12 months); the flat value is stored beside it. `disagreement_z` lowered 0.25 → 0.15 so rating-vs-hit disagreements surface at all | With 40–75 rated films per language an unshrunk mean over 3 films ranks noise first |
| 2026-12-22 | **Post text lives 28 days at the source** (AuraSocialMediaService deletes it, keeps labels and metadata; verified: no X / Reddit text older than 28 days, 4 YouTube rows). Persona signals derived from text (names linked, keyword themes / emotions, sub-audience keyword-rule hits, LLM tags, word count, lexicon polarity, burst membership) are captured into `persona_post_signals` (migration 0016) by every build as of today and by a **daily capture job**, and read back for text-less posts. The text itself is **not** stored. LLM tag cache keyed by prompt + post id (no longer by text) | Without it every monthly version only saw the last 28 days of text, so personas could not accumulate. A monthly-only capture would miss posts whose text expires mid-month. Not copying the text keeps the source's retention policy |
| 2026-12-22 | Persona versions **keep their example quotes** (≤ 280 chars, a few per flag / theme) past the source's 28-day text deletion; `persona_post_signals` still never stores text. Same as P18 `social_posts` excerpts (user decision) | Each version stays self-explanatory: its evidence can be read after the source text is gone |
| 2026-12-23 | **P24 rules were fixed before any outcome was looked at** (archetypes.yaml): freshness is per language market; index = min(1, gap / 36 months) × (1 − 0.5 × saturation); a hit counts only 28 days after its release; a type with no hit on record is "unproven" (no index), not overdue; a film needs ≥ 50% of its weight in proven types to be scored. Credible = the 95% cluster-bootstrap CI (archetype × year × language, 4000 reps) is wholly above 0 **and** the effect stays positive once each type's own earlier record is removed. Weights are separate for rating and hit, capped at 0.6 points / 0.2 hit share, else 0 | Choosing the curve after seeing results would make the validation worthless |
| 2026-12-23 | Saturation compares a type's share of releases with its **usual share**, not raw counts. Raw 12- and 36-month counts are stored and shown beside it | The source tables hold ~4× more films per year now than in 2005–10, so raw counts would call every type saturated today |
| 2026-12-23 | Telugu ratings pass the pre-set rule only just (CI +0.009 to +1.480) and are **kept on**, with the note on the board saying it is one of 10 tests. The rule was not tightened afterwards | Same reason: no tuning on results. P25 should treat this bonus as weak evidence |
| 2026-12-23 | The LLM never sees ratings, revenue or hit labels when tagging, and the prompt forbids using a film's reception. Manual overrides live in `archetype_overrides` and win over the analysis tag, which wins over the metadata tag of the same film (by TMDB id) | Otherwise the tags would leak the outcome that freshness is tested against |
| 2026-12-23 | **P25 defaults, caps and acceptance rules were written before any fit was run** (persona_rating.yaml). A fit is accepted per persona and per output only if leave-one-out beats the base rate (MAE by 0.02; hit log loss by 0.01 with no accuracy loss). Rejected outputs keep the defaults even where the defaults themselves score better | No tuning on results |
| 2026-12-23 | **The rating uses nothing that was shown to an audience** (user decision): no trailer, teaser or song views and no posts about the film itself. The user named trailers and teasers; own-film posts follow from the same reason. The buzz term and the two hype components are gone from the model, the fit and the UI; the expected level = budget and hero scale, equal weights. A film without a release date is judged on today's market, and its clash / timing term says "no data". Supersedes the P25 prompt; PROMPTS.md P25 / P26 corrected; `persona_rating.yaml` 1.1.0 | The software predicts before anything is showcased, so these inputs never exist. Training on them would also teach weights the product cannot use |
| 2026-12-23 | **Two display / filter settings were changed after seeing movie 1's first ratings**: `themes.min_strength` 0.25 → 0.4 and `notes.min_points` 0.05 → 0.02. The first removed a weak "vulgarity" term worth −0.04 to −0.11 (0 for Kannada) from movie 1; the second only shows more love / dislike notes. Neither is fitted, so the leave-one-out results do not test them | The theme was faint in the film, and nothing passed the old note threshold. Logged because it was a choice made on seen output |
| 2026-12-23 | Craft, themes and cross-language weights are not fitted | The historical films were never analysed |
| 2026-12-23 | A film's own posts are taken out of people support, segment heroes and cross-language sentiment. When the film's own outcome is in the persona's data, the rating automatically uses the before-release persona | The rating must not see its own answer |
| 2026-12-23 | The Outlook picker remembers the choice in the browser (`useUiStore.audience`); "General" is P22's estimate. The Compare persona lives in the URL (`?persona=`) | The prompt asks for memory on Outlook; Compare is already URL-driven and shareable |
| 2026-12-23 | **The target is Whistle; the hit chance is gone** (user decision): a film's Whistle percent / 10 is its real rating, first in the outlook's truth order. Hit chance is removed from terms, fits, API, CLI, Outlook and Compare (`persona_ratings.p_hit` dropped, `persona_rating.yaml` 2.0.0). Persona pages still show historical hit traits (P23 / P24) | "Hit Chance need not be predicted. The goal of this product is to get the Rating as accurately as possible" |
| 2026-12-23 | A film's own Whistle never enters its own prediction: level and weights are recomputed without it. Before the release day the site's number is buzz and is ignored | Otherwise the comparison would prove nothing |
| 2026-12-23 | **The Whistle acceptance rule was changed after its first result.** First rule: level + *fitted* weights must beat one average, no Whistle and the level alone by 0.02. It was rejected (1.03 against 1.04 for the level alone). Now two questions at the same margin: (1) level + default weights against one average and no Whistle: accepted, 1.02 against 1.17 and 1.25; (2) fitted against default weights: 1.03 against 1.02, so the **defaults stay** | One verdict for two questions threw away a clear gain in the level because the weights did not improve. The weights the first rule rejected are still rejected. Logged because it was decided on seen output, and earlier exploration on the same films preceded it |
| 2026-12-23 | The feed is whistle-site's built file, not `localhost:4321` | That port is a dev server running since 2026-11-19; it served 44 stale films, the build has 56 |
| 2026-12-23 | **Accuracy counts only films the software has watched** (user decision). The 28-film leave-one-out table is off the Outlook page: those films were guessed from metadata, so it only tests the starting level. The likely range is marked "untested" until 8 watched films have a Whistle (`outlook.yaml` calibration.min_films); then it comes from their misses. The rating is shown as typical film + known without watching + what watching changed, measured by rating the film twice (with and without everything our analysis produced) | "The score should be given only by running the movie" |
| 2026-12-23 | Forward rules live in `taxonomy/forward.yaml`, not persona_rating.yaml | Editing that file would invalidate every stored rating |
| 2026-12-23 | **The freeze is in the database**: a trigger refuses any UPDATE or DELETE of `persona_predictions`, a CHECK refuses one made on or after the release day in India; scores have their own table | A forward check is worth nothing if it can be edited |
| 2026-12-23 | **Deviation: the daily job also predicts** films with no prediction yet, not only the monthly rebuild | AuraSocialMediaService tracks releases about two weeks ahead, so a monthly run would miss most films |
| 2026-12-23 | A film counts once per persona (its last prediction before release). Its score follows the Whistle; the first one is kept. A Whistle generated before the release is ignored | Rebuilds must not count a film twice; early Whistles move; before release the number is buzz |
| 2026-12-23 | **Deviation: the Outlook accuracy line counts only watched films** (`outlook_basis: watched`). Metadata-only forward films are on the persona page, as their own group | The user's decision of the same day: accuracy counts only films the software has watched. The P26 prompt predates it; `all` switches back |
| 2026-12-23 | The baseline is frozen with the prediction: the audience's average Whistle that day, language-weighted, without the film. Drift needs 8 films in every window compared and only finished months | Otherwise the baseline would know the future, or one film would raise an alert |
| 2026-12-23 | Excluded tracked films are skipped unless whistle-site lists them; TMDB details are ignored when their date is over 60 days off | Postponed films; wrong TMDB matches ("Gentleman") |
| 2026-12-24 | **A following counts in a rating only once it predicts Whistle**: the `fanbase` term is 0 until ≥ 10 films have earlier fan posts, the miss improves by the usual margin and the bootstrap's low end is above 0 | User asked for fanbase as a signal. On 31 films (6 with fan posts) adding it made the miss worse, 1.09 → 1.15 |
| 2026-12-24 | **Automatic learning is guarded, not guaranteed to improve**: every persona job refits on Whistle when ≥ 3 new films are scored, and adopts the new weights only if they miss by no more than the active ones on the same films | "Better every build" cannot be promised; never adopting a worse fit can |
| 2026-12-24 | Audience summaries describe the audience and check our scores; a film's own summary never feeds its own rating | Predict before showcase |
| 2026-12-24 | Whistle stays the target; IMDb is shown beside it only when it has enough votes | The user named either; Whistle was already decided |
| 2026-12-24 | **The product is for unreleased films** (user): rate them, say what works and what to improve. Whistle and IMDb exist only for released films and only check how close the software gets | An unreleased film must work with no Whistle, IMDb or TMDB page (tested) |
| 2026-12-24 | **Training inputs hold nothing from after a showcase**: post-release features and `lead_actor_tmdb_popularity` (read when the film is analysed) are left out; persona terms are recomputed as of before the release, from the announcement only, unweighted; the persona's level is left out because it averages other films' labels | A model trained on them would look accurate on released films and fail on unreleased ones |
| 2026-12-24 | Curves are stored whole but offered to a model as 7 numbers each, and `readiness` warns when stage or AI model versions differ between films | With about 100 films a model would otherwise learn noise, or the change of version |
| 2026-12-25 | **Ratings learn from every watched film** (user request): the misses of the other watched films are added as a `learned` term, shrunk by how few there are. Used only when it lowers the leave-one-out miss; the amounts in learning.yaml were set by judgement, not fitted | "Get closer to the Whistle with every film". It cannot promise that each film is closer: one film's surprise teaches nothing about the next |
| 2026-12-25 | Lessons start at 2 films, may depend on the virtual audience's rating from 6 and on single scores from 15. This is not the user's own rating model (about 100 films, P26d) | With fewer films a detailed model learns noise |
| 2026-12-25 | A film's own Whistle and summary never touch its own rating, strengths or fixes; `plain` (without learning) is what the lessons are made of, so learning never feeds on itself | Predict before showcase |
| 2026-12-25 | Audience summaries move how a score is read by at most 10 points, scale a fix's gain, and turn a fix into a strength only when the score read that way reaches 70 | Summaries lean towards praise (both films about 9 to 1), so they must not wipe out the fixes |
| 2026-12-29 | The strict direction score and the predicted praise are two numbers | Audiences praise the direction of almost every film; one number cannot both advise a filmmaker and match that |
| 2026-12-29 | Pacing, first and second half are shown and compared with audiences but are not rating components | Engagement and the drag / sag penalties already count them; weights would have to be fitted to five films |
| 2026-12-29 | Background songs are not scored on staged-number criteria; background score uses related moods | Nearly all songs in the five films play under a scene; an exact mood match marked normal scoring as a flaw |
| 2026-12-29 | Story, direction, supporting cast and emotion are judged by an LLM on the whole film, against anchored criteria (5 = ordinary) | Measured scene emotion was 45-47 for all five films: it cannot tell them apart |
| 2026-12-29 | The virtual audience's average comes from the other watched films, not a constant | It is a property of our scale, needs no real rating, and leaves the film itself out |
| 2026-12-25 | Points of ours that a summary does not mention are not counted as wrong | The user: a summary covers only a few aspects |
| 2026-12-28 | **A clip is a `movies` row (`kind = 'clip'`) plus a `studio_clips` row**; every film list, persona, training and tuning query leaves clips out | Stages, jobs, media, faces and series work unchanged with a movie id |
| 2026-12-28 | **Deviation: clips use their own stage graph and a `clip` profile, not `fast`.** Film-wide stages are left out; separation, shots, camera and music stay at the standard density | At `fast` density a clip would differ from its references by how it was measured, not by what is in it |
| 2026-12-28 | References are **measured again as if each were a clip** (`clip_measure`, cached per film in `$AMM_DATA_DIR/_studio/refs`), not read from their stored scores | A film scene's stored scores use its place in the film, which a clip does not have |
| 2026-12-28 | References come from the first tier with at least 3 scenes of the type: hit films, then benchmark films, then any analysed film. The page always says which one | The benchmark library is empty, so a strict "hits only" rule would give no percentile at all |
| 2026-12-28 | **The LLM words findings, it does not make them.** Kind, timecode and numbers come from the measurement; an observation with a number that is not in its finding is replaced by the rule text. Its suggested fixes are its own | Notes a director acts on must be traceable |
| 2026-12-28 | Something no worse than hit or benchmark references is never a fix. Against an unlabelled library a tie still counts, because the rubric then knows more than the references | The first review asked for more crowd while the clip was already ahead of 80% of the scenes |
| 2026-12-28 | A role on screen within the first second has no reveal: the key moment is then the biggest drop, else the engagement peak | The first review praised a drop 85 s after a "reveal" at 0:00 |
| 2026-12-28 | A/B recommends on the criteria measured in **every** take, and calls it too close under 3 points | A take must not win by being measurable on more things |
| 2026-12-28 | A typed cast member is matched by name among known people, or created. No TMDB lookup | The film is unreleased and its title should not leave the machine |
| 2026-12-28 | **Speech recognition stays large-v3 in `standard`; turbo only in `fast`** | On four Tamil stretches turbo was faster (3.2× against 2.0× realtime) but repeated itself and labelled every one English |
| 2026-12-28 | `standard` separates sound with `htdemucs`, `deep` with `htdemucs_ft` | The fine-tuned model is four models run in turn; separation is among the longest stages |
| 2026-12-28 | Stages marked `overlap` run beside the main lane (2 helpers) when memory allows; GPU models stay one at a time | CPU stages used to wait for GPU ones and the reverse |
| 2026-12-28 | **A re-run keeps finished upstream stages even when stale**; `--refresh-upstream` asks for them | Re-running one late stage after a code change re-ran hours of work nobody asked for |
| 2026-12-28 | Settings that change speed but not results are `speed_only` and left out of the fingerprint | Tuning threads or batch sizes must not invalidate films |
| 2026-12-28 | Out of memory: retry with half the batch. A worker that dies 3 times in a stage fails the job. Disk full: fail at once, with advice | Retrying the same thing loops for ever |
| 2026-12-28 | HDR becomes standard colour in ffmpeg's scaler (perceptual intent), for the proxy and every frame reader of the source | The Homebrew build has no zscale or libplacebo |
| 2026-12-28 | **Scheduled persona work waits for films** (and for a first film to exist), a day at most | On a new installation the first film sat behind a persona rebuild of up to 15 minutes |
| 2026-12-28 | The job log warns when the machine is short of memory | With other programs open, transcription crawled about ten times slower with no error to see |
| 2026-12-28 | `docs/openapi.json` is exported from the code; tests hold it, API.md and the frontend's mock API together | Three descriptions of one API drift apart |
| 2026-12-29 | **With approximate stems (`fast`), speech and lyrics are read from the mix**, less the sung stretches (`lyrics_audio`, the `dialogue` stem) | The quick split muffles voices: Whisper kept 30–78% of the words of five stretches, against 88–99% from the mix |
| 2026-12-29 | **With approximate stems a song needs recognised sung words** | Score leaks into the quick vocals stem: 11 false songs in a horror film. Switching the "music + vocals = singing" rule off instead lost every real Tamil song |
| 2026-12-29 | `fast` looks for dancing only in the songs that are kept (`song_video` poses them) | Most of the pose time went to stretches that were not songs. Songs there are told apart as performance or background by faces alone |
| 2026-12-29 | `AMM_LLM_PROVIDER` decides for every stage; no key and no Ollama model means those parts are skipped | Stages chose for themselves, so a film failed when the Claude account ran out of credit |
| 2026-12-29 | Tests hide the keys of `.env` and use no local model (`tests/conftest.py`); `AMM_LLM_RECORD=1` is the exception | `test_cli` ran a real analysis with the real Claude key, on every run |
| 2026-12-30 | **Action, comedy, villain and visuals are judged on the whole film, and shown beside the rating** | The scene rubrics give 0 for laughs and impacts even in films praised for them; a weight cannot be chosen from five films |
| 2026-12-30 | The film judge gets the whole dialogue, not two lines a scene | Scene summaries leave out lines that explain a turn, so it found plot holes the film does not have |
| 2026-12-30 | The interval is scored over its whole block, like the climax | A block often ends quietly after its big scene |
| 2026-12-31 | **One point of our verdict moves the rating by 2 points, not 0.5** (`outlook.yaml` `slope`) | Our films score 4.9-6.2 where audiences gave 3.1-8.3: every rating stayed near the average, and a film scoring 90 on everything could not pass 8.2. The leave-one-out miss on six films falls up to a slope of 3; 2 because six films are few |
| 2026-12-31 | A long scene drags only when it also holds the audience less than the film's median | Baththa's interval, among its strongest scenes, was penalised for its length |
| 2026-12-31 | Memorable scenes start at 52 (the top tenth of seven films), 16 are full marks | 65 was reached by 2 of 693 scenes |
| 2026-12-31 | A half is scored on its story, its emotion (an LLM call of its own) and its engagement in equal parts; it stays out of the rating | Engagement alone rates a quiet film low. The whole film's story, emotion and engagement are in the rating already |
| 2026-12-31 | No points for a middle that does not sag, and no word-of-mouth bonus | The first is the absence of a fault and shows in engagement; the second happens after release |
| 2026-12-31 | Half of the climax score is the ending as judged (payoff, what stays), half how strongly it plays | Loudness alone gave O.M 84, the highest of eight films; its audience was split (15 liked, 13 disliked) and our judge called it generic |
| 2027-01-01 | Two different TMDB ids are never the same film in the social match; a title that is only a part of the other is at most a candidate | Baththa was linked to Arjunan Per Paththu ("pattu" in "arjunan per pattu") |
| 2027-01-01 | "Repeat value" is shown as "Memorable moments"; keys (`repeat_value`, `repeat`) and scoring stay | It counts scenes, lines and cheers, not whether people would watch again. No simulated fix lowered the average miss by more than 0.01 |
| 2027-01-01 | A film of which under 85% was analysed is shown as partial and left out of the learning | A cut-off download looked like a whole film in its report. The eight whole films are all at 96% or more |
| 2027-01-01 | Bachelor Party D'eux teaches the learning nothing (`learning.yaml`: `leave_out`); its results stay and it is not re-analysed | Its download was cut short: 33 of 132 minutes have a picture, while its Whistle is for the whole film |
| 2026-12-31 | Ratings are computed from the unrounded verdict (`rating.exact`) | With a slope of 2, rounding it to 0.1 first moved a rating by up to 0.1 |
| 2026-12-31 | The sagging-middle penalty stays at 0.4 | 0.6 would bring O.M and Cosmic Samson closer, but they are the only two films with a sag. Compare both on the next films |
| 2027-01-01 | **A worker restarts itself when the code changed**, between jobs and only once the new code loads | `make dev` reloads the API but not the worker. A worker from before a merge mixed old modules with new files and failed every job |
| 2027-01-02 | **The sagging-middle penalty grows with the lull: 0 at 8 min, 0.8 from 12 min** (replaces the flat 0.4 of 2026-12-31) | A 9.9 min lull cost nothing and a 10 min one 0.8 points of the final rating. Of flat 0.4, flat 0.6 and this rule, written down before Hello Kadhal was rated, it has the lowest miss, also with any one film left out |

## Hand-off notes (latest first)

### Gradual sagging penalty (2027-01-02)
- **Built**: `sagging_middle.min_s` 480 / `full_s` 720 and `rating.penalties.sagging_middle` 0.8 (now the most it can cost) in
  `scorecard.yaml`; `Sagging.share`; scorecard version 10. The metric's inputs carry `penalty_share`. Lulls over 8 min are
  now called a sag (was 10), so Aakasam Lo Oka Tara (9.1 min) gets one.
- **Refreshed**: `movie_scorecard` and `predictor_export` of all ten films (jobs 126-135). No film was analysed again.
- **Verify**: `uv run amm whistle status`; `/movies/3/report`; `tests/test_scorecard_units.py`; `make test`, `make lint`.
- **Measured**, main-language rating, each film without its own Whistle:

| Film | Longest lull | Penalty | Before | After | Whistle / 10 |
|---|---|---|---|---|---|
| Sathyavan Savithiri | 6.6 min | 0 | 6.6 | 6.9 | 7.1 |
| Appa Kutty | 6.6 min | 0 | 6.6 | 6.9 | 6.5 |
| O.M | 11.5 min | 0.69 | 6.7 | 6.2 | 6.1 |
| Cosmic Samson | 16 min | 0.8 | 4.2 | 3.5 | 3.1 |
| Aakasam Lo Oka Tara | 9.1 min | 0.22 | 8.7 | 8.5 | 8.3 |
| Hello Kadhal | 1.3 min | 0 | 5.5 | 5.8 | 5.5 |
| **Average miss (6 films)** | | | **0.45** | **0.28** | |
| Bachelor Party D'eux (partial, teaches nothing) | 3.1 min | 0 | 3.8 | 4.2 | 3.5 |
| Niram | 6.0 min | 0 | 3.7 | 4.1 | none |
| Baththa | 6.5 min | 0 | 7.4 | 7.7 | none |
| Adarsha Kutumba | 11.0 min | 0.61 | 5.6 | 5.4 | none |

- **Known issues**: only O.M and Cosmic Samson have a long sag and a Whistle, so 0.28 flatters the rule; new films are the
  test. Films without a sag rise by 0.3-0.4, because each is compared with the average of the others: Hello Kadhal was
  exact before and is 0.3 high now. All misses but Sathyavan Savithiri's are on the high side.
- **Note**: the app learns again after each refreshed film; read the accuracy about a minute after the last job ends.

### Fix — Studio clip "Analysis failed": the worker ran old code (2027-01-01)
- **Cause**: the worker started at 06:48, `whole_ratio` was merged at 06:57. The job imported the new `social_source.py`
  against the old `social_text` in memory: `ImportError: cannot import name 'whole_ratio'`. Nothing was wrong with the clip.
- **Built**: `pipeline/reload.py` (`CodeWatch`, `restart`), used by `Worker.run_forever`; not with `--once`. Code that does
  not load is logged, and no job starts until the next edit.
- **Verify**: `tests/test_worker_reload.py`; or save a file in `backend/amm` while an idle worker runs: it logs "the code
  changed; restarting". Checked on a copy of the package with a broken edit, then a good one.
- **Known limits**: a worker started before this fix needs one manual restart. An edit *during* a job can still
  break that job, because stages import lazily. `.env` changes still need a restart.

### Baththa's social match; "Memorable moments" (2027-01-01)
- **Built**: `release_candidates` skips a release with another TMDB id and caps part-of-title matches
  (`match.part_confidence` in `social.yaml`). Scorecard version 9: label only. All nine scorecards were rebuilt from
  saved results; no film was analysed again and no rating moved.
- **Verify**: `GET /api/movies/8/social` → `status: none`; the report says "Memorable moments".
- **Known issues** of the score, left alone until 3-5 more films have a Whistle: `peaks` is 100 for every film
  (`max_peaks` is both the cap and full marks); over half of a scene's memorability is excitement and reactions, so quiet
  films score low; songs only range 44-58. Real rewatch talk cannot be checked: post text is mostly not stored.

### A film can be left out of the learning (2027-01-01)
- **Built**: `leave_out` (TMDB id: why) in `taxonomy/learning.yaml`. `watched_learning` stores such films under
  `left_out`, so their own audience comparison stays; the rating correction, score shifts and `rating_outlook.gather`
  skip them. They still count in the average film (`va_center`) and in the accuracy list.
- **Verify**: `GET /api/whistle` → `watched_learning.why` ends with "Left out: Bachelor Party D'eux."
- **Measured**: average miss 0.52 on five films (0.44 on six with it). O.M 6.7 → 6.6, Cosmic Samson 4.0 → 4.1, others same.
- **Partial films found automatically**: `services/partial_film.py` compares what was analysed with the length the file
  claims (size / bitrate) and TMDB's running time. Under 85% (`partial_film.min_share`) a film shows "Only 33 of 132
  minutes analysed" in the library and above each of its pages (`MovieSummary.partial`), and teaches nothing.
- **Sag penalty, simulated only**: Adarsha Kutumba (IMDb 5.6) is 6.2 at 0.4 and 5.9 at 0.6. Compare on the next films with
  a Whistle: flat 0.4, flat 0.6, and a penalty growing from 0 at 8 min to 0.8 at 12 min. Its repeat value (83) looks high.

### Climax: half of it is whether the ending lands (2026-12-31)
- **Built**: `climax.judged_share` / `judged` in `scorecard.yaml`, `climax_payoff` in `movie_scorecard.py`, scorecard
  version 7. No new LLM call. Without a film judgement the climax is scored as before.
- **Verify**: Report → Climax payoff names the judged criteria; `make test`, `make lint`.
- **Measured** (climax score; rating before → after; Whistle / 10): O.M 84 → 73, 6.7 → 6.7, 6.1. Cosmic Samson 76 → 59,
  4.2 → 4.0, 3.1. Sathyavan Savithiri 72 → 68, 6.5 → 6.5, 7.1. Appa Kutty 74 → 66, 6.4 → 6.7, 6.5. Aakasam Lo Oka Tara
  72 → 68, 8.5 → 8.5, 8.3. Bachelor Party 52 → 46, 3.6 → 3.6, 3.5. Niram 65 → 53, 4.2 → 3.9. Baththa 69 → 70, 7.2 → 7.4.
  Average miss on six films 0.45 → 0.43.
- **Rounding fixed after it** (scorecard version 8): ratings, the average film and the learning use `rating.exact`; pages
  still show one decimal. O.M 6.6, Appa Kutty 6.6, Aakasam 8.6, Bachelor Party 3.7, Niram 4.0; Sathyavan Savithiri 6.5,
  Cosmic Samson 4.0 and Baththa 7.4 unchanged. Average miss stays 0.43.
- **Next**: 3-5 more films with a Whistle, mostly Tamil; note each rating with a sag penalty of 0.4 and 0.6 first.

### Our verdict counts more; memorable scenes, drag and halves (2026-12-31)
Asked after Baththa: rated 6.7, IMDb 8.5, no Whistle yet.
- **Built**: `slope` 0.5 → 2.0 (`outlook.yaml`); memorable-scene bar 65 → 52, full marks 8 → 16
  (`scorecard.yaml`); a long scene above the film's median engagement is no drag (`scene_scores.py`,
  version 4); each half = story + emotion (new LLM call `halves_judgement`) + engagement (scorecard
  version 6, `film_judgement` stage version 4). About $0.22 a film.
- **Verify**: Report → First half / Second half tiles; the Library and Outlook ratings; `make test`, `make lint`.
- **Measured**, main-language rating, each film without its own Whistle:

| Film | Before | After | Whistle / 10 |
|---|---|---|---|
| Sathyavan Savithiri | 6.2 | 6.5 | 7.1 |
| Appa Kutty | 6.4 | 6.4 | 6.5 |
| O.M | 6.3 | 6.7 | 6.1 |
| Cosmic Samson | 5.0 | 4.2 | 3.1 |
| Aakasam Lo Oka Tara | 7.5 | 8.5 | 8.3 |
| Bachelor Party D'eux | 4.8 | 3.6 | 3.5 |
| Niram | 5.4 | 4.2 | none |
| Baththa | 6.7 | 7.2 | none (IMDb 8.5) |
| **Average miss (6 films)** | **0.87** | **0.45** | |

- **Known issues**: the slope was chosen on these six films, so 0.45 flatters it; new films are the real
  test. The three Tamil films alone do not show the pattern, and O.M got worse. Learning now subtracts
  0.3-0.55 from every film because our ratings run high without it. Baththa's repeat value stays low (33):
  2 memorable scenes and no line marked quotable. A worker started before this change runs the old code
  until `make dev` is restarted.

### Audience check: "Did we say it?" follows the current scores (2026-12-30)

- **Problem**: O.M showed action 55 and visuals 65 beside "OURS has no point about…". The comparison was saved at 07:19, the scores at 07:21. That re-analysis ran through a one-off script that called `JobRunner` directly; only `Worker` learns after a job.
- **Fix**: `learned.settle_points` decides the points matched to none of our strengths or fixes from the current score, on every read. The matched ones still change only when the app learns again.
- **Wording**: prompt `audience_match` v2 writes for the reader ("we", "viewers"). A reason that still names the prompt's lists is replaced.
- **Verify**: `tests/test_watched_learning.py`; O.M's audience check. **Recorded**: O.M said 15, opposite 2, missed 0 of 17 (was 13 / 1 / 3). The five ratings did not change.
- **Note**: to re-run stages outside the app, use `amm rerun` and a worker, or run `amm whistle learn` afterwards.

### Action, comedy, villain and visuals; interval block; story judged with the dialogue (2026-12-30)

**Built** (user request)
- **Points for action, comedy, villain and visuals** (0-100, judgement.yaml 3.0.0). Action and visuals are judged from the contact sheets with the direction, comedy and villain from the record. A film with under 3 minutes of fights or comedy scenes, or without an antagonist, is not scored on it. Shown in a report section of their own, in findings, strengths, the audience check and the predictor features (1.3.0). **Not rating components**: five films are too few to weigh them.
- **Visuals** in the audience check compare the judged score. `craft.cinematography` only measures the look of average frames, never effects or spectacle; it stays in the craft score.
- **Interval**: scored over the whole interval block (5 to 20 min) with the climax's formula, and tears count as a reaction. Before, only the last 5 minutes counted: O.M's ambush (peak 89) was outside them.
- **Story, supporting cast, emotion**: the judge reads the whole dialogue (prompt v4) and must look there for an answer before it calls something a hole. For Appa Kutty it had named three faults the dialogue refutes (S46: the opening chase; S57-S58: the gang leads to the mother's house; S46: why Surya leaves Chennai).
- Scorecard version 5, `film_judgement` version 3.

**Recorded** (before / after; interval, story; then the new scores)

| Film | Interval | Story | Visuals | Action | Comedy | Villain | Rating | Whistle |
|---|---|---|---|---|---|---|---|---|
| Cosmic Samson | 45 / 78 | 42 / 45 | 58 | 52 | 49 | 43 | 5.4 / 5.4 | 3.1 |
| O.M | 49 / 69 | 53 / 60 | 65 | 55 | 58 | 56 | 6.3 / 6.4 | 6.1 |
| Appa Kutty | 55 / 69 | 48 / 57 | 53 | 34 | 43 | 51 | 6.4 / 6.5 | 6.5 |
| Sathyavan Savithiri | 62 / 73 | 57 / 63 | 54 | none | 45 | 61 | 6.5 / 6.5 | 7.1 |
| Aakasam Lo Oka Tara | 60 / 73 | 54 / 59 | 59 | none | 48 | 30 | 7.8 / 7.8 | 8.3 |

- Average miss 0.74 / 0.74: no change. Audience check: 37 of 53 / 47 of 58 aspects agree.

**Known issues**
- O.M's LLM budget was raised to $11 (user, 2026-12-30); $10.31 is spent, enough for about one more judgement.
- The interval now "works" in all five films, and all five audiences liked it: not tested on a weak one.
- Cosmic Samson's comedy (49, liked 12 to 0) is just under the mark of 50. Not adjusted.
- Comedy is judged from translated text: wordplay is lost. The five films get 43-58.
- About $0.39 to $0.48 a film for both calls.
- Appa Kutty's file has ten advertisements (about 2.5 min) that are still measured as scenes.
- `make ci`'s browser step cannot start while `make dev` runs (Vite's lock); it was run from a copy.
- **Restart `make dev`**: the running worker has the old code.
- **Verify**: `tests/test_film_judgement.py`, `tests/test_scorecard_units.py`; `/movies/4/report`, section "The elements".

### Library ratings stay current (2026-12-29)

- An open Library tab reads the ratings again when you return to it (`useMovies`). Before, it kept the old ones until a reload or a job finished in that tab.
- The server's kept ratings (`services/main_rating.py`) also follow edits to `persona_rating.yaml` and `archetypes.yaml`; before, only after a restart.

### Direction: judged from the pictures, and the audience's praise predicted (2026-12-29)

**Built** (user request: come close to what audiences say about the direction)
- **The judge sees the film.** The direction has its own LLM call (`direction_judgement`): up to 16 contact sheets (opening, key segments, three longest songs, then the widest gaps; nine shots each) plus the record. Frames are cropped to the picture: black bars go, and with them the player bar that showed a title (`services/film_judgement.py`: `pick_sheets`, `picture_area`, `with_sheets`). Actors' faces can still be recognised; the prompt forbids using that.
- **The audience's criteria** (judgement.yaml 2.0.0), from the summaries of 53 films: vision and style, execution of the big scenes, command of the genre, sincerity and detail, performances drawn.
- **Predicted praise** (`services/direction_appeal.py`, `direction_appeal.yaml`): the usual share of praise in other films' summaries, moved by our strict score against the other judged films. The film's own summary is never used. The audience check compares this; the rating keeps the strict score.
- **Learns by itself**: the usual share follows every new audience summary. From 15 judged films with 5+ posts on the direction, level and slope are fitted, and used only when they predict left-out films better by 0.5 points.
- `GET /api/movies/{id}/direction-appeal` and a panel on the Outlook tab.

**Recorded**

| Film | Strict score before / now | Predicted praise | Audience (praise / criticism) |
|---|---|---|---|
| Cosmic Samson | 45 / 58 | 82% | 6 / 0 |
| O.M | 53 / 65 | 90% | 15 / 4 |
| Appa Kutty | 47 / 50 | 74% | none |
| Sathyavan Savithiri | 49 / 52 | 77% | 3 / 0 (too few) |
| Aakasam Lo Oka Tara | 50 / 58 | 83% | 35 / 0 |

- Agrees with the audience in 3 of 3 films (before 1 of 3). Saying "liked" for every film would too: in 14 of 15 films with enough posts the direction is liked.
- The predicted share misses by 16 points on the three films, the same share for every film by 14.5: too few films to say that the strict score helps.
- A second judgement of three films moved 0.6 to 2.2 points. Average rating miss 0.73 / 0.74: no change.

**Also fixed**: the frontend contract test could not load `docs/openapi.json` after each change of it (Vitest's module cache); `vite.config.ts` now allows that one file.

**Known issues**
- $0.29 to $0.50 a film for both calls (before about $0.17).
- Not tested on a film whose direction was disliked: none of the five is one.

### Sung notes, visuals, halves, pacing, direction (2026-12-29)

**Built** (user request, from the differences with audience summaries)
- **Sung notes** (`song_audio` v2): faint separation residue and very unsure pitch readings are dropped, octave slips put right, the range counts singing time. Against notes a second tracker (Essentia Melodia) agrees on, 37 songs: range error 6.6 to 1.2 semitones, memorability error 0.133 to 0.074.
- **Visuals**: the picture-quality scale ended at 6.0; 98% of scenes of the five films lie in 3.9-5.2. Now 4.0-5.2 (`aesthetic_ramp`, songs.yaml). Director Studio's clip criterion still uses 4-6.
- **First and second half**: the audience's first half was compared with our first 20 minutes, and the second half with nothing. New scorecard metrics `first_half` / `second_half` (mean engagement either side of the interval). They count as working from 57, the "grip" level of scorecard.yaml.
- **Pacing**: new scorecard metric `pacing` from scene fit, drag share and longest lull. `craft.pacing` only checks scene lengths and cutting speed, so a dragging film got 71-84. Not a rating component: the penalties already cover it.
- **Direction**: film_judgement prompt v2. The judge blamed films for our record (machine-split scenes, label counts, garbled lines, talk-heavy text).
- **Clear opinion** needs 5 posts, not 3 (`clear_posts`): 3 to 0 happens by chance 1 time in 8.
- Scorecard version 4; three new tiles in the report.

**Recorded** (before / after)

| Film | Songs | Visuals | First half | Second half | Pacing | Direction | Rating | Whistle |
|---|---|---|---|---|---|---|---|---|
| Cosmic Samson | 64 / 69 | 55 / 63 | 55 | 69 | 82 / 57 | 42 / 45 | 5.3 / 5.3 | 3.1 |
| O.M | 59 / 63 | 54 / 61 | 56 | 59 | 73 / 58 | 51 / 53 | 6.3 / 6.3 | 6.1 |
| Appa Kutty | 74 / 78 | 60 / 73 | 55 | 48 | 71 / 65 | 45 / 47 | 6.5 / 6.5 | 6.5 |
| Sathyavan Savithiri | 63 / 67 | 55 / 64 | 53 | 57 | 81 / 59 | 46 / 49 | 6.4 / 6.5 | 7.1 |
| Aakasam Lo Oka Tara | 60 / 66 | 57 / 67 | 66 | 65 | 84 / 73 | 45 / 50 | 7.7 / 7.7 | 8.3 |

- Average miss 0.74 / 0.73: no real change. Audience check: 32 of 54 / 36 of 53 aspects agree (the post threshold and two mappings changed too).

**Known issues**
- Direction is still harsher than audiences (agrees in 1 of 3 films): it is judged from text, without seeing the film.
- The second-half score does not follow audiences (2 of 4): O.M's was disliked and gets 59, Appa Kutty's was liked and gets 48.
- Audiences mention pacing almost only to complain and visuals almost only to praise, so agreement there says little about whether we rank films correctly.

### Music scores: songs and background score were too harsh (2026-12-29)

**Built** (user request: every film was told to improve its music while audiences praised it)
- **Songs**: a song that plays under a scene (`presentation: background`) is no longer judged as a staged number: choreography, dancer sync, danceability, chant-ability and the like show "not counted" (`background_skips` in songs.yaml 1.1.0). Lyrics we could not hear weigh less (`lyrics_heard`). The film's song score is a mean by length, so a 25 s snippet is not a full song.
- **Background score** (`craft.bgm_fit`): related moods count in part (heroic music in a tense scene), and feelings no music mood stands for (boredom, surprise, disgust) are left out. `taxonomy/music_moods.yaml`, its own file so that a change does not make the audience model stale.
- The repeat-value advice no longer asks every film for a catchier song. Scorecard version 3, `scene_scores` and `song_scores` version 2.

**Recorded** (before / after)

| Film | Songs | Background score | Rating | Whistle |
|---|---|---|---|---|
| Cosmic Samson | 49 / 64 | 60 / 84 | 5.3 / 5.3 | 3.1 |
| O.M | 50 / 59 | 48 / 71 | 6.3 / 6.3 | 6.1 |
| Appa Kutty | 60 / 74 | 39 / 68 | 6.4 / 6.5 | 6.5 |
| Sathyavan Savithiri | 58 / 63 | 40 / 69 | 6.4 / 6.4 | 7.1 |
| Aakasam Lo Oka Tara | 46 / 60 | 53 / 76 | 7.7 / 7.7 | 8.3 |

- Agreement with audience summaries: 39 to 46 of 70 points; background score 0 to 3 of 3 films, songs 1 to 2 of 5. Outlook lists the songs as a fix for none of the five.
- **The average miss did not move** (0.75 with the old music scores, 0.74 now). All five films gained, the rating compares films with each other, and songs weigh 5%.

**Known issues**
- The song score does not tell loved music from ordinary music: Aakasam (praised 103 to 0) gets 60, Sathyavan Savithiri (0 to 3) gets 63. Its targets are heuristic (`benchmark.n_songs: 0`).
- Sung range read 20-32 semitones for most Aakasam songs: tracking errors, fixed in the entry above.

### Rating corrections: three penalties, four new scores (2026-12-29)

**Built** (user request, after looking at what drives the misses)
- **Craft deduction**: the virtual audience's rating is compared with the mean of the *other* watched films (`rating_outlook.va_center`; 2 films' worth of the old 6.0 while there are few), not with a fixed 6.0 that no film reached. It uses no audience score, so it works for unreleased films. One more analysed film moves every rating a little.
- **Vulgarity**: read from item numbers only (new certification dimension `vulgarity`). It used to count every romance scene.
- **Sagging middle**: a lull must last 10 minutes, not 5. Before, all five films had the penalty; now Cosmic Samson (16 min) and O.M (11.5 min).
- **Story, direction, supporting cast, emotion** (0-100): new stage `film_judgement` (one Claude call per film, about $0.15; `taxonomy/judgement.yaml`, `services/film_judgement.py`). The title and the actors' names are masked. Rating components with 40% of the weight; without a language model they are left out and the rest share it. Also in the report, fixes, strengths, audience check, lessons and the predictor features (predictor.yaml 1.2.0).
- Scorecard version 2; the version 1 rows are kept.

**Recorded** (each film without its own Whistle; Cosmic Samson's Whistle fell from 3.7 to 3.1)

| Film | Whistle | Before | Now |
|---|---|---|---|
| Cosmic Samson | 3.1 | 5.4 (+2.3) | 5.2 (+2.1) |
| O.M | 6.1 | 6.1 (0.0) | 6.3 (+0.2) |
| Appa Kutty | 6.5 | 5.9 (-0.6) | 6.4 (-0.1) |
| Sathyavan Savithiri | 7.1 | 6.1 (-1.0) | 6.4 (-0.7) |
| Aakasam Lo Oka Tara | 8.3 | 7.1 (-1.2) | 7.7 (-0.6) |
| **Average miss** | | **1.01** | **0.74** |

- The three penalties do nearly all of it (0.76 without the new scores). The new scores rate Cosmic Samson lowest on all four.
- The penalties were found on these same five films, so the gain is not proven until new films are rated. The weights of the new scores were fixed before any film was judged.

**Known issues**
- A second judgement of the same film differs by up to about 4 points per score (0.1 or less in the rating).
- A model may still recognise a film from its plot.
- **Restart `make dev`**: a worker started before this change does not know the new stage.
- **Verify**: `tests/test_film_judgement.py`; `uv run amm whistle status`; `/movies/4/report`.

### Library shows the main-language rating (2026-12-29)

- User request: the Library shows the rating by the persona of the film's main language (Telugu for Aakasam Lo Oka Tara, Malayalam for Cosmic Samson, Tamil for the others), with whose rating it is, on the cards, in the list and when sorting. Before, it was the virtual audience's own (`overall_rating`, still in the API).
- `services/main_rating.py`, `main_rating` on `MovieSummary`, `features/library/rating.ts`. A film with no such rating shows the virtual audience's, labelled as such.
- Kept in the backend's memory until the scorecard, the film, the persona version, the active models, the Whistle sync, the day or the film's newest stored rating changes: rating a film takes about 0.3 s, so the first load after a change is slower.
- **Verify**: `/library` in both views; `test_the_library_shows_the_main_language_rating`.
- **Recorded**: 7.1, 6.1, 6.1, 5.9, 5.4 (Aakasam Lo Oka Tara, Sathyavan Savithiri, O.M, Appa Kutty, Cosmic Samson).
- **Learning at 5 watched films: off.** Average miss 0.89 without it, 0.99 with it. From announced facts alone the miss is 0.79, so what we measure in the film does not help yet.

### P28 — Hardening, v1.0 (2026-12-29)

**Built**: odd formats, failure handling, overlapping stages, set-up checklist and Settings, phone
layout, README, TROUBLESHOOTING, OpenAPI export with contract tests, `make ci`. See the decisions of
2026-12-28 and 29.

**Verify**: `make ci`; `/settings`; `scripts/ci.sh` lists the parts.

**Full films** (M1 Pro 16 GB, other programs open, separate schemas and data folders)

| | Film 1, `standard` | Film 1, `fast` | Film 2, `standard` |
|---|---|---|---|
| Film | *Night of the Living Dead*, English, 95.9 min | the same | *Satyavan Savitri*, Tamil, 132 min |
| Time | 4568 s = **0.79×** (target 1.5×) | 2525 s = **0.44×** (target 0.5×) | about 11,300 s = **1.42×**, in two parts |
| Language model | Claude, $1.20 | none | Claude, $0.56, until the credit ran out; then none |
| Longest stages (s) | speech recognition 873, separation 777, active speaker 450, proxy 388, faces 377 | speech recognition 614, active speaker 389, proxy 354, separation 289, faces 199 | speech recognition 3890, active speaker 1845, Whisper translation 1156, separation 952, faces 645 |
| Highest stage memory | 5.2 GB (audio segmentation) | 5.6 GB (the same) | 6.8 GB (audio segmentation) |
| Swap in use, whole machine | up to 18.9 GB | up to 13.7 GB | up to 23 GB |
| Disk | 4.0 GB | 3.1 GB | 5.0 GB |

- `fast` before tuning: 0.96×, with a local Ollama model (about 2000 s of it) and 11 false songs.
- No run of `fast` with Claude was made: the account had no credit. Expect some minutes more.

**Accuracy spot-checks**
- Film 1, `standard`: famous lines word for word; the six main characters with the right names and
  actors; the plot summary is right (the model may know the film). Wrong: "Inc" and "Pittsburgh"
  credited as actors, two stray Hindi lines. No human-made subtitles found, so no word error rate.
- Film 1, `fast` against `standard`: 90% of its words found, 96% of the words match. One false song
  (a newsreader over music, 51 s).
- Film 2 against the stored `htdemucs_ft` analysis: shots 2250 = 2250, scenes 87 / 84, songs 5 / 4,
  lines 2384 / 2374. Transcripts agree on 77% of the characters (mean of 20 s windows; median 85%);
  mean confidence 0.628 / 0.633. So the lighter separation shows no clear harm to Tamil, but without a
  checked transcript it is not proven equal.

**Fresh clone**: setup, migrate, doctor, `make dev`, a 30 s clip and a whole film all finished from a
clean clone following the README, on other ports and without keys. The model files were already on
this machine, so a first download of everything was not timed.

**Known issues in v1.0**
- **Restart `make dev`**: the running worker has the old code.
- When the Claude credit runs out, the film fails at that stage until Retry (docs/TROUBLESHOOTING.md).
- `fast` is a preview: not for Tamil, and songs without recognised words are missed. Its songs were
  tested on a whole film only in English.
- Film 2 was not one continuous run and had no story stages; `deep` was not measured again.
- Words such as "Inc" on credit cards can become people.
- Memory is the limit on 16 GB: when the machine swaps, stages can run many times slower.
- InsightFace and Essentia models are for non-commercial use only.
- Without `HF_TOKEN`, speakers are told apart by the simpler wespeaker model.
- No hit films in the benchmark library yet (P27).

**Next steps**
- Cloud GPU worker (the job queue is already in Postgres; media storage has to move).
- Several users, with sign-in through AuraService.
- Trailer alignment: where a trailer's shots sit in the film. Never an input to a rating.
- A hand-checked Tamil transcript, to measure word error rate.

### P27 — Director Studio (2026-12-28)

**Built**
- Migration 0022 (`movies.kind`, `studio_projects`, `studio_clips`). `pipeline/clips.py` + `stages/clips.py`: one graph for video (39 stages), one for audio only (17), job kind `studio`, ahead of films in the queue.
- `services/clip_measure.py` (a stretch measured on its own, drop against reveal, line clarity), `clip_benchmark.py` (references, percentiles, closest scenes), `clip_review.py` (findings, feedback), `clip_run.py`, `studio.py` (clips, cast, faces, compare). Rules and wording: `taxonomy/studio.yaml`. Prompt `studio_feedback`.
- API `/api/studio/*` (docs/API.md). UI `features/studio/`: projects, drop zone and path, clip cards, review, face tagging, reference beside the clip, takes on synced players.

**Verify**: `tests/test_studio_units.py`, `tests/test_studio_pipeline.py`, `features/studio/studio.test.tsx`; in the app press G then D.

**Recorded** (test clips cut from movie 1, in a separate schema and data folder; M3 Pro)

| Clip | Length | Time | Score | References |
|---|---|---|---|---|
| Hero intro, take 1 | 132 s | 312 s (other work running) | 46.5, hero tagged | 5 scenes, library |
| Hero intro, take 2 (its middle cut out) | 107 s | 230 s (machine idle) | 43.8 | 5 scenes, library |
| Song, audio only | 138 s | 196 s (test suite running) | 71.4 | 18 songs, library |
| Score cue, audio only | 60 s | 65 s | 14.2 (no drop) | 5 cues, library |

- Slowest stages: speech recognition 53 s, stem separation 40 s, faces and active speaker 20 s each. A new review alone takes about 10 s, a face tag 20 to 30 s.
- A/B of the two takes: too close to call (46.5 against 43.8, under the 3-point margin); take 1 has the better punch line.

- Feedback: about $0.012 per review (Sonnet). References measured in about 3 s per scene type.
- Tagging the hero moved the reveal from "none" to 0:09 and the score from 42.7 to 46.5. Both people were then recognised in take 2 without tagging.
- Synced playback held two takes within 0.03 s.

**Known issues**
- **Restart `make dev` before queueing a clip**: the running worker has the old code. Migration 0022 is already applied to the real database.
- **No hit films in the benchmark library**, so percentiles compare with 3 analysed films, one of which is the source of the test clips. Hero intro has 5 references and is marked thin. Mark hits with `amm benchmark add`.
- Rubric targets are still heuristic. Scores rank takes better than they grade a scene.
- An untagged clip takes the face on screen longest as the hero (it was the heroine in the test). The page says so; tag the faces.
- `test_whisper_wespeaker_on_two_voices` fails on this machine, and also on `main` before P27: Whisper starts the first line at 0.0 s instead of 1.0 s.

### Fix — Analysis tab crash after the Screening Room (2026-12-26)

- Opening a film's Analysis tab from its Screening Room (or the reverse) crashed with "Something went wrong": the results preview and the timeline cached different data under the same key, `['waveform', url]`. They now have their own keys (`waveform-raw`, `waveform-levels`). Opening the tab directly always worked, so page tests missed it.
- **Verify**: `src/features/analysis/media-preview.test.tsx` (both orders); in the app, switch between the two tabs.

### P26e — Learning from every watched film (2026-12-25)

**Built**
- `taxonomy/learning.yaml` (+ `.py`); `services/learned.py` (the maths, and what is applied to a film); `services/watched_learning.py` (`learn`: lessons, summary against our points, the version in `model_versions`, kind `watched_learning`); prompt `audience_match` (one call per film, about $0.01, cached in `$AMM_DATA_DIR/learning`).
- Runs by itself after every finished analysis (worker), at the end of every persona job, and at the daily Whistle sync. By hand: `amm whistle learn [--force]`.
- Applied in `persona_rating.compute` (term `learned`), forward predictions of watched films, and `rating_outlook` (fix ranking, strengths).
- UI: the "Learned from other films" step, "Did we say it?" in the audience check, "What it has learned" in the accuracy section.

**Verify**: `uv run amm whistle status`; `/movies/1/outlook`; `tests/test_watched_learning.py`.

**Recorded** (2 watched films, both Tamil, both rated too low)

| Film | Whistle | Without learning | Taught by the other film |
|---|---|---|---|
| Sathyavan Savithiri | 7.1 | 6.1 (−1.0) | 6.3 (−0.8) |
| Appa Kutty | 6.5 | 5.9 (−0.6) | 6.2 (−0.3) |

Average miss 0.77 → 0.51. Two films prove little. Audience points: 15 of 22 already said, 4 opposite, 3 missed (supporting cast, second half, direction). Scores read higher for the next film: engagement +6, interval +3.5, songs +1.5.

**Known issues**
- Restart `make dev`: the running worker has the old code and does not learn after an analysis (the backend's daily run does).
- The matching is an LLM's judgement: a second run on the same input gave 15 instead of 14. Some matches are loose; the matched point is shown so it can be checked.
- Supporting cast, second half, direction, story, comedy and emotion have no score of ours, so summaries cannot correct them.
- The other films' starting level contains this film's Whistle, a small leak in the leave-one-out miss.
- If P22's craft calibration is ever activated, leave each film's own score out of it first, or the lessons shrink wrongly.


### P26d — Training data for a future rating model (2026-12-24)

The user will build the model as more films are analysed (goal: about 100). This only captures the data.

**Built**
- Migration 0021. `outcome_observations`: each day's Whistle and every change of the audience feedback counts (both sources only hold the latest). `training_samples`: a frozen copy of a film's inputs with the stage and AI model versions that measured them; a trigger refuses edits and deletes, and it has no foreign key to `movies`.
- `services/training_data.py`, `taxonomy/training.yaml`. The Whistle sync and the daily scheduler keep the history; `predictor_export` freezes a sample at the end of every analysis (a failure there is only a warning).
- `amm dataset build` writes `$AMM_DATA_DIR/_training/<time>/`: `films` (one row per watched film: `x_` inputs, `p_` persona terms, `y_` labels), `market` (released films nobody watched), `scenes`, `songs`, `curves`, `embeddings`, `texts` (parquet) and `manifest.json` (column dictionary, readiness). `amm dataset status` shows readiness, history and disk room.

**Verify**: `uv run amm dataset status`; `uv run amm dataset build`; `tests/test_training_data.py`.

**Recorded**: 1 watched film (with a Whistle), 594 market films (33 with a Whistle, 561 with an IMDb-style rating), 100 curves. The build takes 8 s.

**Known issues**
- Whistle history starts 2026-12-24. Scores at 7 / 14 / 30 days are empty for films already past that age, and need the backend (or `amm whistle sync`) running daily.
- Disk: 5.1 GB per film, room for about 63 more. Most of it is the audio mix and stems.
- Restart `make dev` after this upgrade: the running worker has the old code and would not freeze samples (`dataset build` does it anyway).
- No UI: command line only.

### P26c — Unreleased films first; accuracy against Whistle and IMDb (2026-12-24)

- `whistle_fit.watched` also takes released films with only an IMDb rating; each source has its own count and average miss. Whistle still drives `n`, `mae` and the likely range.
- `/audience-check` answers `not_released` before the release, and the Outlook hides the section.
- New test: a film with no TMDB page, release date, Whistle or IMDb still gets its rating, fixes and strengths. Its language must be known.
- Movie 1 rated only with what was known before its release: 6.1, the same as its normal rating (Whistle 7.2).
- **Verify**: `/movies/1/outlook`, `uv run amm whistle status`.

### P26b — Personas learn from summaries, fanbases and Whistle (2026-12-24)

**Built**
- Analysis Monitor 500: persona jobs store `force` as a bool, which `jobs.job_detail` iterated. Jobs without stages now show only their log.
- `taxonomy/reception.yaml`, `services/persona_reception.py`: traits `reception` (what audiences praised and criticised per aspect, each film once; fans against everyone else per film) and `fanbase` (accounts and posts per lead, director, music director).
- `whistle_fit.learn` (run by every persona job; `amm whistle learn [--force]`), the fanbase test, IMDb beside Whistle in `watched`.
- `GET /api/movies/{id}/audience-check`: our scores against the film's audience summary.
- UI: `features/personas/reception-sections.tsx`, Heroes and Heroines tabs (gender from the cast table, never guessed), `features/outlook/audience-check.tsx`, IMDb column and last lesson in `whistle-record.tsx`.

**Verify**: `make test`, `make lint`; `/analysis`, `/personas/tamil`, `/movies/1/outlook`; `uv run amm whistle status`.

**Recorded** (all five personas rebuilt as 2026-12.6)
- Calibration `whistle-20261224-014505165` adopted: miss 1.06 against 1.08 for the previous one on the same 31 films, none of them watched.
- Movie 1: 5.6 → 6.1 against Whistle 7.2 (miss −1.6 → −1.1). All of it is the new calibration (hype weight fitted to 0, starting level +0.16), not the new traits. It is one film.
- Movie 1 against its audience: 4 of 7 aspects agree. Differs on interval, screenplay (we score them too low) and pacing (too high).
- Summary balance against Whistle: Spearman 0.69 (27 films); lead performance 0.69, screenplay 0.60. Fans are about 0.2 warmer than others.
- Fanbase: 7 of 31 films have earlier fan posts, 10 needed. Not counted.

**Known issues**
- Craft cannot be calibrated until 8 watched films have a Whistle; there is 1.
- The CLI `persona rebuild` does not call `learn`; the job does.
- `amm worker` does not reload code: restart `make dev` after an upgrade.
- Summaries exist only since 2026-11 (49 films), so older films teach through ratings, genres and people only.

### P26 — Persona track record (2026-12-23, `30766aa`)

**Built**
- `taxonomy/forward.yaml` (+ `.py`), `services/persona_forward.py` (upcoming films, predict, score, forward training cases, daily `track`), `services/persona_record.py` (maths, months, drift, hits and misses); migration 0020.
- Hooks: `personas.rebuild` predicts after building; the daily capture job predicts new films, scores, alerts and proposes fits. `persona_fit.fit(include_forward=)`.
- API and CLI: docs/API.md "Track record (P26)". UI: `features/personas/track-record.tsx` on the persona page, the accuracy line by the Outlook chip, alerts in the Analysis Monitor.

**Verify**: `make test`, `make lint`; `uv run amm persona predict` (a second run adds nothing), `uv run amm persona track-record tamil`; `/personas/tamil`, `/movies/1/outlook`.

**Pending forward films** (frozen 2026-12-23 by persona 2026-12.5, Whistle calibration #19)

| Persona | Pending | First release | Last release |
|---|---|---|---|
| South Indian | 27 | 2026-12-24 | 2027-01-08 |
| Tamil | 10 | 2026-12-24 | 2027-01-01 |
| Telugu | 8 | 2026-12-24 | 2027-01-08 |
| Kannada | 6 | 2026-12-24 | 2027-01-01 |
| Malayalam | 3 | 2026-12-24 | 2027-01-08 |

**First scores: from 2026-12-24**, when 9 of them release, as soon as whistle-site shows a Whistle for one. All 27 were predicted from announced facts; none was watched, so Outlook says "0 of 8 watched forward films".

**Known issues**
- **The predictions barely differ from the average guess**: Tamil 6.3–6.5 against 6.48. Metadata terms are small, so little gain over the baseline should be expected until films are watched before release.
- On the real data the predictions were written with `amm persona predict`, the function a rebuild calls. The rebuild itself is covered by a fixture test, not run again for real.
- The daily job needs the backend running (`AMM_PERSONA_SCHEDULER`); a film released while it is off gets no prediction and cannot get one later.
- The Whistle calibration takes precedence over P25 fits: activating a forward proposal changes ratings only when that calibration is rolled back. `amm whistle fit` already learns from released films with a Whistle.
- Whistle has no sub-audiences: each is compared with the whole film.
- Light theme: the "Pending" labels in the Analysis Monitor's stage graph fail contrast, and the Jobs button's label does not match its text (both older than P26).

### P25 follow-up — Accuracy on watched films only (2026-12-23, `f5636a7`)

**Built**: `whistle_fit.watched`, GET /api/whistle `watched`, `persona_rating.unwatched` and `rating.announced` / `rating.watched` (`persona_rating.yaml` 2.1.0); Outlook headline split and "Watched films against Whistle"; ranges removed from the across-audiences and Compare tables; `amm whistle status` prints the accuracy first.

**Accuracy: 1 watched film, missed by 1.6** (Satyavan Savitri, Tamil: 5.6 against 7.2). Typical Tamil film 6.38, known without watching −0.26 (mostly the expected level), watching −0.48. No craft calibration is possible until 8 watched films have a Whistle.

### P25 follow-up — Whistle as the target (2026-12-23, `1436a13`)

**Built**: `taxonomy/whistle.yaml` (+ `.py`), `services/whistle.py` (feed, matching, calibration in use), `services/whistle_fit.py` (what was known before each release, leave-one-out test), `services/persona_ridge.py`; migration 0019 `whistle_scores`; `amm whistle sync | fit | status | activate | rollback`; GET /api/whistle; `features/outlook/whistle-record.tsx`. The Outlook page shows the Whistle beside the prediction and puts fixes, strengths and missing elements before the breakdown.

**Verify**: `make test`, `make lint`; `uv run amm whistle status`; `uv run amm persona rate --movie 1 --persona tamil`; `/movies/1/outlook`.

**Starting level, not accuracy** (28 released films nobody here has watched, active version #19, each guessed from the other 27 by metadata)

| | Films | Average miss | Without Whistle | Whistle level |
|---|---|---|---|---|
| All | 28 | **1.02** | 1.25 | |
| Tamil | 9 | 0.51 | 0.53 | 6.46 |
| Telugu | 7 | 0.93 | 1.45 | 6.95 |
| Malayalam | 5 | 1.26 | 1.96 | 5.32 |
| Kannada | 7 | 1.60 | 1.46 | 6.55 |

57% are within 1 point. The gain is nearly all the per-language level: the level alone misses by 1.04.

**Movie 1 against its Whistle of 7.2**: Tamil 5.6 (before this change 6.0), so 1.6 too low and outside its 4.4–6.9 range. Level 6.38, craft −0.40, hype −0.34. Neither penalty is tested against Whistle. They were not tuned to this one film.

**Known issues**
- **Craft is the missing piece.** No scored film but movie 1 is analysed, so nothing shows whether our virtual audience tracks Whistle. P22's calibration needs 8 analysed films with a score and uses Whistle first.
- The ± range comes from films without craft, so it does not include craft's own error.
- Kannada got slightly worse; 7 films from 3.6 to 8.6 leave its level uncertain.
- P22's calibration, once active, would include the film's own score in its craft map: leave it out then.
- Whistle scores move daily and the calibration is a snapshot: re-run `amm whistle fit` when `status` lists new films.

### P25 — Persona rating (2026-12-23, `73b76d8`)

**Built**
- `taxonomy/persona_rating.yaml` (+ `.py`); `services/persona_terms.py` (the terms, sub-audiences, hit model), `persona_market.py` (expected level, clash, own-post removal), `persona_rating.py` (rate, similar films, across audiences, storage), `persona_fit.py` (leakage-free backtest, fit, activate, rollback).
- Migration 0018 `persona_ratings` (each result with its inputs); fits in `model_versions`, kind `persona_rating`.
- API and CLI: docs/API.md "Persona rating (P25)".
- UI: `features/outlook/persona-select.tsx`, `persona-view.tsx`; `features/compare/persona-compare.tsx`.

**Verify**: `make test`, `make lint`; `uv run amm persona rate --movie 1 --persona tamil`; open `/movies/1/outlook`, Tab to "Rate it as", arrows + Enter. `uv run amm persona fit --persona tamil` stores a proposal and activates nothing (about 20 s; all five in parallel about 2 min).

**Movie 1 (Satyavan Savitri), persona version 2026-12.5, active fits**

| Persona | Rating (interval) | Base | Hit chance (base) | Biggest terms besides craft (−0.40 for all) |
|---|---|---|---|---|
| South Indian | 5.7 (4.7–6.7) | 6.48 | 14% (35%) | hype −0.43, taste +0.14, people −0.14 |
| Tamil | 6.0 (5.0–7.1) | 6.76 | 16% (36%) | hype −0.34, taste +0.05 |
| Telugu | 5.4 (4.4–6.4) | 6.05 | 12% (31%) | hype −0.33, taste +0.22, Tamil films −0.22 |
| Kannada | 5.6 (4.2–7.0) | 6.42 | 14% (21%) | hype −0.30, taste −0.10 |
| Malayalam | 6.3 (5.5–7.1) | 6.73 | 16% (50%) | hype −0.40, taste +0.20, Tamil films +0.15 |

**Leave-one-out on the 3-year films** (metadata terms, traits as of before each release; "base" = the persona's base rate or base shares)

| Persona | Rating MAE: base → fitted (defaults) | n | Hit log loss: base → fitted (defaults) | Accuracy: base → fitted | n | Active |
|---|---|---|---|---|---|---|
| South Indian | 0.871 → **0.799** (0.799) | 164 | 1.021 → **0.997** (1.011) | 42% → 50% | 263 | both fitted |
| Tamil | 0.872 → 0.898 (0.835) | 40 | 1.013 → **0.985** (1.044) | 36% → 43% | 56 | hit fitted, rating defaults |
| Telugu | 0.884 → 0.868 (0.809) | 53 | 1.018 → **0.995** (0.983) | 51% → 52% | 77 | hit fitted, rating defaults |
| Kannada | 1.046 → 1.105 (1.147) | 20 | 0.992 → 1.019 (0.968) | 57% → 57% | 59 | defaults, **worse than the base rate on ratings** |
| Malayalam | 0.673 → **0.639** (0.639) | 51 | 1.030 → **0.963** (1.003) | 51% → 58% | 71 | both fitted |

Dropping the trailer and post inputs cost nothing: every hit log loss improved slightly, rating errors moved by at most 0.011, and Telugu's hit fit now passes.

The gains are small. The rating is mostly the base rate plus a modest correction.

**Hype**: rating points per unit of expected level (95% CI): South Indian −1.39 (−1.94 to −0.83), Tamil −1.57 (−2.58 to −0.62), Telugu −1.99 (−2.97 to −1.12); Malayalam −0.86 (−1.72 to +0.13) and Kannada +0.03 (−2.07 to +2.22) are not settled. This does not separate hype from craft.

**5 biggest hype penalties** (South Indian; delivered = percentile of the *real* rating, so a diagnostic, not a prediction)

| Film | Expected | Delivered | Real rating | Penalty |
|---|---|---|---|---|
| The Raja Saab (2026) | 99% | 2% | 3.1 | −0.64 |
| Indian 2 (2024) | 97% | 2% | 3.7 | −0.64 |
| Toxic (2026) | 98% | 3% | 4.0 | −0.64 |
| Kanguva (2024) | 95% | 5% | 4.4 | −0.64 |
| Game Changer (2025) | 98% | 10% | 5.0 | −0.62 |

The first four tie at the cap; order = the gap.

**Tests**: `test_persona_terms.py`, `test_persona_rating_api.py`; frontend `persona-rating.test.tsx` (6). Backend 521 passed, 2 skipped (run as 4 parallel parts); frontend 250 passed; lint clean. In the running app with Chrome: all 5 audiences switched by keyboard only, the choice survived a reload, and axe found nothing new in dark or light.

**Known issues**
- **Movie 1's expected level rests on one signal** (hero scale, 88th percentile) because its budget is unknown; the page says so. **There is no way to enter a budget**: it is only read from the AuraPredictor row.
- **The hit weight of "disappointment" sits at its bound (2.0) for South Indian, Tamil and Malayalam** (1.68 for Telugu), so its true size is unknown. Craft is assumed average in the backtest, so the fit learns "big films flop more", not "badly made big films flop more".
- Craft still comes from P22's provisional mapping: the same −0.40 for every audience.
- Genre, theme, emotion and topic traits still include the film's own posts (a small share). Post counts per author and earlier films' final ratings are not cut in time.
- The certificate is our indicative band when no source has one.
- The real library has one analysed film, so the Compare persona view was checked only on mock data.
- The shell does not fit phones (fixed 240 px sidebar; the Report page overflows more than Outlook): for P28.

### P24 — Film archetypes and freshness (2026-12-23, `458a702`)

**Built**
- `taxonomy/archetypes.yaml` (+ `archetypes.py`): 26 archetypes (definition, positive / negative cues, example films), tagging limits, the freshness curve, validation rules, spot checks, image-break settings.
- Migration 0017: `film_archetypes` (cache by film + taxonomy version) and `archetype_overrides`.
- `services/archetype_tags.py`: history from both film tables (read only), TMDB overview + keywords (disk cache), batched Haiku tagging, analysed films from the P13 synthesis (Sonnet), overrides. New pipeline stage `film_archetypes` after `movie_synthesis`.
- `services/freshness.py` (market state, leakage-free outcomes, validation, board, spot checks), `services/image_break.py` (trait + `for_film`, the hook for P25), `services/persona_freshness.py` (wires both into a build). A persona build first tags at most 400 new films.
- Persona traits `freshness` and `image_break`; the version diff reports status moves ("Biopic: neutral → overdue").
- CLI `amm archetypes tag | override | validate`; API `GET/PUT /api/movies/{id}/archetypes`, `GET /api/personas/{id}/freshness` (docs/API.md).
- UI: persona page board, validation, spot checks and image-break table (`features/personas/freshness-sections.tsx`); archetype chips with reasons and an editor on the movie report (`features/archetypes/`).

**Verify**: `make test`, `make lint`; `uv run amm archetypes validate` (3 s, stores nothing); `uv run amm archetypes tag` (all cached, $0); open `/personas/telugu` and `/movies/1/report`. Re-record LLM fixtures: `AMM_LLM_RECORD=1 uv run pytest tests/test_archetypes_pipeline.py`.

**Tagging, real data**: 4,955 films since 2005 (Tamil 1,511, Malayalam 1,418, Telugu 1,275, Kannada 751); 4,677 have at least one archetype, 278 fit none, 54 more only have tags too unsure to use, so 4,623 count for freshness. 133 had no TMDB overview. **LLM cost: $0.54 in total** (253 Haiku calls $0.530, including a 60-film trial and one restart; 1 Sonnet call $0.005 for movie 1). A re-run made 0 calls. Read by eye, a random 30: one clear miss (*Englishkaran* → sports underdog) and a few debatable ones. Movie 1 (Satyavan Savitri): courtroom drama 60%, suspense thriller 25%, family drama 15%.

**Validation** (freshness from earlier films only; effect = fully fresh vs not fresh; hit effects are hit-rate share):

| Persona | Target | n | Effect | 95% CI | Without the type's own record | Weight |
|---|---|---|---|---|---|---|
| South Indian | rating | 513 | +0.127 | −0.343 to +0.593 | +0.206 | 0 |
| South Indian | hit | 1471 | −0.025 | −0.123 to +0.072 | +0.018 | 0 |
| Tamil | rating | 159 | −0.123 | −0.960 to +0.620 | 0.000 | 0 |
| Tamil | hit | 396 | −0.124 | −0.300 to +0.047 | −0.076 | 0 |
| **Telugu** | **rating** | 177 | **+0.763** | **+0.009 to +1.480** | +0.836 | **0.6** |
| Telugu | hit | 464 | +0.077 | −0.103 to +0.244 | +0.124 | 0 |
| Kannada | rating | 57 | −0.378 | −1.954 to +1.211 | −0.369 | 0 |
| Kannada | hit | 209 | −0.033 | −0.237 to +0.172 | −0.007 | 0 |
| Malayalam | rating | 120 | −0.053 | −0.871 to +0.759 | +0.022 | 0 |
| Malayalam | hit | 402 | −0.028 | −0.214 to +0.167 | +0.016 | 0 |

**Read it as: "overdue" does not predict success in general.** The Telugu rating result is fragile. For it: the slope is positive in both halves of the history (+0.42, +1.21) and within years (+1.04), and no single archetype drives it. Against it: the lower bound moves between 0.00 and +0.04 with the bootstrap seed, a 99.5% interval (correcting for 10 tests) includes 0 (about −0.3 to +1.8), only 14 of the 177 films were overdue, and Telugu hit rate shows nothing.

**Spot checks, as of release**

| Film | Freshness | Rated overdue? | Why |
|---|---|---|---|
| Kanchana (2011-07-22) | 1.00 | **Yes** | Horror-comedy 100%; last Tamil hit Muni (2007-09), 46 months |
| Baahubali: The Beginning (2015-07-10) | 0.634 | **No, just under 0.66** | Period epic 60% is overdue on its own (last hit Dhammu, 38 months), but mass action 40% had a hit 3 months before |
| K.G.F: Chapter 1 (2018-12-20) | 0.421 | **No** | Mass action 60%, last hit Bharjari 15 months before; period epic 40% had no Kannada hit on record (unproven) |

Dhammu is a debatable "period epic" tag; it was left alone rather than corrected after seeing the result.

**5 strongest image breaks** (outside vs inside the hero's usual types; shrunk; ranked with 1 rating point = 50 pts of hit rate)

| Hero | Effect (shrunk) | Unshrunk | Films outside vs inside |
|---|---|---|---|
| Sivakarthikeyan | rating +0.80 (hit +11 pts) | +1.81 | 6 vs 3 (hit 9 vs 4) |
| Darshan Thoogudeepa Srinivas | rating +0.70 (hit +1 pt) | +1.87 | 3 vs 3 (hit 9 vs 7) |
| Sharwanand | hit −30 pts | −66 pts | 7 vs 3 |
| Fahadh Faasil | hit +27 pts | +68 pts | 8 vs 2 |
| Nithiin | hit −26 pts | −48 pts | 4 vs 10 |

All rest on few films: directions to look at, not facts.

**Tests**: `test_archetypes_units.py` (20) and `test_archetypes_pipeline.py` (recorded LLM fixtures, no live calls); frontend `archetypes.test.tsx` (4). Backend 490 passed, 2 skipped; frontend 244 passed; lint clean. Board, image-break table, chips and editor were checked in the running app on real data. Persona versions 2026-12.4 (all 5) carry the new traits.

**Deviations**: the image break uses films back to 2005, not only the 3-year window (few leads have enough films otherwise). It covers the two top-billed leads, so heroines appear too.

**Fixed on the way**: `traits_before()` crashed for a persona with enough films by one actor but too few overall for a base rate; such effects are now "not enough data". P25's backtests would have hit it.

**Known issues**
- **Sub-audience image breaks are empty for every hero**: no hero has ≥ 20 posts of a sub-audience on both sides, because few rated films have posts. The trait is computed and will fill as P23b captures accumulate.
- Hit labels exist for only ~850 of ~4,200 films in the previous-movies table, so "last hit" can miss a real hit and overstate a gap.
- 2026 coverage in the film tables is thin (about 20 Telugu films in the last 12 months), so today's "0 releases in 12 months" is often missing data.
- The stage path is tested, but movie 1 was tagged with `amm archetypes tag --movie 1`, not by a full pipeline run.
- `for_film` returns nothing for a hero with no usual type today (e.g. Sivakarthikeyan).

### P23b — Keep text signals past the source's 28-day text deletion (2026-12-22, `b51b3e7`)

**Why**: AuraSocialMediaService deletes post text after 28 days and keeps labels and metadata. Verified on the real tables: X and Reddit have no text older than 28 days (YouTube 4 rows); ~75% of post rows were already text-less. Each persona build recomputed its text signals from the source, so every monthly version only saw the last 28 days of text and could not accumulate.

**Built**
- Migration 0016 `persona_post_signals` (one row per opinion / fan post: linked names, keyword themes / emotions / sub-audience rule hits, LLM tags, word count, lexicon polarity, burst membership, extractor hash). **No text column**; a test checks that no post text reaches the table.
- `services/persona_capture.py`: `apply_stored` (text-less posts get their captured signals), `restore_bursts`, `save` (upsert). Every build as of today captures; a past `as_of` never overwrites. `personas.capture()` = capture only.
- Scheduler: when no rebuild is due and the last capture is older than `capture.every_hours` (20), it queues a capture job (label "Persona text-signal capture") on the same worker queue. CLI `amm persona capture [--no-llm]`.
- LLM tag cache keyed by prompt + post id (old text-keyed entries still read).
- `coverage.text_signals` `{with_text, from_capture, text_lost_uncaptured}`, shown on the persona page's Coverage card.

**Tests**: `test_text_deletion_keeps_signals`: build, null every post's text, rebuild. Heroes' post counts, rival negativity, themes, sub-audience counts, bursts, fan-war drops and emotions are identical. With the captures deleted, the same rebuild loses them (the control). The scheduler test also covers the daily capture job. Backend suite 0 failures, frontend 240/240, lint clean.

**Real DB (2026-12-22)**: first capture saved 29,737 posts with text (posted 2026-11-24 → 2026-12-21); 13,870 carry LLM tags (1,941 newly tagged, $0.067), 3,822 named people, 5 burst members. **48,938 opinion / fan posts had already lost their text before any capture.** For those, only labels and metadata exist (entity links, sentiment, intent, region, topic).

**Operating note**: captures only run when the backend (scheduler) **and a worker** are running. The source deletes text after 28 days, so a gap of more than ~4 weeks loses that period's text signals for good. A worker running daily keeps the LLM tag cap (4,000 per run) above the daily volume.

### P23 — Audience personas: data, traits, monthly rebuild (2026-12-22, `fd765fa`)

**Built**
- `taxonomy/personas.yaml` (+ `personas.py`, pydantic): 5 enabled personas (South Indian composite, Tamil, Telugu, Kannada, Malayalam), Bollywood / North Indian defined but disabled; 3-year window, monthly cadence, minimum counts, genuine filter, regions, sub-audiences (mass, young urban / critical, family, diaspora), recency half-life 12 months, shrinkage, fan-war / burst / rating-bombing thresholds, themes, LLM caps.
- `services/persona_source.py`: one READ ONLY load of films (truth: entered IMDb → rating_10 with ≥ 1000 votes → hit label), cast and role history, entities, posts (+ mentions labels), feedback. `persona_signals.py`: genuine filter, polarity, phonetic name gazetteer, linking, membership, sub-audiences, fan wars, bursts, rating bombing, clashes. `persona_traits.py`: all traits (base, likes / dislikes per target, rating-vs-hit, genres + pairs + trend, format, clashes, people incl. supporting cast flags, cross-language + dubbed, themes, emotions, aspects, sub-audience blocks + splits, flags, coverage), flat and weighted. `persona_llm.py`: cached post tagger (Haiku) and cited profile (Sonnet) with template fallback.
- `services/personas.py`: rebuild (skip same month unless `--force`), versions `YYYY-MM[.n]`, diff, `traits_before(date)` leakage guard, `persona_rebuild` system job, `DailyScheduler` (start-up + daily). Migration 0015 `persona_versions` + immutability trigger.
- CLI `amm persona rebuild|list|show|diff|schedule`; API `/api/personas…` (docs/API.md "Personas"); worker dispatch by job kind; jobs carry `label`.
- UI: `/personas` (cards) and `/personas/$personaId` (profile with cited traits, likes / dislikes for ratings and box office, rating vs hit, sortable people tables, genres, format + clashes, cross-language, themes with examples, emotions / topics / aspects, sub-audience radio switch (arrows / Home / End) + "where they split", fan-war and bombing evidence, coverage, "changed this month", version picker, rebuild). Nav item Personas, **G then P**.

**Verify**: `make test` / `make lint`; `uv run amm persona list`; `uv run amm persona show tamil --segment mass`; `uv run amm persona diff tamil`; open `/personas`. Recording the p23 LLM fixtures again: `AMM_LLM_RECORD=1 uv run pytest tests/test_persona_pipeline.py`.

**Tests**: `tests/test_persona_units.py` (18: taxonomy, composite weighting, shrinkage, recency, truth order, genuine filter, polarity, gazetteer, membership, sub-audiences, hero and film-level fan wars, aggregators, bursts, rating bombing, clashes, rating-vs-hit, end-to-end traits + leakage, diff) and `tests/test_persona_pipeline.py` (4, fixture `source.schema` with every source table, recorded LLM fixtures: rebuild, skip, force, diff, immutability trigger, `before=` guard, scheduler + worker job, API). Frontend `features/personas/personas.test.tsx` (5). Backend suite 0 failures; frontend 240/240; ruff, mypy, eslint, tsc, prettier clean. axe on the three persona views: no violations of ours (the shell's Jobs button `label-content-name-mismatch` predates P23).

**Acceptance on the real DB (as of 2026-12-22, version 2026-12.3, built by worker job 13 in 13 m 49 s)**. `amm persona rebuild` built all 5 (2026-12); a second plain rebuild skipped all 5; `--force` made 2026-12.2, and job 13 (forced, via the worker) 2026-12.3; job 14 (plain, from the API) skipped in 0.1 s. Likes / dislikes are shrunk deltas (rating points; hit-rate share), n = films.

| Persona | Base | Top 5 likes, rating | Top 5 likes, hit | Top 5 dislikes, rating | Top 5 dislikes, hit |
|---|---|---|---|---|---|
| South Indian | 6.48 (n 165), hit 41% (n 264) | Family +0.48 (12), Cert U +0.41 (23), drama-family +0.34 (9), mystery-thriller +0.30 (11), Adventure +0.30 (16) | comedy-crime +.20 (5), Cert U +.16 (31), drama-fantasy +.15 (6), comedy-drama +.14 (39), Comedy +.12 (93) | comedy-horror −0.64 (7), comedy-fantasy −0.62 (4), Horror −0.58 (10), action-comedy −0.52 (14), runtime long −0.33 (40) | History −.23 (8), drama-history −.20 (5), fantasy-thriller −.18 (7), action-history −.18 (5), action-crime −.16 (24) |
| Tamil | 6.76 (40), hit 42% (56) | Family +0.44 (3), release clash +0.33 (6), Cert U +0.29 (8), runtime short +0.28 (6), regular timing +0.27 (9) | Cert U +.15 (8), comedy-drama +.13 (12), runtime short +.12 (7), Fantasy +.10 (4), action-fantasy +.10 (4) | Sci-fi −0.26 (3), action-thriller −0.23 (14), Thriller −0.23 (14), Fantasy −0.19 (3), Cert UA −0.17 (28) | crime-drama −.20 (7), Crime −.18 (8), action-crime −.15 (7), History −.15 (3), drama-thriller −.13 (10) |
| Telugu | 6.05 (54), hit 38% (78) | Cert U +0.44 (3), Family +0.41 (5), crime-drama +0.40 (6), runtime standard +0.36 (28), drama-thriller +0.34 (7) | crime-drama +.19 (7), Comedy +.12 (26), drama-romance +.10 (12), drama-thriller +.10 (9), Sci-fi +.09 (4) | runtime long −0.55 (15), comedy-horror −0.42 (4), Horror −0.39 (5), Action −0.35 (29), Fantasy −0.34 (8) | History −.13 (3), Adventure −.11 (7), runtime long −.10 (19), drama-family −.09 (7), adventure-drama −.08 (4) |
| Kannada | 6.42 (20), hit 26% (59) | regular timing +0.47 (4), Comedy +0.32 (3), Fantasy +0.31 (4), Drama +0.29 (10), release clash +0.21 (3) | action-fantasy +.10 (4), action-thriller +.09 (4), drama-romance +.08 (10), Drama +.06 (28), action-drama +.04 (10) | Crime −0.41 (3), festival timing −0.23 (15), Thriller −0.13 (7), runtime standard −0.10 (11), no clash −0.08 (17) | comedy-thriller −.11 (5), Crime −.10 (6), songs before release −.10 (3), comedy-romance −.09 (6), runtime short −.07 (19) |
| Malayalam | 6.73 (51), hit 57% (71) | Mystery +0.39 (8), Adventure +0.39 (5), adventure-drama +0.36 (4), mystery-thriller +0.33 (7), drama-thriller +0.29 (10) | adventure-drama +.14 (4), comedy-drama +.12 (16), festival timing +.11 (44), release clash +.10 (8), Comedy +.10 (33) | action-comedy −0.43 (6), Cert U −0.30 (11), Action −0.27 (19), action-drama −0.21 (9), Comedy −0.21 (24) | action-thriller −.19 (9), Action −.15 (25), action-crime −.15 (6), runtime short −.12 (18), action-drama −.10 (12) |

| Persona | Top 5 supported heroes (support; films, opinion posts) | Biggest sub-audience split | Fan-war drops | Coverage (films / rated / genuine posts / fan posts / films with posts / mass, young urban, family, diaspora posts) |
|---|---|---|---|---|
| South Indian | Jayasurya +0.50 (1, 131), Asif Ali +0.44 (3, 0), Basil Joseph +0.41 (8, 1), Sai Kumar +0.35 (7, 2), Naslen +0.35 (3, 12) | Family: mass +0.75 (33) vs diaspora −0.08 (23) | 99 | 264 / 165 / 37,152 / 34,522 / 5 (1.9%) / 5,285, 1,160, 545, 201 |
| Tamil | Vijay Sethupathi +0.21 (3, 19), Abhirami +0.18 (3, 3), Santhanam +0.02 (2, 75), Nani +0.01 (0, 217), Pradeep Ranganathan −0.01 (3, 1) | Thriller: mass +0.60 (243) vs young urban −0.27 (28) | 10 | 56 / 40 / 8,711 / 15,816 / 2 (3.6%) / 791, 187, 114, 42 |
| Telugu | Sai Kumar +0.47 (5, 2), Meenakshi Chaudhary +0.31 (3, 6), Vijay +0.31 (0, 165), Rao Ramesh +0.31 (5, 0), Rashmika Mandanna +0.22 (3, 12) | Action: mass +0.78 (693) vs young urban −0.33 (77) | 67 | 78 / 54 / 16,492 / 8,420 / 0 / 3,441, 597, 279, 61 |
| Kannada | Rukmini Vasanth +0.32 (3, 0), Vinay Rajkumar +0.18 (4, 21), Reeshma Nanaiah −0.08 (3, 0), Shiva Rajkumar −0.08 (3, 7), Dhananjay −0.14 (2, 56) | Action: mass +0.89 (70) vs young urban −0.37 (23) | 3 | 59 / 20 / 3,671 / 6,089 / 2 (3.4%) / 301, 156, 81, 70 |
| Malayalam | Jayasurya +0.77 (1, 130), Joju George +0.51 (1, 77), Asif Ali +0.40 (3, 0), Naslen +0.28 (3, 11), Basil Joseph +0.27 (8, 1) | Action: family +0.83 (23) vs young urban −0.15 (66) | 16 | 71 / 51 / 6,204 / 2,865 / 0 / 635, 196, 67, 28 |

Fan-war examples (from the traits' evidence, fan of → target): ENE Repeat fan → *Bhogi*: "E cinema lo unna 10 daridralalo idokati 🤣🤣🤣 #Bhogi #BhogiReview"; Vrushakarma fan → *Alias Rukmini*: "A rare record in Indian Cinema – Back-to-back disasters as Hero & Producer in a single year.🔥💯 Nani ra Ko…"; Cosmic Samson fan → *Prempaatta*: "#Prempaatta - An outdated, poorly constructed drama that fails to engage." Bursts: 1 cluster (5 posts) in South Indian / Tamil. Rating-side bombing flagged (weight 0.3): Indian 2, Martin, Toxic: A Fairy Tale for Grown-ups. Rating vs hit, e.g. Tamil "Release: clash: rated well, not rewarded at the box office (+0.33, −8 pts)", Telugu "action-comedy: rewarded at the box office, not in ratings (−0.34, +9 pts)". LLM: 3 runs × ~4,000 newly tagged posts ≈ $0.12–0.15 each (Haiku), 5 profiles per run (Sonnet).

**Known issues / caveats**
- **Thin post↔film overlap**: posts cover films tracked from 2026-11, so only 0–5 rated films per persona have posts. Rating / hit likes come from the films; posts give people, genre mood, themes and sub-audiences. Profiles say so.
- **Top heroes are "leads"**: billed 1st or 2nd, so heroines appear (Abhirami, Rukmini Vasanth). Heroes with 0 films in the window but many posts rank by sentiment only (Nani in Tamil, Vijay in Telugu: posts from that region about their films). The P25 consumer should treat `films` = 0 rows as post-only.
- Many likes rest on 3–6 films (above `min_counts.films` 3, shrunk); treat single-trait swings as weak. Kannada has only 20 rated films.
- Many source rows have archived (empty) text. They count with their analyser label, but cannot be examples. Tamil's 10 fan-war drops are all such rows.
- The tagger labels at most `tag_max_posts` (4,000) new posts per run, highest engagement first. The cache grows run by run, so theme verdicts move between early versions (the 2026-12.2 / .3 diffs are mostly theme verdict changes).
- Aliases with no film in the window are listed in coverage (`unresolved_aliases`).
- Language market weights for the composite are a judgement (see decisions).

### P22 — Rating outlook: IMDb-style rating, what worked, what is missing, what to fix (2026-12-22, `bc22c56`)

Asked for directly (not in PLAN.md): predict an IMDb-style overall rating from what the pipeline
measures, and say what worked very well, what is missing and what can be improved.

**Built**
- `taxonomy/outlook.yaml` + `outlook.py` (validated): truth sources, base rate, provisional map,
  calibration rules, improvement texts, strength thresholds, genre expectations.
- `services/rating_outlook.py`: base rates by language, real-rating candidates, the estimate
  (provisional / calibrated), calibration (affine / components, leave-one-out), counterfactual
  improvements, strengths, the genre checklist, and `candidates` (films to analyse next).
- Migration 0014 `rating_truths`; API `GET /api/movies/{id}/outlook`,
  `PUT …/outlook/truth`, `GET|POST /api/outlook/calibration`, `…/{vid}/activate`, `…/rollback`,
  `GET /api/outlook/candidates`; CLI `amm rating show|truth|calibrate|activate|rollback|candidates`.
- UI: new **Outlook** movie tab (after Report): the rating card, ranked fixes with gains and
  Screening Room links, strengths + critic notes, the genre checklist, weak spots, calibration
  progress with a real-rating form and the films to analyse next.

**Verify**: `make test` (backend 440 passed, 2 skipped, incl. 14 new; frontend 235 passed incl. 2 new), `make lint`;
`uv run amm rating show --movie 1`; open `/movies/1/outlook`.

**Recorded on movie 1 (Satyavan Savitri)**
- VA 5.2 (Mixed) → **6.4 / 10, likely 5.2–7.6, provisional**; above 35 % of 170 well-voted Tamil
  films (base rate 6.82, middle half 6.1–7.7). No usable real rating (TMDB 8.0 from 1 vote).
- Fixes: trim the 10 drag scenes (+0.22), tighten the 26:22–33:01 sag (+0.20), overall engagement
  (+0.11), open faster (+0.08), repeat value / memorable scenes (+0.08), song 4 (+0.03); all at
  once ≈ 7.2.
- Worked: emotional variety 74, climax payoff 72, performance 87 and pacing 81 craft, 3 peaks.
- Missing (thriller): a pre-interval bang. Antagonist found via the villain role (hidden villain),
  interval via the key segment.

**Known issues / next**
- Uncalibrated until ≥ 8 analysed films have real ratings (30 for component weights). Only one
  film is analysed. `amm rating candidates` lists well-voted Tamil films across rating bands.
- Genre expectations and the 0.5 provisional slope are judgements to revisit after calibration.

### P19b — AuraPredictor alignment from its source (2026-12-22, `fe678f8`)

The AuraPredictor repo became available (`/work/space/AuraPredictor/AuraPredictor`, `eab813d`).
Step 1 of P19 was redone against it, and everything that depended on guesses was fixed.

**Built / changed**
- `services/aura_history.py`: AuraPredictor's cast and crew history, ported exactly (decisions
  log). It covers filmography, prior films, last-3 hits and flops by revenue / budget, the ratio,
  `*_movie_count`, and name resolution to its spelling. Each person's last 3 films, with tiers, are
  in the feature's provenance.
- Schema **1.1.0** (143 movie features):
  - The AuraPredictor-named features now use its definitions.
  - `aura:` covers only names AuraPredictor really uses.
  - New: `*_aura_name`, `*_movie_count`, `supporting_actors_aura` / `_known`,
    `production_companies`, `track_record_as_of`.
  - FEATURES.md is regenerated.
- `services/aura_predictor.py` was rewritten to the real `/v1/predict/upcoming` contract:
  - required budget and runtime
  - `cbfcRating`, `productionCompany`, and `ratings` including ours
  - `predictions` with `notes` and `modelVersion`
  - `/healthz`
  - 503 means `unavailable`, and pydantic 422 errors become readable reasons
- **UI:**
  - Budget (USD) is required.
  - New Certificate and Production company fields.
  - Each name shows how it was matched.
  - The header says which ratings will be scored.
  - The result shows the predicted gross for our rating with its band, a per-rating table
    (gross, low, high), AuraPredictor's notes and its model version, plus a "has no trained model"
    state.
- Fixtures: `backend/tests/fixtures/aurapredictor/predict_upcoming.json` holds AuraPredictor's
  documented example request and response, its 422 and 503 bodies, its request field list, and
  the request it accepted for Satyavan Savitri.

**Verify**
- `make test`: backend 426 passed, 2 skipped; frontend 233 passed. `make lint` is clean.
- `uv run amm features export --movie 1` checks a film against the schema;
  `uv run amm features export --movie 1 --queue` runs the stage.

**Recorded (Satyavan Savitri, job #12, 2026-12-22)**
- Job #12 ran only `predictor_export`; the other 45 stages were skipped. No LLM calls.
- **Validation:** valid against schema 1.1.0, 138 of 143 features filled. The export also passes
  `jsonschema` with 0 errors (1 movie, 84 scene and 4 song records).
- **Lead Keerthy Suresh:** matched by TMDB id. 15 prior films in AuraPredictor's data; last 3
  before 2026-11-20 are Baby John (2024, flop), Kalki 2898-AD (2024, flop) and Maamannan (2023,
  hit), so 1 hit / 2 flops, ratio 0.5; career count 37. (Under the old verdict-based numbers it was
  11 films, 0/2, 0.0.)
- **Director Praveen S Vijaay:** not in AuraPredictor's data, so a debut there (0 films, no
  ratio).
- **Music director Sam C S:** exact match in `india_movies_data_collection.music_director`, career
  count 76. He has no `actors_data_collection` credits, so his AuraPredictor history is empty
  (0 films, no ratio), exactly as AuraPredictor computes it. The old 18 films / 0–3 came from
  another table.
- **Supporting cast:** 3 of 4 are in its data; Charukesh is not.
- **Request:** genre "Drama, Crime", runtime 132, language tamil, cbfcRating UA (estimate),
  productionCompany "Zee Studios, Drumsticks Productions", ratings [4, 5.2, 6, 8].
- **Contract check:** that request was sent through AuraPredictor's own app with the model stubbed,
  and every field reached its handler. A bad date returns "releaseDate: Value error, must be a date
  as YYYY-MM-DD".
- **Live server:** AuraPredictor is not running here, so the page shows "AuraPredictor is not
  running".
- **Cross-check:** the history port against AuraPredictor's `build_features.compute_feature_row`
  on all 2,884 scoreable films gives 5,690 person histories, 3,715 of them non-empty, and **0
  mismatches**.

**Live prediction (2026-12-22)**
- **AuraPredictor set-up** (its repo, nothing committed there):
  - `uv venv venv --python 3.11 && uv pip install --python venv/bin/python -r requirements.txt`.
    Its own tests: 184 passed.
  - `scripts/train_model.py` (read-only on the DB) took 8 s. Test-set median APE 47.3%, log-MAE
    0.657, n_test 573. Top importances: budget 11.5, primary_language 9.0, gdp 7.0, rating_10
    6.9, number_of_screens 6.8, release_event_type 4.0.
  - Training rewrote the tracked `aurapredictor/artifacts/feature_layout.json` (log_mae,
    model_version 2026-12-22). It is left uncommitted in that repo.
  - Serve with `AURA_DB_URL=… venv/bin/python scripts/serve_api.py`, taking `AURA_DB_URL` from
    our `.env`, so there is no `secrets.properties`. `/healthz` returns `modelLoaded: true`. The
    budget-risk model is not trained.
- **Satyavan Savitri:** sent from our app (`POST /api/movies/1/predictor/predict`), status ok in
  33 ms; stored, and shown on the Features tab.
  - The budget is **an assumption**: US$4.0M, the median of 81 Tamil films since 2023 in
    `india_movies_data_collection` (middle half US$1.8M–10.7M). The film is not in its data.
  - Predicted gross by assumed rating:

    | Rating | Gross | Band |
    |---|---|---|
    | 4 | US$1.34M | |
    | **5.2 (ours)** | **US$1.82M** | **US$0.94M–3.51M** |
    | 6 | US$2.24M | |
    | 8 | US$4.80M | |

  - AuraPredictor's notes: rating range assumed 1000; Praveen S Vijaay and Sam C S treated as
    debuts. Both agree with our `*_aura_name` / history features.

**Known issues**
- ~~No live prediction has been made~~. Done 2026-12-22, see "Live prediction" below.
- The certificate is our indicative band, not a CBFC certificate. The form labels it and lets you
  edit it.
- `/v1/budget-risk/upcoming` (max / safe budget, OPPORTUNITY / RISK) takes the same inputs and is
  not wired up yet. It is a small follow-up if wanted.

### P19 — AuraPredictor features + Compare (2026-12-21, `de8d122`)

**Built**
- **Feature schema** `taxonomy/predictor.{yaml,py}`, v1.0.0.
  - Levels: 133 movie features, 24 scene, 21 song.
  - Movie groups: content, music, star & crew, craft, audience model, social (post-release only).
  - Validation, a JSON Schema per level, the pre-release filter, and the Markdown generator.
  - `amm features doc [--check]` regenerates docs/FEATURES.md "Predictor features"; the test
    fails on drift.
- **Migration 0013**:
  - `predictor_features` gains `provenance`, `validation`, `prediction`, `stage_version`,
    `updated_at`
  - new `predictor_scene_features`, `predictor_song_features`, `predictor_feature_catalog`
  - the view `predictor_features_flat`
- **Services:**
  - `predictor_features` (gather plus the pure builders)
  - `predictor_export` (JSON / CSV / parquet, with schema-typed columns)
  - `aura_predictor` (input mapping, request, tolerant band parser, band choice by our rating,
    graceful failure)
  - `compare` (arc resampling, scorecard deltas, feature diff ranked by spread)
- **Stage** `predictor_export` (cpu, after `movie_scorecard` and `social_validation`). Files go
  in `<movie>/predictor/`: `features.json` and `{movie,scenes,songs}.{csv,parquet}`.
- **API** `api/predictor.py` (docs/API.md "Predictor"):
  - `GET /predictor/schema`, `GET /movies/{id}/features`
  - `GET|POST /movies/{id}/predictor[/predict]`, `GET /predictor/health`
  - `GET /compare`
- **CLI:** `amm features doc|export [--queue]`.
- **Settings:** `AURA_PREDICTOR_URL` overrides the base URL.
- **UI:**
  - **Features tab** `/movies/:id/features`:
    - schema check and coverage
    - downloads (JSON, CSV, parquet, scenes, songs; "pre-release only")
    - **Send to AuraPredictor**: derived inputs with their sources, editable; the user enters the
      release date and budget; a revenue band table with the band for our rating marked, the
      reason, and the request sent; a clear "not running" state
    - the feature table, by group, with search, definitions, units, pre/post badges and source
      stages
  - **Compare** `/compare?ids=…`:
    - picker for 2–4 analysed films, the first is the baseline
    - overlaid emotional arcs and engagement curves on a 0–100 % story axis (dash-coded, end
      labels, keyboard crosshair, table view)
    - scorecard deltas, saying better / worse
    - song score small multiples
    - a feature-difference table by group
  - New design tokens `--series-1…4` (DESIGN §3a).

**Key files**
- `backend/amm/taxonomy/predictor.{yaml,py}`, `services/{predictor_features,predictor_export,aura_predictor,compare}.py`,
  `stages/predictor_export.py`, `api/predictor.py`, `db/migrations/versions/0013_predictor_features.py`
- `frontend/src/features/{predictor,compare}/*`, `lib/api/predictor.ts`, `mocks/predictor.ts`,
  `design/series.ts`

**Verify**
- `make test`:
  - backend: 427 passed, 2 skipped. New: `test_predictor_units.py` (17: schema, last-3 formula,
    mapping, 4 response shapes, a mock transport for ok / HTTP error / down / no band, Compare
    helpers, FEATURES.md in sync) and `test_predictor_pipeline.py` (3: stage rows, files, flat
    view, JSON Schema validation with `jsonschema`, every export format, send ok / down /
    incomplete, Compare).
  - frontend: 233 passed (new `compare.test.tsx`, `features.test.tsx`).
- `make lint` is clean.
- `uv run amm features export --movie 1` checks a film against the schema;
  `uv run amm features export --movie 1 --queue` runs the stage.
- Open `/movies/1/features` and `/compare?ids=1,2`.

**Recorded on real data (Satyavan Savitri, job #11, 2026-12-21)**
- Job #11 ran only `predictor_export`; every other stage was skipped by fingerprint. No LLM calls.
- **Validation:** valid against schema 1.0.0. The real export also validates against the
  published JSON Schema (`jsonschema`, draft 2020-12): 1 movie, 84 scene and 4 song records, 0
  errors.
- **Coverage:** 128 of 133 movie features.
  - Full: content 54/54, music 13/13, craft 10/10, audience 19/19, social 13/13.
  - Star & crew 19/24. The 5 gaps are the director's box-office record: Praveen S Vijaay has no
    rows in `india_movies_data_collection`.
- **Flat view:** 133 rows (116 numeric, 12 text, 5 null).
- **Values:**
  - va_rating 5.2, "Mixed"
  - lead Keerthy Suresh: 11 prior lead films, last 3 = 0 hits / 2 flops, ratio 0.0
  - music director Sam C S: 18 films, 0 / 3, ratio 0.0
  - ensemble prior hit rate 0.73
  - social approval 71.6 (gap +19.6 over predicted), climax 87.4
- **AuraPredictor inputs:** genre "Drama, Crime", runtime 132, language "tamil", release
  2026-11-20 (TMDB). With the server down, the predict call returned `unavailable` ("not
  reachable at http://127.0.0.1:8082 (ConnectError)…"); the UI shows "AuraPredictor is not
  running".
- **axe (Playwright, real API):** no violations from P19 pages. The only finding is the shell's
  existing Jobs button (`label-content-name-mismatch`), not from P19.
- **Compare** was checked on the mock API with 4 films in both themes. This machine has only one
  analysed film, so a real comparison waits for a second analysis.

**Deviations / known issues**
- ~~The AuraPredictor repo was not available, so the `/v1/predict/upcoming` contract was
  unverified~~. Resolved in P19b (above): it now follows the real contract, checked against
  AuraPredictor's own app.
- ~~The budget unit is unknown~~. Resolved in P19b: it is US dollars.
- Credit OCR noise in music-director credits ("Skip Intro", "UP Next") is avoided by preferring
  the TMDB-linked credit; a film without one may still pick a noisy name. It is editable in the
  form.
- `scene_count` (84) includes end-credit scenes, while the scorecard's story stats use 83.

### P18 — Social validation (2026-12-21, `88d3ae7`)

**Built**
- Migration `0012_social_validation`:
  - `movies.social`
  - new `social_posts` (snapshots of linked posts)
  - `social_links` reworked (`post_id`, `target_key`, `evidence`, unique per post and target)
  - `validation_results` + `target_key` / `label`
  - new `model_versions`
- `taxonomy/social.{yaml,py}`: source mapping, match, transliteration folding, weights,
  multilingual lexicon, link thresholds, reception, comparison levels, tuner.
- Services:
  - `social_source` (read-only queries)
  - `social_text` (folding, fuzzy quotes, timestamps, clause sentiment)
  - `social_link` (matchers, dedupe, LLM disambiguation)
  - `social_segments`, `social_reception`, `social_compare`
  - `tuning` / `tuning_run`
- Stages `social_link` (io, after `movie_scorecard`) and `social_validation` (cpu).
- API `api/validation.py` (docs/API.md "Validation"); CLI `amm validate link|tune|report`.
- Validation page (`/validation?movie=`):
  - match card with candidates and Refresh
  - rank-correlation cards
  - predicted-vs-observed scatter per level (24 px focusable points, tooltip; click / Enter opens
    the Screening Room; misses ringed and labelled; table view)
  - misses with sample posts, linked posts per song, top scenes, characters, segments
  - across-films table and the model version history (propose / activate / roll back)
- docs/FEATURES.md: the AuraSocialMediaService mapping and every feature.

**Key files**
- `backend/amm/services/social_*.py`, `services/tuning*.py`, `stages/social.py`,
  `api/validation.py`, `llm/prompts/social_link.md`, `taxonomy/social.*`
- `frontend/src/features/validation/*`, `lib/api/validation.ts`, `mocks/validation.ts`

**Verify**
- `make test`:
  - backend: 406 passed, 2 skipped. With `ANTHROPIC_API_KEY` now in `.env`,
    `test_budget_blocks_the_run_and_can_be_raised` passes too; it failed while `auto` resolved
    to Ollama at $0. Tests use a fake key (`conftest.py`), so none reaches the API. New:
    `test_social_units.py` (11), `test_social_pipeline.py` (3, on a fixture source schema with
    a stand-in LLM) and `test_ollama_provider.py` (5).
  - frontend: 226 passed (new `features/validation/validation.test.tsx`).
- `make lint` is clean.
- `uv run amm validate link --movie <id>`, then `uv run amm validate report --movie <id>`; open
  `/validation?movie=<id>`.

**Recorded with the cast named (TMDB 1540824, jobs #9–#10, 2026-12-21)** (current)
- **Finding the film:**
  - The TMDB search on the file-name title "Satyavan Savitri Movie" found nothing.
  - `movies.tmdb_id` was set to 1540824, the id on the AuraSocialMediaService tracked release,
    which resolves to "Sathyavan Savithiri" (2026-11-20). The app only accepts a TMDB id at
    Analyze time, so it was set directly on this project's own row.
  - Then `amm rerun --movie 1 --stage tmdb_enrich --downstream`. Claude spend: $2.91.
- **Cast:** identity names 8 of 77 face clusters, 52% of character screen time.
  - Savithiri (Keerthy Suresh), 44.1 min
  - Markandeyan (Mysskin), 26.8 min
  - Bala Saravanan, 19.3 min
  - Deepak (Charukesh), 18.7 min
  - Credit OCR mixed streaming-player text into the music-director credit ("Skip Intro",
    "Watch Credits", "UP Next" beside "Sam C S").
- **Scorecard:** 5.2/10 "Mixed", 7 whistle moments (was 1).
- **Links:** 2,599 in all. Movie 2,183, aspect 194, segment 129, song 58, character 31,
  scene 4. The LLM decided 2 of 15 ambiguous posts, for $0.001.
- **Characters**, observed approval (predicted expressive intensity):
  - Savithiri (Keerthy Suresh): 91.3 (31.5), 14 links
  - Markandeyan (Mysskin): 84.8 (31.9), 9 links
  - Deepak (Charukesh): 80.2 (28.0), 5 links
- **Scenes:** S4, the B&W Savitri-Yama prologue, gets "Black & White Savithri Sequence" (the
  B&W cue rule below); S47, a courtroom scene, gets "courtroom scenes".
- **Songs:** unchanged. Song 2: 52 links, buzz 79.4 (predicted 58.5). Song 3: 6 links,
  approval 70.8 (predicted 56.8).
- **Rank correlation** (model `baseline`)

  | Level | n | Spearman | Kendall |
  |---|---|---|---|
  | segment approval | 5 | 0.90 | 0.80 |
  | character approval | 3 | 0.50 | 0.33 |
  | character buzz | 76 | 0.39 | 0.32 |

- **Film:** predicted 52.0 against approval 71.6 and README score 58.6. Your Whistle score is
  71%: 65% liked, 12% borderline, 23% disliked.
- **Segments, observed approval against predicted:**
  - climax 87.4 against 72.0
  - second half 87.1 against 55.1
  - interval 84.0 against 62.3
  - first half 75.0 against 53.4
  - BGM 66.3 against 50.2
- **Tuner:** both proposals were `no_gain`.

**Earlier: recorded on real data with Claude (Satyavan Savitri, job #7, 2026-12-21)**
- After `ANTHROPIC_API_KEY` was added, `amm rerun --movie 1 --stage refine_scenes --downstream`
  re-ran every LLM stage on Claude Sonnet 5.5. That included translate, which now uses Claude
  (it logged no LLM calls on the first run).
  - **Spend:** $4.01 of the $10 budget, no errors.
    - translate: 84 calls, $1.26
    - scene_understanding: 82 calls, $2.24
    - roles: $0.16
    - movie_synthesis: $0.19
    - refine_scenes: 7 calls, $0.09
    - song_lyrics: 4 calls, $0.07
  - **Analysis changes:**
    - 83 scenes (2 splits)
    - scorecard 5.0/10 "Mixed", arc "Man in a hole"
    - logline: "A young advocate who postpones her arranged marriage to practise law … defend
      her husband in a murder trial …"
- **Links:** 2,589 in all. Movie 2,183, aspect 208, segment 129, song 58, scene 11. The LLM had
  nothing ambiguous to decide.
- **Songs:** unchanged.
  - Song 2 "Sakkarai Penne": 52 links. Buzz 79.4 against predicted 56.2.
  - Song 3 "Koodinge": 6 links. Approval 70.8 against 55.3; buzz 20.6 against 51.1.
  - Songs 1 and 4: unlinked. Claude, like the local model, would not name the songs.
- **Top scenes:** Claude's scene locations make the matches precise.
  - S4, "forest stage setting for the Savitri-Yama play", the B&W prologue: the "Black & White
    Savithri Sequence" (cosine 0.403).
  - "Courtroom scenes":
    - S26 (courthouse entrance, inside song 2): 4 links, approval 76.3 against predicted 34.7
      (the biggest scene miss)
    - S46 (courtroom): 3 links
    - S58 (rain, then courtroom): 2 links
  - S78, a flashback montage: 1 B&W link.
- **Rank correlation** (`validation_results`, model `baseline`)
  - scene buzz against memorability: n = 82, Spearman **−0.166**, Kendall **−0.135**. Only 5
    scenes have posts, so this is mostly ties.
  - segment approval against segment score: n = 5, Spearman **0.80**, Kendall **0.60** (was 0.30
    / 0.20 with Ollama)
- **Film:** approval 71.6, README score 58.6, against a predicted 50.0.
- **Segments, observed approval against predicted:**
  - climax 87.4 against 67.2
  - second half 87.1 against 51.4
  - interval 84.0 against 59.9
  - first half 75.0 against 49.0
  - BGM 66.3 against 50.8
- **Tuner:** both proposals were `no_gain`.
  - scene_emotion: leave-one-out mean rho −0.059 → −0.066
  - audience_stimulus: 0.131 → 0.139, below the gain needed
  - Nothing was activated.

**Earlier run on Ollama only (jobs #3–#6, before the key was set)**
- Analysis: job #1 (standard, `ta`) failed at `scene_understanding`. Ollama's default 4,096-token
  context could not hold an image prompt plus the 16,000-token output budget, so the server
  answered HTTP 400, which was reported as "unreachable". Fixed in the provider (`num_ctx` sized
  per request, cap `ollama_max_ctx`; HTTP refusals carry Ollama's reason). Re-run as job #3:
  every remaining stage done (80 scenes via `gemma4:e2b`, 4 songs, scorecard 4.9/10 "Uneven").
- Match: `tracked_releases` 95 "Sathyavan Savithiri" / `managed_entities` 9000033 by folded
  title, confidence 1.0.
- Corpus: 2,206 posts, all history rows (**no text**), 702 analyser labels; 26 videos; 26
  `film_audience_feedback` aspect summaries.
- Links (job #6): 2,586 in all. Movie 2,183, aspect 208, segment 129, song 58, scene 8. The LLM
  had nothing ambiguous to decide (0 calls, $0).
- **Linked posts per song**
  - **Song 2 "Sakkarai Penne"** (37:51–40:59): 52 links. That is its lyric video, matched
    because the lyrics contain "Sakkarai Penne" (score 96), plus 51 video comments at
    confidence 0.83. Observed buzz 79.4 against predicted virality 57.0. Approval is not
    reported, because fewer than 3 of the posts carry a sentiment label.
  - **Song 3 "Koodinge"** (1:02:43–1:04:11): 6 links, the lyric video and 5 comments. The
    lyrics open with கூடிங்கே "kūṭiṅkē". This only matched after the voicing fold (decisions
    log). Approval 70.8 against predicted 58.0; buzz 20.6 against predicted 53.6.
  - **Songs 1 and 4** are unlinked. The local LLM could not name any song (title confidence
    0.1–0.2), and the titles of the other song videos (Rippipee, Maayavi, Rise of Savithiri,
    Sakkarai Pilla) do not occur in the partial lyrics (31–66% coverage).
- **Top scenes** (from the aspect summaries, scored with the multilingual MiniLM embedder)
  - **S74**, courtroom climax (2:07:37): 4 links. Approval 76.6 against predicted 32.3, the
    film's biggest scene miss. Buzz 53.3 against 52.9.
  - **S14**, courtroom (16:31): 3 links. Buzz 46.7 against 51.6.
  - **S1**, the black-and-white opening: 1 link, "Black & White Savithri Sequence"
    (cosine 0.393, z 2.8).
- **Rank correlation** (`validation_results`, model version `baseline`)
  - scene buzz against memorability: n = 80, Spearman **0.215**, Kendall **0.178**
  - segment approval against segment score: n = 5, Spearman **0.30**, Kendall **0.20**
  - Song, character and movie levels have fewer than 3 targets with posts, so no correlation
    is reported for them.
- **Film:** approval 71.6 and README score 58.6 (`validation_results`), against a
  predicted rating of 49.0 (4.9/10).
- **Segments, observed approval against predicted:**
  - climax 87.4 against 47.6
  - second half 87.1 against 53.9
  - interval 84.0 against 20.7
  - first half 75.0 against 51.0
  - BGM 66.3 against 46.4

  Viewers liked the film more than the virtual audience predicted.
- **Tuner** (`amm validate tune`): both proposals were `no_gain`, so nothing was activated.
  - scene_emotion: leave-one-out mean rho 0.102 → 0.071
  - audience_stimulus: −0.040 → −0.036
  - One film's sparse links are not enough to move the weights.

**Deviations / known issues**
- History rows carry no text, so on this film the post-text matchers (lyric quotes, dialogue,
  names, timestamps) have nothing to read. They are tested on fixture rows. Real links come from
  song videos, their comments and the aspect summaries.
- Song titles depend on credits or the LLM. With no credits, even Claude declines to name this
  film's songs (title confidence 0.05–0.1; the film is newer than its knowledge), so songs link
  only through lyric-video titles. A possible follow-up is to offer song_lyrics the release's
  song-video titles as candidates.
- The MiniLM embedder must be in the Hugging Face cache (`backend: auto` never downloads it);
  without it, TF-IDF linked no scene on this film.
- Movie-level correlation needs ≥ 3 analysed films with social data; this machine has one.
- No TMDB token: characters may be unnamed, so name links fall back to feedback subjects.
- The scatter opens the Screening Room on click / Enter, not on hover (decisions log).

### P17 — Movie Report, Scenes Explorer, Cast & Crew (2026-12-20, `3c8cd6e`)

**Built**
- Stage `movie_scorecard` (cpu, v1, depends on `scene_scores`, `song_scores`). It computes every
  PLAN §5.6 movie metric from the audience curve, the scenes, faces, songs, dialogue, audio events
  and the story synthesis:
  - arc and six-shape fit, annotated peaks
  - variety, first-act grip, sagging middle, second-half drop, interval hook, climax payoff
  - lead share, hero–villain balance, whistle and elevation counts, song placement map
  - craft averages, indicative certification, repeat value
  - the 0–10 rating with verdict and rationale, what worked / what didn't, segment rubric cards
  - per-character emotional range and presence
  
  It writes the `movie_scorecard` row (`overall_rating`, so the Library ring shows it) and
  `scorecard/scorecard.json`.
- API: `GET /report`, `/scenes/table` and `/people` (docs/API.md "Movie Report").
- Movie Report page (`/movies/:id/report`):
  - editorial hero (backdrop, poster, rating ring out of 10, verdict, logline)
  - verdict breakdown, arc chart (engagement + fortune small multiple, numbered peaks, crosshair, a
    table view), act structure, metric tiles
  - screening notes, segment rubric cards, songs placement lane, cast & crew with track records
  - craft and certification, comparables, Export PDF
  
  Every number links to its moment (`/screening?t=`).
- Scenes Explorer (`/movies/:id/scenes`):
  - virtualized table or grid
  - filters in the URL: type, emotion family / nuance (audience or on screen), character,
    song / fight / comedy, score range on any score, text
  - sorting, a mini player preview on hover / focus / select, and Open in the Screening Room
- Cast & Crew: a People section above the P09 cluster review. It shows role, screen and dialogue
  time, emotional-range chips, a clickable presence strip and the track record.

**Key files**
- `backend/amm/taxonomy/scorecard.{yaml,py}`, `services/movie_scorecard.py` (pure),
  `stages/movie_scorecard.py`, `services/comparables.py`, `api/report.py`
- `frontend/src/features/report/*` (`report-page`, `arc-chart`, `report-ui`, `report-utils`,
  `print.ts`), `features/scenes/*`, `features/credits/people-section.tsx`, `lib/api/report.ts`,
  `mocks/report.ts`
- `DataTable` gained `onRowActive` / `selectedKey`; `ScoreRing` gained `max`.

**Verify**
- `make test`: backend 389 passed (new `test_scorecard_units.py`, `test_report_api.py`);
  frontend 223 passed (new `features/report/report.test.tsx`). `make lint` is clean.
- `uv run amm run <id> --stages movie_scorecard`, then open `/movies/5/report`, `/movies/5/scenes`
  and `/movies/5/cast`.
- Export PDF opens the print dialog in the light theme. App chrome, tabs and controls are hidden.

**Recorded metrics (real films)**
- Maamannan (5): **5.3 Mixed**.
  - Arc: rags to riches, r 0.63, 6 peaks.
  - First act 51.8 (steady), no sag, second half +2.1 (rises), interval hook 44.4.
  - Climax 80.1 (peak 88, whistle 0.62), variety 54.6, repeat 57.
  - Indicative UA 13+ (violence 56).
  - Hero–villain balance 1.14 (villain-heavy), heroine 7%. Whistles 5, elevation 14.
  - Craft: performance 95, sound 39.
  - Verdict: "the climax is its strength (80); the songs are the weak spot (36)".
- NOTA (6): **3.7 Weak**, tragedy (r 0.48), a 10.7 min sag, second-half drop 4.6.
- Comparables for Maamannan: NOTA, 34% similar (flop, 0.42× budget).
- Sintel, Tears of Steel, Songmix (1–4) have no audience curve, so they are unrated.
- The stage runs in 0.3–1.6 s.

**Deviations / known issues**
- The rating weights and verdict bands are heuristics; calibrate in P18 against social reception.
- The drag penalty is softened because P14 over-flags emotional scenes as drag.
- Certification is a risk signal only: there is no gore or nudity detector.
- The preview player loads the full proxy (range requests). It could not be seen playing in
  automation because Chrome defers media in background tabs. It loads normally in a visible tab.
- `flag` serializes as JSON in the URL (`?flag=["song"]`), the router default.

### P16 — Screening Room v2 (2026-12-20, `8ce7fc4`)

**Built.**
- **Presets** (toolbar radio group, keys 1–5): Watch (video, emotion ribbon, subtitles, HUD),
  Analyze (every panel and track), Audio (audio, emotion, moments and transcript panels plus the
  audio tracks and mixer), Songs (song and lyrics panels, song tracks), Faces (face boxes, HUD,
  on-screen and transcript panels, presence). Each preset remembers its own layout, and "Reset
  this layout" is in the ⋯ menu. The rail width and timeline height animate between presets.
- **Live HUD** (H): emotion ring, family and number, nuance, and the speaking person. It hides
  after 3.5 s of no change, and pointer movement over the video wakes it.
- **Moments feed** panel: reaction peaks, attention drops, punch, funny, quotable and threat
  lines, BGM drops, scene-type entries and song starts. It has filter chips, a virtualised list
  that follows playback, jump with a 2 s pre-roll, and the ; and ' keys.
- **Feedback mode** (R): a rating card at the top of the rail (intensity 1–5, a family from the
  12, nuance, note), then a "Model vs you" table with an agreement summary, and an annotations
  sheet with a type filter, CSV/JSON export, jump and delete.
- **Song panel** (current song: sub-score rings, structure bar with playhead, next song).
- **Deep links**: `?t=`, `?scene=`, `?song=` and `?preset=`, a Share menu (this moment, scene,
  song, or moment in this layout) and ⇧L to copy. The `?` overlay lists the Screening shortcuts
  first.
- **Backend**: `GET /moments`, `GET·POST·DELETE /ratings` and `GET /annotations?format=json|csv`
  (docs/API.md "Screening Room").

**Key files.**
- Backend: `amm/taxonomy/screening.yaml` + `screening.py`, `amm/services/moments.py`,
  `amm/api/screening.py`, `tests/test_screening_api.py`.
- Frontend (`features/screening-room/`): `presets.ts`, `room-toolbar.tsx`, `hud.tsx`,
  `emotion-ribbon.tsx`, `moments-panel.tsx`, `feedback.tsx`, `deep-links.ts`, `screening-page.tsx`
  (restructured), `rail.tsx` (preset-aware `dockOf`, store v2), `shortcuts.ts` (groups).
- Elsewhere in the frontend: `features/songs/song-panel.tsx`, `lib/api/screening.ts`,
  `mocks/screening.ts`, `components/shell/shortcuts-dialog.tsx`.
- Tests: `p16.test.ts` (unit) and `e2e/screening-v2.spec.ts` (functional, visual, axe, fps).

**Verify.**
- `make test`: backend 370, frontend 214.
- `make lint`.
- `cd frontend && npx playwright test`: 29 passed, plus 8 opt-in design-capture skips. The
  screening-v2 spec covers presets and remembered layouts, the HUD, moments, feedback, deep links
  and share, the help overlay, visual snapshots for every preset (1440×900, plus Analyze at 1280),
  axe on every preset in dark and light, and the fps check.
- Update snapshots with `npx playwright test e2e/screening-v2.spec.ts --grep visual
  --update-snapshots`. Baselines are darwin-only.
- Live: `/movies/5/screening?t=2400&preset=watch`, then press 2, R and 5.

**Deviations.**
- Moments are computed in the backend, not the browser. BGM drops are capped per hour (see the
  decisions log).
- Two pre-existing bugs fixed along the way:
  - The lyrics panel and the moments list used `scrollIntoView`, which scrolled the whole rail.
    They now scroll only their own list.
  - Face boxes didn't draw while paused (now `OverlayDef.subscribe`).
- `SpeakerChip` lost its `aria-label` (WCAG 2.5.3).
- The subtitle-sync e2e now waits on its MutationObserver flag instead of a locator poll. Each
  locator retry runs Playwright's accessibility code over the ~28k-node room and blocks the page
  for 300–650 ms, which delayed the very cue it was timing (it measured 360 ms; the app's real
  figure is 15–64 ms).

**Known issues.**
- The demo film is 2.6 h, not 3 h. The 3 h case is covered by the existing timeline-lab perf test.
- The transcript panel renders every line: about 25k DOM nodes on the demo film. It predates P16
  and is a candidate for virtualisation in P28.
- In headless Chrome, the first play after a seek stalls for about 350 ms on main and about
  650 ms here while the demo video starts up.
- Visual baselines are per platform (darwin).

**Metrics.**
- fps, measured on Analyze with all 27 track rows, every panel and the HUD, at 1920×1080 during
  playback (best of three windows):
  - Alone: 60.0 fps, p95 16.7 ms, 0 frames over 20 ms, 0 of 119 video frames dropped.
  - During the full parallel suite: 59.5 fps, p95 16.7 ms.
- Moments on real films (after the BGM cap):

  | Film | Reactions | Lines | BGM drops | Scenes | Songs | Total |
  |---|---|---|---|---|---|---|
  | Maamannan | 9 | 24 | 18 | 32 | 1 | 84 |
  | NOTA | 7 | 0 (no P13 line impact) | 20 | 0 (no P13 scene types) | 2 | 29 |

- On Maamannan, Watch, Analyze, Faces and feedback mode rendered with no page errors. The HUD
  read "Anger 56 · Frustration · S11" in the 40:00 fight. Face boxes now draw while paused.
- DOM: moments feed 3,791 → 301 nodes after virtualisation.

### P15 Songs module (2026-12-19)

**Built.** Five stages after `scene_scores`: `songs_detect` (cpu) → `song_audio` (gpu-heavy) →
`song_lyrics` (io, LLM) → `song_video` (gpu-heavy) → `song_scores` (cpu). Migration 0011 (songs:
idx, presentation, confidence, sources, placement, data). API `amm/api/songs.py` (docs/API.md
"Songs"). UI: Songs page (`features/songs/songs-page.tsx`: card per song, 4 sub-score rings +
overall + virality, play → Screening Room `?t=`, structure bar with hook ticks, music radar,
lyrics with romanization + English, criteria table), karaoke Lyrics panel
(`features/songs/lyrics-panel.tsx`), Songs timeline lane (`tracks/songs.ts`). Screening route
gained `?t=` (seek once ready).

**Key files.** `services/songs_detect.py` (evidence → seeds → merge across instrumental breaks and
same-song dialogue interruptions → scene/music-change bounded extent → vocal check),
`services/song_audio.py` (beat-sync SSM structure, hook with per-row z threshold, pYIN melodic
memorability, Krumhansl key fallback), `ml/essentia_music.py` (isolated child; 14 sha-pinned models
in `~/.cache/amm/models/essentia`), `services/song_lyrics.py` + `llm/prompts/song_lyrics.md`,
`services/song_video.py` (chance-corrected beat-cut alignment, Gini-Simpson locations, scale),
`services/song_scores.py` + `taxonomy/songs.yaml` (criteria, weights, placement, virality, fix texts).

**Verify.** `make test` (unit `tests/test_songs_units.py`, DB pipeline `tests/test_songs_pipeline.py`
on a synthetic film with recorded LLM fixtures `tests/fixtures/llm/p15/`; re-record with
`AMM_LLM_RECORD=1`), `make lint`, then `/movies/<id>/songs`.

**Acceptance: boundaries** (ground truth labelled by hand from mel spectrograms, stem levels and
frame strips, independently of the detector; a whole-film vocals-stem scan for missed songs):

| Film | Song | Label | Detected | Δ start / end |
|---|---|---|---|---|
| NOTA | "Shot Number One" | 53.7–248.3 | 54.0–248.2 | +0.3 / −0.1 ✅ |
| NOTA | "Raja Raja Kula" | 2936.5–3161.2 | 2935.5–3161.0 | −1.0 / −0.2 ✅ |
| Songmix | aria (constructed) | 60.0–120.0 | 60.0–120.0 | 0 / 0 ✅ |
| Maamannan | background vocal over a fight cue | 524.8–584.5 (alt. 609) | 523.0–596.9 | −1.8 / +12.4 ❌ |

All songs found (NOTA 2/2, Songmix 1/1, Maamannan 1/1), no false positives after the vocal check
(4 instrumental-score false positives removed). NOTA song 1's start is a judgment call: the 0:25–0:53
party music under dialogue is a different texture (labelled not part of the song). The Maamannan
end is ill-defined: the vocal sits inside one continuous score cue.

**Acceptance: scores.** No verified chartbuster in the local media. NOTA's lead single "Shot
Number One" overall 69.7 (audio 87.6, virality 71.3) and "Raja Raja Kula" 70.3 vs Maamannan's
4-line background vocal 35.5 (lyrics 2.1, virality 33.9) and the Songmix test aria 40.1. The
synthetic pipeline test asserts a hooky song beats a flat one by ≥ 15 overall with a higher
speed-breaker risk for the one engagement falls under; the unit test separates strong / weak
feature sets by ≥ 30 on every sub-score. LLM cost: NOTA $0.040, Maamannan $0.009, Songmix $0.009.

**Known issues.** Live playback / karaoke not watched in a browser this session (the automation
tab is background-hidden, so Chrome never loads media; pre-existing, also without `?t=`); covered
by tests. Titles: no song in the test films got a confident title (NOTA's credits name only "Power
Play"). Scores are heuristic until P18 calibration.


<!-- Each prompt appends a block like this:
### P0X — <name> (YYYY-MM-DD)
- Built: …
- Key files: …
- How to run / verify: …
- Deviations from plan: …
- Known issues / TODO carried forward: …
- Metrics recorded (runtime, accuracy spot-checks, cost): …
-->

### P14 — Virtual Audience + scores + rubrics (2026-12-19, `1571ab5`)

- **Built:**
  - Taxonomy: `taxonomy/audience.yaml` (reaction models, induced-emotion fusion, pacing norms,
    score weights, drag / skippable / novelty settings) + `taxonomy/audience.py` (Pydantic,
    validated against the feature and signal vocabularies); 13 rubrics in
    `taxonomy/rubrics/*.yaml` (hero intro/build-up, villain intro/build-up, interval block,
    climax, fight, song, comedy, emotional, romance, twist, opening).
  - Stage `audience_model` (v1): per-second engagement 0–100 with attention attack/release,
    fatigue build/recover, interval reset, attention-drop risk + drop windows, 7 reaction
    probabilities with markers, induced-emotion mix. Writes `audience/steps.parquet`, series
    `audience.engagement|reactions|induced`, `audience/reactions.json`, `scenes.engagement`,
    `scenes.audience_emotion`.
  - Stage `scene_scores` (v1): emotion score, 6 craft scores + overall, rubric score(s) with
    per-criterion value/target/score, memorability, drag flag, skippable probability, novelty;
    each `{value, inputs, rationale}` in `scenes.scores`.
  - Benchmark library: migration `0010_benchmarks`, `services/benchmarks.py`, CLI
    `amm benchmark add|remove|list`. Maamannan (5) = hit, NOTA (6) = flop.
  - API (`api/scores.py`): `/movies/{id}/audience`, `/scenes/{idx}/scores`,
    `/scores/feedback` (GET/POST/DELETE), `/benchmarks`; segment kind `reaction`; scene
    segments carry `engagement` / `audience` / `scores` briefs.
  - UI: Engagement track (curve + reaction emoji icons + shaded drop windows, hover names each
    with probability and cause); Current Scene card: animated ScoreRing (emotion), quick stats,
    drag badge, "Why this score" breakdown (rationale, inputs, rubric criteria table) and
    👍 Agree / ✏️ Correct / Undo per score.
- **Key files:** `backend/amm/services/{audience_model,scene_signals,scene_scores,benchmarks}.py`,
  `backend/amm/stages/{audience_model,scene_scores}.py`, `backend/amm/api/scores.py`,
  `frontend/src/features/audience/`, `frontend/src/features/timeline/tracks/audience.ts`,
  `frontend/src/lib/api/audience.ts`, `frontend/src/mocks/audience.ts`.
- **How to verify:** `make test` (`tests/test_audience_units.py`, `tests/test_audience_pipeline.py`,
  `src/features/audience/audience.test.tsx`); run `audience_model` then `scene_scores` on a movie
  with P13 done; open the Screening Room, seek into a scene, expand Current Scene → "Why this score".
- **Deviations:** see the 2026-12-19 P14 decisions (no LLM calls, heuristic rubric targets,
  half film-relative stimulus, centred-embedding novelty, label mapping).
- **Known issues / TODO:**
  - Emotional scenes reach local peaks above the film median (scene 28 max 76) but their scene
    *means* stay low (scene 17 mean 31), so some are flagged as drag; quiet emotion is
    under-rewarded by the arousal-heavy stimulus.
  - No laugh / applause / cringe / boredom markers on Maamannan (a serious drama); thresholds
    are untested on a comedy.
  - Rubric targets are heuristic until P18/P27 learn them from benchmarks; the library has 2 films.
  - The rubric label in the quick-stats grid truncates for long names (full name on hover).
  - Browser check on Maamannan (follow-up): the Engagement track shows the curve, 14 reaction
    icons and 3 drop windows. Fixed then: hover used a ±3 s radius (under 1 px at full-film zoom),
    so icons could not be hovered; it is now pixel-based, and the drop shading was made stronger.
- **Metrics (Maamannan, movie 5):**
  - Runtime: `audience_model` ~0.5 s, `scene_scores` ~0.9 s; LLM cost $0.
  - Engagement: mean 54.3, first 20 min 51.7, p10–p90 ≈ 37–75; 3 drop windows (15:32–16:46
    scene 13 family visit, mean 33; 32:09–32:36 end of scene 17; 93:40–94:02 scene 42).
  - Peaks: fight 22 (39:51, mean 70, max 86), fight 49 (116:03, mean 74, max 86), pre-climax
    50/51 (max up to 88), hero build-up 52, climax 53. Lows: emotional breakdown 17 (31),
    family sentiment 13 (33), transition 21 (35), exposition 9 (37). Acceptance (dips on drag,
    peaks at mass moments) met; emotional moments only partly.
  - Markers: whistle 6 (86:28 p0.78 hero theme + BGM drop in hero build-up scene 40, …,
    121:23), tears 7 (28:35, 31:15, 52:57, 64:04–65:33), gasp 1 (55:27).
  - Scores: 54 scenes, mean emotion 41.6; drag 13, 15, 17, 23, 27, 37, 38, 42; novelty basis
    library (95 NOTA scenes). Scene 40 (hero build-up): emotion 55.6, rubric 78.9 (coverage
    1.0), memorability 66.8, skippable 7.1, novelty 67.3, craft 60.4.
  - NOTA (movie 6, no P13): degrades gracefully, missing features reported, 92 scenes, 10 drag.

### P13 — LLM scene understanding (2026-12-19, `e45aa17`)

- **Built:**
  - `backend/amm/llm`: provider layer on the Anthropic SDK (Claude) with an Ollama fallback
    (`provider: auto` = Claude when a key is set) and a `fixture` provider for tests.
    Structured outputs validated by Pydantic, retries, a 60 s sliding-window rate limiter
    (40 rpm / 400k input tokens), the on-disk content-hash response cache, every call in
    `llm_calls` (tokens, cache read/write, images, cost, latency, stage), prompt caching of
    the system prompt + taxonomy, streaming above 16k max tokens, refusal / max_tokens
    handling. Per-movie budget + offline dry-run estimate (`llm/budget.py`). Versioned prompts
    in `llm/prompts/*.md` (front matter + `=== system ===` / `=== user ===`); the purpose
    logged is `<name>-v<version>`.
  - Stages (all versioned, idempotent, cached):
    - `refine_scenes` (Sonnet): candidates = weak/short auto boundaries (merge?) and the best
      unchosen boundaries in long scenes (split?), batched 6 per call with lines, signals and a
      frame either side. Applied ≥ 0.75, logged in `scenes/refinements.json` and the job log.
    - `scene_understanding` (Sonnet): per scene 4–8 letterbox-cropped keyframes (512 px), the
      named transcript (original | English, numbered lines), sound shares and events, BGM cues,
      songs, characters on screen with lead flags, the fused emotion and visual signals, plus
      the story so far. Returns types (+confidence, why), genre mix, location / time, summary,
      narrative function, expressed vs induced emotion, tonality, dialogue impact per notable
      line, setup/payoff links and open threads. Writes `scenes.scene_types` (source `llm`),
      `genre_mix`, `summary`, `location`, `time_of_day`, `llm_analysis`, `utterances.impact`.
    - `roles` (Opus): hero / heroine / villains / comic & supporting roles, BGM theme → role +
      character, key segments (hero intro, build-ups, heroine / villain intro, interval block,
      pre-climax, climax, songs). Writes `characters.story_role/story`,
      `bgm_cues.theme_role/associated_character_id`, key-segment scene types (source `roles`),
      `movies.story`.
    - `movie_synthesis` (Opus): logline, plot summary, acts, themes, genre, tone, target
      audience, what worked / what didn't (each with scene numbers and why).
  - Migration 0009 (`llm_calls.stage/images/cache_write_tokens`, `movies.llm_budget_usd/story`,
    `characters.story_role/story`). Taxonomy `story.yaml` (+ loader).
  - API (docs/API.md "LLM & story"): `GET /movies/{id}/llm/estimate`, `PUT …/llm/budget`,
    `POST …/llm/run`, `GET …/story`, `GET /llm/costs`. Scene segments carry `data.llm`,
    `data.genre_mix` and type labels/groups; utterances and transcript lines carry `impact`.
  - UI: Current Scene card (type badges with why, genre mix bar, summary, narrative function,
    on-screen vs audience emotion, links that seek), impact chips on transcript lines,
    **Scene types** and **Key segments** timeline tracks, the "LLM understanding" dry-run
    dialog with the budget (Analysis page; "Understand scenes…" in the Current Scene card),
    the cost dashboard in Settings.
- **Key files:** `backend/amm/llm/{provider,budget,schema,prompts}.py`, `llm/prompts/*.md`,
  `llm/models.yaml`; `amm/services/{story_evidence,story_models,scene_understanding,
  scene_refine,story_roles,movie_synthesis,llm_costs}.py`; `amm/stages/{_llm,refine_scenes,
  story}.py`; `amm/api/llm.py`; `taxonomy/story.{yaml,py}`; migration `0009_llm_story.py`;
  `frontend/src/features/story/*`, `src/features/timeline/tracks/story.ts`,
  `src/lib/api/story.ts`, `src/mocks/story.ts`.
- **How to verify:**
  - `make test` (`tests/test_story_pipeline.py`: the four stages end to end on a synthetic
    six-scene film replaying 8 recorded Claude answers, a second full pass all cache hits, the
    API, the budget 402/409 gates; `src/features/story/story.test.tsx`), `make lint`.
  - On a film: Analysis page → "LLM understanding" → check the estimate → Run (needs a worker).
    Or `amm rerun --movie <id> --stage refine_scenes --downstream`.
  - Screenshots: `docs/screenshots/p13/`.
- **Deviations:** `refine_scenes` runs before scene understanding (see decisions). The estimate
  is offline. "Story so far" is the list of earlier scene summaries, not an LLM summary.
- **Known issues / TODO:**
  - LLM answers vary between cold runs: refine applied 2 splits, then 1 merge + 1 split, then
    nothing (the 7:30 split scored 0.70 without on-screen names) — the cache makes each film
    stable once run, but the threshold (0.75) may deserve calibration against human edits.
  - Hero intro and villain intro share Maamannan's scene 11 (4:02–8:07: the greyhound race
    and Veera's gym intro are one auto scene).
  - The title character Maamannan (Vadivelu, P09 lead #1) is cast as `family`, Athiveeran as
    hero. Defensible (the marketing hero), but a "protagonist" role may be wanted later.
  - Video playback in the Screening Room showed a spinner in the browser check (not P13).
  - NOTA not run (dry run: $1.80 for 95 scenes).
- **Recorded (Maamannan, movie 5, 2 h 8 min, 55 scenes):**
  - **Acceptance timecodes** (final run, roles v2):
    - Hero intro: scene 11, **4:03–8:08** (Veera coaching in the training hall; P12's hero
      intro at 6:10 is inside). Heroine intro scene 14 (11:20–14:35).
    - Interval block: scenes 34–38, **67:34–78:55**, ending at the break (P12: interval hero
      moment 78:30–78:54; the next scene opens "after the siege night").
    - Pre-climax 101:40–116:04; climax scenes 50–54, **116:04–127:23** (contains the 118:16
      night fight and the 119:18 cut-rate peak).
  - Roles: hero Athiveeran 'Veera' (0.75), heroine Leela (0.85), villain Ratnavel (0.92),
    secondary villain Shanmugavel.
  - Synthesis logline: a long-submissive Dalit MLA and his estranged son are pushed to defy
    the caste-proud party strongman; primary genre drama (social message, thriller, action).
  - **Cost of a full film (cold): $1.73** — refine $0.09 (7 calls), scene understanding $1.36
    (56 calls, 296 frames, 357k input tokens of which 321k cache reads, 60k output),
    roles $0.12, synthesis $0.16. Avg latency 8.5 s per scene; ~10 min wall time.
    A second cold run cost $1.71; a re-run with nothing changed costs $0.00.
  - P13 development spend on Maamannan: $5.05 (three full runs + a smoke call); the movie's
    total LLM spend incl. P07 translation: $6.63 of its $10 budget.

### P12 follow-up — NOTA, native-frame-rate slow motion, hero needs a person (2026-12-19, `16357de`)

- **Why:** P12 run on NOTA (movie 6, 2 h 24 min, 2,785 shots) to check its hero intro. It
  showed two weaknesses that Maamannan had hidden:
  - SigLIP's slow-motion prompt fires on splashing water, and real-time dancing passed the
    6 fps flow cue. At 1/6 s spacing Farneback underestimates fast limbs.
  - "Hero shot" needed no person: a low-angle slow shot of a gate counted.
- **Built:**
  - **Native-frame-rate check** (`cinematography`): each shot that would be slow-mo ON is
    re-read for 1.5 s mid-shot at the proxy's own rate (24/25 fps, 256 px, consecutive
    frames). `ml/visual.native_motion` gives the median 90th-percentile subject speed (the
    fast parts) and its jitter.
    - The slow-mo score is multiplied by 0.2…1: speed ramp 0.25→0.45 widths/s, jitter ramp
      0.3→0.5 (`profiles.yaml` `slow_motion.native_*`).
    - The reading and the multiplier are stored in `slow_motion.native` and the rationale.
    - Cost: 8 s (Maamannan, 50 candidates), 13 s (NOTA, 83).
  - **Hero shots need someone on screen:** a detected face or SigLIP counting people (`hero.person`).
  - **Who is in a hero shot:** `GET /visual/summary` hero shots carry `on_screen` (named
    characters from P09 face tracks, by overlap) and `lead_on_screen` (P09 lead rank 1). They
    are read at request time, so face edits apply at once. "Hero shot" remains camera
    treatment, not identity.
  - `flow_stats` gains `resid_p90`. Tests: native check and person gate units,
    `tests/test_visual_api.py`.
- **Calibration set** (8 fps strips, `docs/screenshots/p12/`): slow motion = NOTA 3:54 (shot
  24, Varun drinking, droplets drifting) and Maamannan 78:41 (1240); real time = NOTA 0:51
  (6, water-slide body cam), 2:01 (9), 3:50 (21, dancing), 119:20 (2362, a punch) and
  Maamannan 118:21/23 (2000/2001), 8:12/8:16 (123/125).

  | shot | p90 widths/s | jitter | verdict |
  |---|---|---|---|
  | NOTA 24 | 0.16 | 0.09 | slow ✅ kept |
  | Maam. 1240 | 0.14 | 0.05 | slow ✅ kept |
  | NOTA 6 | 0.60 | 0.26 | real ✅ vetoed |
  | NOTA 21 | 0.16 | 0.58 | real ✅ vetoed |
  | NOTA 2362 | 0.81 | 0.13 | real ✅ vetoed |
  | Maam. 2000 | 0.35 | 0.35 | real ✅ vetoed |
  | NOTA 9 | 0.11 | 0.07 | real ❌ still ON (wide shot, small figures: no frame measure separates it) |

- **Results after the fixes:**

  | | slow-mo before → after | hero before → after |
  |---|---|---|
  | Maamannan | 50 → 36 | 12 → 9 |
  | NOTA | 83 → 47 | 5 → 1 |

  - A random sample of 10 remaining slow-mo shots (5 per film), checked at 8 fps: Maamannan
    4/5 genuinely over-cranked (B&W flashback dust and water; a kicked man flying is real
    time). NOTA ~2–3/5: the underwater laugh and the slow hair-toss are; the dark strobe-lit
    club dances (song 49:01–52:41) are unclear or real time. **Overall about 6–7 of 10.**
- **NOTA hero intro (0:50–7:30):** Varun (P09 lead #1, identified at 2:18) is introduced at a
  night pool-party song (0:50–4:05), followed by a police chase (4:10–5:10) and "from tomorrow
  you are Tamil Nadu's CM" (6:54). It is a party-boy introduction, not a low-angle "mass"
  entrance, and no intro shot is a hero shot now. Before the fix, shot 6 (0:51, a water-slide
  body cam) was a false hero shot.
  - The intro's one genuine slow-motion shot is caught: **3:54, Varun drinking with droplets
    drifting** (slow-mo 0.56 ON, native 0.16 widths/s).
  - Of the 10 intro shots P12 originally marked slow-mo, 2:01 (9) remains a false positive.
  - NOTA's only hero shot is the climax 119:20 (2362, low angle × hero pose 0.77). It is the
    villain's henchman (`lead_on_screen: false`, no named face).
  - The gate (74:11) and the red-lit frame (45:33) are gone (`person: false`).
- **Other NOTA metrics:**
  - Letterbox rows 0.122–0.878.
  - Run times: tags ~15 s; decode + flow 168 s (51,734 frames); LAION 316 s; pose 207 s for
    690 s of spans (13.3/s).
  - Top ON tags: On the phone 192, Dance 145, Riot / mob 20, Political rally 18.
  - Pose: songs 1:01–4:08 (energy 0.29, sync 0.85, 8 people) and 49:01–52:41; most intense
    fights 62:44 (the bomb blast, 0.50) and 35:12–36:49 (the riot).
  - emotion_fusion with visual mood: joy 18%, anger 16%, fear 12%, sadness 12%, disgust 11%.
- **Maamannan after the fixes:**
  - Hero shots: 90, 183, 334, 366, 370, 452, 459, 1235, 1240.
  - 452 is now a hero shot by hero pose, not slow-mo.
  - The interval block 78:30–78:54 (1235, 1240 slow-mo ON) remains the frame-verified hero
    slow-mo low-angle moment.
  - P09 ranks Maamannan (title character) as lead #1 and Athiveeran #3. So Athiveeran's hero
    shots report `on_screen: ["Athiveeran 'Veera'", …]` with `lead_on_screen: false`.
- **Known issues:**
  - Wide shots with small figures (NOTA 2:01) and dark, strobe-lit dancing still pass the slow
    motion check.
  - The native check needs ≥ 4 frames inside the shot (1.5 s window), so shots under ~0.25 s
    keep their unchecked score.
  - `lead_on_screen` follows P09's screen-time rank, which picks the title character in
    Maamannan.
  - "On the phone" (192) is NOTA's top tag; not checked.

### P12 — Visual & cinematography (2026-12-19)

- **Built:**
  - Stages:
    - `visual_tags` (CPU, about 15 s per film): SigLIP 2 zero-shot over the P05 keyframe
      embeddings, using the versioned tag bank `taxonomy/visual_tags.yaml` (1.1.0, 12 groups).
      Per shot it records the single-group answers with shares and the ON multi tags. It also
      writes duration-weighted scene votes and fills `Scene.location` / `time_of_day`.
    - `cinematography` (gpu-heavy, resumable): letterbox crop, then a decode at 6 fps (256 px)
      with Farneback flow and per-frame colour (a keyed cache). Per-shot labels:
      - scale (face size, else SigLIP), angle, and camera motion
        (static / pan / tilt / zoom / handheld / drone / tracking);
      - motion energy, lighting key, palette, warmth, saturation and contrast;
      - thirds / centre / symmetry composition, sharpness and noise;
      - the LAION aesthetic score, slow motion and hero shot;
      - the visual mood vector.

      Per scene it adds cut rate, grading consistency, scale and camera mix, and mood.
    - `pose_energy`: RTMO-s on song regions and fight spans. Songs get choreography energy and
      dancer sync; fights get intensity (energy, strikes, proximity of the two main figures,
      action sounds).
  - Visual mood → `emotion_fusion` v2 (the P11 `@visual_mood` hook now has the
    `cinematography` provider).
  - Migration 0008 (`shots.cinematography`, `scenes.visual`).
  - API (docs/API.md "Visual & cinematography"): `GET /visual/summary` and
    `GET /visual/shots/{idx}`. Shot and scene segments carry `data.visual`.
  - Series: `visual.color` (barcode), `visual.motion`, `visual.cut_rate`, `visual.aesthetic`,
    `visual.pose`.
  - UI:
    - tracks: **Barcode** (new `barcode` track type, one column per bucket in its mean colour;
      hover gives hex + warm/cool), **Cut rate**, **Motion**, **Aesthetic**, **Pose**;
    - a **Debug panel** section for the current shot: scale / angle / camera / lighting /
      motion / aesthetic / slow-mo / hero ★ / colour / location / time / people / mood, the ON
      tags, palette swatches with their hex, and each decision's rationale.
- **Key files:**
  - `backend/amm/taxonomy/visual_tags.{yaml,py}`;
  - `amm/ml/{visual,aesthetic,pose}.py` and `ml/clip.py` (`TextTower`);
  - `amm/services/{visual_tags,cinematography,pose_energy}.py`;
  - `amm/stages/{visual_tags,cinematography,pose_energy}.py`;
  - `amm/api/visual.py`, `db/migrations/versions/0008_visual.py`;
  - `frontend/src/features/timeline/tracks/visual.ts`, `src/features/visual/shot-debug.tsx`;
  - `src/lib/api/visual.ts`, `src/mocks/visual.ts`.
- **How to verify:**
  - Tests: `make test` (`tests/test_visual_units.py`: tag bank, scoring, flow on a synthetic
    pan / tilt / zoom, colour, composition, every label rule, pose maths, the mood hook;
    `tests/test_visual_pipeline.py`: the three stages end to end on `cuts.mp4` plus the API,
    series, segments and the cached re-run; `src/features/visual/visual.test.tsx`: tracks,
    barcode drawing and hover, mocks, Debug section).
  - On a film: `amm rerun --movie <id> --stage visual_tags --downstream`, then in the
    Screening Room look at the Barcode track and add the Debug panel ("Add panel").
  - Screenshots: `docs/screenshots/p12/`.
- **Recorded (Maamannan, 2 h 8 min, 2,219 shots, letterboxed 2.39:1 → rows 0.139–0.861):**
  - Speed: tags 15 s; decode + flow 148 s (46,004 frames); LAION 254 s (4,438 keyframes, MPS);
    a re-run after a threshold change takes seconds (flow parts and scores cached); RTMO 200 s
    for 593 s of song/fight (11.9 samples/s).
  - Most frequent ON tags: Fight 61, Dance 54, Gun 23, On the phone 22, Blood 17, Political
    rally 13, Driving 13, Hero pose 13.
  - Mixes:
    - Scale: CU 556 · MCU 524 · MS 416 · WS 261 · FS 214 · ECU 174 · EWS 74.
    - Camera: static 1,358 · tracking 359 · handheld 165 · tilt 120 · pan 100 · zoom in/out
      65/47.
    - Lighting: mid 1,933 · low key 189 · high key 97.
    - Aesthetic: p10/50/90 4.04 / 4.51 / 4.90.
  - Cut rate: mean 17.4/min, peak 50.6/min at 119:18 (the climax fight).
  - **Barcode:** checked in the UI against the filmstrip. It shows the dark opening, the warm
    interiors, the grey black-and-white flashback around 20–35 min, and the daylight
    assembly/rally stretches.
  - **Hero / slow-mo / low angle (acceptance):**
    - 12 hero shots and 50 slow-motion shots (2.3%), checked by contact sheet. **Superseded
      by the P12 follow-up below** (9 hero, 36 slow-mo after the native-frame-rate check).
    - The tagged hero moment is the interval block, **78:30–78:54**: the hero rises with a
      sword through smoke. Shot 1235 (hero 0.50, hero pose) and shot 1240 (78:41: low angle
      1.00, slow-mo 0.53 and ON, hero 0.53 ★, mood Heroic, camera tilt). 8 fps frames confirm
      over-cranked footage (one step takes ~1 s): `maamannan-1240-frames-8fps.jpg`.
    - Also tagged: the climax at 118:21–118:23 (2000/2001, both slow-mo + hero), the B&W
      flashback (452 at 33:34, hero 0.95, slow-mo; 366, 417), and the raised fist at 21:29
      (334). **Correction (follow-up):** checked frame by frame, 2000/2001 are real time (a
      full stick swing within 1/8 s), so they are not slow motion; 452 is a normal running
      stride. The contact sheet alone was not enough to judge speed.
    - The hero's **introduction** (Athiveeran entering the training hall, 6:10–8:40): the
      ground-level / low-angle framings are found (90, 97, 123–125 low angle). Shot 90 is a
      hero shot (low 0.81 × hero pose 0.62). The intro is **not** slow motion; its 8 fps
      frames show real-time steps, so no slow-mo tag there is correct.
  - Pose: 1 song (8:47–9:41; energy 0.24, sync 0.92 with 2 dancers) and 49 fight spans
    (intensity p10/50/90 0.17 / 0.27 / 0.39). The top fights are 106:20–106:54 and the climax
    118:16–118:50.
  - emotion_fusion v2: scenes now take the `cinematography` visual mood. Film mix after
    P12: fear 21%, anger 17%, sadness 14%, joy 11%, tension 10% (not compared with the pre-P12
    run).
- **Deviations:** Farneback only (no RAFT); RTMO instead of RTMPose/MediaPipe; tags reuse the
  P05 embeddings rather than a new image pass; the decode and aesthetic results are keyed
  caches. All are in the decisions log.
- **Known issues / TODO:**
  - SigLIP location and mood are weak (location answers only when its share ≥ 0.3). P13's LLM
    should refine location.
  - Single-tag answers are film-relative (prior correction), so they rank well within a film
    but are less comparable across films.
  - Pose sync is high for anyone standing (≈ 0.9 baseline); fight `sync` is recorded but
    meaningless.
  - Pose reads songs only where P06 found `song_regions`. Maamannan has just one (74 s of
    singing detected), so its other songs get no choreography reading until P06/P15 song
    detection improves.
  - Flow speeds read about 20% low on synthetic pans (Farneback at 256 px). Thresholds are set
    from the measured values.
  - Calibrated on one film (Maamannan). NOTA / ToS / Sintel have not been re-run with P12.
  - In this session the Screening Room's video element showed only its loading spinner
    against the dev server. The timeline, tracks and panels worked. Not investigated, since
    P12 does not touch the player.

### P11 — Emotion engine (2026-12-18)

- **Built:**
  - Stages (after `characters`):
    - `facial_emotion` (gpu-heavy, resumable in 10 min parts): HSEmotion enet_b2_8 classes +
      enet_b0_8_va_mtl valence/arousal on P09 face crops. Quality-gated: small, blurred,
      profile, doubtful and rate-limited faces are skipped and counted.
    - `speech_emotion`: emotion2vec+ large per dialogue line on the dialogue stem, plus
      parselmouth prosody with per-speaker arousal.
    - `text_emotion`: GoEmotions on the English line and the original.
    - `emotion_fusion` (CPU, < 5 s per film): the mapping layer + fusion into steps, lines and
      scenes, the `emotion.expressed` / `emotion.affect` series and `emotion/summary.json`.
  - Mapping tables and calibration: `backend/amm/taxonomy/emotion_mapping.yaml` (validated
    against `emotions.yaml`).
  - API (docs/API.md "Expressed emotion"): `GET /emotion?from&to` (columnar steps with
    per-source share / family / intensity), `GET /emotion/summary`. Transcript lines,
    `/faces/boxes` samples and scene segments carry their emotion.
  - UI:
    - **Emotion panel**:
      - an animated SVG radar of the 11 expressed families (axes are buttons, arrow keys move
        between them, reduced motion jumps);
      - the picked family's nuance bars with %;
      - the source breakdown (face / voice / words / music / sound events: share + their own
        family);
      - a valence × arousal dot;
      - Now ⇄ Scene scope, with the scene's peak (click to seek).
    - **Emotion** stream track (stacked families in EMOTION_STACK_ORDER; height = non-neutral
      share) and a **Valence** line track (−1…1, zero line).
    - Emotion chips on transcript lines and under faces in the F overlay (text label, not only
      colour; hidden when weak or mostly neutral).
- **Key files:**
  - `backend/amm/ml/emotion.py`;
  - `amm/stages/{facial_emotion,speech_emotion,text_emotion,emotion_fusion}.py`;
  - `amm/services/{emotion_math,emotion_fusion,face_emotion}.py`;
  - `amm/taxonomy/{emotion_mapping.yaml,emotion_map.py}`;
  - `amm/api/emotion.py` (+ `transcript.py`, `faces.py`, `services/segments.py`);
  - `frontend/src/features/emotion/{emotion-panel,radar,emotion-store}.tsx?`;
  - `src/features/timeline/tracks/emotion.ts`;
  - `src/lib/api/emotion.ts`;
  - `src/mocks/emotion.ts`.
- **How to verify:**
  - `make test`:
    - backend 306: `test_emotion_units.py` 29 covers mapping coverage and validation,
      calibration, nuance rules, fusion shares, the face and voice baselines,
      language-aware voice, gate and steps / lines / scenes; `test_emotion_api.py` 3;
    - Vitest 177: `emotion.test.tsx` 8;
    - Playwright 14: the new emotion e2e drives the panel, keyboard, scope, tracks and chips.
  - `make lint`.
  - Real media: `amm rerun --movie N --stage facial_emotion --downstream` + `amm worker`
    (re-fuse only: `--stage emotion_fusion`), then the Screening Room (Emotion panel, F,
    transcript).
  - Screenshots: `docs/screenshots/p11/`.
- **Recorded metrics:**
  - **Speed (CPU):**
    - faces 28–42/s: ToS 630 of 2,049 detections read in 23 s; Maamannan 14,219 of 94,998 in
      342 s; NOTA 22,859 of 118,483 in 569 s. Most skips are small or blurred faces, then
      profile faces and the 2 Hz track rate.
    - voice 8–10 lines/s: Maamannan 1,482 lines in 156 s, NOTA 2,236 in 275 s.
    - text: 1,500–2,300 lines in 18–31 s.
    - fusion: 2–5 s.
  - **Calibration** (the top-class probability, p50 / p95, after the corrections):
    - face 0.29–0.35 / 0.56–0.61, so the ramp is 0.22 → 0.65;
    - voice 0.57–0.77 / 1.0, so 0.45 → 0.98 with γ 1.5;
    - text 0.13–0.26 / 0.50–0.84, so 0.25 → 0.85.
  - **Coverage:**

    | Film | Steps with evidence | Lines with the speaker's face |
    |---|---|---|
    | ToS | 90% | 28 of 61 |
    | Maamannan | 94% | 778 of 1,515 |
    | NOTA | 98% | 1,498 of 2,281 |

  - **Film mix** (intensity-weighted):
    - ToS: fear 37%, tension 17%, anger 12%. Music is 44% of the evidence (long score-only
      action passages).
    - Maamannan: fear 21%, anger 17%, sadness 14%, joy 11%.
    - NOTA: joy 18%, anger 16%, fear 12%, sadness 12% (joy was 27% before the voice fixes).
  - **Acceptance spot-check** (10 scenes, judged from the dialogue and knowledge of the films):

    | Scene | Expect | Reads (scene scope) | Main sources | OK |
    |---|---|---|---|---|
    | ToS 7:00–8:30, robot battle (fight) | anger / fear | anger · rage 45 | voice, words → anger; face fear; events tension | ✅ |
    | ToS 11:50–12:14, last scene, Celia's memory (tearful) | sadness | sadness · grief 31 | face sadness 97% | ✅ |
    | ToS 0:00–0:56, break-up on the bridge (argument) | anger / sadness | joy · delight 67 (joy 25%, anger 21%) | voice "happy" 1.0 on 2 lines | ❌ |
    | Maamannan 31:18–32:30, "Why are you crying now?" (tearful) | sadness | sadness · melancholy 39 | face, voice sadness | ✅ |
    | Maamannan 59:24–61:54, "Look at your father!" (confrontation) | anger | anger · rage 50 | voice anger | ✅ |
    | Maamannan 71:12–72:42, "Thank you. Mwah, mwah." (affection, light) | joy | joy · delight 51 | words, voice joy | ✅ |
    | NOTA 26:30–31:24, "dummy CM" banter (comedy) | joy / amusement | joy · amusement 45 | words, voice joy | ✅ |
    | NOTA 62:48–63:06, "a bomb blast happened on the way" (shock) | fear | fear · dread 41 | voice fear; events tension | ✅ |
    | NOTA 63:06–66:42, hospital after the blast (tearful) | sadness / fear | sadness · melancholy 47 | words sadness | ✅ |
    | NOTA 37:54–43:54, riot, "a schoolman has died" | anger / sadness | joy · delight 54 (joy 14%, anger 14%) | Tamil voice "happy" on lines | ❌ |

    **8 of 10 right.** Both misses are emotion2vec hearing "happy" in a heated or grieving
    line. The language weighting brought the NOTA scene from joy to a tie, and the line-level
    readings show the conflict ("You have ruined everything": voice happy 0.99, words anger).
    Further confirmed (not in the 10): NOTA 55:12 "Damn it… go inside!" reads anger, 111:00
    "Please help me… he started threatening me" reads sadness · despair 74; Maamannan 83:24
    song reads sadness. Not judged: ToS 10:00–11:50 reads joy · relief, but on one line
    ("Thank you") and the score. The face mix on ToS was
    35% anger before the baseline; Thom now reads Fear · Anxiety in the battle.
- **Deviations:**
  - The VA head is a second HSEmotion model (enet_b0_8_va_mtl).
  - Text uses an English + a multilingual GoEmotions model, weighted by language.
  - Sound events are a 5th fused source.
  - Voice and faces are baseline-corrected per speaker/character.
  - Voice counts 0.4× outside English/Chinese.
  - The visual mood is a hook until P12.
- **Known issues / TODO:**
  - emotion2vec on Indian-language speech is the weakest source (peaky and erratic). A
    speech-emotion model trained on Indian languages, or prosody-only arousal for those lines,
    would help.
  - Scene-level joy vs anger ties come down to one or two loud voice lines.
  - The stream track is near full height in dialogue-dense stretches, because fused steps carry
    little neutral. An intensity-scaled variant may read better; P14 (audience emotion) will
    tell.
  - `/api/health` reports `disk: false` (29 GB free of 460 GB, 94% used); that predates P11.

### P10 — Who is speaking (2026-12-18)

- **Built:**
  - Stage `active_speaker`: Light-ASD on every face track that overlaps speech, decoded in
    25 fps grey windows; P(speaking) per track per frame in `speaker/asd.parquet` (+ per-track
    summary `asd.json`); heuristic fallback (mouth motion × speech presence).
  - Stage `speaker_identity`: voice embeddings per line, Hungarian cluster → character
    assignment with confidence and rationale, second clusters by voice, off-screen voices by
    voice similarity to confidently named speakers, unresolved clusters marked (off screen /
    voice differs / not seen). Lines updated (`person_id`, `character`, `data.speaker_id` with
    evidence); `speaker/speakers.json` with clusters, candidates and per-person metrics
    (dialogue time, lines, words, wpm, longest monologue).
  - `characters` v3: dialogue time and the dialogue term of the lead score come from
    `speaker_identity` (`dialogue_source`), plus `dialogue` metrics per character.
  - API (docs/API.md "Who said what"): `GET /speakers`, `GET|POST|DELETE /speakers/edits`;
    transcript `who=` filter, speaker fields per line and `people`; `/faces/boxes` adds
    `speaking`; characters add `key`, `dialogue`.
  - UI: transcript lines grouped Zoom-style under avatar + character + actor (rank colours,
    "?" when unsure, rationale on hover); **click a speaker → reassign** (all lines of the voice
    cluster or just this line; a character, a new name, or nobody; toast with undo); "Who said
    what" person filter; On Screen "speaking" badge + pulse, "Speaking off screen" row, per
    person dialogue stat; overlay box pulse + wave mark; Speakers lanes named by person (leads
    first, unnamed voices last, rank colours); Cast page dialogue stat.
- **Key files:** `backend/amm/ml/active_speaker.py`, `amm/stages/{active_speaker,speaker_identity}.py`,
  `amm/services/{active_speaker,speaker_identity,speaker_derive}.py`, `amm/api/speakers.py`
  (+ `transcript.py`, `faces.py`); `frontend/src/features/screening-room/panels/{speaker-reassign,transcript-panel}.tsx`,
  `src/features/faces/{face-store,face-overlay,onscreen-panel}.ts(x)`,
  `src/features/timeline/tracks/speech.ts`, `src/lib/api/speakers.ts`, `src/mocks/faces.ts`.
- **How to verify:** `make test`: backend 274 (`test_speaker_units.py` 12: segment/window
  planning, crops, heuristic, MFCC, Light-ASD weights + output shape when cached, Hungarian +
  line fix, second cluster by voice / off screen, edits, metrics, characters from speakers;
  `test_speakers_api.py` 3: who said what, reassign propagates to the cluster and survives a
  re-derive, 409 before the stage), Vitest 169 (`speakers.test.tsx`: runs, titles, lane
  colours, mock API, face-store speaking incl. the overlap rule, on-screen speaking/off screen,
  reassign cluster + line), Playwright 13. `make lint`. Real media:
  `amm rerun --movie N --stage active_speaker --downstream` + `amm worker`, then the Screening
  Room (transcript, On Screen, F) and Cast & Crew. Screenshots: `docs/screenshots/p10/`.
- **Recorded metrics:**
  - **Speed:** Light-ASD on MPS ≈ 250 face-frames/s. Tears of Steel 3,607 frames in 23 s;
    Maamannan 4,462 segments / 138.5 face-min / 207,282 frames in 834 s (55 min of speaking
    faces); NOTA 7,891 segments / 219 face-min / 328,577 frames in 1,373 s (78.7 min of
    speaking faces). Voice embeddings (WeSpeaker) 7 s / 31 s; identity + re-derive < 2 s.
  - **Coverage:** ToS 4/6 voice clusters named, 88% of dialogue time named. Maamannan 11/25
    clusters, 71% of dialogue time named (87% before the anchor fix, which removed a wrong
    8.7 min voice match). NOTA (144 min) 18/32 clusters, 92% (all visual):
    Varun (Vijay Deverakonda) 15.7 min / 495 lines, Mahendran (Sathyaraj) 14.4 / 389, Robert Tony
    (Gopi Kannadasan) 7.8 / 202, Vinothan Subramani (Nassar) 4.7 / 144. Leads after P10: Varun
    (hero), Mahendran, Vinothan; Maamannan and ToS leads unchanged.
  - **Acceptance spot-check** (every dialogue line of 3 scenes judged from the frames, burned-in
    subtitles and knowledge of the film):
    | Scene | Lines | Right | Wrong | Unresolved |
    |---|---|---|---|---|
    | ToS 23–63 s (Thom / Celia on the bridge, lab) | 10 | 9 | 1 | 0 |
    | ToS 298–392 s (bridge flashback, robot Celia) | 16 | 12 | 1 | 3 |
    | Maamannan 699–771 s (Leela vs the landlord) | 37 | 26 | 1 | 10 |
    | **Total** | **63** | **47 (75%)** | **3 (5%)** | **13 (21%)** |
    **94% of the lines that get a name are right.** The 3 errors are short interjections in
    mixed voice clusters ("Whatever, Tom!", "I know." with Thom's mouth covered, "Wait!").
    The unresolved Maamannan lines are all in S1, a cluster that mixes the landlord and the man in
    the red shirt; the face-level override still names 8 of its lines correctly.
- **Deviations:** the heuristic fallback uses box-relative mouth/eye regions, not landmarks
  (none stored); the speaking pulse uses the attributed line to suppress reacting faces.
- **Known issues / TODO:**
  - Diarization without pyannote (no `HF_TOKEN`) mixes voices; the biggest Maamannan cluster
    is two people. Split-a-cluster by face evidence (re-cluster lines by who is seen speaking)
    would name most of the unresolved lines; for now "Just this line" fixes them by hand.
  - WeSpeaker cosines between different speakers are high on Maamannan (up to 0.6 vs
    0.27–0.37 on ToS), so voice-only matches are kept strict; voice-over narration by a lead is
    only named when that lead's voice is confidently anchored.
  - Light-ASD's crops need ≥ 40 px faces; wide shots and backs of heads stay unscored.
  - The transcript list does not scroll to the current line while paused after a seek (P07
    behaviour: follow on play).
  - Orchestrator (P03, pre-existing): a **forced** stage clears its checkpoint whenever it
    starts, also when its job resumes after a Ctrl-C re-queue, so `amm rerun` of
    `active_speaker` restarts its parts after an interruption. Unforced runs resume. Fix: clear
    only on the first attempt within a job.

### P09 follow-up — Screen-time audit + NOTA (2026-12-16)

- **Question:** the Maamannan leads' screen times (24.0 / 22.8 / 19.5 min) looked low.
- **Audit (Maamannan):** only 25% of detected faces were attributed to a person; 61% sat in
  unclustered tracks with mean face quality 0.09 (assigned: 0.33). By duration-weighted sample
  those are mostly crowds, uncredited supporting actors and blur, *not* the leads. Frames with no
  detected face (20%, 25.5 min) are landscapes, dogs, objects and backs: true negatives. Filling
  gaps between sightings within a shot changed < 1%. The real gap was low-quality lead tracks that
  never clustered → **track recovery** (decisions log) and a second measure, **in-shot time**.
- **Built:** `face_identity.recover_tracks` (+ `recover_sim`, `recover_margin` in
  `profiles.yaml`, `identity` v3); `CharacterRow.shot_s` / API `shot_time_s` (`characters` v2);
  Cast & Crew strip and On Screen panel show both times. Tests in `test_faces_units.py`.
- **Recorded metrics (face visible / in shot, minutes):**

  | Film | #1 | #2 | #3 | heroine |
  |---|---|---|---|---|
  | **Maamannan** (128 min) | Vadivelu 27.9 / 35.8 (hero) | Fahadh Faasil 26.4 / 34.0 | Udhayanidhi Stalin 23.2 / 33.2 | Keerthy Suresh 8.9 / 13.3 |
  | **NOTA** (144 min) | Vijay Deverakonda 41.1 / 53.1 (hero) | Sathyaraj 16.8 / 21.7 | Nassar 16.4 / 20.9 | Mehreen Pirzada 3.0 / 4.1 |

  Before recovery Maamannan was 22.8 / 24.0 / 19.5 / 7.0. "In scenes" (scenes average 2.5 min)
  would be 90–100 min per Maamannan lead, too coarse to call screen time.
- **NOTA first full run:** ASR 2224 dialogue + 72 lyric lines at 1.7× realtime (62 min; Tamil
  0.97), 32 speakers (wespeaker; pyannote needs `HF_TOKEN`), 99 scenes, Claude translation of
  2197 lines in 8 min; faces 118,483 in 34,490 samples (89% with a face) at 38.7 fps; 18,805
  tracks; 551 clusters (173 ≥ 10 s), 346 re-merges, 15 must-not-link splits; references for
  15/15 cast; 19 clusters matched (52% of character screen time), 237 characters. Contact sheet:
  top clusters pure; Vijay Deverakonda, Sathyaraj, Nassar, M. S. Bhaskar, Mehreen Pirzada,
  Karunakaran, Yashika Anand, Sanchana Natarajan correct. Leads: Vijay Deverakonda (hero),
  Sathyaraj (lead), Mehreen Pirzada (heroine, 3 min: a small role in the film).
- **Known issues:** "Robert Tony (Gopi Kannadasan)" on NOTA (confidence 0.88) groups a police
  officer who doesn't clearly match the TMDB photo; verify in the review UI. "Unknown #3" on NOTA
  is faces under the "Thamizh Padam" channel watermark. Crowded political films leave long tails
  of Unknowns (237 characters on NOTA).

### P09 — Faces, identity and leads (2026-12-16)

- **Built:**
  - Stages `faces` → `face_tracks` → `face_clusters` → `identity` → `characters` (decisions log).
    Outputs in `faces/`: `detections.parquet` + `embeddings.npy`, `tracks.parquet/.npz` +
    `thumbs/`, `clusters.json`, `references.npz`, `identity.json`, `characters.json`, plans for
    re-derivation; series `faces.detected`, `faces.people` (people / characters / leads per frame);
    `face_tracks` and `characters` rows.
  - API (docs/API.md "Faces & characters"): `GET /characters`, `GET /faces/boxes`,
    `GET /faces/clusters[/{id}]`, `GET|POST|DELETE /faces/edits`.
  - UI: **face-box overlay** (F) with interpolated boxes, name pills and lead marker, in rank
    colours; **On Screen** panel (faces at the playhead, thumbs, names, lead badges, face count,
    click to jump); **Presence** lanes (top 10 characters, leads first); **Cast & Crew → Faces &
    characters**: ranked character strip, cluster review with sample faces, candidates and
    rationale, merge (multi-select), split (pick faces → new group or another person), rename,
    "Who is this?" assign (cast, nobody, or a new name), "Not a person", corrections list with
    undo.
- **Key files:** `backend/amm/ml/faces.py`, `amm/stages/{faces,face_tracks,face_clusters,identity,characters}.py`,
  `amm/services/{face_tracking,face_clustering,face_identity,characters,faces_derive}.py`,
  `amm/api/faces.py`, migration `0007_faces.py`; `frontend/src/features/faces/`
  (`face-store.ts`, `face-overlay.ts`, `onscreen-panel.tsx`, `cluster-review.tsx`),
  `src/features/timeline/tracks/presence.ts`, `src/design/characters.ts`, `src/lib/api/faces.ts`,
  `src/mocks/faces.ts`.
- **How to verify:** `make test`: backend 258, Vitest 160, Playwright 13 (+8 opt-in) (`test_faces_units.py` 20: pose/quality, crops, tracker through
  a crossing and a cut, clustering with must-not-link and a variant re-merge, low-quality
  clusters, identity matching/unknowns, edits replay with renumbered clusters, mention naming,
  spans, leads, series; `test_faces_api.py`: synthetic face files → identity → characters → API,
  merge/rename/assign surviving a renumbering re-cluster, undo, 409 before the stages run).
  Vitest: interpolation, store, on-screen-now, presence lanes, Cast page review. Playwright: the
  overlay boxes follow the (mock) faces during playback within 0.004 of the frame and F turns
  them off. `make lint`. Real media: `amm rerun --movie N --stage faces --downstream`,
  `amm worker`, then the Screening Room (press F) and Cast & Crew. Screenshots:
  `docs/screenshots/p09/`.
- **Recorded metrics (acceptance spot-check):**
  - **Maamannan** (2 h 8 min): 94,998 faces in 30,670 samples at 4 fps (80% of samples have a
    face), **40 fps on CoreML (≈13 min end to end)**; 13,160 tracks (median 0.8 s); 219 clusters
    (81 with ≥ 10 s), 184 re-merges, 7 must-not-link splits; references for 16/17 cast; 15
    clusters matched, 67% of character screen time named. **Screen time: Ratnavel (Fahadh
    Faasil) 24.0 min, Maamannan (Vadivelu) 22.8, Athiveeran 'Veera' (Udhayanidhi Stalin) 19.5,
    Leela (Keerthy Suresh) 7.0, Shanmugavel (Sunil) 5.0, Sindhanai Rajan (Lal) 3.5.** That
    matches the film: the four principals in that order, with Fahadh's antagonist on screen
    most. **Leads:** Maamannan (hero, title role, billed 1st), Ratnavel (lead → the villain),
    Leela (heroine). Veera ranks #3 but the third lead slot goes to the heroine by design. Contact
    sheet: the top 4 clusters are pure. Lal's cluster has a few Fahadh faces (confidence 0.85,
    fixable by split). A junk cluster (dog, sign, logo; 143 s) is now a low-quality extra.
  - **Tears of Steel** (12 min): 2,049 faces, 47 fps; 151 tracks; 10 clusters; 5/8 matched (all
    correct by contact sheet), 72% of character screen time. Old Thom 1.5 min, Kapitän 1.4, Thom
    0.8, Celia 0.6, Barly 0.4; Unknown #1–#3 are actors without TMDB photos. Leads: Kapitän
    (hero), Thom, Old Thom. Celia gets no "heroine" because her TMDB gender is unset.
  - Identity references: 7 s (ToS) / 35 s (Maamannan) the first time, about 3 s from the cache.
- **Deviations:** InsightFace (research-only licence) rather than a weight-free fallback;
  dialogue time in the lead score uses a provisional speaker map until P10; box series in
  parquet rather than per-track `bbox_series_path`.
- **Known issues / TODO:**
  - Heroine needs TMDB gender 1; unknown gender (ToS Celia) leaves the slot to `lead`. P13
    should assign story roles from the plot.
  - Long tail of small "Unknown #n" clusters on crowded films (109 characters on Maamannan,
    most < 1 min): extras and crowd faces. Merging or discarding is a review task.
  - A cluster can absorb a few faces of a co-star (Lal + Fahadh) when they never share a frame.
    Split in the review UI fixes it.
  - NOTA (movie 6) was not run: its speech chain (translate, diarization) has not run yet, and
    `identity` depends on it (~55 min).
  - The best thumbnail is the highest-quality face in a track, which can be a partial face (the
    Kapitän's thumbnail shows the prop brain).

### P08 — Credits OCR + TMDB (2026-12-16)

- **Built:**
  - `credits_ocr`: samples the P05 opening/end-credit and title-card regions (plus short dark
    text-heavy inline spans) at 2 fps, dedupes unchanged frames, stitches crawls, reads with
    Apple Vision, drops logos and masked text, saves one JPEG per card → `credits/ocr.json`.
  - `credits_parse`: rules parser (+ optional LLM via the provider interface) → role, name,
    character, song, evidence; OCR variants merged → `credits/parsed.json`.
  - `tmdb_enrich`: finds the film (given id or scored search), fetches credits, keywords,
    genres, images; matches people (fuzzy + phonetic + transliteration); merges with
    confidence, rationale, conflicts; caches poster/backdrop/profile images; pulls track
    records from AuraPredictor (read-only); stores `people` + `credits` (keeping human
    decisions) → `credits/credits.json`.
  - API: `GET/POST /api/movies/{id}/credits`, `PATCH …/credits/{id}`,
    `GET /api/images/tmdb/{size}/{file}`; Library `poster_url` (docs/API.md).
  - UI: **Cast & Crew** page (`/movies/:id/cast`): role groups, photos, OCR/TMDB/Manual badges,
    status and confidence, conflict notes, "Why" popover with the credit frame and track
    record, filter, show-unverified toggle, inline confirm/reject/edit (keys C/X/E on a focused
    card), add credit. Library cards show TMDB posters.
- **Key files:** `backend/amm/stages/{credits_ocr,credits_parse,tmdb_enrich}.py`,
  `amm/services/{credits_ocr,credits_parse,credits_merge,names,tmdb,track_record}.py`,
  `amm/ml/ocr.py`, `amm/taxonomy/credits.{yaml,py}`, `amm/api/credits.py`, migration
  `0006_credits.py`; `frontend/src/features/credits/cast-page.tsx`, `src/lib/api/credits.ts`,
  `src/mocks/credits.ts`.
- **How to verify:**
  - `make test`: backend 236 (`test_credits_units.py`: names, labels, parser, Vision reader on
    rendered frames, logos, offline TMDB client, search scoring, the Maamannan merge on recorded
    TMDB data; `test_credits_pipeline.py`: the real runner on `cuts.mp4` with a recorded TMDB id,
    then the API, edits and a re-run that keeps them. Vision tests skip off macOS). Vitest 154,
    Playwright 12. `make lint`.
  - Real media: `amm rerun --movie N --stage credits_ocr --downstream`, `amm worker`, then open
    Cast & Crew. Screenshots: `docs/screenshots/p08/`.
- **Recorded metrics (acceptance spot-check against TMDB):**
  - **Maamannan** (2023, ta): resolved by search, TMDB 906223. 49 credits (OCR+TMDB 26, OCR 2,
    TMDB 21), no conflicts. Director **Mari Selvaraj** ✓, music director **A.R. Rahman** ✓,
    DOP **Theni Eashwar** ✓ (read "THENI ESWAR", unlabeled, resolved via TMDB), editor
    R. K. Selva ✓; top-billed cast **Vadivelu, Udhayanidhi Stalin, Fahadh Faasil, Keerthy
    Suresh** ✓ (all read on opening cards and matched). OCR: 488 of 645 frames read in 44 s,
    129 cards.
  - **NOTA** (2018, ta): resolved by search, TMDB 512534 at 0.85 (title 1.0, people 1.0).
    80 credits (OCR+TMDB 20, OCR 49, TMDB 11); 43 auto, 37 unverified (end-crawl readings not
    on TMDB), no conflicts. Director **Anand Shankar** ✓, music **Sam C S** ✓ (read "SAM -CS"),
    DOP **Santhana Krishnan Ravichandran** ✓, editor Raymond Derrick Crasta ✓, producer
    K. E. Gnanavelraja ✓, Studio Green ✓; top cast **Vijay Deverakonda, Mehreen Pirzada,
    Sathyaraj** ✓ (Nassar from TMDB). OCR: 1466 of 1875 frames in 129 s, 277 cards (42 spans).
- **Deviations:** see the decisions log (EasyOCR optional; rules parser by default since no
  Anthropic key; conflicts only when TMDB's person is unread).
- **Known issues / TODO:**
  - `ANTHROPIC_API_KEY` was set on 2026-12-16 as a **30-day key (expires ~2027-01-15)**. An
    expired key or an empty credit balance now fails with a message saying what to do (new key
    at platform.claude.com/keys/api-keys, or add credits under Billing).
  - With the key set, `parser: auto` uses Claude to structure messy crawl cards; the rules leave
    unverified noise in end crawls ("Vex Director Srirengarajj" = a split VFX label, some
    character|actor pairs read in the wrong orientation on NOTA).
  - **Indic-script credits are not read** without the `indic` extra (Maamannan's Tamil cards:
    their English twins are read instead). Installing it replaces `cv2`; it needs an isolated
    env or `opencv-contrib` pin first.
  - Profile photos are fetched for the first 60 people (TMDB cast first), so some crew show
    initials (NOTA's director). Raise `max_profile_images` if wanted.
  - Burned-in subtitle band detection (to move the P07 overlay) was not done here.
  - Track records match box-office rows by name; namesakes can merge (rare in practice;
    acting records use TMDB ids and are exact).

### P07 — Speech: ASR, translation, diarization (2026-12-16)

- **Built:**
  - **`asr`** (gpu-heavy, after the audio family): Silero VAD (15 s blocks) on the P06 dialogue
    stem, plus lyric regions (song regions ∩ VAD on the vocals stem). These are packed into
    ≤ 28 s chunks. Language ID runs per chunk with priors (declared ×3, film majority ×2) over
    te/ta/hi/kn/ml/en. Decoding uses mlx-whisper large-v3 (fallback faster-whisper, then the
    embedded subtitle track) with word timestamps, and the hallucination guards in
    `taxonomy/speech.yaml`. Each line keeps its original script, an ISO 15919 romanization and a
    code-mix ratio. The raw decode is a keyed cache (`speech/asr_raw.jsonl` + `.meta.json`): an
    interrupted run resumes at the next chunk, and a guard-only change re-assembles without
    decoding again.
  - **`diarization`** (gpu-heavy): pyannote 3.1 when `HF_TOKEN` is set. Otherwise WeSpeaker
    clustering of **ASR lines** (long lines also scanned for a speaker change), with MFCC as
    the weight-free fallback. Speakers are mapped onto words, lines are split at speaker
    changes, short blips are absorbed, and speakers are renamed S1…SN by talk time. It writes the
    `utterances` rows and `speech/scene_features.parquet` (the scenes' `transcript` signal).
  - **`translate`**: English per utterance, batched by scene. `auto` uses Claude (structured
    JSON, scene context, disk cache, `llm_calls` log) when a key is set, else Whisper translate
    on the original audio. `ollama` and `passthrough` are selectable. English lines are their own
    translation.
  - **`transcript_qc`**: embedded text subtitles vs the transcript (windowed WER, coverage both
    ways, start/end offsets of matched cues). Written to `speech/qc.json` and the API.
  - **Minimal LLM provider** (`amm/llm/`): Claude / Ollama / recorded-fixture providers,
    `call_json` with cache + cost log, and `models.yaml` prices. P13 extends it.
  - Migration `0005_speech` (utterance `idx, kind, text_roman, source, confidence, overlap,
    data`).
  - API: `GET /api/movies/{id}/transcript` (time window, cursor pagination, kind/speaker
    filters, diacritic-insensitive search, speakers, languages, subtitle check). Utterance
    segments carry the new fields (docs/API.md).
  - UI:
    - **Transcript panel**: follows playback (auto-scroll, toggle), karaoke word highlight on
      the current line, an Original/English radiogroup, search (Enter seeks, Esc clears), click
      a line to seek, speaker labels in speaker colours, lyrics in italics, overlap badge, a
      dotted underline and tooltip for low confidence, and romanization under the current line.
    - **Subtitle overlay**: transcript English / original / embedded tracks / off, from the
      player menu (C still toggles).
    - **Speakers** lane track.
    - Speaker colours in `design/speakers.ts` (DESIGN.md §3b).
- **Key files:** `backend/amm/stages/{asr,diarization,translate,transcript_qc}.py`,
  `amm/services/{transcript,translation,speech_text}.py`, `amm/ml/{asr,vad,diarize}.py`,
  `amm/llm/{provider.py,models.yaml}`, `amm/taxonomy/speech.{yaml,py}`, `amm/api/transcript.py`,
  migration `0005_speech.py`; `frontend/src/lib/api/transcript.ts`,
  `features/screening-room/panels/transcript-panel.tsx`, `features/player/{subtitle-overlay,controls}.tsx`,
  `features/timeline/tracks/speech.ts`, `design/speakers.ts`.
- **How to verify:**
  - `make test`: backend 203, including a **real Whisper + WeSpeaker test**. Two macOS `say`
    voices must land in different clusters, with line starts in tolerance. It is skipped
    without the weights or the voices. Vitest: 149.
  - `make lint`.
  - `cd frontend && npx playwright test` (12 pass; the 8 screenshot specs are opt-in). The
    P07 test measures the subtitle overlay
    in-page: the line appears 16–22 ms after its start.
  - Real media: `amm rerun --movie N --stage asr --downstream` then `amm worker`. Open the
    Screening Room, then the Transcript panel. Screenshots: `docs/screenshots/p07/`.
- **Deviations:** see the decisions log:
  - No WhisperX forced alignment.
  - WeSpeaker line clustering instead of pyannote (no `HF_TOKEN`).
  - Whisper translate instead of an LLM (no `ANTHROPIC_API_KEY`).
  - Scenes now depend on diarization.
  - Subtitles are a check, and a fallback only when no ASR model loads.
- **Known issues / TODO:**
  - **Set `HF_TOKEN`** (and accept the pyannote/speaker-diarization-3.1 +
    segmentation-3.0 terms) to get pyannote with overlap detection. The embedding fallback
    over-splits a feature film (Maamannan: 25 clusters, the top 6 hold most of the talk) and
    misattributes short interjections ("Whatever, Tom!" in ToS).
  - **Set `ANTHROPIC_API_KEY`** for LLM translation. Whisper translate maps English words back
    to lines by time, and English word order differs from Tamil, so a sentence that spans two
    lines can split oddly ("You said that we / shouldn't vacate. What / will he do?"). Read in
    sequence it is fine, but per-line accuracy is approximate. Some lines (short
    exclamations) get no English; the UI shows the original. Measured on the final run: 4 %
    (60 lines, median 0.6 s).
  - On a film with **burned-in subtitles** (Maamannan) our overlay draws over them. Switch it
    off (C or the player menu). P08's text detection can find the band and move the overlay.
  - Whisper sometimes loops on a stretch even in 3 s pieces: 6 of 381 Maamannan chunks still
    lose a few seconds of speech. Rejected, never shown as garbage.
  - Without `HF_TOKEN`, WeSpeaker gives 25 clusters on Maamannan; the main characters are
    stable, but the tail is over-split.
  - Lines at a chunk edge can overlap by less than half and both survive the dedupe (Maamannan
    732 s: two takes of "if you want to vacate, vacate").
  - The Sintel VAD still misses quiet, reverberant lines (17/26 subtitle cues found), and a
    quiet line is never decoded. A second, lower-threshold VAD pass inside music-only stretches
    is the next thing to try.
  - Burned-in subtitles (Maamannan) are a free reference: P08's OCR can feed `transcript_qc`.
  - Disk: 30 GB free now (17.5 GB at the worst point), under the app's 50 GB warning, so `/api/health` reports "degraded".
    A feature film's speech outputs are small (Maamannan `speech/` 2.3 MB), but stems and
    proxies are not.
  - Speakers are clusters, not people: P10 maps them to faces and names (fills
    `utterances.character` / `person_id`).
- **Metrics recorded (M3 Pro, MPS):**
  - **Sintel (English, 14.8 min):** 0.9 min of speech, 24 dialogue + 8 lyric lines, ASR 76 s
    (1.6× realtime). Against the embedded English track: **WER 0.23** (0.55 before the VAD
    block fix), 17 cues matched. First pass: **start offset median −0.61 s**. Against Silero's
    speech onsets, line starts were a steady **0.40 s early** on Sintel and ToS (20/24 first
    words sat exactly on the chunk start), while the subtitle cues were within 0.13 s of the
    onsets. Fixed by the onset snap (decisions log). After it: subtitle start offset **median
    −0.25 s**, and against the **energy onset of the dialogue stem** (12 lines measured), our line
    starts are within **0.08 s median** (two outliers are a breath before the line), while the
    track's cues are 0.36 s late. Line timing now follows the audio, inside the 300 ms bar.
    Overlay render latency in the browser: 16–22 ms after the line start. Re-assembling from the
    cached decode took 8 s (no Whisper calls).
  - **Tears of Steel (English, 12.2 min):** 2.0 min of speech, 61 lines, ASR 93 s (1.7×);
    re-assembly from the cache 4 s.
    6 speakers (WeSpeaker, 8 s). **Spot check, two scenes (23–43 s, 298–392 s):** all of
    Celia's lines are S3 ("You're a jerk, Tom", "robot hand", "You broke my heart", "crush
    you") and all of Tom's lines are S1 ("Look, Celia", "I'm freaked out", "Listen Celia", "The
    world's changed, Celia"). The errors are 1–2 word interjections (2 of 21 lines). With
    1.5 s windows (the first design) the same film gave 15 clusters with Tom and Celia mixed.
  - **Maamannan (Tamil, 2 h 8 min), full film:**
    - VAD: 53.7 min of speech (42 %), 381 chunks.
    - ASR: full decode 2358 s (**1.6× realtime**). Film language ta (96.7 %; en 1.4 %, the rest
      code-mixed lines).
    - Lines: 1,384 on the first pass → **1,481 dialogue + 1 lyric** after the fixes. The rate
      guard (letters, not code points) gave back 54 lines (rejections 54 → 1), and the loop
      repair gave back 59 more (rejections for compression 10, from 7 chunks re-decoded in
      pieces). 6 of 381 chunks still loop in some ≤ 3 s piece; that speech is missing (e.g.
      728–733 s).
    - Each fix re-assembled from the cached decode: 3–4 min (only the looping chunks are
      decoded again), not 40.
    - Diarization (WeSpeaker): 23 s, 25 clusters, 1,490 utterances (15 split at speaker changes).
      Talk time of the top 6: 8.7 / 8.6 / 5.9 / 3.9 / 3.5 / 2.8 min. The tail is over-split;
      pyannote (HF_TOKEN) or P10's faces should merge it.
    - Translation (Whisper translate): **1,394/1,454 lines in 815 s** (9.4× realtime of
      speech). 60 lines (4 %) have no English: one- or two-word interjections, median 0.6 s.
    - Memory: worker peak **2.8 GB RSS**, MLX 2.9 GB active / 3.8 GB peak with the cache cap.
      Without the cap the decode reached a 12 GB footprint and stalled the machine in swap.
    - Total speech chain on a fresh film ≈ 55 min (ASR 40, diarization 0.5, translation 14).
    - **Speaker spot check** (eviction scene 699–771 s, checked against frames with the film's
      burned-in English subtitles): 5/5 lines right on the first run. The final run has the same
      turns under new numbers: the heroine is S6/S7 ("How can you go and vacate after three
      years…", "Tell them who they are…"), and the landlord is S1/S2 ("My life and my wife's
      life is important to me", "I'll pay you…"). A 0.3 s "Don't worry about" went to a third
      cluster.
    - **English** (14 lines sampled across the film): 11 readable and right in meaning, 1
      shifted from a neighbour line (55:20), 2 wrong where the ASR misheard (113:11 low
      confidence 0.37; a Thirukkural line at 126:09). After the repeat filter: 0 lines repeat a
      sentence inside them. Screenshots: `maamannan-overlay-en.png`,
      `maamannan-transcript-{tamil,en}.png`.

### P06 follow-up — second feature film fixes (2026-12-16)
- **Built:**
  - Song regions bridge instrumental breaks: sung runs up to `music_gap_s` (25 s) apart merge
    when everything between them is music or singing. Dialogue still splits them.
  - `shots` v2 builds a persistent-text mask (120 frames across 5–95 % of the runtime; cells
    covered by text in ≥ 30 % of them). Text boxes that mostly overlap it (channel logo,
    watermark, burned-in subtitle band) are left out of text density. The mask is stored in
    `shots.json` as `persistent_text`.
  - `credit_regions` v2 flags opening credits that the head search window cut off:
    `evidence.window_end` is set and confidence is halved (`window_end_confidence`).
- **Key files:** `amm/ml/frames.py`, `amm/stages/shots.py`, `amm/stages/credit_regions.py`,
  `amm/services/audio_classes.py`, `amm/pipeline/profiles.yaml`, tests in
  `tests/test_audio_units.py` and `tests/test_shots_scenes_units.py`.
- **How to verify:** `make test`; `amm rerun --movie N --stage audio_segmentation --downstream`
  then `--stage credit_regions --downstream`; check `regions` and `song_regions`.
- **Re-run results (all six library movies):**
  - Second feature film (2 h 24 min): songs 6 fragments → 2 regions (both real songs); the
    channel logo is masked (22 cells); end credits 8436.2 s (real ≈ 8440 ✓); opening credits
    1.2–596.8 s, now flagged `window_end` at confidence 0.37 (real last card ≈ 556 s).
  - First feature film: opening credits 242.6 → 190.6 s (real ≈ 165); no flag.
  - Sintel: songs 746.6–820.9 and 846.3–872.8 (credits song); regions unchanged.
  - ToS: opening 1.5–125.5 now flagged (story starts ≈ 80 s, so the flag is right).
  - Synthetic songmix: flagged (its text runs past the short head window).
- **Known issues / TODO:**
  - Not fixed: the title card of the second film (large, blurred, red text taller than
    `max_h_frac`) is missed, and opening-credit ends are only flagged, not corrected. The cheap
    text detector cannot tell credits from story text on dark frames; P08 (OCR + TMDB title and
    crew names) should decide both.
  - Event spot check on the second film (15): 6 right, 3 wrong (`temple_bells`, `train`,
    `gunshot`), 6 unverifiable.

### P06 — Audio analysis (2026-12-15)
- **Built:**
  - **`audio_separation`** (gpu-heavy): Demucs htdemucs_ft in overlapping chunks (resumable),
    stems vocals/drums/bass/other + `music` (non-vocal sum) as FLAC under `audio/stems/`.
  - **`audio_segmentation`**: per-frame class {speech, speech_over_music, singing, music, effects,
    silence} from ina + PANNs tags + stem activity, Viterbi-smoothed into `audio_class` segments
    with scores, evidence and a rationale. Song regions; the `dialogue` stem (vocals outside songs).
  - **`audio_events`**: PANNs at 1 Hz on the mix and the music stem, 27 curated categories in
    `taxonomy/audio.yaml` (icon, group, thresholds), hysteresis + merge; top AudioSet labels stored.
  - **`audio_features`**: series `audio.loudness` (BS.1770 short-term + momentary), `dynamics`,
    `flux`, `rhythm` (onset rate, tempo + strength), `music_energy`, `silence`, `intelligibility`
    (dialogue vs music stem SNR in speech). Summary metrics in the outputs. Scenes now use it.
  - **`bgm_cues`**: music cues from the music stem, CLAP embeddings per window, agglomerative
    themes (recurring = ≥ 2 cues), CLAP mood prompts, BGM drops (rise after a low, inside cues).
  - API: `audio_class` + `bgm_drop` segment kinds, `media.stems`, `.flac` serving.
  - UI: tracks Audio classes, Loudness, Music energy, Audio events (icon markers), BGM cues
    (theme colours + drop triangles), plus hidden intelligibility / tempo / flux / dynamics /
    silence. **Audio panel**: class now + rationale, LUFS, SNR, energy meter; stem mixer (Original
    / Dialogue only / Music only / Custom, per-stem slider + mute/solo, live sync readout); current
    cue; nearby events that seek. Palettes in `src/design/audio.ts` (DESIGN.md §3b).
- **Key files:** `backend/amm/stages/audio_*.py`, `bgm_cues.py`; `amm/services/audio_*.py`,
  `bgm.py`; `amm/ml/{separation,audioset,ina,clap,audio_io}.py`; `amm/taxonomy/audio.yaml`;
  migration `0004_audio.py`; `frontend/src/features/timeline/tracks/audio.tsx`,
  `features/player/stem-mixer.ts`, `screening-room/panels/audio-panel.tsx`, `design/audio.ts`.
- **How to verify:** `make test` (backend 157, vitest 142), `make lint`, `cd frontend && npx
  playwright test` (11; the P06 test plays 8 s dialogue-only and asserts drift < 80 ms and that
  only `dialogue.flac` loads). Real media: `scripts/fetch_test_media.sh --audio`, analyze, then
  open the Screening Room → Audio panel. Screenshots: `docs/screenshots/p06/`.
- **Deviations:** see the decisions log (music stem as the effects source, CLAP instead of
  OpenL3, ina in a subprocess, `bgm_drop` as its own kind, the dialogue stem written by
  segmentation).
- **Known issues / TODO:**
  - Speech is under-called in dense mixes: Sintel 3 % and ToS 9 % (+2 % speech over music) of
    the runtime. Offline, 61 % (Sintel) and 63 % (ToS) of ina-speech frames become speech; the
    rest goes to music/effects when score or effects are loud. P07's VAD/ASR should feed back.
  - Event labels are right about the *moment* more often than the *category* (spot check below).
    `train`/`rain`/`temple_bells` fire on score and engine rumble. Raise those thresholds or
    require the mix source once more films are checked.
  - A theme id has no role yet (hero/villain arrive in P11/P13).
  - Validation on a 2 h 8 min feature film (720p, stereo): all stages ran in 62 min (separation
    3.4× realtime); stem sync 6 ms steady / 22 ms max over 60 s. Found and fixed the singing rule
    (decisions log). Still open: (a) film songs mixed under dialogue-like vocals are not found as
    song regions (the singing class is conservative; P15 does real song detection), (b) burned-in
    subtitles extend the opening-credits region (≈ 75 s too long) because they read as on-screen
    text (partly fixed by the persistent-text mask, see the follow-up block), (c) `train` fires on non-train rumble.
- **Metrics recorded (M-series Mac, MPS):**
  - Separation: Demucs htdemucs_ft 3.1× realtime on Sintel (14.8 min, 15 chunks), 3.8× on the
    trailer. Full audio chain on Sintel ≈ 7 min.
  - Classes (share of runtime): Sintel music 47 %, effects 23 %, silence 19 %, singing 8 %,
    speech 3 %; one song region 746.6–820.9 s (the end-credits song "I Moved On", correct).
    songmix: song region 59–121 s vs the aria at 60–120 s (correct); singing 28 %.
    ToS: music 64 %, effects 22 %, speech 9 %, speech over music 2 %.
  - Features: Sintel −23.8 LUFS integrated, LRA 25.1 LU, dialogue SNR median 22.7 dB; ToS
    −12.0 LUFS, LRA 20.8, SNR 7.7 dB (44 % of speech masked). Fixture tempo 120 ± 4 and LUFS
    match pyloudnorm.
  - BGM: Sintel 17 cues → 6 themes (3 recurring), 5 drops; ToS 18 cues → 5 themes (4
    recurring), 3 drops.
  - **Stem sync, real Sintel stems in Chrome:** 60 s of Dialogue only from 1:48: steady drift
    6–8 ms, mean 8.7 ms, max 76 ms (the start-up transient). A seek to 12:40 while playing was in
    sync within 6 s; switching to Music only kept sync. Only `dialogue.flac` then `music.flac`
    were fetched.
  - **Event spot check (12 events, ToS + Sintel; frames at peak −0.75 s / +0.25 s, checked by
    eye — picture only, no listening):**

    | Film | Peak | Event (top AudioSet) | On screen | Verdict |
    |---|---|---|---|---|
    | ToS | 13.5 s | explosion (Explosion 0.31) | white blast in the reactor hall | ✅ |
    | ToS | 440.5 s | gunshot (Fusillade 0.19) | tower hit, debris flying | ✅ |
    | ToS | 493.5 s | gunshot (Fusillade 0.22) | soldier firing in the organ hall | ✅ |
    | Sintel | 283.5 s | animal (Bird 0.23) | flock of birds, baby dragon | ✅ |
    | Sintel | 583.5 s | glass_break (Shatter 0.52) | ice crystals shatter as Sintel falls | ✅ |
    | Sintel | 591.5 s | animal (Roar 0.59) | the dragon roars | ✅ |
    | Sintel | 205.5 s | scream (Screaming 0.28) | the dragon screeches | ✅ moment, ≈ label |
    | ToS | 116.5 s | thunder (Thunder 0.26) | sniper aims and fires | ⚠️ moment, wrong label |
    | ToS | 112.5 s | train (Train 0.50) | robot gunship flies over | ⚠️ moment, wrong label |
    | ToS | 272.5 s | rain (Rain 0.33) | man walking on a dry bridge | ❌ |
    | ToS | 569.5 s | explosion (Boom 0.21) | quiet living-room scene | ❌ (likely score hit) |
    | ToS | 639.5 s | temple_bells (Singing bowl 0.30) | end credits | ❌ (score) |

    7 of 12 right (6 exact + 1 close label), 2 more at the right moment with the wrong label,
    3 false positives (2 from the music stem alone, 1 from both sources), all over score. Recorded in Known issues.

### P05 — Shot & scene segmentation (2026-12-15)
- **Built:**
  - **`shots` stage** (gpu-heavy).
    - TransNetV2 on MPS over a 48×27 rawvideo stream; detection is checkpointed in `shots/detection.npz`.
    - Cut / dissolve / fade classification with transition spans. PySceneDetect fallback (the `fast` profile).
    - A 4 fps sample pass for per-sample features (luma, saturation, sharpness, dark fraction,
      text density and lines, scroll), saved to `shots/frame_stats.parquet`.
    - 3 keyframes per shot (JPEG + WebP), per-shot stats, `Shot` rows, and the `visual.basic` series.
  - **`shot_embeddings` stage.** SigLIP2 per keyframe, written to `embeddings/shots.npz`.
  - **`credit_regions` stage.** Opening credits, title card and end credits go to `Region` rows and
    `regions/credits.json`, each with evidence.
  - **`scenes` stage.**
    - A signal registry: visual, transition, and audio/transcript hooks for P06/P07.
    - Configurable weights and constraints. Each boundary stores its confidence, signals and rationale.
    - A refiner registry for P13. The plan is saved to `scenes/plan.json`.
  - **Human correction.**
    - `GET/POST/DELETE /api/movies/{id}/scenes/edits`: split or merge at a time, re-derived from
      the plan, with undo.
    - Edits are stored as annotations and survive a scenes rerun.
  - **Evaluation.**
    - `amm eval-boundaries LABELS --movie ID [--tolerance] [--json]`: P/R/F1 at ±1 s with
      one-to-one matching and spans, region IoU, misses and false positives.
    - Format doc: `docs/LABELING.md`.
    - Label files: `tests/fixtures/labels/cuts.boundaries.yaml` (exact, synthetic) and
      `sintel_trailer.boundaries.yaml` (hand-labelled from frame strips).
  - **UI.**
    - Scene strip (alternating tones). Shot `ticks` track (taller accent ticks for
      dissolves/fades). Credits track.
    - ←/→ by shot and ⇧←/→ by scene on real data.
    - Current Scene panel: index, timecodes, duration, shot count, boundary source + confidence,
      rationale, a keyframe strip (click to seek), Split here / Merge ← / Merge →, and the edit
      log with Undo.
    - S / ⇧S shortcuts. A toast with Undo.
    - Mock API for scenes, edits and regions.
- **Key files:**
  - Backend: `backend/amm/stages/{shots,shot_embeddings,credit_regions,scenes}.py`,
    `amm/services/{shot_boundaries,scenes,evaluation}.py`, `amm/ml/{transnet,clip,frames,device}.py`,
    `amm/api/scenes.py`, `amm/services/media.py` (`RawFrames`), and migration `0003_shots_scenes_regions.py`.
  - Config: `amm/pipeline/profiles.yaml` (sections `shots`, `shot_embeddings`, `credit_regions`, `scenes`).
  - Frontend: `src/features/screening-room/{scene-edits.ts,panels/panels.tsx,shortcuts.ts}`,
    `src/features/timeline/tracks/{types,builtin}.ts` (ticks, credits), `src/lib/api/scenes.ts`.
  - Tests: `backend/tests/test_shots_scenes_{units,pipeline}.py`,
    `frontend/src/features/screening-room/scenes.test.ts`, and the `e2e/screening.spec.ts` P05 test.
  - Docs: `docs/LABELING.md`, `docs/API.md` ("Scene corrections"), `docs/DESIGN.md` §7 and §8.
- **How to verify:**
  - `make migrate`, `make test` and `make lint`. Then `cd frontend && npx playwright test`.
  - Real film: `amm rerun --movie <id> --stage shots --downstream`, then `amm worker --once`, then
    `amm serve` + `npm run dev`, and open `/movies/<id>/screening`. ⇧→ / → navigate, and S splits
    (undo from the toast or the panel's edit log).
  - Score: `amm eval-boundaries backend/tests/fixtures/labels/sintel_trailer.boundaries.yaml --movie <trailer id>`.
  - Screenshots are in `docs/screenshots/p05/`.
- **Tests:**
  - Backend: 130 pytest. The P05 integration test on the synthetic `cuts.mp4` (28 s, title card,
    cuts, a 1 s dissolve, a fade through black, scrolling credits) checks all of these:
    - shots P/R = 1.0 at ±0.5 s, and the transition kinds;
    - keyframes and embeddings;
    - regions IoU ≥ 0.8;
    - scene recall 1.0;
    - the segments API and WebP media;
    - split/merge/undo through the API;
    - a rerun keeping the edit.
  - Frontend: 121 Vitest and 10 Playwright tests. The new e2e test covers ⇧→/⇧← against the panel
    index, S split → +1 scene, "Edited", undo from the log, and merge from the panel.
- **Deviations:**
  - 4 stages instead of 1–2 (see Decisions).
  - Embeddings are in npz, not pgvector (pgvector is not installed).
  - Audio and transcript continuity are hooks only (P06/P07), so scenes currently rely on visual +
    transition signals.
  - TransNetV2 threshold 0.4 plus many-hot detection (see Decisions).
- **Known issues / TODO:**
  - Sintel's scenes are under-segmented in long stretches: 109–367 s and 484–684 s are single
    scenes. Better candidates are expected once P06 audio, P07 transcript and the P13 LLM review
    feed the plan. `min_scene_s`/`threshold` are in `profiles.yaml`.
  - Credit detection targets feature films. On the 52 s trailer it finds only the "presents" card
    (as a title card), and the end card is shorter than `min_end_s`, scaled. Title cards over
    imagery (not near-black) are not recognised when opening credits exist.
  - Two trailer shot misses: a whip cut at 16.83 s inside an action burst, and the slow fade from
    the title to "coming soon" at 47.4 s. One false positive at 18.96 s (a light change in the corridor).
  - The trailer label file was made by Claude from frame strips and should get a human spot-check.
  - PyTorch must stay < 2.15 until macOS is updated to 15+ (MPS abort).
- **Metrics recorded:**
  - **Full Sintel (14:48, 1688×720 proxy, 21312 frames), standard profile, M3 Pro.** The job with
    the 4 P05 stages (ingest and proxy skipped) took **84 s** wall, peak RSS 2.9 GB:

    | Stage | Time | Output |
    |---|---|---|
    | shots | 48 s | 177 shots: 166 cuts, 4 dissolves, 6 fades. TransNetV2 on MPS at 463 frames/s, plus the sample pass and 495 keyframes (3 per shot, minus duplicates in short shots) |
    | shot_embeddings | 35 s | 495 keyframes → SigLIP2 768-d on MPS, 56 img/s |
    | credit_regions | 0.1 s | opening credits 5.0–30.2 s (0.65), end credits 747.5–888.0 s (0.99). No title card, which is correct: Sintel's title is at the end |
    | scenes | 0.05 s | **14 scenes**, median 38 s. Signals: visual + transition (audio/transcript unavailable). Boundaries are forced at both credits edges, and one splits the name cards from the scrolling crawl at 784.7 s |

  - **Sintel trailer (52 s) vs hand labels** at ±1 s:
    - Shots: P 0.941 / R 0.889 / F1 0.914 (17 predicted, 18 labelled), mean |Δ| 0.15 s. Full
      analysis took 18.7 s.
    - Scenes: P 0.50 / R 0.11. A 52 s montage is not what the film-tuned grouping (min 8 s) is for.
    - Regions: IoU 0 (see Known issues).
  - **Thresholds before tuning** (trailer shots, F1 at ±1 s):
    - 0.5 (paper default): 0.800
    - 0.4: 0.875
    - 0.4 + many-hot gradual detection: 0.914
  - **Real-data UI check (Chrome).**
    - ⇧→ from 0 landed at 5.0208 s (scene 2's first frame) and on scenes 4 and 6 correctly.
    - S at 1:58 split scene 6, snapping to a cut, so there were 15 scenes. The panel showed
      "Edited", 67 shots and 8 keyframes.
    - Undo from the edit log brought it back to 14 scenes and 0 edits.

### P04 — Screening Room v1 (2026-12-15)
- **Built:**
  - **Time-series and segment API.**
    - Series: `GET /movies/{id}/series/catalog` and `/series?keys=a,b,prefix.*&from&to&resolution&columns`.
      Data comes from parquet, downsampled to min/max/mean per bucket on an aligned power-of-two
      ladder, with an LRU read cache.
    - Segments: `GET /movies/{id}/segments?kinds=…&from&to&subtitle_track&limit` covers shot, scene,
      song, utterance, audio_event, bgm_cue and face_track from the DB, and chapter and subtitle from
      the ingest outputs.
    - Typed pydantic schemas. Strong ETag + 304, `private, no-cache`, gzip.
    - `write_series()` is the writer that later stages use (atomic parquet + `metric_series` upsert).
  - **Player.**
    - Custom controls on the proxy `<video>`, with frame-accurate seek and frame steps.
    - J/K/L shuttle (2×/4×/8×; reverse is emulated). ←/→ by shot and ⇧←/→ by scene, with time
      fallbacks.
    - Rate 0.25–2×, volume/mute, fullscreen, theater, and metrics follow (the same `<video>` floats
      as a mini player while the rail becomes a panel grid).
    - Subtitle overlay slot (embedded tracks). Canvas overlay registry (face boxes in P09).
    - SMPTE timecode `h:mm:ss:ff`.
  - **Timeline engine** (`features/timeline`).
    - One rAF clock. A DOM playhead. Per-row canvases redrawn only when stale.
    - Zoom from the whole film to 2 s with `[` `]`, ⌘/Ctrl + wheel, wheel over the ruler, or pinch.
      Pan with ⇧ + wheel, a horizontal swipe, or the overview window.
    - Follow modes page / smooth / off (suspended for 2.5 s after manual interaction).
    - Click/drag to seek, with a hover thumbnail preview from the sprite sheet.
    - Track registry types: segments, lanes, markers, line, area, stream, waveform and filmstrip.
    - Tracks can be reordered (drag, or ↑/↓ on the grip), collapsed, hidden and resized. The layout
      persists.
    - The series tile cache (`SeriesCache`) memoizes windows.
  - **Built-in tracks:**
    - Scenes, Shots, Chapters, Filmstrip, Waveform (coarse level first, then fine) and Subtitles.
    - Audio events and Presence (empty until P06/P09, hidden when empty).
    - A generic track for every catalog series: a stream graph when every column is an emotion
      family, otherwise an area chart.
  - **Right rail:**
    - A dockable panel system: rail or bottom dock, reorder, collapse, hide, and "Add panel".
    - Panels: Current Scene (falls back to chapters), Emotion, On Screen, Transcript (falls back to
      subtitles; click to seek; follows playback), Lyrics, Audio (peak meter) and Debug (fps,
      dropped frames, draw ms, tiles; hidden by default).
    - Each panel runs on `usePlaybackTime(hz)` and has an empty state that names the prompt which
      fills it.
  - **`/dev/timeline` lab:** a synthetic 3 h film with 12 tracks of every type, an fps meter, and
    a `window.__timelineLab` hook.
- **Key files:**
  - Backend: `backend/amm/services/{series,segments}.py`, `backend/amm/api/timeline.py`.
  - Frontend: `frontend/src/features/{player,timeline,screening-room}/`, `src/lib/api/timeline.ts`,
    `src/components/ui/menu.tsx`, `src/pages/dev-timeline/`.
  - Mocks: `src/mocks/timeline.ts` + `handlers.ts`.
  - E2E: `e2e/{screening,perf}.spec.ts`, `e2e/make-demo-media.mjs`, `e2e/global-setup.ts`.
  - Docs: `docs/API.md` "Timeline data", `docs/DESIGN.md` §7 (keys) and §8 (Menu, registries).
- **How to verify:**
  - `make lint` and `make test`.
  - `cd frontend && npx playwright test`. The first run generates the demo media (~30 s, then
    cached; `npm run demo-media -- --force` rebuilds it).
  - Manually: `amm serve` + `npm run dev`, then open `/movies/1/screening` (Sintel) and `/dev/timeline`.
  - Screenshots are in `docs/screenshots/p04/`.
- **Tests:**
  - Backend: 103 pytest, including 13 for timeline.
  - Frontend: 117 Vitest, including 20 on timeline math and 14 on player, clock, timecode, layout,
    series cache and thumbnails.
  - E2E: 9 Playwright tests. `screening.spec`:
    - Ruler seek: the playhead is within 1.5 px of `currentTime`, and the seek lands mid-frame.
    - `,` `.` frame steps and the timecode.
    - → to the exact shot boundary.
    - Playback, with the playhead tracking within 2 px.
    - L L shows 2×.
    - Zoom 2.6 h → 2.0 s → fit.
    - Hover preview and ⌘ + wheel zoom.
    - Hide, collapse and reorder persisting across a reload.

    `perf.spec` checks the 60 fps target (below).
- **Deviations:**
  - The "metrics follow" mode is a floating in-page mini player, not the browser's
    Picture-in-Picture API. The prompt says "picture-in-picture-like". The real PiP window can't
    host our overlays.
  - The layout persists per browser (localStorage), since there are no user accounts yet.
  - The shortcut map extends the prompt's (see Decisions).
- **Known issues / TODO:**
  - In metrics-follow mode, the mini player covers the right ~30% of the timeline. It is not
    draggable yet (a P18 polish item).
  - Reverse shuttle is seek-driven, so it is choppy on long-GOP media. The proxy's 1 s keyframes
    keep it usable.
  - Chrome defers media loading in background tabs. Automated checks must use a foreground page
    (Playwright does).
  - The series catalog is empty on real movies until P05+ write series. Shots and scenes are empty
    until P05, so ←/→ use the ±5 s/±30 s fallbacks.
  - The bottom dock and the rail share one panel order.
- **Metrics recorded:**
  - **Timeline lab, 1920×1080, Chrome, M3 Pro.** 3 h film, 12 tracks, 3076 face tracks, 540k
    waveform peaks, three 4 Hz series:

    | Mode | fps | Worst frame | Max draw |
    |---|---|---|---|
    | Page follow | 60.0 | 16.8 ms, 0 frames over 20 ms | 3.1 ms |
    | Smooth follow (every row redraws every frame) | 60.0 | 16.8 ms | 2.2 ms |

    A full redraw of all rows at whole-film zoom takes 2.8 ms (median of 20).
  - **Real Sintel (movie 1).**
    - The ruler click at 50% seeked to 444.0208 s (frame 10656 mid-frame).
    - The playhead was at x = 478.10 px against 478.11 px expected.
    - Played 2 s → +1.96 s.
    - 444 thumbnails, 26 German subtitle cues and 8 chapters render.
    - Zoom reached a 3.2 s window in 12 presses of `]`.
  - **API on Sintel.** Segments: chapter 8, subtitle 26, shot 0. The series catalog is empty
    (no series stages yet).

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
  - Bundle-size warning from P02 still stands (P28).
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
    route-level code-splitting in P28.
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
