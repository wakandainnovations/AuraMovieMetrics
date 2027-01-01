import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import type { MovieList } from '@/lib/api';
import { mockDb, server } from '@/mocks/node';
import { renderApp } from '@/test/render';

import { validateAnalyzeForm } from './analyze-validation';
import { validateLibrarySearch } from './search';

const moviesRegion = () => screen.getByRole('region', { name: 'Movies' });

describe('Library page', () => {
  it('shows skeletons, then the poster grid with ratings and statuses', async () => {
    renderApp('/library');
    expect(await screen.findByText('Loading library…')).toBeInTheDocument();
    expect(await screen.findByText('14 movies')).toBeInTheDocument();
    const region = moviesRegion();
    expect(within(region).getAllByRole('link')).toHaveLength(14);
    expect(
      within(region).getByRole('meter', { name: 'Neelakasham rating, Malayalam persona' }),
    ).toHaveAttribute('aria-valuenow', '8.4');
    // no persona rating: the virtual audience's own, and it says so
    expect(
      within(region).getByRole('meter', { name: 'Vettai Raja rating, Virtual audience' }),
    ).toHaveAttribute('aria-valuenow', '7.2');
    expect(within(region).getByText('Failed')).toBeInTheDocument();
    expect(within(region).getByText('Queued')).toBeInTheDocument();
  });

  it('says when only a part of a film was analysed, on its card and on its pages', async () => {
    const film = mockDb.current.movies.find((m) => m.id === 1)!;
    film.partial = { analysed_s: 1980, full_s: 7920, share: 0.25, why: 'The file stops early.' };
    const { unmount } = renderApp('/library');
    expect(await screen.findByText('Only 33 of 132 minutes analysed')).toBeInTheDocument();
    unmount();
    renderApp('/movies/1/report');
    const note = await screen.findByRole('complementary', { name: 'Partial film' });
    expect(note).toHaveTextContent('Only 33 of 132 minutes analysed. The file stops early.');
  });

  it('filters by search text (debounced, in the URL)', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search movies' }), 'vett');
    await waitFor(() => expect(router.state.location.search).toMatchObject({ q: 'vett' }));
    await waitFor(() => expect(within(moviesRegion()).getAllByRole('link')).toHaveLength(2));
  });

  it('reads filters from the URL and offers to clear them', async () => {
    renderApp('/library?status=analyzed&language=te');
    expect(await screen.findByText('4 movies match')).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]!);
    expect(await screen.findByText('14 movies')).toBeInTheDocument();
  });

  it('shows an empty state when nothing matches', async () => {
    renderApp('/library?q=zzzz');
    expect(await screen.findByRole('heading', { name: 'No movies match' })).toBeInTheDocument();
  });

  it('switches to the list view (sortable table)', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.click(screen.getByRole('radio', { name: 'List' }));
    const grid = await screen.findByRole('grid', { name: 'Movies' });
    await userEvent.click(within(grid).getByRole('button', { name: /Rating/ }));
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({
        view: 'list',
        sort: 'rating',
        order: 'asc',
      }),
    );
  });

  it('shows the empty library state', async () => {
    mockDb.current.movies = [];
    mockDb.current.jobs = [];
    renderApp('/library');
    expect(
      await screen.findByRole('heading', { name: 'The screening room is empty' }),
    ).toBeInTheDocument();
  });
});

describe('Analyze new movie dialog', () => {
  it('validates, maps server errors to fields, then queues the movie', async () => {
    const rendered = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.click(screen.getByRole('button', { name: 'Analyze new movie' }));
    const dialog = await screen.findByRole('dialog', { name: 'Analyze a movie' });
    const path = within(dialog).getByLabelText('Movie file');

    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Enter the full path');
    expect(path).toHaveAttribute('aria-invalid', 'true');
    expect(path).toHaveFocus();

    await userEvent.type(path, '/films/notes.txt');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));
    expect(await within(dialog).findByText('Not a supported video file')).toBeInTheDocument();

    await userEvent.clear(path);
    await userEvent.type(path, '/Volumes/Films/Sapno.Ka.Safar.2026.mkv');
    await userEvent.click(within(dialog).getByRole('radio', { name: /Deep/ }));
    await userEvent.type(within(dialog).getByLabelText(/TMDB id/), '1084736');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText('Analysis queued')).toBeInTheDocument();
    const added = mockDb.current.movies[0];
    expect(added).toMatchObject({
      title: 'Sapno Ka Safar',
      year: 2026,
      analysis_profile: 'deep',
      tmdb_id: 1084736,
    });
    // straight to the new movie's Analysis Monitor
    const { router } = rendered;
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/movies/${added!.id}/analysis`),
    );
    expect(await screen.findByRole('list', { name: 'Pipeline stages' })).toBeInTheDocument();
    expect(mockDb.current.movies).toHaveLength(15);
  });

  it('a duplicate file shows the existing movie with a link to it', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.click(screen.getByRole('button', { name: 'Analyze new movie' }));
    const dialog = await screen.findByRole('dialog', { name: 'Analyze a movie' });
    await userEvent.type(
      within(dialog).getByLabelText('Movie file'),
      '/films/Neelakasham.2024.mkv',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));
    expect(
      await within(dialog).findByText(/Already in the library as “Neelakasham”/),
    ).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Open it' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies/2/analysis'));
  });

  it('validateAnalyzeForm checks absolute paths and TMDB ids', () => {
    expect(validateAnalyzeForm('', '')).toHaveProperty('source_path');
    expect(validateAnalyzeForm('films/a.mkv', '')).toHaveProperty('source_path');
    expect(validateAnalyzeForm('/a.mkv', '12x')).toHaveProperty('tmdb_id');
    expect(validateAnalyzeForm('/a.mkv', '0')).toHaveProperty('tmdb_id');
    expect(validateAnalyzeForm('/a.mkv', '42')).toEqual({});
  });
});

describe('validateLibrarySearch', () => {
  it('keeps valid params and drops junk', () => {
    expect(
      validateLibrarySearch({
        q: 'x',
        status: 'analyzed',
        language: 'te',
        year: '2024',
        sort: 'rating',
        order: 'asc',
        view: 'list',
      }),
    ).toEqual({
      q: 'x',
      status: 'analyzed',
      language: 'te',
      year: 2024,
      sort: 'rating',
      order: 'asc',
      view: 'list',
    });
    expect(
      validateLibrarySearch({
        status: 'nope',
        year: 'abc',
        sort: 'x',
        view: 'tiles',
        language: '<script>',
      }),
    ).toEqual({});
  });
});

describe('Library ratings', () => {
  it('are read again when you come back to the tab', async () => {
    const list = (await (await fetch('/api/movies')).json()) as MovieList;
    const movie = list.items.find((m) => m.status === 'analyzed')!;
    let value = 6.5;
    server.use(
      http.get('/api/movies', () => {
        const main_rating = {
          value,
          low: 5,
          high: 8,
          persona_id: 'tamil',
          persona_label: 'Tamil',
        };
        return HttpResponse.json({ ...list, items: [{ ...movie, main_rating }], total: 1 });
      }),
    );
    renderApp('/library');
    await waitFor(() => expect(document.body).toHaveTextContent('Tamil persona rating 6.5'));
    value = 7.1;
    act(() => {
      window.dispatchEvent(new Event('visibilitychange'));
    });
    await waitFor(() => expect(document.body).toHaveTextContent('Tamil persona rating 7.1'));
  });
});
