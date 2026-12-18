/**
 * The fused expressed emotion around the playhead (P11), fetched in fixed 60 s chunks (the
 * current and the next, like the face boxes) and read per step. No React: the Emotion panel
 * polls `at(t)` at a throttled rate.
 */
import type { EmotionFamilyId } from '@/design/emotions';
import type { EmotionSource, EmotionWindow } from '@/lib/api/emotion';

export const EMOTION_CHUNK_S = 60;

export interface SourceMoment {
  share: number;
  family: EmotionFamilyId | null;
  intensity: number | null;
  neutral: number | null;
}

export interface EmotionMoment {
  t: number;
  /** Probability per family (expressed families + boredom), and the neutral share. */
  families: Partial<Record<EmotionFamilyId, number>>;
  neutral: number;
  family: EmotionFamilyId;
  nuance: string;
  /** Nuance shares within every family (each family's shares sum to 1). */
  nuances: Record<EmotionFamilyId, { id: string; share: number }[]>;
  intensity: number;
  valence: number;
  arousal: number;
  confidence: number;
  sources: Partial<Record<EmotionSource, SourceMoment>>;
}

type Fetcher = (from: number, to: number) => Promise<EmotionWindow>;

export class EmotionStore {
  private chunks = new Map<number, 'loading' | 'error' | EmotionWindow>();
  private listeners = new Set<() => void>();
  status: 'idle' | 'ok' | 'missing' = 'idle';

  constructor(private fetcher: Fetcher | null = null) {}

  reset(fetcher: Fetcher | null): void {
    this.fetcher = fetcher;
    this.chunks.clear();
    this.status = 'idle';
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private emit() {
    this.listeners.forEach((l) => l());
  }

  ensure(t: number): void {
    const c = Math.max(0, Math.floor(t / EMOTION_CHUNK_S));
    this.load(c);
    this.load(c + 1);
  }

  private load(c: number): void {
    if (!this.fetcher || this.chunks.has(c)) return;
    this.chunks.set(c, 'loading');
    const fetcher = this.fetcher;
    fetcher(c * EMOTION_CHUNK_S, (c + 1) * EMOTION_CHUNK_S)
      .then((d) => {
        if (this.fetcher !== fetcher) return;
        this.add(c, d);
        this.emit();
      })
      .catch(() => {
        if (this.fetcher === fetcher) this.chunks.set(c, 'error');
      });
  }

  /** Merge a chunk (tests call this directly). */
  add(c: number, d: EmotionWindow): void {
    this.chunks.set(c, d);
    this.status = d.status;
  }

  /** The reading at t, or null (not loaded, no data, or no evidence at that step). */
  at(t: number): EmotionMoment | null {
    const d = this.chunks.get(Math.max(0, Math.floor(t / EMOTION_CHUNK_S)));
    if (!d || typeof d === 'string' || !d.t.length || !d.step_s) return null;
    const i = Math.floor((t - d.t[0]!) / d.step_s + 1e-6);
    if (i < 0 || i >= d.t.length) return null;
    return momentAt(d, i);
  }
}

/** Step `i` of a window as a moment (null where there is no evidence). */
export function momentAt(d: EmotionWindow, i: number): EmotionMoment | null {
  const fi = d.family?.[i];
  const ni = d.nuance?.[i];
  const row = d.probs?.[i];
  if (fi == null || ni == null || !row) return null;
  const families: Partial<Record<EmotionFamilyId, number>> = {};
  let neutral = 0;
  d.families.forEach((f, k) => {
    if (f === 'neutral') neutral = row[k] ?? 0;
    else families[f] = row[k] ?? 0;
  });
  const nuances = {} as Record<EmotionFamilyId, { id: string; share: number }[]>;
  const shares = d.nuance_shares?.[i] ?? [];
  d.nuances.forEach((n, k) => {
    const f = d.families[d.nuance_family?.[k] ?? -1];
    if (!f || f === 'neutral') return;
    (nuances[f] ??= []).push({ id: n, share: shares[k] ?? 0 });
  });
  for (const list of Object.values(nuances)) list.sort((a, b) => b.share - a.share);
  const sources: Partial<Record<EmotionSource, SourceMoment>> = {};
  for (const s of d.sources) {
    const b = d.by_source?.[s];
    const share = b?.share[i] ?? 0;
    if (!b || !share) continue;
    const sf = b.family[i];
    sources[s] = {
      share,
      family: sf != null ? (d.families[sf] as EmotionFamilyId) : null,
      intensity: b.intensity[i] ?? null,
      neutral: b.neutral[i] ?? null,
    };
  }
  return {
    t: d.t[i]!,
    families,
    neutral,
    family: d.families[fi] as EmotionFamilyId,
    nuance: d.nuances[ni]!,
    nuances,
    intensity: d.intensity?.[i] ?? 0,
    valence: d.valence?.[i] ?? 0,
    arousal: d.arousal?.[i] ?? 0,
    confidence: d.confidence?.[i] ?? 0,
    sources,
  };
}
