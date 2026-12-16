import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { buildIntervalIndex } from '@/features/timeline/math';
import { presenceData, PRESENCE_LANES } from '@/features/timeline/tracks/presence';
import type { Character, FaceBoxes, Segment } from '@/lib/api';
import { mockDb } from '@/mocks/node';
import { renderApp } from '@/test/render';

import { FaceBoxStore, interpolate } from './face-store';
import { onScreenAt } from './onscreen-panel';

const seg = (id: number, a: number, b: number, cid: number | null): Segment => ({
  id: `face_track:${id}`, kind: 'face_track', start_s: a, end_s: b, label: null,
  group: cid == null ? null : `character:${cid}`,
  data: { track_id: id, character_id: cid },
}); // prettier-ignore

const char = (id: number, rank: number, name: string): Character =>
  ({
    id, label: name, name, person: null, thumb_url: null, screen_time_s: 10, screen_share: 0.1, shot_time_s: null,
    first_appearance_s: 0, scenes: [], dialogue_s: null, lead_rank: rank, is_lead: rank <= 3,
    lead_role: rank === 1 ? 'hero' : null, billing_order: null, confidence: 1, source: 'auto',
    clusters: [], score: null, score_parts: {}, speakers: [], rationale: null,
  }) as Character; // prettier-ignore

describe('face box interpolation', () => {
  const ts = [10, 10.25, 10.5, 11.5];
  const bx: [number, number, number, number][] = [
    [0, 0, 0.1, 0.1], [0.1, 0, 0.2, 0.1], [0.2, 0, 0.3, 0.1], [0.6, 0, 0.7, 0.1],
  ]; // prettier-ignore
  it('interpolates between close samples', () => {
    expect(interpolate(ts, bx, 10.125, 0.25, 2.5)?.[0]).toBeCloseTo(0.05);
  });
  it('does not bridge a gap longer than maxGapSamples, but holds a sample one period', () => {
    expect(interpolate(ts, bx, 10.6, 0.25, 2.5)).toEqual(bx[2]);
    expect(interpolate(ts, bx, 11.0, 0.25, 2.5)).toBeNull();
    expect(interpolate(ts, bx, 9.9, 0.25, 2.5)).toBeNull();
    expect(interpolate(ts, bx, 11.7, 0.25, 2.5)).toEqual(bx[3]);
    expect(interpolate(ts, bx, 11.8, 0.25, 2.5)).toBeNull();
  });
  it('store merges overlapping chunks and labels characters', () => {
    const st = new FaceBoxStore();
    const d: FaceBoxes = {
      from: 0, to: 60, fps: 4, t: [1, 1.25, 1.25], track: [7, 7, 7],
      box: [[0, 0, 0.1, 0.1], [0.2, 0, 0.3, 0.1], [0.2, 0, 0.3, 0.1]],
      tracks: { '7': { character_id: 3, cluster_id: 0, start_s: 1, end_s: 1.5 } },
    }; // prettier-ignore
    st.add(0, d);
    st.setCharacters(new Map([[3, { label: 'Leela', rank: 2, isLead: true, role: 'heroine' }]]));
    const [b] = st.at(1.125);
    expect(b?.character?.label).toBe('Leela');
    expect(b?.box[0]).toBeCloseTo(0.1);
    expect(st.at(5)).toHaveLength(0);
  });
});

describe('on screen now', () => {
  const items = [seg(1, 0, 10, 2), seg(2, 5, 8, 1), seg(3, 6, 7, null), seg(4, 9, 12, 1)];
  const index = buildIntervalIndex(items);
  const rank = new Map([
    [1, 1],
    [2, 2],
  ]);
  it('lists characters by rank and counts extras', () => {
    const now = onScreenAt(items, index, 6.5, rank);
    expect(now.characters.map((c) => c.id)).toEqual([1, 2]);
    expect(now.faces).toBe(3);
    expect(now.others).toBe(1);
    expect(onScreenAt(items, index, 9.5, rank).characters.find((c) => c.id === 1)?.since).toBe(9);
    expect(onScreenAt(items, index, 20, rank).faces).toBe(0);
  });
});

describe('presence lanes', () => {
  it('a lane per character, by rank, capped', () => {
    const chars = Array.from({ length: PRESENCE_LANES + 2 }, (_, i) => char(i + 1, i + 1, `C${i + 1}`));
    const items = [seg(1, 0, 5, 2), seg(2, 1, 3, 1), seg(3, 2, 4, null), seg(4, 0, 2, PRESENCE_LANES + 2)];
    const d = presenceData(items, chars);
    expect(d.groups[0]).toBe('1. C1');
    expect(d.groups).toHaveLength(PRESENCE_LANES);
    expect(d.items.map((s) => s.label)).toEqual(['C2', 'C1']); // time order
  }); // prettier-ignore
});

describe('faces on the Cast & Crew page', () => {
  const movieId = () => mockDb.current.movies[0]!.id;
  it('lists characters and corrects a face group', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    const sec = await screen.findByRole('region', { name: /Faces & characters/ });
    const strip = await within(sec).findByRole('list', { name: 'Characters by lead rank' });
    expect(within(strip).getAllByText('Hero').length).toBeGreaterThan(0);
    const grp = within(sec).getAllByRole('list', { name: /^Sample faces of / });
    expect(grp.length).toBeGreaterThan(2);
    await userEvent.click(within(sec).getAllByRole('button', { name: /Rename/ })[0]!);
    const box = within(sec).getByRole('textbox', { name: /Character name for/ });
    await userEvent.clear(box);
    await userEvent.type(box, 'Veera{Enter}');
    await waitFor(() => expect(within(sec).getAllByText(/Veera/).length).toBeGreaterThan(0));
    expect(await within(sec).findByText(/Corrections \(1\)/)).toBeInTheDocument();
  });
});
