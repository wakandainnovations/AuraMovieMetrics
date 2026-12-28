# Troubleshooting

Start with `make doctor`, or **Settings** in the app. Both say what is missing and how to fix it.

## Setting up

| You see | Do this |
|---|---|
| `ffmpeg: not found` | `brew install ffmpeg` |
| Database: cannot connect | Start Postgres (`brew services start postgresql@16`) and check `AURA_DB_URL` in `.env` |
| Database: tables are not created yet | `make migrate` |
| `pgvector not installed` | Nothing: it is optional and only speeds up similarity searches |
| The page is empty, "Couldn't load the library" | The API is not running: `make dev`, and look at its output |
| Port 8090 or 5180 is in use | Another copy is running. Stop it, or set `AMM_PORT` (API) or `AMM_WEB_PORT` (app) in `.env` |
| A model download fails | Press **Try again** in Settings, or `cd backend && uv run amm models download ID`. Behind a proxy, set `HTTPS_PROXY`. Weights can also be copied into `AMM_MODEL_DIR` |

## An analysis

**It stays "queued".** No worker is running. `make dev` starts one; `make worker` adds one. A second
worker does not make one film faster, and only one stage uses the GPU at a time.

**It failed.** Open **Analysis**: the stage that failed shows why. Fix the cause and press **Retry**;
finished stages are kept.

| Error | Meaning and fix |
|---|---|
| Not enough disk space | The film needs the amount shown. Free some, or move `AMM_DATA_DIR` (copy the old folder first) |
| the source file changed since it was added | The file was replaced. Add it again as a new film |
| out of memory | The stage already tried again with smaller batches. Close other programs, then Retry. Use the standard profile instead of deep |
| the worker died 3 times during this stage | It stopped retrying so it would not loop. Look at the log of that stage. Usually memory: close other programs and Retry |
| no video stream / not a playable video | The file is audio only or broken. Check that it plays in VLC |
| Your credit balance is too low | The Claude account has no credit left. Add credit, then Retry. Or set `AMM_LLM_PROVIDER=none` (no written parts) or `ollama` in `.env`, restart `make dev`, then Retry |
| budget reached | The language-model cap for this film. Raise it on the film's **Analysis** page, then Retry |

**The computer slept or the worker was stopped.** Start `make dev` again. The job resumes within a
minute at the stage it was in. `caffeinate -i make dev` keeps a Mac awake.

**It is slow.** Usually memory: when the Mac swaps, everything crawls (speech recognition ran about
ten times slower in our test). The job's log says so when it happens. Close browsers, IDEs and
Ollama models, or use the fast profile. The time left is a guess until a few
stages have finished.

**I changed the code or pulled an update, and nothing changed.** Restart `make dev`: a running
worker keeps the code it started with.

**A re-run did not pick up new settings for earlier stages.** That is on purpose: finished earlier
stages are kept. Add `--refresh-upstream` to `amm rerun` to run them again too, which can take hours.

## Odd results

| You see | Why, and what to do |
|---|---|
| The wrong language was analysed | The file has several audio tracks. Add it again and pick the track in the Analyze dialog |
| Dialogue in the wrong script, or nonsense lines | Set the language hint. Do not use the fast profile for Tamil: its smaller speech model repeats itself |
| People have no names | No TMDB token, or the film is not on TMDB. Name them on **Cast & Crew** |
| One person appears as two | Merge them on **Cast & Crew**. Your corrections survive a re-run |
| "damaged parts of the sound are silent" | The file has broken stretches. Times after them are still right; a better copy gives better results |
| "The file ends early" | An incomplete copy or download. Only the part that plays is analysed |
| Two people speaking are taken for one | Set `HF_TOKEN` for the more exact speaker model, or correct lines in the transcript |
| Fewer or shorter songs than expected on the fast profile | Its sound split is rough, so a song needs words that were recognised. Songs without words are found on standard |
| No summary, no written report | No language model is set up, or its budget ran out |

## Starting clean

Data of film N is in `$AMM_DATA_DIR/N`. Your movie file is never touched. Before deleting that
folder, stop the worker; the film then has to be analysed again.

Tests that were stopped half-way can leave `amm_test_…` schemas in the database. They hold nothing
of yours. List them with `psql -d aura -c '\dn amm_test_*'`.

## Asking for help

Include the output of `make doctor`, the error from the **Analysis** page and the stage it was in.
Never paste your `.env`.
