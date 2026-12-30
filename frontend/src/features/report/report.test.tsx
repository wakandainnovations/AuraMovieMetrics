import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ScoreRing } from '@/components/ui';
import type { SceneRow } from '@/lib/api';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderApp, renderUi } from '@/test/render';

import { filterScenes, hasFilters, validateScenesSearch } from '@/features/scenes/scene-filters';

const row = (idx: number, p: Partial<SceneRow> = {}): SceneRow => ({
  idx, start_s: idx * 60, end_s: idx * 60 + 50, duration_s: 50, region: null,
  types: [{ type: idx % 2 ? 'fight' : 'romance', label: idx % 2 ? 'Fight' : 'Romance', confidence: 0.8 }],
  summary: `scene ${idx} at the river`, location: null, time_of_day: null, narrative: null,
  expressed: { family: 'joy', nuance: 'amusement', intensity: 50 },
  audience: { family: idx % 2 ? 'tension' : 'love', nuance: idx % 2 ? 'suspense' : 'tenderness' },
  engagement: { mean: 40 + idx * 5, peak: null, min: null },
  scores: { emotion: 30 + idx * 10, rubric: null, rubric_id: null, rubric_label: null, craft: 60, memorability: 50, novelty: 40, skippable: 10, drag: false },
  characters: idx < 3 ? [{ id: 7, name: 'Hero', screen_s: 20 }] : [],
  flags: { song: idx === 2, fight: idx % 2 === 1, comedy: false },
  song_idx: null,
  ...p,
}); // prettier-ignore
const ROWS = [0, 1, 2, 3, 4, 5].map((i) => row(i));

describe('P17 scenes explorer: URL state and filters', () => {
  it('validates the search params and drops junk', () => {
    expect(
      validateScenesSearch({ type: 'fight', flag: 'song,bogus', min: '40', max: '900', sort: 'craft', sel: '3', char: 'x', view: 'grid' }),
    ).toEqual({ type: 'fight', flag: ['song'], min: 40, sort: 'craft', sel: 3, view: 'grid' }); // prettier-ignore
    expect(validateScenesSearch({ type: 'Robert"); drop', score: 'nope' })).toEqual({});
    expect(hasFilters({ sort: 'craft' })).toBe(false);
    expect(hasFilters({ flag: ['fight'] })).toBe(true);
  });

  it('filters by type, family, nuance, character, flags, score range and text', () => {
    const ids = (s: Parameters<typeof filterScenes>[1]) => filterScenes(ROWS, s).map((r) => r.idx);
    expect(ids({ type: 'fight' })).toEqual([1, 3, 5]);
    expect(ids({ fam: 'love' })).toEqual([0, 2, 4]);
    expect(ids({ fam: 'joy', side: 'expressed' })).toHaveLength(6);
    expect(ids({ fam: 'tension', nu: 'suspense' })).toEqual([1, 3, 5]);
    expect(ids({ char: 7 })).toEqual([0, 1, 2]);
    expect(ids({ flag: ['song'] })).toEqual([2]);
    expect(ids({ flag: ['song', 'fight'] })).toEqual([]);
    expect(ids({ min: 50, max: 70 })).toEqual([2, 3, 4]); // emotion = 30 + 10 * idx
    expect(ids({ score: 'engagement', min: 60 })).toEqual([4, 5]);
    expect(ids({ q: 'Hero' })).toEqual([0, 1, 2]);
  });

  it('sorts by any score, nulls last, ties in film order', () => {
    const rows = [...ROWS, row(6, { scores: { ...ROWS[0]!.scores, emotion: null } })];
    expect(filterScenes(rows, { sort: 'emotion' }).map((r) => r.idx)).toEqual([
      5, 4, 3, 2, 1, 0, 6,
    ]);
    expect(filterScenes(rows, { sort: 'emotion', dir: 'asc' }).map((r) => r.idx)).toEqual([
      0, 1, 2, 3, 4, 5, 6,
    ]);
    expect(filterScenes(rows, { sort: 'craft' }).map((r) => r.idx)).toEqual([0, 1, 2, 3, 4, 5, 6]);
  });
});

describe('P17 rating ring out of 10', () => {
  it('scales to max and keeps one decimal', () => {
    renderUi(<ScoreRing value={7.2} max={10} label="Rating" />);
    const m = screen.getByRole('meter', { name: 'Rating' });
    expect(m).toHaveAttribute('aria-valuenow', '7.2');
    expect(m).toHaveAttribute('aria-valuemax', '10');
    expect(m.getAttribute('aria-valuetext')).toMatch(/^7\.2 of 10/);
  });
});

describe('P17 movie report page', () => {
  it('reads as screening notes, with every number linked to the film', async () => {
    renderApp(`/movies/${DEMO_MOVIE_ID}/report`);
    const article = await screen.findByRole('article', { name: /Movie report/ });
    expect(await within(article).findByRole('heading', { level: 1 })).toBeInTheDocument();
    expect(screen.getByRole('meter', { name: /virtual-audience rating/ })).toHaveAttribute('aria-valuenow', '7.2');
    expect(screen.getAllByText('Strong').length).toBeGreaterThan(0);
    // the arc and its peaks
    expect(screen.getByRole('heading', { name: 'Rags to riches' })).toBeInTheDocument();
    const fig = screen.getByRole('figure', { name: /engagement/i });
    expect(within(fig).getAllByRole('link', { name: /Peak 1/ })[0]).toHaveAttribute('href', expect.stringMatching(/\/screening\?t=\d+/));
    // sections
    for (const name of ['What worked', 'What didn’t', 'Craft averages', 'Certification risk'])
      expect(screen.getByRole('region', { name })).toBeInTheDocument();
    expect(screen.getByRole('article', { name: 'Hero intro segment' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Lead cast' })).toBeInTheDocument();
    expect(screen.getByText(/Comparables appear once 2 or more films/)).toBeInTheDocument();
    // every finding's moment is a deep link into the Screening Room
    const worked = screen.getByRole('region', { name: 'What worked' });
    for (const a of within(worked).getAllByRole('link'))
      expect(a.getAttribute('href')).toMatch(/\/movies\/1\/screening\?t=\d+/);
  }); // prettier-ignore

  it('exports to PDF through the print dialog in the light theme', async () => {
    const print = vi.spyOn(window, 'print').mockImplementation(() => {
      expect(document.documentElement.classList.contains('light')).toBe(true);
    });
    document.documentElement.classList.add('dark');
    renderApp(`/movies/${DEMO_MOVIE_ID}/report`);
    await userEvent.click(await screen.findByRole('button', { name: /Export PDF/ }));
    await waitFor(() => expect(print).toHaveBeenCalledOnce());
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    print.mockRestore();
  });

  it('says when a movie has no scorecard yet', async () => {
    renderApp('/movies/2/report');
    expect(await screen.findByText('Not scored yet')).toBeInTheDocument();
  });
});

describe('the elements', () => {
  it('shows points for action, villain and visuals, and why comedy has none', async () => {
    renderApp(`/movies/${DEMO_MOVIE_ID}/report`);
    const box = await screen.findByRole('region', { name: /The elements/ });
    expect(within(box).getByRole('region', { name: 'Action' })).toHaveTextContent('61');
    expect(within(box).getByRole('region', { name: 'Villain' })).toHaveTextContent('54.3');
    const comedy = within(box).getByRole('region', { name: 'Comedy' });
    expect(comedy).toHaveTextContent('—');
    expect(comedy).toHaveTextContent(/Only 1.2 min/);
  });
});

describe('P17 scenes explorer page', () => {
  it('filters through the URL and previews the selected scene', async () => {
    // jsdom has no layout: give the virtualized table a viewport to render rows into
    const ch = vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600);
    const cw = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(960);
    const { router } = renderApp(`/movies/${DEMO_MOVIE_ID}/scenes`);
    const grid = await screen.findByRole('grid', { name: 'Scenes' });
    await waitFor(() => expect(within(grid).getAllByRole('row').length).toBeGreaterThan(2));
    const total = within(grid).getAllByRole('row').length;
    await userEvent.click(screen.getByRole('button', { name: 'Song' }));
    await waitFor(() => expect(router.state.location.search).toMatchObject({ flag: ['song'] }));
    await waitFor(() => expect(within(grid).getAllByRole('row').length).toBeLessThan(total));
    const first = within(grid).getAllByRole('row')[1]!;
    await userEvent.click(first);
    await waitFor(() => expect(router.state.location.search).toHaveProperty('sel'));
    const sel = (router.state.location.search as { sel: number }).sel;
    const preview = screen.getByRole('complementary', { name: 'Scene preview' });
    expect(within(preview).getByRole('heading', { name: `Scene ${sel}` })).toBeInTheDocument();
    expect(within(preview).getByRole('link', { name: /Open/ })).toHaveAttribute('href', expect.stringContaining(`scene=${sel}`));
    ch.mockRestore();
    cw.mockRestore();
  }); // prettier-ignore
});

describe('P17 cast & crew: people', () => {
  it('lists people with screen time, emotional range and a presence strip', async () => {
    renderApp(`/movies/${DEMO_MOVIE_ID}/cast`);
    const section = await screen.findByRole('region', { name: /People in the film/ });
    const people = await within(section).findAllByRole('article');
    expect(people.length).toBeGreaterThan(0);
    const p = people[0]!;
    expect(within(p).getAllByText('Hero').length).toBeGreaterThan(0);
    expect(
      within(p).getByRole('img', { name: /on screen in \d+ of 160 slices/ }),
    ).toBeInTheDocument();
    expect(within(p).getByRole('list', { name: /most expressed emotions/ })).toBeInTheDocument();
    expect(within(p).getByText(/Before this film/)).toBeInTheDocument();
  });
});
