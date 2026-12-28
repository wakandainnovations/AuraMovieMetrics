# AuraMovieMetrics

A virtual audience for films. Give it a movie file and it watches: scenes, faces, voices, songs,
music, camera work and credits. It then says how an audience is likely to feel minute by minute,
rates the film, and says what works and what to fix. It is made for films that are **not released
yet**; for released films the real reception shows how close it got.

- **Screening Room**: replay the film with every measurement in step with the picture
- **Report, Outlook, Scenes, Songs, Cast & Crew**: the film's scorecard and the reasons behind it
- **Director Studio**: score a single take, song or music cue and compare takes
- **Compare, Validation, Personas**: films side by side, checked against social reception, per audience

Everything runs on your machine. Only text and a few still frames go to the language model, when one
is set up.

## Set up

You need macOS on Apple Silicon (what it is built and measured on), [Homebrew](https://brew.sh) and
about 30 GB of free disk, plus 5 to 10 GB per film.

```bash
brew install ffmpeg uv node postgresql@16
brew services start postgresql@16
createdb aura                     # skip if you already have the shared `aura` database

git clone https://github.com/wakandainnovations/AuraMovieMetrics.git
cd AuraMovieMetrics
make setup                        # Python 3.11 and Node packages; creates .env
```

Open `.env` and fill in:

| Setting | Needed | What for |
|---|---|---|
| `AURA_DB_URL` | yes | `postgresql://USER@localhost:5432/aura`. Empty: read from `../AuraPredictor/config/secrets.properties` |
| `AMM_DATA_DIR` | no | Where film data goes. Pick a disk with room |
| `ANTHROPIC_API_KEY` | recommended | Translation, scene understanding, the written report: about $4 to $8 per film, capped at $10 |
| `TMDB_API_READ_ACCESS_TOKEN` | recommended | Cast photos, so faces get names, and posters |
| `HF_TOKEN` | no | A more exact split of who speaks when (pyannote; accept its terms on Hugging Face) |

`AMM_LLM_PROVIDER` picks the language model: `claude` (default), `ollama` for a local one, or `none`.
Without a Claude key a local Ollama is used if it has the model `gemma4:e2b`; otherwise those parts
are skipped, and translation is done by the speech model.

```bash
make migrate                      # creates the movie_metrics tables
make doctor                       # checks ffmpeg, database, keys, GPU and disk
make models                       # optional: downloads the models now (12 GB) instead of on first use
make dev                          # opens the API, one worker and the app
```

Go to <http://localhost:5180>, press **N**, and paste the full path of a movie file. The Library
shows a checklist until set-up is finished; **Settings** has the same list, the models and the costs.

Your movie files are only ever read, never changed or moved.

## Day to day

| Command | Does |
|---|---|
| `make dev` | API on :8090, one worker, app on :5180. Restart it after pulling changes: a running worker keeps the old code |
| `make ci` | Every check: lint, types, unit tests, API contract, browser smoke test |
| `make doctor` | What is missing on this machine |
| `cd backend && uv run amm analyze FILE --language ta` | Add a film from the terminal (`--audio N` picks a track) |
| `cd backend && uv run amm rerun --movie 1 --stage songs_detect --downstream` | Run part of an analysis again |
| `cd backend && uv run amm jobs` | Recent jobs |
| `cd backend && uv run amm models list` | Models, sizes and licences |

## How long a film takes

Measured on an Apple M1 Pro with 16 GB, other programs open. 1× is the length of the film.

| Profile | Time | Disk per hour of film | Measured on |
|---|---|---|---|
| Fast | 0.44× | 1.9 GB | An English film of 96 min, no language model |
| Standard | 0.8× to 1.4× | 2.3 to 2.5 GB | The same film with Claude; a Tamil film of 132 min, full of dialogue (in two parts) |
| Deep | about 2× | more | Earlier runs, older code |

- **Dialogue is what takes time**: speech recognition is the longest stage.
- **Claude** cost $1.20 for the English film on standard. **A small local model** (Ollama) is free, but
  added about half the film's length to a fast analysis.
- **Fast is a preview.** It kept 90% of the words standard found, and its songs are less certain. Do
  not use it for Tamil.

The profile is chosen per film. Stages that finished are kept: a stopped or failed analysis resumes
where it was, and changing one thing re-runs only what depends on it.

**Hardware.** 16 GB of memory is enough: one GPU model is loaded at a time. Close other heavy
programs during an analysis; on a machine that is swapping, times can double. Other platforms run
on the CPU with faster-whisper and are not measured; expect many times longer.

**Formats.** Anything ffmpeg reads. HDR is converted to standard colours, variable frame rates are
made constant, interlaced pictures are deinterlaced, 5.1 sound is mixed down, and with several audio
tracks you choose. Damaged stretches are skipped without shifting the rest.

## Models and licences

`make models` downloads those of the standard profile. **Two sets are not for commercial use**
(in bold): replace or license them before using this commercially.

| Model | Used for | Size | Licence |
|---|---|---|---|
| Whisper large-v3 | Speech to text, song lyrics, language of each line | 3.1 GB | MIT |
| Whisper large-v3 turbo | Speech to text in the fast profile and Director Studio | 1.6 GB | MIT |
| InsightFace buffalo_l | Finding faces and telling people apart | 620 MB | **Non-commercial research only** |
| HTDemucs | Splitting sound into dialogue, music and effects | 84 MB | MIT (Demucs project; the model card states none) |
| HTDemucs fine-tuned | The same split, more carefully (deep profile) | 336 MB | MIT (Demucs project; the model card states none) |
| PANNs CNN14 | Sound events (applause, gunfire, rain…) and speech/music segments | 327 MB | CC BY 4.0 (weights), MIT (code) |
| LAION CLAP | Music cues, themes and moods | 615 MB | Apache 2.0 |
| Essentia music models | Song genre, mood, danceability and instruments | 31 MB | **CC BY-NC-SA 4.0 (non-commercial)** |
| SigLIP 2 (ViT-B/16) | Scenes, settings and what is on screen | 1.5 GB | Apache 2.0 |
| CLIP ViT-L/14 with the LAION aesthetic head | How good a frame looks | 1.7 GB | Apache 2.0 |
| WeSpeaker ResNet34-LM | Telling voices apart | 27 MB | CC BY 4.0 |
| Light-ASD | Which face on screen is speaking | 4 MB | MIT |
| HSEmotion | Emotions on faces | 47 MB | Apache 2.0 |
| emotion2vec+ large | Emotions in the voice | 1.9 GB | FunASR model licence, own terms (see its model card) |
| emotion2vec+ base | Emotions in the voice (fast profile and Director Studio) | 1.1 GB | FunASR model licence, own terms (see its model card) |
| RoBERTa GoEmotions | Emotions in English and translated lines | 502 MB | MIT |
| Multilingual GoEmotions | Emotions in lines in their own language | 713 MB | MIT |
| RTMO-s | Body poses, dance and movement | 76 MB | Apache 2.0 |
| Multilingual MiniLM | Matching social posts to scenes | 480 MB | Apache 2.0 |

TransNetV2 (MIT) and inaSpeechSegmenter (MIT) come with their Python packages. Test media: Blender's
*Sintel* and *Tears of Steel* (CC BY 3.0), see `backend/tests/fixtures/README.md`.

## More

- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md): when something does not work
- [docs/API.md](docs/API.md) and [docs/openapi.json](docs/openapi.json): the API
- [docs/FEATURES.md](docs/FEATURES.md): every feature exported to AuraPredictor, and the data behind it
- [docs/PLAN.md](docs/PLAN.md), [docs/PROGRESS.md](docs/PROGRESS.md): design, decisions, measured results, known issues
- [docs/DESIGN.md](docs/DESIGN.md): the interface; [docs/LABELING.md](docs/LABELING.md): labelling reference films

The code is a FastAPI backend in `backend/amm` and a React app in `frontend/src`. Films run through
51 stages (`backend/amm/stages`), queued in Postgres; settings are in
`backend/amm/pipeline/profiles.yaml` and `backend/amm/taxonomy/`.
