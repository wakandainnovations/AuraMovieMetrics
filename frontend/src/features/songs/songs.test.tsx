import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { palette } from '@/features/timeline/registry';
import { listTracks } from '@/features/timeline/registry';
import '@/features/timeline/tracks/builtin';
import { songColor, songLabel } from '@/features/timeline/tracks/songs';
import type { RadarAxis, Segment } from '@/lib/api';
import { server } from '@/mocks/node';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderApp, renderUi } from '@/test/render';

import { lineAt, radarPoints, sectionInfo, songAt, wordIndexAt } from './song-math';
import { MusicRadar, StructureBar } from './song-ui';

const LINES = [
  { start_s: 10, end_s: 12 },
  { start_s: 14, end_s: 16 },
  { start_s: 30, end_s: 32 },
];

describe('P15 songs: helpers', () => {
  it('finds the song, the line and the word playing', () => {
    const songs = [
      { start_s: 0, end_s: 50 },
      { start_s: 100, end_s: 200 },
    ];
    expect(songAt(songs, 20)).toBe(0);
    expect(songAt(songs, 60)).toBe(-1);
    expect(songAt(songs, 150)).toBe(1);
    expect(lineAt(LINES, 5)).toBe(-1);
    expect(lineAt(LINES, 13)).toBe(0); // held after it ends
    expect(lineAt(LINES, 15)).toBe(1);
    expect(lineAt(LINES, 25)).toBe(-1); // a long gap: nothing lit
    expect(lineAt(LINES, 31)).toBe(2);
    const words: [number, number, string][] = [
      [10, 10.5, 'oh'],
      [10.5, 11, 'my'],
      [11, 12, 'heart'],
    ];
    expect(wordIndexAt(words, 9)).toBe(-1);
    expect(wordIndexAt(words, 10.7)).toBe(1);
  });

  it('radar points scale with the value; missing values sit at the centre', () => {
    const pts = radarPoints([1, null, 0.5, 0], 100, 50);
    expect(pts[0]?.[0]).toBeCloseTo(100);
    expect(pts[0]?.[1]).toBeCloseTo(50); // top, full radius
    expect(pts[1]).toEqual([100, 100]);
    expect(pts[2]?.[0]).toBeCloseTo(100);
    expect(pts[2]?.[1]).toBeCloseTo(125); // bottom, half radius
    expect(sectionInfo('chorus').short).toBe('C');
    expect(sectionInfo('???').label).toBe('Section');
  });

  it('the songs lane labels each song with its score and colours it by band', () => {
    const def = listTracks().find((t) => t.id === 'songs');
    expect(def?.label).toBe('Songs');
    const p = palette('dark');
    const s = (overall: number | null) =>
      ({ id: 'song:1', kind: 'song', start_s: 0, end_s: 1, label: 'Heartbeat', group: null, data: { overall } }) as Segment; // prettier-ignore
    expect(songLabel(s(81.6))).toBe('Heartbeat · 82');
    expect(songLabel(s(null))).toBe('Heartbeat');
    expect(songColor(s(85), p)).not.toBe(songColor(s(30), p));
    expect(songColor(s(null), p)).toBe(p.accent);
  });
});

describe('P15 songs: UI', () => {
  it('the structure bar names every section, seeks on click and shows the hook count', async () => {
    const seeks: number[] = [];
    renderUi(
      <StructureBar
        song={{
          start_s: 100,
          end_s: 160,
          structure: [
            { label: 'intro', start_s: 100, end_s: 110 },
            { label: 'chorus', start_s: 110, end_s: 130 },
            { label: 'interruption', start_s: 130, end_s: 140 },
            { label: 'chorus', start_s: 140, end_s: 160 },
          ],
          hook: { source: 'audio', strength: 0.8, repetitions: 2, time_to_hook_s: 12, start_s: 112, occurrences_s: [112, 142] },
        }}
        onSeek={(t) => seeks.push(t)}
      />,
    ); // prettier-ignore
    const group = screen.getByRole('group', { name: 'Song structure' });
    const buttons = within(group).getAllByRole('button');
    expect(buttons).toHaveLength(4);
    expect(buttons[1]).toHaveAccessibleName('Chorus at 01:50');
    await userEvent.click(buttons[3]!);
    expect(seeks).toEqual([140]);
    expect(screen.getByText(/Hook ×2/)).toHaveTextContent('first at +12 s');
    expect(screen.getByText('Dialogue')).toBeInTheDocument();
  });

  it('the radar is an image with every axis in its name', () => {
    const axes: RadarAxis[] = [
      { axis: 'energy', label: 'Energy', value: 0.8 },
      { axis: 'clarity', label: 'Vocal clarity', value: null },
      { axis: 'hook', label: 'Hook', value: 0.25 },
    ];
    renderUi(<MusicRadar axes={axes} />);
    expect(screen.getByRole('img')).toHaveAccessibleName(
      'Music features: Energy 80%, Vocal clarity not measured, Hook 25%',
    );
  });

  it('the Songs page shows a card per song with four sub-scores, and play opens the room at the song', async () => {
    const { router } = renderApp(`/movies/${DEMO_MOVIE_ID}/songs`);
    const list = await screen.findByRole('list', { name: 'Songs in film order' });
    const cards = within(list).getAllByRole('listitem');
    expect(cards.length).toBeGreaterThan(0);
    const first = cards[0]!;
    for (const name of ['Overall', 'Audio', 'Lyrics', 'Video', 'Placement'])
      expect(within(first).getByRole('meter', { name })).toBeInTheDocument();
    expect(within(first).getByRole('region', { name: 'Why it works' })).toBeInTheDocument();
    expect(within(first).getByRole('img', { name: /Music features/ })).toBeInTheDocument();

    // lyrics with translation
    await userEvent.click(within(first).getByRole('button', { name: /Lyrics & score details/ }));
    const lyrics = await within(first).findByRole('region', { name: 'Lyrics' });
    expect(within(lyrics).getAllByRole('button').length).toBeGreaterThan(0);
    expect(within(lyrics).getAllByText('Your smile is my light')[0]).toBeInTheDocument();

    await userEvent.click(
      within(first).getByRole('button', { name: /^Play .* in the Screening Room$/ }),
    );
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/movies/${DEMO_MOVIE_ID}/screening`),
    );
    expect(router.state.location.search).toMatchObject({ t: expect.any(Number) });
  });

  it('a film without songs says so', async () => {
    server.use(
      http.get('/api/movies/:id/songs', ({ params }) =>
        HttpResponse.json({ movie_id: Number(params.id), count: 0, items: [] }),
      ),
    );
    renderApp(`/movies/${DEMO_MOVIE_ID}/songs`);
    expect(await screen.findByText('No songs found')).toBeInTheDocument();
  });
});
