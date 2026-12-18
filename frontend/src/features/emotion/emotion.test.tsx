import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { faceEmotionText } from '@/features/faces/face-overlay';
import { FaceBoxStore } from '@/features/faces/face-store';
import { listTracks } from '@/features/timeline/registry';
import '@/features/timeline/tracks/builtin';
import {
  fetchEmotionWindow,
  fetchFullTranscript,
  getJson,
  isExpressive,
  type FaceBoxes,
  type SeriesCatalogItem,
} from '@/lib/api';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderUi } from '@/test/render';

import { AffectDot } from './emotion-panel';
import { EmotionStore } from './emotion-store';
import { EmotionRadar, RADAR_FAMILIES } from './radar';

describe('P11 emotion store', () => {
  it('reads the step at t from the mock window, with nuances and sources', async () => {
    const w = await fetchEmotionWindow(DEMO_MOVIE_ID, 0, 60);
    expect(w.status).toBe('ok');
    expect(w.families.at(-1)).toBe('neutral');
    const st = new EmotionStore();
    st.add(0, w);
    const m = st.at(10.2)!;
    expect(m.t).toBe(10);
    const total = Object.values(m.families).reduce((a, b) => a + b, 0) + m.neutral;
    expect(total).toBeCloseTo(1, 2);
    expect(m.families[m.family]).toBe(Math.max(...Object.values(m.families)));
    const shares = m.nuances[m.family]!.reduce((a, n) => a + n.share, 0);
    expect(shares).toBeCloseTo(1, 2);
    expect(m.nuances[m.family]![0]!.id).toBe(m.nuance);
    expect(Object.keys(m.sources)).toContain('face');
    expect(st.at(75)).toBeNull(); // chunk 1 not loaded
  });

  it('fetches the playhead chunk and the next one', async () => {
    const fetcher = vi.fn((a: number, b: number) => fetchEmotionWindow(DEMO_MOVIE_ID, a, b));
    const st = new EmotionStore(fetcher);
    st.ensure(65);
    expect(fetcher.mock.calls.map((c) => c[0])).toEqual([60, 120]);
    await new Promise<void>((r) => st.subscribe(r));
    expect(st.status).toBe('ok');
  });
});

describe('P11 emotion views', () => {
  it('chips hide weak or mostly neutral readings', () => {
    expect(isExpressive({ intensity: 60, neutral: 0.2 })).toBe(true);
    expect(isExpressive({ intensity: 12, neutral: 0.2 })).toBe(false);
    expect(isExpressive({ intensity: 60, neutral: 0.9 })).toBe(false);
    expect(isExpressive(null)).toBe(false);
  });

  it('the radar labels every expressed family and selects one on click; arrows move focus', async () => {
    const onSelect = vi.fn();
    renderUi(
      <EmotionRadar values={{ joy: 0.5, sadness: 0.1 }} selected="joy" onSelect={onSelect} />,
    );
    expect(RADAR_FAMILIES).not.toContain('boredom');
    expect(RADAR_FAMILIES).toHaveLength(11);
    expect(screen.getByRole('img', { name: /Emotion radar: Joy.* 50%/ })).toBeInTheDocument();
    const joy = screen.getByRole('button', { name: /^Joy.*50%: show nuances/ });
    expect(joy).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByRole('button', { name: /^Sadness.*: show nuances/ }));
    expect(onSelect).toHaveBeenCalledWith('sadness');
    joy.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(document.activeElement).not.toBe(joy);
    expect(document.activeElement?.getAttribute('aria-label')).toMatch(/show nuances/);
  });

  it('the valence-arousal dot names its values', () => {
    renderUi(<AffectDot valence={-0.4} arousal={0.8} />);
    expect(screen.getByRole('img', { name: 'Valence -0.40, arousal 0.80' })).toBeInTheDocument();
  });

  it('face boxes carry their emotion; the overlay chip names it in text', () => {
    const st = new FaceBoxStore();
    const d: FaceBoxes = {
      from: 0, to: 60, fps: 4, t: [1, 1.25], track: [7, 7],
      box: [[0, 0, 0.1, 0.1], [0, 0, 0.1, 0.1]], speaking: [null, null],
      emotion: [{ family: 'joy', nuance: 'delight', intensity: 62.4, neutral: 0.2 }, null],
      tracks: { '7': { character_id: 3, cluster_id: 0, start_s: 1, end_s: 1.5 } },
    }; // prettier-ignore
    st.add(0, d);
    const e = st.at(1.1)[0]!.emotion!;
    expect(faceEmotionText(e)).toBe('Joy · Delight 62');
    expect(st.at(1.3)[0]!.emotion).toBeNull();
  });
});

describe('P11 mock API + tracks', () => {
  it('transcript lines and scenes carry an emotion reading', async () => {
    const t = await fetchFullTranscript(DEMO_MOVIE_ID);
    const d = t.items.filter((u) => u.kind === 'dialogue');
    expect(d.every((u) => u.emotion?.family)).toBe(true);
    expect(t.items.filter((u) => u.kind === 'lyrics').every((u) => !u.emotion)).toBe(true);
  });

  it('the emotion stream and valence tracks claim their series', async () => {
    const ids = listTracks().map((x) => x.id);
    expect(ids).toEqual(expect.arrayContaining(['emotion-stream', 'emotion-valence']));
    const claims = listTracks().flatMap((x) => x.claims ?? []);
    expect(claims).toEqual(
      expect.arrayContaining(['series:emotion.expressed', 'series:emotion.affect']),
    );
    const cat = await getJson<{ items: SeriesCatalogItem[] }>(
      `/api/movies/${DEMO_MOVIE_ID}/series/catalog`,
    );
    const ex = cat.items.find((x) => x.key === 'emotion.expressed')!;
    expect(ex.columns).not.toContain('boredom');
    expect(ex.columns).toHaveLength(11);
  });
});
