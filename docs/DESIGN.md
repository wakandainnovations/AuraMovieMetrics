# AuraMovieMetrics: "Screening Room" design system

> A dark, cinematic, calm interface where the film is the hero and the data is there, elegant and
> legible, when you want it. (PLAN.md §9)

Live reference: **`/dev/ui`** (component gallery: every token and component in both themes, side by
side). Screenshots: `docs/screenshots/p02/`.

| Where | What |
|---|---|
| `frontend/src/design/tokens.ts` | Color tokens (dark + light), motion, z-layers, radii, shadows |
| `frontend/src/design/emotions.ts` | Emotion palette, stack order, nuance shades |
| `frontend/tailwind.config.ts` | Maps tokens → CSS variables + Tailwind keys (no values live here) |
| `frontend/src/styles/index.css` | Fonts, base styles, focus ring, reduced motion |
| `frontend/src/components/ui/` | Component library (Radix-based, shadcn-style) |
| `frontend/src/components/shell/` | App shell: nav, top bar, ⌘K palette, job indicator, shortcuts |
| `backend/amm/taxonomy/emotions.yaml` | Source of truth for emotion ids/nuances/colors (`color`, `color_light`) |

Tokens are TypeScript, so tests can check them: `tokens.test.ts` (WCAG AA) and `emotions.test.ts`
(contrast, CVD separation, sync with the YAML). Changing a value that breaks AA fails `make test`.

---

## 1. Principles

1. **The film is the hero.** Near-black warm graphite and quiet chrome; color is spent on data
   (emotions, scores) and on a single amber accent for focus and primary actions.
2. **Data is legible, never decorative.** Tabular mono numerals, values always given in text,
   explainable scores (each score has a band label and, later, a rationale).
3. **Color never carries meaning alone.** Every emotion color comes with an icon and a label, and
   every status with an icon and text. Bars and rings carry `aria-valuetext`.
4. **Keyboard-first.** Everything is reachable without a mouse (§7).
5. **Calm motion.** 150–250 ms ease-out. Only values animate longer, and everything respects
   reduced motion.

## 2. Color tokens

Use tokens through Tailwind (`bg-surface-1`, `text-ink-muted`, `ring-border`, `bg-accent/15`, …).
Never hard-code hex in components. Values are channel triplets in CSS variables, so alpha works
(`bg-bad/15`).

| Token | Dark | Light | Use |
|---|---|---|---|
| `base` | `#0B0B0F` | `#F7F5F0` | App background |
| `surface-1` | `#13131A` | `#FFFFFF` | Cards, nav, tables |
| `surface-2` | `#1B1B24` | `#F3F0EA` | Inputs, hovered rows, chips |
| `surface-3` | `#242430` | `#EEEBE4` | Menus, tooltips, tracks |
| `border` | `#2A2A36` | `#E2DED5` | Decorative hairlines (never the only cue) |
| `border-strong` | `#75737F` | `#8A857A` | Form-control outlines: **≥ 3:1** (WCAG 1.4.11) |
| `ink` | `#ECEAE4` | `#17161D` | Primary text |
| `ink-muted` | `#A9A7B2` | `#4F4D58` | Secondary text |
| `ink-subtle` | `#8D8B97` | `#65636E` | Captions, placeholders (still ≥ 4.5:1) |
| `accent` | `#F5B841` | `#F5B841` | Amber-gold fill: primary button, active marks |
| `accent-hover` | `#FFC95C` | `#E8A82A` | Hover fill |
| `accent-ink` | `#1A1408` | `#1A1408` | Text on accent (10.3:1) |
| `accent-fg` | `#F5B841` | `#8A5A00` | Accent as text/icon/focus ring on surfaces |
| `ok` / `warn` / `bad` / `info` | `#4ADE80` `#FBBF24` `#F87171` `#7DB2FF` | `#12703A` `#8F5B00` `#B42318` `#1D4ED8` | Status: always with icon + label |

**Verified contrast** (worst case over all four surfaces of the theme): every text token is
≥ 4.5:1 and `border-strong` ≥ 3:1. Lowest values: dark `ink-subtle` 4.6:1, light `warn` 4.8:1, light
`ink-subtle` 4.95:1. `border-strong`: dark 3.3:1, light 3.1:1. Status colors are reserved: they never stand in for "series 4".

## 3. Emotion palette

One hue per family (PLAN.md §4.1), tuned **separately for each theme**. A single hex cannot clear
contrast on both near-black and paper.

| Family | Icon | Dark | Light |
|---|---|---|---|
| Joy | Smile | `#E8CA17` | `#9A860D` |
| Love | Heart | `#F462A4` | `#CB3C81` |
| Sadness | CloudRain | `#3789FD` | `#0B66D6` |
| Fear | Ghost | `#9167EA` | `#7244C5` |
| Anger | Flame | `#EB514F` | `#C2272D` |
| Surprise | Zap | `#1DD3F9` | `#0B8DB6` |
| Disgust | Frown | `#8EA104` | `#718109` |
| Heroism / Elevation | Crown | `#DD9314` | `#AD720D` |
| Tension | Activity | `#F86927` | `#CA4F10` |
| Calm | Waves | `#0DC79D` | `#0D8963` |
| Devotion / Spiritual | Sparkles | `#ED8EF3` | `#A03FA7` |
| Boredom (audience only) | Hourglass | `#8B8F99` | `#6E717B` |

How the palette was made (P02): hue anchors from PLAN §9 were kept. Joy moved to sunny yellow, so
it no longer duplicates the UI accent, and heroism became a deeper gold. A search then tuned OKLCH
lightness/chroma per family and per theme, plus a **stack order**, maximizing the worst
adjacent-pair separation. The dataviz validator (Machado 2009 CVD simulation, OKLab ΔE×100) scored
each candidate.

**Results** (tested in `emotions.test.ts`):

- **Contrast:** every family color and every generated nuance shade is ≥ 3:1 (WCAG non-text) on all
  four surfaces of its theme. Lowest: dark fear 3.9:1, light joy 3.05:1.
- **Deuteranopia/protanopia, adjacent pairs in stack order:** worst ΔE 11.1 (dark) / 10.8 (light);
  the target is ≥ 8. **Normal vision, adjacent:** worst ΔE 19.8; the target is ≥ 15.
- **All pairs:** with 12 hues, no palette can make every pair distinct under CVD, and the validator
  confirms it. The closest pairs are related warm families: heroism↔disgust and heroism↔tension
  under protan/deutan, anger↔tension and joy↔heroism in normal vision. So there are two rules:
  1. **Stacked/adjacent use** (stream graph, stacked bars, legends) uses `EMOTION_STACK_ORDER`:
     heroism, fear, disgust, devotion, joy, love, sadness, calm, tension, surprise, anger, boredom.
     Never re-order or cycle per chart, and keep the 2 px surface gap between segments.
  2. **Any-pair use** (scene strip, scatter, chips) always pairs color with the family **icon +
     label** (the `EmotionChip`, the `EmotionMix` legend) and offers a text/table view. Within one
     scatter or map, prefer ≤ 3 families or small multiples.
- Boredom is deliberately grey (low chroma = disengagement). It is the one family below the chroma
  floor, and its icon carries it.
- The dark lightness band is wider than the validator's default (0.48–0.70), because the Screening
  Room surfaces go up to `#242430` and marks must stay ≥ 3:1 there.

**Nuance shades** (`nuanceShade(nuance, theme)`): the same hue, with lightness stepped across the
family's nuances (±0.05 OKLCH L; later nuances lighter in dark mode and darker in light mode). Each
shade is then pushed back until it clears 3:1 on every surface. Nuances are ordinal *within* a
family and are never used to tell families apart.

CSS: `rgb(var(--emo-<family>))`, Tailwind `bg-emo-joy`, `text-emo-fear/80`. JS (charts, canvas):
`emotionColor(family, theme)` with `useTheme()`.

## 3a. Comparison series (P19)

Films compared side by side (Compare page) use a fixed 4-slot categorical palette
(`src/design/series.ts`, CSS `--series-1…4`, Tailwind `series-1…4`). It is the dataviz reference
palette's first four slots, in order: blue, orange, aqua, yellow.

- **Fixed slots.** A film keeps its slot when another is added or removed. Slots are never cycled,
  and a fifth film is not allowed.
- **Validated** with the dataviz validator, adjacent pairs, for overlaid lines and side-by-side bars:
  - light on `#FFFFFF`: CVD and normal-vision gates pass
  - dark on `#13131A`: every gate passes
- **Second cue.** In light mode, orange, aqua and yellow sit below 3:1 on white. So every series
  also has a **dash pattern** (solid, dashed, dotted, dash-dot), a **direct label** at the line end,
  a legend and a table view. Colour is never the only cue.
- **Not interchangeable with other palettes.** These colours never stand in for emotion families
  or status. A reordered set (blue, orange, aqua, magenta) failed the CVD gate (deutan ΔE 0.4),
  which is why yellow stays in slot 4 even though it sits near the UI accent.
- **Better / worse deltas** in the comparison tables use `ok` / `bad` text, always with an arrow
  icon and the word "better" or "worse".

## 3b. Audio palettes (P06)

Source: `src/design/audio.ts`. The ids, labels and order come from `backend/amm/taxonomy/audio.yaml`
and a test keeps them in sync.

**Audio classes.** One fixed hue per class, tuned per theme:

| Class | Dark | Light |
|---|---|---|
| Speech | `#86D5E4` | `#0189CF` |
| Speech over music | `#14CE89` | `#059464` |
| Singing | `#E160D3` | `#8B006A` |
| Music | `#8193FE` | `#754BCA` |
| Effects | `#E8A713` | `#9A320A` |
| Silence | `#919298` | `#68686F` |

**BGM themes** cycle through 8 hues (dark `#DE7405 #BAC378 #2DA00C #37D1E8 #3394FD #BAB6FD #E043A8
#FEB4C0`, light `#763300 #9C8108 #416D05 #099787 #004E6F #5D58DE #7A1D83 #B20F4A`). A cue whose
theme appears once is drawn in the muted grey (dark `#919298`, light `#68686F`), so colour
means "this tune comes back". **Audio events** take a theme-cycle colour per group (action, crowd,
human, alarm, nature, music) plus a lucide icon per category.

Rules (enforced by `audio.test.ts`):

- Every mark is ≥ 3:1 against every timeline surface, in both themes.
- Class pairs are ≥ 15 ΔE (OKLab ×100) apart with normal vision and ≥ 8 under deutan and protan
  simulation. Neighbours in the theme cycle meet the same bar, and each is ≥ 12 from muted (a
  lower bar: muted is also told apart by the "appears once" hover text).
- Block labels use `textOn(fill)`: base or ink, whichever contrasts more, ≥ 4.5:1.
- Colour is never the only cue: class blocks carry labels, events carry icons and names, and
  BGM drops are drawn as accent triangles with a hairline.

**Stem mixer.** The Audio panel's presets (Original, Dialogue only, Music only, Custom) form a
radiogroup (arrow keys). Each channel has a labelled slider and M/S toggle buttons with
`aria-pressed`. The sync state is plain text (`In sync: drift 6 ms …`). The fallback separator
shows an "approximate" badge.

**Speakers (P07).** `S1…SN`, numbered by talk time, take the BGM theme cycle (`design/speakers.ts`).
Neighbours in the cycle meet the CVD bar above, and the main voices of a scene are usually
neighbours. The label always comes with the colour: the lane name in the Speakers track, and the
`S2:` prefix in the Transcript panel. Lyrics have no speaker. They are set in italics with a note
icon, and with ♪ marks in the subtitle overlay.

**Transcript panel (P07).** The panel has a search box (Enter seeks to the first match, Esc
clears it), an Original / English radiogroup (arrow keys, roving tabindex) and a Follow toggle
(`aria-pressed`). Scrolling the list by hand turns Follow off. Every line is a button that seeks
to the line's start. The current line has `aria-current` and highlights each word as it is spoken
(karaoke, in the original language only). Its romanization is shown under it. A line whose
confidence is under 0.45 gets a dotted underline and a tooltip with the score. It is not dimmed,
so its contrast is unchanged. The `lang` attribute is
set per line for screen readers. The subtitle menu offers Off, Transcript English, Transcript in
the original language, and the embedded tracks. A cue lands within one 15 Hz tick of its start
(measured at 16–22 ms in e2e; the bar is 300 ms).

## 4. Typography

| Role | Face | Notes |
|---|---|---|
| UI | **Inter Variable** | 14/400 body, 600 for headings; `cv11`, `ss01` |
| Numbers, timecodes, code | **JetBrains Mono Variable** | Always `.tabular` (tabular-nums, slashed zero) |
| Titles | **Fraunces Variable** (`font-display`) | Page titles, movie titles, dialog titles; optical sizing |

The fonts are self-hosted from `@fontsource-variable/*` and bundled by Vite (no CDN requests). The
scale is Tailwind's default, plus `text-2xs` (11/16) for dense captions. Eyebrows are 12 px
uppercase with 0.18em tracking in `accent-fg`.

## 5. Space, shape, depth, layers

- **Spacing:** an 8-pt grid on Tailwind's 4 px scale: use even steps (2, 4, 6, 8, 10, 12, 16 →
  8–64 px). Page gutter `px-6 lg:px-10`, `py-8`; content max width 1440 px (1800 px for the
  Screening Room).
- **Radii:** `sm 6` · `md 8` (badges, chips inside) · `lg 12` (controls) · `xl 16` (popovers,
  palette items) · `2xl 20` (cards, dialogs). Chips and badges are pills.
- **Shadows:** `shadow-1` (resting), `shadow-2` (raised/tooltips), `shadow-3` (overlays, hovered
  cards), `shadow-glow` (accent emphasis). They are heavier in dark mode, where shadows read less.
- **Glass + blur only on overlays:** `.glass` (surface-1 at 78% + 16 px blur) for the top bar,
  dialogs, sheets, toasts, the palette and poster badges.
- **Z-layers:** `base 0` · `raised 10` · `sticky 20` (top bar) · `nav 30` · `overlay 40` (scrims) ·
  `modal 50` · `popover 60` · `toast 70` · `tooltip 80`. Use `z-<name>`, never raw numbers.

## 6. Motion

| Token | Value | Use |
|---|---|---|
| `duration-instant` | 80 ms | Press feedback |
| `duration-fast` | 150 ms | Hover colors, toggles |
| `duration-base` | 200 ms | Card lift, fades, pop-ins |
| `duration-slow` | 250 ms | Sheets, toasts, nav width |
| `duration-value` | 900 ms | Number tickers, ScoreRing sweep |
| `ease-out` | `cubic-bezier(0.22,1,0.36,1)` | Default for everything entering |
| `ease-in-out` / `ease-in` | | Morphs / exits |

Micro-interactions: cards lift by 4 px and their posters zoom 3% on hover; buttons scale to 0.98
when pressed; skeletons shimmer; toasts slide up; the speaking avatar pulses; the ScoreRing sweeps
and ticks up.

**Reduced motion:** `prefers-reduced-motion` or the in-app toggle (⌘K → "Reduce motion", stored as
`data-motion="reduced"` on `<html>`) cuts every transition and animation to ~0. JS animations check
`useReducedMotion()`, and the ScoreRing then renders its final value directly.

## 7. Accessibility & keyboard

- WCAG AA contrast is enforced by tests (§2, §3). The focus ring is 2 px `accent-fg` with a 2 px
  offset, visible on every interactive element.
- A skip link sits before the shell. Landmarks: `nav[Primary]`, `nav[Breadcrumb]`, `main`, and
  `role=search` for library filters.
- Meters/rings use `role="meter"` with `aria-valuetext` ("86 of 100, Excellent"). Charts are
  `role="img"` with a text summary. Chips announce family, nuance and intensity.
- The DataTable is an ARIA grid: `aria-sort` on sortable headers, `aria-rowcount` for virtualized
  rows, ↑/↓ to move between rows and Enter to open.
- Shortcuts (also listed in the `?` dialog):

| Keys | Action |
|---|---|
| ⌘K / Ctrl K | Command palette (pages, movies, actions) |
| ⌘B / Ctrl B | Collapse/expand the nav |
| N | Analyze new movie |
| / | Focus Library search |
| G then L/A/C/D/V/S | Go to Library / Analysis / Compare / Director Studio / Validation / Settings |
| ? | Shortcut help |

Screening Room (P04). These keys are skipped while you type in a field or while a dialog or menu is
open:

| Keys | Action |
|---|---|
| Space | Play / pause |
| J / K / L | Shuttle back / stop / forward (press again for 2×, 4×, 8×; reverse is emulated with seeks) |
| , / . | Previous / next frame (seeks land mid-frame, `(n + 0.5) / fps`) |
| ← / → | Previous / next shot (±5 s when a film has no shots). Lands on the first frame of the new shot |
| ⇧← / ⇧→ | Previous / next scene (±30 s when a film has no scenes) |
| S · ⇧S | Split the scene at the playhead (snaps to a cut within 1 s) · merge with the nearer neighbour. A toast offers Undo |
| [ / ] | Timeline zoom out / in (whole film down to a 2 s window); `\` fits the film |
| < / > | Slower / faster (0.25×–2×) |
| Home / End | Start / end |
| C · T · F | Subtitles · Transcript panel · face overlay |
| M · ⇧M | Metrics rail · mute |
| W · P · ⇧F | Theater · metrics follow (floating mini player) · fullscreen |
| ⌘/Ctrl + wheel, pinch | Zoom at the cursor. Wheel over the ruler zooms too, and ⇧ + wheel or a horizontal swipe pans |

Timeline tracks can be reordered from the keyboard: focus a track's grip, then press ↑/↓.

Screening Room v2 (P16) adds:

| Keys | Action |
|---|---|
| 1 – 5 | Layout preset: Watch · Analyze · Audio · Songs · Faces |
| H | Live HUD over the video |
| R | Rate this scene (feedback mode; focuses the rating card) |
| ; / ' | Previous / next moment in the feed (jumps with the feed's pre-roll) |
| ⇧L | Copy a link to this moment |

The `?` dialog lists the Screening groups first on that route. The preset switcher is a radio group
(roving tabindex, arrows / Home / End); the HUD and Rate toggles use `aria-pressed`. A closed rail
stays mounted but is `inert` + `aria-hidden`, so its 250 ms width animation never traps focus.
Moment rows, speaker chips and rating choices take their accessible name from their visible text
(WCAG 2.5.3); the rating radios are native inputs styled through their labels. Every preset passes
axe (WCAG 2 A/AA, 2.1 A/AA) in both themes (`e2e/screening-v2.spec.ts`).

### Screening Room layout (P16)

- **Presets** remember their own view (rail open, timeline height, HUD, face boxes, panel docks and
  order, track visibility and order). Watch: video, the emotion ribbon and subtitles; Analyze:
  everything; Audio, Songs and Faces: their own panels and tracks. Switching animates the rail
  width (`grid-template-columns`) and timeline height (`duration-slow`, `ease-out`), and the rail
  content fades in. "Reset this layout" (⋯ menu) restores a preset's defaults.
- **Live HUD** (top left of the video): a glass pill (`bg-black/45`, `backdrop-blur-md`) with an
  intensity ring in the family colour, the family and its number, the nuance and the speaking
  person's avatar. It hides after 3.5 s without pointer movement or a change of reading.
- **Emotion ribbon** (Watch): one dominant family per bucket in the §3 palette, moment ticks above
  it; a slider (click, drag, ←/→ ±10 s) with a hover tooltip.
- **Moments feed**: filter chips per category, a virtualised list that follows playback (only its
  own scroll moves, never the rail), sentence-case labels, strength as 1–3 dots.
- **Feedback card**: intensity 1–5 (Flat … Overwhelming), a 3-column family grid, nuance, note;
  the model's reading sits next to yours with ok/warn badges; the annotations sheet exports CSV
  or JSON.
- Deep links: `?t=` (seconds), `?scene=` and `?song=` (1-based, as shown in the UI), `?preset=`.


## 8. Components (`src/components/ui`)

| Component | Notes |
|---|---|
| `Button` | `primary · secondary · outline · ghost · danger · link`; `sm/md/lg`; `loading`; `asChild` for links |
| `IconButton` | Requires `label` (the accessible name and tooltip); optional `shortcut` |
| `Input`, `Field` | Leading/trailing slots; `invalid`; `Field` wires the label, hint and error ids |
| `Select` | Radix Select; `label` for icon-only contexts; `leading` icon |
| `Tabs` | Radix Tabs, pill style |
| `Tooltip` | Hints only, never essential info; supports a `shortcut` |
| `Popover` | Radix Popover on `surface-3` |
| `Dialog` | Glass panel, required `title`, optional `description`/`footer`, sizes `sm/md/lg` |
| `Sheet` | Side panel (a dialog anchored left/right) |
| `Toast` / `Toaster` | `toast()`, `toast.success/warning/error`, optional action; Radix live region |
| `Badge` | Tones `neutral · accent · ok · warn · bad · info · outline` |
| `EmotionChip` | Icon + label (+ nuance) + intensity bar + value |
| `EmotionIcon` | The family icon (the secondary encoding) |
| `ScoreRing` | Animated 0–100 ring; bands ≥80 Excellent (ok), ≥65 Good (accent), ≥50 Mixed (warn), else Weak (bad) |
| `Sparkline` | 2 px line, soft area, peak dot; requires a `label` |
| `Meter` | Bounded bar with a formatted value |
| `Skeleton` | Shimmer placeholder |
| `EmptyState` | Icon, title, description, action |
| `Kbd` | Key cap; `MOD` = ⌘ on Apple, Ctrl elsewhere |
| `DataTable` | Sortable (client or controlled/server), virtualized (TanStack Virtual), keyboard rows |
| `Card` (+ `CardHeader/Title/Description/Body`) | `interactive` adds lift and shadow |
| `Timecode` | Tabular `h:mm:ss[:ff]`; becomes a seek button with `onSeek` |
| `Avatar` | Face thumbnail or initials, lead badge (crown for #1), speaking pulse |
| `Menu` (+ `MenuItem/CheckboxItem/RadioGroup/RadioItem/Label/Separator`) | Radix DropdownMenu on `surface-3`; used for the timeline's Tracks and Follow menus and the panel `…` menus |

Audience picker (P25): `src/features/outlook/persona-select.tsx`, an editable ARIA combobox (arrows,
Home / End, type to filter, Enter, Escape; focus stays in the input). Used by Outlook and Compare.

Track record (P26): `src/features/personas/track-record.tsx`. `OverlayChart` takes `labels` for an x
axis that is not story time (months). `AlertList` is the warning banner on the persona page and the
Analysis Monitor: `warn/15` with `ink` text and an underlined `ink` link (accent text fails AA there).

Library-specific pieces live in `src/features/library/`: `MovieCard`, `MoviePoster` (TMDB art, or
generated key art from the movie's dominant emotions), `EmotionMix` (stacked share bar + legend),
`StatusBadge`, `AnalyzeDialog`.

Screening Room pieces:
- `src/features/player/`: the player, its controls and the overlay registry.
- `src/features/timeline/`: the engine, the track registry and the track types `segments · lanes ·
  markers · ticks · line · area · stream · waveform · filmstrip`. The P05 tracks:
  - **Scenes**: blocks in alternating neutral tones. The colour becomes the dominant emotion once
    P11 exists.
  - **Shots**: `ticks`, a hairline per cut. Dissolves and fades get a taller `accent` tick. Hover
    shows the shot and how it began.
  - **Credits**: regions for the opening credits, the title card and the end credits.
- `src/features/screening-room/`: the rail and dock, the panel registry and the panels.

Later prompts add tracks with `registerTrack()`, rail panels with `registerPanel()` and video
overlays with `registerOverlay()`. They do not edit the page.

### Synced players (P27)

`features/studio/players.tsx` plays two to four clips on one clock: one play button, one seek bar
(arrow keys work on it), and sound from one clip at a time. Clips line up on their start or on their
key moment, so the time can read as minus. Each clip carries its comparison-series mark (3a), and
the engagement chart below uses the same one. Used for takes and for a clip beside its reference.

## 9. Themes

Dark is the default and light is the alternative, toggled in the top bar or the ⌘K palette and
persisted in `localStorage` (`amm-ui`). An inline script in `index.html` applies the class before
first paint (no flash). `<ThemeScope theme="light">` re-themes a subtree, as in the gallery, and
`useTheme()` returns the nearest scope for JS-computed colors. Light mode is not an automatic
inversion: every token and emotion color has its own light value, validated against light surfaces.
Generated posters stay dark in both themes, because they are artwork.

## 10. Adding to the system

1. Need a color? Add a token to `tokens.ts` with both theme values; tests will tell you whether it
   meets AA.
2. Need a component? Build it in `components/ui`, use tokens only, give it an accessible name and
   a keyboard path, add it to `/dev/ui`, and test it in `ui.test.tsx`.
3. Changing an emotion color? Change `emotions.yaml` **and** `emotions.ts`, then re-run `make test`
   (contrast, CVD adjacency and YAML sync are all checked).
