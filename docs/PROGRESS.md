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
