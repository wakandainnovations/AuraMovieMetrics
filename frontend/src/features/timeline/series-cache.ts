import { fetchSeries, type SeriesWindow } from '@/lib/api';

import { ladderLevel, TILE_BUCKETS, tilesFor } from './math';

/**
 * Memoized series windows. A view at zoom level L is covered by fixed tiles (TILE_BUCKETS buckets
 * of `native_dt · 2^L`), so panning and re-zooming reuse what is already loaded. While a tile is in
 * flight, the draw falls back to any coarser cached tile over the same span, so tracks never blank.
 */
export interface SeriesSource {
  fetchTile(key: string, level: number, from: number, to: number): Promise<SeriesWindow>;
}

export interface SeriesHandle {
  key: string;
  columns: string[];
  nativeDt: number;
  /** y domain; defaults to the catalog summary min/max. */
  domain?: [number, number];
  cache: SeriesCache;
}

type Entry =
  | { status: 'loading'; promise: Promise<void> }
  | { status: 'ready'; data: SeriesWindow }
  | { status: 'error' };

export interface ResolvedWindow {
  t: number[];
  bucket: number;
  values: Record<
    string,
    { min: (number | null)[]; max: (number | null)[]; mean: (number | null)[] }
  >;
  /** Every tile was available at the requested level. */
  complete: boolean;
}

export class SeriesCache {
  private tiles = new Map<string, Entry>();
  private listeners = new Set<() => void>();
  stats = { requests: 0, hits: 0, fallbacks: 0 };

  constructor(
    private readonly source: SeriesSource,
    private readonly maxTiles = 800,
  ) {}

  onUpdate(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  get size() {
    return this.tiles.size;
  }

  private k(key: string, level: number, i: number) {
    return `${key}|${level}|${i}`;
  }

  private request(key: string, level: number, index: number, from: number, to: number) {
    const id = this.k(key, level, index);
    if (this.tiles.has(id)) return;
    this.stats.requests++;
    const promise = this.source
      .fetchTile(key, level, from, to)
      .then((data) => {
        this.tiles.set(id, { status: 'ready', data });
        this.evict();
      })
      .catch(() => {
        this.tiles.set(id, { status: 'error' });
      })
      .finally(() => this.listeners.forEach((l) => l()));
    this.tiles.set(id, { status: 'loading', promise });
  }

  private evict() {
    // Map keeps insertion order: drop the oldest ready tiles beyond the cap
    for (const [k, v] of this.tiles) {
      if (this.tiles.size <= this.maxTiles) break;
      if (v.status !== 'loading') this.tiles.delete(k);
    }
  }

  private ready(key: string, level: number, i: number): SeriesWindow | null {
    const e = this.tiles.get(this.k(key, level, i));
    if (e?.status !== 'ready') return null;
    // refresh LRU position
    this.tiles.delete(this.k(key, level, i));
    this.tiles.set(this.k(key, level, i), e);
    return e.data;
  }

  /** Buckets covering [t0, t1) at `level` (falling back to coarser cached levels per tile). */
  window(h: SeriesHandle, level: number, t0: number, t1: number, maxLevel = 30): ResolvedWindow {
    const out: ResolvedWindow = {
      t: [],
      bucket: h.nativeDt * 2 ** level,
      values: {},
      complete: true,
    };
    for (const c of h.columns) out.values[c] = { min: [], max: [], mean: [] };
    const tiles = tilesFor(t0, t1, level, h.nativeDt);
    let lastT = -Infinity;
    for (const tile of tiles) {
      let win = this.ready(h.key, level, tile.index);
      if (win) this.stats.hits++;
      else {
        this.request(h.key, level, tile.index, tile.from, tile.to);
        out.complete = false;
        // coarser fallback: tile index at level L' that contains this tile's start
        for (let l = level + 1; l <= maxLevel && !win; l++) {
          const tileS = h.nativeDt * 2 ** l * TILE_BUCKETS;
          win = this.ready(h.key, l, Math.floor(tile.from / tileS));
          if (win) {
            this.stats.fallbacks++;
            out.bucket = Math.max(out.bucket, win.bucket_s);
          }
        }
      }
      if (!win) continue;
      for (let i = 0; i < win.t.length; i++) {
        const t = win.t[i]!;
        if (t < tile.from - 1e-9 || t >= tile.to - 1e-9 || t <= lastT) continue;
        if (t + win.bucket_s < t0 || t > t1) continue;
        out.t.push(t);
        lastT = t;
        for (const c of h.columns) {
          const v = win.values[c];
          const o = out.values[c]!;
          o.min.push(v?.min[i] ?? null);
          o.max.push(v?.max[i] ?? null);
          o.mean.push(v?.mean[i] ?? null);
        }
      }
    }
    return out;
  }

  /** Warm the coarsest useful level for the whole film (one or two tiles). */
  prefetchOverview(h: SeriesHandle, duration: number) {
    const level = ladderLevel(duration, TILE_BUCKETS, h.nativeDt);
    for (const tile of tilesFor(0, duration, level, h.nativeDt))
      this.request(h.key, level, tile.index, tile.from, tile.to);
  }
}

/** Fetches tiles from GET /api/movies/{id}/series (resolution = TILE_BUCKETS → exact level). */
export class ApiSeriesSource implements SeriesSource {
  constructor(private readonly movieId: number) {}
  async fetchTile(key: string, _level: number, from: number, to: number) {
    const res = await fetchSeries(this.movieId, {
      keys: [key],
      from,
      to,
      resolution: TILE_BUCKETS,
    });
    const w = res.series[0];
    if (!w) throw new Error(`series ${key} missing`);
    return w;
  }
}

/** In-memory series (Timeline lab, mocks): same bucketing as the backend. */
export class MemorySeriesSource implements SeriesSource {
  constructor(
    private readonly data: Record<
      string,
      { t: Float64Array | number[]; columns: Record<string, Float64Array | number[]>; dt: number }
    >,
    private readonly latencyMs = 0,
  ) {}

  async fetchTile(key: string, _level: number, from: number, to: number) {
    const d = this.data[key];
    if (!d) throw new Error(`series ${key} missing`);
    if (this.latencyMs) await new Promise((r) => setTimeout(r, this.latencyMs));
    return downsampleSeries(key, d.t, d.columns, d.dt, from, to, TILE_BUCKETS);
  }
}

/** TypeScript twin of `amm.services.series.downsample` (used by the mock API and the lab). */
export function downsampleSeries(
  key: string,
  t: ArrayLike<number>,
  columns: Record<string, ArrayLike<number>>,
  dt: number,
  from: number,
  to: number,
  maxBuckets: number,
): SeriesWindow {
  const level = ladderLevel(to - from, maxBuckets, dt);
  const bucket = dt * 2 ** level;
  const names = Object.keys(columns);
  const out: SeriesWindow = {
    key,
    resolution_hz: 1 / dt,
    bucket_s: bucket,
    level,
    columns: names,
    t: [],
    count: [],
    values: Object.fromEntries(names.map((n) => [n, { min: [], max: [], mean: [] }])),
  };
  let lo = 0;
  let hi = t.length;
  while (lo < hi) {
    const m = (lo + hi) >>> 1;
    if (t[m]! < from) lo = m + 1;
    else hi = m;
  }
  let i = lo;
  while (i < t.length && t[i]! < to) {
    const b = Math.floor(t[i]! / bucket + 1e-9);
    let j = i;
    while (j < t.length && t[j]! < to && Math.floor(t[j]! / bucket + 1e-9) === b) j++;
    out.t.push(Number((b * bucket).toFixed(9)));
    out.count.push(j - i);
    for (const n of names) {
      const col = columns[n]!;
      let mn = Infinity;
      let mx = -Infinity;
      let sum = 0;
      let ok = 0;
      for (let k = i; k < j; k++) {
        const v = col[k]!;
        if (!Number.isFinite(v)) continue;
        ok++;
        sum += v;
        if (v < mn) mn = v;
        if (v > mx) mx = v;
      }
      const s = out.values[n]!;
      s.min.push(ok ? mn : null);
      s.max.push(ok ? mx : null);
      s.mean.push(ok ? sum / ok : null);
    }
    i = j;
  }
  return out;
}
