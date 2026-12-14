import { describe, expect, it } from 'vitest';

import {
  buildIntervalIndex,
  buildPeakMipmap,
  centerOn,
  clampViewport,
  followViewport,
  formatTick,
  frameIndex,
  frameTime,
  itemAt,
  ladderLevel,
  levelForView,
  nextBoundary,
  panBy,
  peaksPerPixel,
  prevBoundary,
  shuttle,
  snapToFrame,
  span,
  stackSilhouette,
  tickStep,
  ticks,
  tilesFor,
  timeToX,
  TILE_BUCKETS,
  visibleRange,
  xToTime,
  zoomAround,
} from './math';

const FILM = 3 * 3600; // a 3 h film

describe('viewport', () => {
  it('clamps to the film and to the minimum span', () => {
    expect(clampViewport({ start: -50, end: 100 }, FILM)).toEqual({ start: 0, end: 150 });
    expect(clampViewport({ start: FILM - 10, end: FILM + 90 }, FILM)).toEqual({
      start: FILM - 100,
      end: FILM,
    });
    expect(clampViewport({ start: 10, end: 10.5 }, FILM)).toEqual({ start: 10, end: 12 });
    expect(clampViewport({ start: 0, end: 1e9 }, FILM)).toEqual({ start: 0, end: FILM });
    // a film shorter than the minimum span shows all of it
    expect(clampViewport({ start: 0, end: 1 }, 1.5)).toEqual({ start: 0, end: 1.5 });
    expect(clampViewport({ start: NaN, end: NaN }, FILM)).toEqual({ start: 0, end: FILM });
  });

  it('zooms around an anchor that stays put on screen', () => {
    const v = { start: 1000, end: 2000 };
    const anchor = 1250; // 25% across
    const z = zoomAround(v, 0.5, anchor, FILM);
    expect(span(z)).toBe(500);
    expect(timeToX(anchor, z, 1000)).toBeCloseTo(timeToX(anchor, v, 1000));
    // zooming out past the film clamps to the full film
    expect(zoomAround(v, 1e6, anchor, FILM)).toEqual({ start: 0, end: FILM });
  });

  it('zooms from the full film down to a 2 s window and back', () => {
    let v = { start: 0, end: FILM };
    const anchor = 5432.1;
    for (let i = 0; i < 60; i++) v = zoomAround(v, 0.8, anchor, FILM);
    expect(span(v)).toBeCloseTo(2, 6);
    expect(v.start).toBeLessThanOrEqual(anchor);
    expect(v.end).toBeGreaterThanOrEqual(anchor);
    for (let i = 0; i < 80; i++) v = zoomAround(v, 1.25, anchor, FILM);
    expect(v).toEqual({ start: 0, end: FILM });
  });

  it('pans within bounds and centers', () => {
    expect(panBy({ start: 10, end: 20 }, -50, FILM)).toEqual({ start: 0, end: 10 });
    expect(panBy({ start: 10, end: 20 }, 5, FILM)).toEqual({ start: 15, end: 25 });
    expect(centerOn(100, 10, FILM)).toEqual({ start: 95, end: 105 });
    expect(centerOn(1, 10, FILM)).toEqual({ start: 0, end: 10 });
  });

  it('maps time and pixels both ways', () => {
    const v = { start: 100, end: 200 };
    expect(timeToX(150, v, 800)).toBe(400);
    expect(xToTime(400, v, 800)).toBe(150);
    expect(xToTime(timeToX(123.456, v, 1234), v, 1234)).toBeCloseTo(123.456, 9);
  });

  it('follows the playhead by page or smoothly', () => {
    const v = { start: 0, end: 100 };
    expect(followViewport(v, 50, 'page', FILM)).toBe(v); // inside: untouched (no redraw)
    expect(followViewport(v, 101, 'page', FILM)).toEqual({ start: 96, end: 196 });
    expect(followViewport(v, 101, 'off', FILM)).toBe(v);
    expect(followViewport(v, 500, 'smooth', FILM)).toEqual({ start: 470, end: 570 });
    expect(followViewport(v, FILM, 'page', FILM)).toEqual({ start: FILM - 100, end: FILM });
  });
});

describe('ruler ticks', () => {
  it('picks a readable step for any zoom', () => {
    expect(tickStep(FILM, 1200)).toBe(900); // 3 h at 1200 px → 15 min labels
    expect(tickStep(2, 1200)).toBe(0.2); // 2 s window → 0.2 s labels
    expect(tickStep(60, 1200)).toBe(5);
    expect(tickStep(0, 1200)).toBe(1);
  });

  it('generates aligned major/minor ticks without float drift', () => {
    const t = ticks({ start: 3599.95, end: 3602.05 }, 1200);
    expect(t.step).toBe(0.2);
    expect(t.major[0]).toBe(3600);
    expect(t.major).toContain(3601);
    expect(t.major.every((x) => Math.abs(x / 0.2 - Math.round(x / 0.2)) < 1e-6)).toBe(true);
    const all = [...t.major, ...t.minor].sort((a, b) => a - b);
    expect(all[0]).toBeGreaterThanOrEqual(3599.95);
    expect(all[all.length - 1]).toBeLessThanOrEqual(3602.05);
    const full = ticks({ start: 0, end: FILM }, 1200);
    expect(full.major).toEqual(Array.from({ length: 13 }, (_, i) => i * 900));
  });

  it('formats tick labels', () => {
    expect(formatTick(3725, 60)).toBe('1:02:05');
    expect(formatTick(65, 5)).toBe('1:05');
    expect(formatTick(65.4, 0.2)).toBe('1:05.4');
    expect(formatTick(59.99999, 0.1)).toBe('1:00.0');
  });
});

describe('interval index', () => {
  const shots = Array.from({ length: 2000 }, (_, i) => ({ start_s: i * 5, end_s: i * 5 + 5 }));
  const idx = buildIntervalIndex(shots);

  it('finds visible items with binary search', () => {
    const [i0, i1] = visibleRange(idx, 102, 117);
    expect([i0, i1]).toEqual([20, 24]);
    expect(visibleRange(idx, 1e6, 1e6 + 10)).toEqual([2000, 2000]);
  });

  it('handles overlapping intervals (long items stay visible)', () => {
    const items = [
      { start_s: 0, end_s: 1000 }, // a long one
      { start_s: 10, end_s: 12 },
      { start_s: 500, end_s: 501 },
      { start_s: 900, end_s: 905 },
    ];
    const ix = buildIntervalIndex(items);
    const [i0, i1] = visibleRange(ix, 600, 700);
    const hits = items.slice(i0, i1).filter((s) => s.end_s > 600 && s.start_s < 700);
    expect(hits).toEqual([items[0]]);
    expect(itemAt(ix, 11)).toBe(1);
    expect(itemAt(ix, 600)).toBe(0);
    expect(itemAt(ix, 2000)).toBe(-1);
  });

  it('steps between boundaries (←/→ by shot)', () => {
    const starts = idx.starts;
    expect(nextBoundary(starts, 12)).toBe(15);
    expect(nextBoundary(starts, 15)).toBe(20); // sitting on a cut → the next one
    expect(prevBoundary(starts, 12)).toBe(10);
    expect(prevBoundary(starts, 10.1)).toBe(5); // just after a cut → the previous cut
    expect(prevBoundary(starts, 0.1)).toBeNull();
    expect(nextBoundary(starts, 9999)).toBeNull();
  });
});

describe('frames', () => {
  it('snaps to the middle of a frame so seeks are frame-exact', () => {
    expect(frameIndex(1, 24)).toBe(24);
    expect(frameIndex(frameTime(24, 24), 24)).toBe(24);
    expect(frameTime(0, 25)).toBeCloseTo(0.02);
    expect(frameIndex(snapToFrame(10.0001, 23.976), 23.976)).toBe(frameIndex(10.0001, 23.976));
    // stepping forward/back by one frame round-trips at awkward rates
    for (const fps of [23.976, 24, 25, 29.97, 30, 60]) {
      for (const n of [0, 1, 1439, 215_999]) {
        expect(frameIndex(frameTime(n, fps), fps)).toBe(n);
      }
    }
  });
});

describe('J/K/L shuttle', () => {
  it('speeds up, slows down, reverses and stops', () => {
    expect(shuttle(0, 'l')).toBe(1);
    expect(shuttle(1, 'l')).toBe(2);
    expect(shuttle(8, 'l')).toBe(8);
    expect(shuttle(4, 'j')).toBe(2);
    expect(shuttle(1, 'j')).toBe(-1);
    expect(shuttle(-1, 'j')).toBe(-2);
    expect(shuttle(-2, 'l')).toBe(-1);
    expect(shuttle(-1, 'l')).toBe(1);
    expect(shuttle(4, 'k')).toBe(0);
    expect(shuttle(0, 'j')).toBe(-1);
  });
});

describe('series ladder', () => {
  it('matches the backend rules', () => {
    expect(ladderLevel(3600, 1000, 0.5)).toBe(3);
    expect(ladderLevel(100, 1000, 1)).toBe(0);
    expect(ladderLevel(4001, 1000, 1)).toBe(3);
    expect(ladderLevel(10, 5, 0)).toBe(0);
  });

  it('tiles are fixed windows that cover the view', () => {
    const dt = 0.25;
    const level = levelForView({ start: 1000, end: 2000 }, 1000, dt);
    expect(level).toBe(3); // 1000 s / (500 buckets · 0.25 s) = 8 → 2^3
    const tiles = tilesFor(1000, 2000, level, dt);
    const tileS = dt * 2 ** level * TILE_BUCKETS;
    expect(tiles[0]!.from).toBeLessThanOrEqual(1000);
    expect(tiles[tiles.length - 1]!.to).toBeGreaterThanOrEqual(2000);
    expect(tiles.every((t) => Math.abs(t.to - t.from - tileS) < 1e-9)).toBe(true);
    // panning reuses tiles
    const panned = tilesFor(1100, 2100, level, dt).map((t) => t.index);
    expect(panned.filter((i) => tiles.some((t) => t.index === i)).length).toBeGreaterThan(0);
  });
});

describe('waveform mipmap', () => {
  const peaksPerS = 50;
  const seconds = 3 * 3600;
  const n = peaksPerS * seconds;
  const data = new Int8Array(n * 2);
  for (let i = 0; i < n; i++) {
    const amp = i === 123_456 ? 127 : Math.round(20 + 10 * Math.sin(i / 500));
    data[2 * i] = -amp;
    data[2 * i + 1] = amp;
  }
  const levels = buildPeakMipmap(data, peaksPerS);

  it('builds halving levels down to ~1k peaks', () => {
    expect(levels[0]!.min.length).toBe(n);
    expect(levels[1]!.rate).toBe(25);
    expect(levels[levels.length - 1]!.min.length).toBeLessThanOrEqual(1024);
  });

  it('keeps transients at every zoom and costs O(width)', () => {
    const tPeak = 123_456 / peaksPerS;
    for (const v of [
      { start: 0, end: seconds },
      { start: tPeak - 30, end: tPeak + 30 },
      { start: tPeak - 1, end: tPeak + 1 },
    ]) {
      const px = peaksPerPixel(levels, v, 1200);
      expect(px.max.length).toBe(1200);
      expect(Math.max(...px.max)).toBeCloseTo(127 / 128);
    }
    const t0 = performance.now();
    for (let i = 0; i < 100; i++) peaksPerPixel(levels, { start: 0, end: seconds }, 1600);
    expect((performance.now() - t0) / 100).toBeLessThan(4); // ms per full-film redraw
  });

  it('leaves columns outside the audio empty', () => {
    const px = peaksPerPixel(levels, { start: seconds - 1, end: seconds + 1 }, 100);
    expect(px.has[10]).toBe(1);
    expect(px.has[90]).toBe(0);
  });
});

describe('stream stacking', () => {
  it('centers layers on the midline in the given order', () => {
    const { y0, y1, maxTotal } = stackSilhouette([
      [1, 2, null],
      [3, 0, 4],
    ]);
    expect(maxTotal).toBe(4);
    expect(Array.from(y0[0]!)).toEqual([-2, -1, -2]);
    expect(Array.from(y1[0]!)).toEqual([-1, 1, -2]);
    expect(Array.from(y1[1]!)).toEqual([2, 1, 2]);
  });
});
