import type { LucideIcon } from 'lucide-react';

import { COLOR_TOKENS } from '@/design/tokens';
import { emotionColor, type EmotionFamilyId, type Theme } from '@/design/emotions';
import type { MovieDetail } from '@/lib/api';

import type { Viewport } from './math';
import type { SeriesCache } from './series-cache';

/* ---------------------------------------------------------------------------------------------
 * Two registries:
 *   - track TYPES: renderers ("segments", "line", "area", "stream", "markers", "lanes", plus the
 *     built-in "waveform" and "filmstrip"). A type draws one row on a canvas.
 *   - track DEFINITIONS: a named track for a movie (id, label, type, data hook). Later prompts add a
 *     track by calling `registerTrack({...})` at module load; it appears in the track picker and
 *     shows up on the timeline as soon as its data exists.
 * ------------------------------------------------------------------------------------------- */

export interface Palette {
  theme: Theme;
  base: string;
  s1: string;
  s2: string;
  s3: string;
  border: string;
  borderStrong: string;
  ink: string;
  muted: string;
  subtle: string;
  accent: string;
  accentFg: string;
  emotion: (f: EmotionFamilyId) => string;
}

const palettes = new Map<Theme, Palette>();
export function palette(theme: Theme): Palette {
  let p = palettes.get(theme);
  if (!p) {
    const c = COLOR_TOKENS[theme];
    p = {
      theme,
      base: c.base,
      s1: c['surface-1'],
      s2: c['surface-2'],
      s3: c['surface-3'],
      border: c.border,
      borderStrong: c['border-strong'],
      ink: c.ink,
      muted: c['ink-muted'],
      subtle: c['ink-subtle'],
      accent: c.accent,
      accentFg: c['accent-fg'],
      emotion: (f) => emotionColor(f, theme),
    };
    palettes.set(theme, p);
  }
  return p;
}

export interface RenderCtx {
  ctx: CanvasRenderingContext2D;
  /** CSS pixels (the context is scaled for devicePixelRatio). */
  width: number;
  height: number;
  view: Viewport;
  duration: number;
  colors: Palette;
  /** Ask for another draw (e.g. an image or a data tile just arrived). */
  invalidate: () => void;
}

export interface TrackType<D = unknown, O = unknown> {
  type: string;
  draw: (rc: RenderCtx, data: D, opts: O) => void;
  /** Hover text for time `t` at `y` px inside the row (shown in the timeline tooltip). */
  hit?: (data: D, opts: O, t: number, y: number, height: number) => string | null;
}

const types = new Map<string, TrackType<never, never>>();

export function registerTrackType<D, O>(def: TrackType<D, O>): void {
  types.set(def.type, def as unknown as TrackType<never, never>);
}
export function getTrackType(type: string): TrackType<unknown, unknown> | undefined {
  return types.get(type) as TrackType<unknown, unknown> | undefined;
}

export type TrackStatus = 'loading' | 'ready' | 'empty' | 'error';

export interface TrackData<D> {
  status: TrackStatus;
  data: D | null;
  /** Short note for the header (e.g. "English · 1,204 cues"). */
  note?: string;
}

/** What a track's data hook gets. `movie` is null in the Timeline lab. */
export interface TrackDataCtx {
  movieId: number;
  movie: MovieDetail | null;
  /** Series tiles for tracks that draw a catalog series (absent in the Timeline lab). */
  seriesCache?: SeriesCache;
}

export interface TrackDef<D = unknown, O = unknown> {
  id: string;
  label: string;
  icon?: LucideIcon;
  type: string;
  /** Default row height in px. */
  height: number;
  /** Sort key for the default order (lower = higher up). */
  order?: number;
  description?: string;
  options?: O;
  /** Hidden until the user turns it on. */
  defaultHidden?: boolean;
  /** Generic track ids this track replaces (e.g. `series:audio.loudness`), so they are not added. */
  claims?: string[];
  /** Hide the row entirely (not just collapse) while its data is empty. Default true. */
  hideWhenEmpty?: boolean;
  /** React hook (called once per row, always the same hook for a given def). */
  useData: (ctx: TrackDataCtx) => TrackData<D>;
}

const defs = new Map<string, TrackDef<never, never>>();
const defListeners = new Set<() => void>();
let defSnapshot: TrackDef[] = [];

export function registerTrack<D, O>(def: TrackDef<D, O>): () => void {
  defs.set(def.id, def as unknown as TrackDef<never, never>);
  defSnapshot = [...defs.values()] as unknown as TrackDef[];
  defSnapshot.sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
  defListeners.forEach((l) => l());
  return () => {
    defs.delete(def.id);
    defSnapshot = defSnapshot.filter((d) => d.id !== def.id);
    defListeners.forEach((l) => l());
  };
}

export function subscribeTracks(l: () => void): () => void {
  defListeners.add(l);
  return () => defListeners.delete(l);
}
export const listTracks = (): TrackDef[] => defSnapshot;
