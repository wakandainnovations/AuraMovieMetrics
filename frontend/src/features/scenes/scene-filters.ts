import type { SceneRow } from '@/lib/api';

/* Scenes Explorer URL state (?type=&fam=&nu=&side=&char=&flag=&score=&min=&max=&q=&sort=&dir=
 * &view=&sel=) and the pure filter / sort over the scenes table. Shareable and back-button
 * friendly like the Library. `sel` is the 1-based scene number, as the UI shows it. */

export const SCORE_KEYS = ['emotion', 'engagement', 'rubric', 'craft', 'memorability', 'novelty', 'skippable'] as const; // prettier-ignore
export type ScoreKey = (typeof SCORE_KEYS)[number];
export const SCORE_LABEL: Record<ScoreKey, string> = {
  emotion: 'Emotion score',
  engagement: 'Engagement',
  rubric: 'Rubric',
  craft: 'Craft',
  memorability: 'Memorability',
  novelty: 'Novelty',
  skippable: 'Skippable',
};
export const FLAGS = ['song', 'fight', 'comedy'] as const;
export type Flag = (typeof FLAGS)[number];
export const SORT_KEYS = ['idx', 'duration', ...SCORE_KEYS] as const;
export type SortKey = (typeof SORT_KEYS)[number];

export interface ScenesSearch {
  type?: string;
  fam?: string;
  nu?: string;
  /** Which emotion the family filter reads: the audience's (default) or what is on screen. */
  side?: 'audience' | 'expressed';
  char?: number;
  flag?: Flag[];
  score?: ScoreKey;
  min?: number;
  max?: number;
  q?: string;
  sort?: SortKey;
  dir?: 'asc' | 'desc';
  view?: 'table' | 'grid';
  sel?: number;
}

const num = (v: unknown, lo: number, hi: number) => {
  const n = Number(v);
  return v != null && v !== '' && Number.isFinite(n) && n >= lo && n <= hi ? n : undefined;
};
const id = (v: unknown) => (typeof v === 'string' && /^[a-z_]{2,40}$/.test(v) ? v : undefined);

/** A change to the URL state: `undefined` clears a param. */
export type ScenesPatch = { [K in keyof ScenesSearch]?: ScenesSearch[K] | undefined };

export function validateScenesSearch(raw: Record<string, unknown>): ScenesSearch {
  const out: ScenesSearch = {};
  const type = id(raw.type);
  if (type) out.type = type;
  const fam = id(raw.fam);
  if (fam) out.fam = fam;
  const nu = id(raw.nu);
  if (nu) out.nu = nu;
  if (raw.side === 'expressed' || raw.side === 'audience') out.side = raw.side;
  const ch = num(raw.char, 1, Number.MAX_SAFE_INTEGER);
  if (ch && Number.isInteger(ch)) out.char = ch;
  const flags = (Array.isArray(raw.flag) ? raw.flag : typeof raw.flag === 'string' ? raw.flag.split(',') : [])
    .filter((f): f is Flag => (FLAGS as readonly unknown[]).includes(f)); // prettier-ignore
  if (flags.length) out.flag = [...new Set(flags)];
  if ((SCORE_KEYS as readonly unknown[]).includes(raw.score)) out.score = raw.score as ScoreKey;
  const min = num(raw.min, 0, 100);
  if (min != null) out.min = min;
  const max = num(raw.max, 0, 100);
  if (max != null) out.max = max;
  if (typeof raw.q === 'string' && raw.q.trim()) out.q = raw.q.slice(0, 80);
  if ((SORT_KEYS as readonly unknown[]).includes(raw.sort)) out.sort = raw.sort as SortKey;
  if (raw.dir === 'asc' || raw.dir === 'desc') out.dir = raw.dir;
  if (raw.view === 'grid' || raw.view === 'table') out.view = raw.view;
  const sel = num(raw.sel, 1, 100000);
  if (sel && Number.isInteger(sel)) out.sel = sel;
  return out;
}

export function scoreOf(r: SceneRow, k: ScoreKey | 'duration' | 'idx'): number | null {
  if (k === 'idx') return r.idx;
  if (k === 'duration') return r.duration_s;
  if (k === 'engagement') return r.engagement.mean;
  return r.scores[k];
}

export function hasFilters(s: ScenesSearch): boolean {
  return !!(s.type || s.fam || s.nu || s.char || s.flag?.length || s.min != null || s.max != null || s.q); // prettier-ignore
}

export function filterScenes(rows: readonly SceneRow[], s: ScenesSearch): SceneRow[] {
  const side = s.side ?? 'audience';
  const key = s.score ?? 'emotion';
  const needle = s.q?.trim().toLowerCase();
  const out = rows.filter((r) => {
    if (s.type && !r.types.some((t) => t.type === s.type)) return false;
    const emo = r[side];
    if (s.fam && emo.family !== s.fam) return false;
    if (s.nu && emo.nuance !== s.nu) return false;
    if (s.char && !r.characters.some((c) => c.id === s.char)) return false;
    if (s.flag?.length && !s.flag.every((f) => r.flags[f])) return false;
    if (s.min != null || s.max != null) {
      const v = scoreOf(r, key);
      if (v == null) return false;
      if (s.min != null && v < s.min) return false;
      if (s.max != null && v > s.max) return false;
    }
    if (needle) {
      const hay = `${r.summary ?? ''} ${r.location ?? ''} ${r.types.map((t) => t.label).join(' ')} ${r.characters.map((c) => c.name).join(' ')}`.toLowerCase(); // prettier-ignore
      if (!hay.includes(needle)) return false;
    }
    return true;
  });
  const sk = s.sort ?? 'idx';
  const dir = (s.dir ?? (sk === 'idx' ? 'asc' : 'desc')) === 'asc' ? 1 : -1;
  return out.sort((a, b) => {
    const va = scoreOf(a, sk);
    const vb = scoreOf(b, sk);
    if (va == null && vb == null) return a.idx - b.idx;
    if (va == null) return 1;
    if (vb == null) return -1;
    return va === vb ? a.idx - b.idx : (va - vb) * dir;
  });
}
