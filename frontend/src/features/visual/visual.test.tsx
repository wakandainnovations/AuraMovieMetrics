import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { PlayerProvider } from '@/features/player/context';
import { getTrackType, listTracks, palette } from '@/features/timeline/registry';
import {
  MemorySeriesSource,
  SeriesCache,
  type SeriesHandle,
} from '@/features/timeline/series-cache';
import '@/features/timeline/tracks/builtin';
import { rgbHex } from '@/features/timeline/tracks/visual';
import {
  getJson,
  tagLabels,
  type SeriesCatalogItem,
  type ShotDetail,
  type VisualSummary,
} from '@/lib/api';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderUi } from '@/test/render';

import { ShotVisualDebug } from './shot-debug';

describe('P12 visual tracks', () => {
  it('registers barcode, cut rate, motion, aesthetics and pose, each claiming its series', async () => {
    const tracks = listTracks();
    const byId = new Map(tracks.map((t) => [t.id, t]));
    for (const [id, key] of [
      ['visual-barcode', 'visual.color'],
      ['visual-cut-rate', 'visual.cut_rate'],
      ['visual-motion', 'visual.motion'],
      ['visual-aesthetic', 'visual.aesthetic'],
      ['visual-pose', 'visual.pose'],
    ] as const) {
      expect(byId.get(id)?.claims).toContain(`series:${key}`);
    }
    expect(byId.get('visual-barcode')?.type).toBe('barcode');
    // the mock catalog serves every visual series, so no generic fallback track appears
    const cat = await getJson<{ items: SeriesCatalogItem[] }>(
      `/api/movies/${DEMO_MOVIE_ID}/series/catalog`,
    );
    const keys = cat.items.map((i) => i.key);
    for (const k of ['visual.color', 'visual.cut_rate', 'visual.motion', 'visual.aesthetic']) {
      expect(keys).toContain(k);
    }
  });

  it('rgbHex clamps and pads', () => {
    expect(rgbHex(1, 0.5, 0)).toBe('#ff8000');
    expect(rgbHex(-1, 0.02, 2)).toBe('#0005ff');
  });

  it('the barcode paints one column per bucket in its mean colour; hover names hex and warmth', async () => {
    // three "scenes": warm orange, cool blue, grey (0.5 s samples)
    const n = 120;
    const t = Array.from({ length: n }, (_, i) => i * 0.5);
    const pick = (i: number, a: number, b: number, c: number) => (i < 40 ? a : i < 80 ? b : c);
    const source = new MemorySeriesSource({
      'visual.color': {
        t,
        dt: 0.5,
        columns: {
          r: t.map((_, i) => pick(i, 0.85, 0.2, 0.5)),
          g: t.map((_, i) => pick(i, 0.5, 0.35, 0.5)),
          b: t.map((_, i) => pick(i, 0.2, 0.8, 0.5)),
          warmth: t.map((_, i) => pick(i, 0.7, -0.6, 0)),
        },
      },
    });
    const cache = new SeriesCache(source);
    const h: SeriesHandle = {
      key: 'visual.color',
      columns: ['r', 'g', 'b', 'warmth'],
      nativeDt: 0.5,
      cache,
    };
    cache.window(h, 0, 0, 60); // request the finest tiles, then let them arrive
    await new Promise((r) => setTimeout(r, 0));
    const fills: string[] = [];
    const ctx = {
      fillRect: () => fills.push(String(ctx.fillStyle)),
      fillStyle: '' as string,
    } as unknown as CanvasRenderingContext2D;
    const type = getTrackType('barcode')!;
    type.draw(
      {
        ctx,
        view: { start: 0, end: 60 },
        width: 120,
        height: 28,
        duration: 60,
        colors: palette('dark'),
        invalidate: () => undefined,
      } as never,
      h,
      undefined,
    );
    const colours = fills.slice(1); // the first fill is the background
    expect(colours.length).toBeGreaterThan(10);
    expect(colours.every((c) => /^#[0-9a-f]{6}$/.test(c))).toBe(true);
    expect(new Set(colours)).toEqual(new Set(['#d98033', '#3359cc', '#808080']));
    expect(type.hit?.(h, undefined, 10, 14, 28)).toBe('#d98033 · warm');
    expect(type.hit?.(h, undefined, 30, 14, 28)).toBe('#3359cc · cool');
  });
});

describe('P12 visual API mocks and Debug panel', () => {
  it('serves a summary with labels and hero shots, and full shot records', async () => {
    const s = await getJson<VisualSummary>(`/api/movies/${DEMO_MOVIE_ID}/visual/summary`);
    expect(s.status).toBe('ok');
    const labels = tagLabels(s.catalog);
    expect(labels.get('slow_motion')).toMatch(/slow/i);
    expect(s.hero_shots.length).toBeGreaterThan(0);
    const d = await getJson<ShotDetail>(`/api/movies/${DEMO_MOVIE_ID}/visual/shots/0`);
    expect(d.cinematography.camera?.rationale).toBeTruthy();
  });

  it('shows the current shot’s labels, tags and palette as text', async () => {
    renderUi(
      <PlayerProvider fps={24} duration={600}>
        <ShotVisualDebug movieId={DEMO_MOVIE_ID} />
      </PlayerProvider>,
    );
    const box = await screen.findByTestId('shot-visual');
    const w = within(box);
    expect(w.getByText('Scale')).toBeInTheDocument();
    expect(w.getByText('Camera')).toBeInTheDocument();
    expect(w.getByText('Hero shot')).toBeInTheDocument();
    // swatches always come with their hex value (never colour alone)
    expect(w.getAllByText(/^#[0-9a-f]{6}$/).length).toBeGreaterThan(0);
    // the full record's rationale, one line per decision (camera, lighting, …)
    expect(await w.findByText('mean luma and shadow share')).toBeInTheDocument();
    expect(w.getByText('lighting:')).toBeInTheDocument();
  });
});
