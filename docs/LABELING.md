# Boundary labels: format and how to make them

Hand-labelled shot and scene boundaries and credit regions are ground truth for
`amm eval-boundaries` (P05). Later prompts tune thresholds against them. One YAML file covers one
media file. Keep label files next to the tests (`backend/tests/fixtures/labels/*.boundaries.yaml`)
or anywhere else for real films. Never put label files in the data dir.

## Format `amm-boundaries/1`

```yaml
format: amm-boundaries/1          # required, exact string
media:
  file: sintel_trailer-480p.mp4   # what was labelled (name only, for humans)
  duration_s: 52.208              # sanity check: every time must lie inside it
  fps: 24                         # needed only for SMPTE timecodes (h:mm:ss:ff)
labeler: Jane Doe                 # who
date: 2026-12-15
method: 24 fps frame strips around each change   # how (free text)
tolerance_s: 1.0                  # default match tolerance (the CLI's --tolerance overrides it)
ignore:                           # optional: spans scored for neither side
  - [0, 1.8]                      # e.g. fade-in from black at the very start
shots:                            # optional section: boundaries = the start of each new shot
  - 13.917                        # a plain time = a hard cut at that instant
  - {t: 35.542, kind: dissolve, span: [35.0, 36.083]}  # a gradual transition
  - {t: 9.333, kind: fade, span: [8.4, 9.333], note: "fade through black"}
scenes:                           # optional section: the start of each new scene
  - 9.333
regions:                          # optional section: credit spans used by P08
  - {kind: opening_credits, start: 9.333, end: 11.75}
  - {kind: title_card, start: 41.25, end: 47.417}
  - {kind: end_credits, start: 47.417, end: 51.0}
```

The rules:

- **Times** can be seconds (`13.917`), `m:ss(.fff)`, `h:mm:ss(.fff)`, or SMPTE `h:mm:ss:ff` (this
  form needs `media.fps`). A time must lie in `[0, duration_s]`.
- **Shot boundary** = the first frame of the new shot, i.e. `frame_index / fps`. Do not label the
  start of the film (t = 0).
- **Gradual transitions** (dissolve, fade, wipe) give a `span: [first, last]` that covers the
  frames where the two shots mix, or the dark frames of a fade. `t` is where you would cut, usually
  the middle of the dissolve or the darkest point of a fade. A prediction anywhere inside the span
  counts as an exact hit (distance 0).
- **`kind`** is free text, but use `cut`, `dissolve`, `fade` or `wipe` for shots. The tooling
  reports it and does not score it.
- **Scenes** are boundaries between *dramatic units*: a change of place, time or sequence. A cut
  inside one conversation is not a scene change. Credits and title cards are scenes of their own.
- **Regions** `kind` is one of `opening_credits`, `title_card` or `end_credits` (the same names as
  the `regions` table). `start`/`end` are times.
- **`ignore`** spans drop predictions and labels inside them from scoring. Use them for stretches
  you cannot judge, e.g. a fade-in from black at the start or a montage of flash frames.

## Scoring

`amm eval-boundaries LABELS --movie ID [--tolerance S] [--json]` reads the movie's shots, scenes
and regions from the DB and reports:

- **Shots and scenes**: precision, recall and F1 with one-to-one matching. Each prediction matches
  at most one label, nearest pairs first. A pair counts when its distance is ≤ tolerance (default
  ±1 s, as P05 asks), and the distance is 0 inside a label's span. The report also gives the mean
  absolute offset of the matches, the misses and the false positives.
- **Regions**: temporal IoU of each labelled region with the best prediction of the same kind.

The code is `backend/amm/services/evaluation.py`.

## How to label

1. Make contact sheets at 4 fps over the whole clip to find every visible change.
2. For each change, render a 24 fps strip (every frame, labelled with time and frame number) over
   about ±0.6 s. Record the first frame of the new shot. For gradual transitions, record the
   first and last mixed frames.
3. Check doubtful cuts at full size. Whip pans, a foreground object crossing the lens and motion
   blur look like cuts in thumbnails but are not.
4. Write down how you did it (`method`) and what you could not decide (`ignore`). Do not copy
   detector output into a label file: labels must be independent of the thing they score.

`backend/tests/fixtures/labels/` holds:

| File | Media | Labeller | Notes |
|---|---|---|---|
| `cuts.boundaries.yaml` | `tests/fixtures/generated/cuts.mp4` (28 s synthetic) | `make_clips.py` | Exact by construction. The P05 integration test checks it against `CUTS_TRUTH`. |
| `sintel_trailer.boundaries.yaml` | `tests/fixtures/downloaded/sintel_trailer-480p.mp4` (52 s) | Claude, frame inspection | 18 shot boundaries, 9 scenes, 3 regions. A person should spot-check it before fine tuning. |
