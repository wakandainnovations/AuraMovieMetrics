# Scene-type rubrics (P14)

One file per key scene type. `applies_to` lists the scene-type ids (scene_types.yaml) that the
rubric scores. Each criterion reads one **scene signal** (`amm/services/scene_signals.py`,
`SIGNALS`; the loader rejects unknown names) and scores it against a target range:

- `mode: range`: 1 inside `target: [lo, hi]`, falling linearly to 0 at `tolerance` outside it.
- `mode: up`: 0 at or below `target[0]`, 1 at or above `target[1]` (more is better).
- `mode: down`: 1 at or below `target[0]`, 0 at or above `target[1]` (less is better).

The rubric score is the weighted mean over the criteria whose signal is available (coverage is
reported). Targets are **heuristic** (`benchmark.source: heuristic`) until the benchmark library
(P14 scaffold, `amm benchmark`) has enough hits/flops to learn them (P18/P27).
Bump a file's `version` when you change it; the set's hash is part of `scene_scores`' fingerprint.
