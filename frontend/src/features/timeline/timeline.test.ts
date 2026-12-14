import { describe, expect, it } from 'vitest';

import { applyOrder, timelineLayoutStore } from './layout-store';
import {
  MemorySeriesSource,
  SeriesCache,
  downsampleSeries,
  type SeriesHandle,
} from './series-cache';
import { parseThumbsVtt, thumbAt } from './thumbnails';

describe('layout', () => {
  it('applies the saved order, keeping unplaced tracks in their default slots', () => {
    expect(applyOrder(['a', 'b', 'c', 'd'], ['c', 'a'])).toEqual(['c', 'b', 'a', 'd']);
    expect(applyOrder(['a', 'b'], [])).toEqual(['a', 'b']);
    expect(applyOrder(['a', 'b'], ['x', 'b', 'a'])).toEqual(['b', 'a']);
  });

  it('moves, hides, collapses and clamps heights; namespaces are separate', () => {
    const s = timelineLayoutStore('test-a');
    s.getState().move('c', 0, ['a', 'b', 'c']);
    expect(s.getState().order).toEqual(['c', 'a', 'b']);
    s.getState().setHidden('b', true);
    s.getState().toggleCollapsed('a');
    s.getState().setHeight('a', 5000);
    expect(s.getState().hidden.b).toBe(true);
    expect(s.getState().collapsed.a).toBe(true);
    expect(s.getState().heights.a).toBe(320);
    expect(timelineLayoutStore('test-b').getState().order).toEqual([]);
    s.getState().reset();
    expect(s.getState().order).toEqual([]);
  });
});

describe('series cache', () => {
  const n = 3600 * 4;
  const t = Float64Array.from({ length: n }, (_, i) => i / 4);
  const v = Float64Array.from({ length: n }, (_, i) => Math.sin(i / 100));

  it('downsamples like the backend (aligned power-of-two buckets)', () => {
    const w = downsampleSeries('k', t, { value: v }, 0.25, 100, 1100, 250);
    expect(w.level).toBe(4); // 1000 s / (250 · 0.25 s) = 16 = 2^4
    expect(w.bucket_s).toBe(4);
    expect(w.t[0]).toBe(100);
    expect(w.count.every((c) => c === 16)).toBe(true);
    expect(w.values.value!.max[0]).toBeCloseTo(Math.max(...Array.from(v.slice(400, 416))), 9);
  });

  it('memoizes tiles, falls back to coarser cached levels and reuses tiles when panning', async () => {
    const source = new MemorySeriesSource({ k: { t, columns: { value: v }, dt: 0.25 } });
    const cache = new SeriesCache(source);
    let updates = 0;
    cache.onUpdate(() => updates++);
    const h: SeriesHandle = { key: 'k', columns: ['value'], nativeDt: 0.25, cache };
    cache.prefetchOverview(h, 3600);
    await new Promise((r) => setTimeout(r, 0));
    const coarse = cache.stats.requests;
    expect(coarse).toBeGreaterThan(0);

    const first = cache.window(h, 2, 1000, 1200);
    expect(first.complete).toBe(false);
    expect(first.t.length).toBeGreaterThan(0); // drawn from the overview tile meanwhile
    expect(cache.stats.fallbacks).toBeGreaterThan(0);
    await new Promise((r) => setTimeout(r, 0));
    expect(updates).toBeGreaterThan(1);

    const second = cache.window(h, 2, 1000, 1200);
    expect(second.complete).toBe(true);
    expect(second.bucket).toBe(1);
    const reqs = cache.stats.requests;
    cache.window(h, 2, 1010, 1210); // small pan inside the same tiles
    expect(cache.stats.requests).toBe(reqs);
    // strictly increasing bucket times across tile edges
    expect(second.t.every((x, i) => i === 0 || x > second.t[i - 1]!)).toBe(true);
  });
});

describe('thumbnails', () => {
  it('parses the sprite VTT and resolves sheets relative to it', () => {
    const vtt = [
      'WEBVTT',
      '',
      '00:00:00.000 --> 00:00:02.000',
      'sprite_001.jpg#xywh=0,0,160,68',
      '',
      '00:00:02.000 --> 00:00:04.000',
      'sprite_001.jpg#xywh=160,0,160,68',
      '',
      '00:03:18.000 --> 00:03:20.000',
      'sprite_002.jpg#xywh=0,0,160,68',
    ].join('\n');
    const idx = parseThumbsVtt(vtt, '/api/movies/1/media/sprites/thumbs.vtt');
    expect(idx.thumbs).toHaveLength(3);
    expect(idx.tileW).toBe(160);
    expect(idx.tileH).toBe(68);
    expect(thumbAt(idx, 3)?.x).toBe(160);
    expect(thumbAt(idx, 500)?.url).toBe('/api/movies/1/media/sprites/sprite_002.jpg');
    expect(thumbAt(idx, -1)?.start).toBe(0);
  });
});
