/**
 * Face boxes for the player overlay (P09): fetched in fixed 60 s chunks around the playhead (the
 * current and the next chunk, so playback never waits), kept per track, and **interpolated**
 * between the 4-per-second samples so a box glides with the face at 60 fps instead of jumping.
 *
 * A sample is shown when the playhead is between two samples of its track that are at most
 * `maxGapSamples` apart (linear interpolation), or for one sample period after a lone one. Tracks
 * never cross a cut, so a box never slides from one shot into the next.
 *
 * Each sample also carries P(speaking) from the active-speaker stage (P10): `speaking` is the
 * value of the sample the playhead is in (null where not scored: no dialogue), and the face's
 * expressed emotion (P11, null where the face was not read: small, blurred, profile).
 *
 * No React here: the overlay's draw loop calls `at(t)` every frame.
 */
import type { FaceEmotion } from '@/lib/api/emotion';
import type { FaceBoxes } from '@/lib/api/faces';

export const CHUNK_S = 60;

export interface CharacterLabel {
  label: string;
  rank: number | null;
  isLead: boolean;
  role: string | null;
}

export interface BoxAt {
  track: number;
  box: [number, number, number, number];
  characterId: number | null;
  character: CharacterLabel | null;
  /** P(speaking) now (P10), null where not scored. */
  speaking: number | null;
  /** The face's expressed emotion now (P11), null where not read. */
  emotion: FaceEmotion | null;
}

/** P(speaking) at or above this shows the "speaking now" pulse. */
export const SPEAKING_P = 0.5;
/** While the current line is attributed to someone on screen, another face only counts as
 * speaking at this P (overlapping speech): a reacting face is a common false positive. */
export const OVERLAP_P = 0.9;

interface TrackSamples {
  t: number[];
  box: [number, number, number, number][];
  sp: (number | null)[];
  em: (FaceEmotion | null)[];
  characterId: number | null;
}

type Fetcher = (from: number, to: number) => Promise<FaceBoxes>;

export class FaceBoxStore {
  private chunks = new Map<number, 'loading' | 'error' | number[]>(); // chunk → track ids
  private tracks = new Map<number, TrackSamples>();
  private fps = 4;
  private listeners = new Set<() => void>();
  characters = new Map<number, CharacterLabel>();
  maxGapSamples = 2.5;

  constructor(private fetcher: Fetcher | null = null) {}

  /** Point the store at another movie (or refetch after a cluster edit). */
  reset(fetcher: Fetcher | null): void {
    this.fetcher = fetcher;
    this.chunks.clear();
    this.tracks.clear();
  }

  setCharacters(chars: Map<number, CharacterLabel>): void {
    this.characters = chars;
    this.emit();
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private emit() {
    this.listeners.forEach((l) => l());
  }

  /** Load the chunk holding t and the next one (no-op when cached or in flight). */
  ensure(t: number): void {
    const c = Math.max(0, Math.floor(t / CHUNK_S));
    this.load(c);
    this.load(c + 1);
    if (t - c * CHUNK_S < 2 && c > 0) this.load(c - 1);
  }

  private load(c: number): void {
    if (!this.fetcher || this.chunks.has(c)) return;
    this.chunks.set(c, 'loading');
    const fetcher = this.fetcher;
    fetcher(c * CHUNK_S, (c + 1) * CHUNK_S)
      .then((d) => {
        if (this.fetcher !== fetcher) return; // reset meanwhile
        this.add(c, d);
        this.emit();
      })
      .catch(() => {
        if (this.fetcher === fetcher) this.chunks.set(c, 'error');
      });
  }

  /** Merge a chunk's samples (tests call this directly). */
  add(c: number, d: FaceBoxes): void {
    if (d.fps) this.fps = d.fps;
    const ids = new Set<number>();
    for (let i = 0; i < d.t.length; i++) {
      const tr = d.track[i]!;
      ids.add(tr);
      let s = this.tracks.get(tr);
      if (!s) {
        s = {
          t: [],
          box: [],
          sp: [],
          em: [],
          characterId: d.tracks[String(tr)]?.character_id ?? null,
        };
        this.tracks.set(tr, s);
      }
      const t = d.t[i]!;
      const at = upper(s.t, t);
      if (s.t[at - 1] === t) continue; // already have it (overlapping fetch)
      s.t.splice(at, 0, t);
      s.box.splice(at, 0, d.box[i]!);
      s.sp.splice(at, 0, d.speaking?.[i] ?? null);
      s.em.splice(at, 0, d.emotion?.[i] ?? null);
    }
    this.chunks.set(c, [...ids]);
  }

  /** Who the transcript says is speaking at t (set by the On Screen panel). */
  lineSpeaker: ((t: number) => number | null) | null = null;

  /** Characters whose face is seen speaking at t: P(speaking) ≥ SPEAKING_P, and, while the
   * current line's speaker is on screen, only them (others need OVERLAP_P). */
  speakingAt(t: number, boxes: BoxAt[] = this.at(t)): Set<number> {
    const line = this.lineSpeaker?.(t) ?? null;
    const lineOn = line != null && boxes.some((b) => b.characterId === line);
    const out = new Set<number>();
    for (const b of boxes) {
      if (b.characterId == null) continue;
      const p = b.speaking ?? 0;
      if (p >= (lineOn && b.characterId !== line ? OVERLAP_P : SPEAKING_P)) out.add(b.characterId);
    }
    return out;
  }

  loaded(t: number): boolean {
    return Array.isArray(this.chunks.get(Math.floor(t / CHUNK_S)));
  }

  /** Boxes on screen at t, interpolated. */
  at(t: number): BoxAt[] {
    const c = Math.floor(t / CHUNK_S);
    const ids = new Set<number>();
    for (const k of [c - 1, c]) {
      const v = this.chunks.get(k);
      if (Array.isArray(v)) v.forEach((x) => ids.add(x));
    }
    const dt = 1 / this.fps;
    const out: BoxAt[] = [];
    for (const id of ids) {
      const s = this.tracks.get(id);
      if (!s?.t.length) continue;
      const box = interpolate(s.t, s.box, t, dt, this.maxGapSamples);
      if (!box) continue;
      const k = upper(s.t, t) - 1;
      out.push({
        track: id,
        box,
        characterId: s.characterId,
        character: s.characterId != null ? (this.characters.get(s.characterId) ?? null) : null,
        speaking: k >= 0 ? (s.sp[k] ?? null) : null,
        emotion: k >= 0 ? (s.em[k] ?? null) : null,
      });
    }
    return out;
  }
}

function upper(arr: number[], x: number): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const m = (lo + hi) >>> 1;
    if (arr[m]! > x) hi = m;
    else lo = m + 1;
  }
  return lo;
}

/** The box at t from a track's samples (see the module doc), or null. */
export function interpolate(
  ts: number[],
  boxes: [number, number, number, number][],
  t: number,
  dt: number,
  maxGapSamples: number,
): [number, number, number, number] | null {
  const i = upper(ts, t); // ts[i-1] <= t < ts[i]
  const a = i - 1;
  if (a >= 0 && i < ts.length && ts[i]! - ts[a]! <= maxGapSamples * dt + 1e-6) {
    const f = (t - ts[a]!) / (ts[i]! - ts[a]!);
    const p = boxes[a]!;
    const q = boxes[i]!;
    return [p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1]),
            p[2] + f * (q[2] - p[2]), p[3] + f * (q[3] - p[3])]; // prettier-ignore
  }
  // a sample holds for one sample period (a track's span ends at its last sample + 1/fps)
  if (a >= 0 && t - ts[a]! < dt - 1e-6) return boxes[a]!;
  return null;
}
