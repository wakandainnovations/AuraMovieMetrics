import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import type { MovieSummary } from '@/lib/api';
import { useUiStore } from '@/lib/store';
import { mockOutlook } from '@/mocks/outlook';
import { mockPersonaRating } from '@/mocks/persona-rating';
import { server } from '@/mocks/node';
import { renderApp } from '@/test/render';

describe('P25 persona rating on the Outlook tab', () => {
  afterEach(() => useUiStore.setState({ audience: null }));

  it('opens on the film’s own language with rating, sub-audiences and hype', async () => {
    renderApp('/movies/1/outlook');
    const box = await screen.findByRole('combobox', { name: 'Rate it as' });
    expect(box).toHaveValue('Tamil');
    expect(await screen.findByText('Tamil rating')).toBeInTheDocument();
    const head = screen.getByRole('region', { name: 'Predicted rating' });
    expect(within(head).getByText('6.5')).toBeInTheDocument();
    expect(head).toHaveTextContent('films with a Whistle score here');
    expect(document.body).not.toHaveTextContent(/hit chance/i);
    expect(within(head).getByRole('link', { name: /Tamil audience/ })).toHaveAttribute(
      'href',
      '/personas/tamil',
    );

    const seg = screen.getByRole('region', { name: 'Sub-audiences' });
    expect(seg).toHaveTextContent('Mass7.4');
    expect(seg).toHaveTextContent('Not enough data (12 posts)');
    expect(seg).toHaveTextContent('the second half’s pace');

    const hype = screen.getByRole('region', { name: 'Expected against delivered' });
    expect(within(hype).getByRole('meter', { name: 'Expected level' })).toHaveAttribute(
      'aria-valuenow',
      '70',
    );
    expect(hype).toHaveTextContent('Falls short of what was expected');
  });

  it('explains every term, the notes, similar films and the re-ranked fixes', async () => {
    renderApp('/movies/1/outlook');
    const table = await screen.findByRole('table', { name: 'Rating by term' });
    const row = (name: RegExp) => within(table).getByRole('row', { name });
    expect(row(/Craft and quality/)).toHaveTextContent('−0.40');
    expect(row(/Freshness/)).toHaveTextContent('no data');
    expect(row(/^Total/)).toHaveTextContent('6.46');
    await userEvent.click(within(table).getByText('Taste fit'));
    expect(within(table).getByText(/Drama: mean 7.0/)).toBeVisible();

    expect(
      within(screen.getByRole('region', { name: 'What Tamil audiences will love' })).getByText(
        'Drama',
      ),
    ).toBeInTheDocument();
    const loved = screen.getByRole('region', { name: 'Rated highest' });
    expect(within(loved).getAllByText(/Same type: courtroom/)).toHaveLength(2);
    expect(loved.querySelectorAll('img')).toHaveLength(1); // no poster: a placeholder
    expect(screen.getByRole('region', { name: 'Rated lowest' })).toHaveTextContent(
      'None of these films is close enough',
    );
    const fixes = screen.getByRole('region', { name: 'Fixes, ranked by rating gain' });
    expect(within(fixes).getAllByText('for Tamil').length).toBeGreaterThan(0);
    expect(within(fixes).getByText('+0.30')).toBeInTheDocument();
  });

  it('shows how close the predictions come to Whistle, the largest miss first', async () => {
    renderApp('/movies/1/outlook');
    const table = await screen.findByRole('table', { name: 'Predicted rating against Whistle' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows.map((x) => x.textContent)).toEqual([
      'Harbour Lights Telugu7.04.7+2.3',
      'Ninth Gate Road Kannada6.87.2−0.4',
      'Monsoon Ledger Tamil6.46.3+0.1',
    ]);
    expect(screen.getByRole('region', { name: 'Predictions against Whistle' })).toHaveTextContent(
      '67% are within 1 point',
    );
  });

  it('puts the film’s Whistle beside the prediction and says how far off it is', async () => {
    server.use(
      http.get('/api/movies/:id/outlook', async ({ request }) => {
        const id = new URL(request.url).searchParams.get('persona');
        const m = { id: 1, title: 'x' } as MovieSummary;
        const best = {
          source: 'whistle', label: 'Whistle', value: 7.2, votes: null, usable: true,
          why: '72% on whistle-site, read 2026-12-23',
        }; // prettier-ignore
        const o = mockOutlook(m);
        return HttpResponse.json({
          ...o,
          truth: { best, candidates: [best] },
          ...(id && { persona_rating: mockPersonaRating(m, id) }),
        });
      }),
    );
    renderApp('/movies/1/outlook');
    const head = await screen.findByRole('region', { name: 'Predicted rating' });
    expect(await within(head).findByText('The prediction is 0.7 too low.')).toBeInTheDocument();
    expect(head).toHaveTextContent('72% on whistle-site');
    expect(head).toHaveTextContent('Not used in the prediction.');
  });

  it('switches audience with the keyboard alone and remembers the choice', async () => {
    const user = userEvent.setup();
    const { unmount } = renderApp('/movies/1/outlook');
    const box = await screen.findByRole('combobox', { name: 'Rate it as' });
    await screen.findByText('Tamil rating');
    box.focus();
    await user.keyboard('{ArrowDown}');
    expect(box).toHaveAttribute('aria-expanded', 'true');
    const list = screen.getByRole('listbox', { name: 'Rate it as' });
    expect(within(list).getByRole('option', { name: /Tamil/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await user.keyboard('{ArrowDown}');
    const active = document.getElementById(box.getAttribute('aria-activedescendant')!);
    expect(active).toHaveTextContent('Telugu');
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Telugu rating')).toBeInTheDocument();
    expect(box).toHaveFocus();
    expect(screen.getByRole('status', { name: '' })).toBeInTheDocument();
    unmount();

    renderApp('/movies/1/outlook');
    expect(await screen.findByText('Telugu rating')).toBeInTheDocument();

    // typing filters; Escape leaves the choice alone
    const again = screen.getByRole('combobox', { name: 'Rate it as' });
    await user.clear(again);
    await user.type(again, 'mala');
    expect(screen.getAllByRole('option')).toHaveLength(1);
    await user.keyboard('{Escape}');
    expect(again).toHaveValue('Telugu');
  });

  it('puts all audiences side by side and picks one from the table', async () => {
    const user = userEvent.setup();
    renderApp('/movies/1/outlook');
    const table = await screen.findByRole('table', {
      name: 'Rating and terms per audience',
    });
    const heads = within(table)
      .getAllByRole('columnheader')
      .map((h) => h.textContent);
    expect(heads).toEqual(['South Indian', 'Tamil', 'Telugu', 'Malayalam']);
    expect(within(table).getByRole('row', { name: /^Taste fit/ })).toHaveTextContent('−0.20');
    expect(within(table).queryByRole('row', { name: /^Craft/ })).toBeNull(); // the same for all
    expect(screen.getByText(/Kannada: Too few rated/)).toBeInTheDocument();
    await user.click(within(table).getByRole('button', { name: 'Show Malayalam' }));
    expect(await screen.findByText('Malayalam rating')).toBeInTheDocument();
  });

  it('falls back to the general estimate when an audience cannot rate the film', async () => {
    useUiStore.setState({ audience: 'kannada' });
    renderApp('/movies/1/outlook');
    expect(await screen.findByRole('alert')).toHaveTextContent('Too few rated Kannada films.');
    expect(screen.getByText('IMDb-style rating')).toBeInTheDocument();
  });

  it('compares films under a persona', async () => {
    const user = userEvent.setup();
    const { router } = renderApp('/compare?ids=1,2');
    const box = await screen.findByRole('combobox', { name: 'Audience' });
    await user.click(box);
    await screen.findByRole('option', { name: 'Tamil' }); // the persona list has loaded
    await user.type(box, 'tam');
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ ids: '1,2', persona: 'tamil' }),
    );
    const table = await screen.findByRole('table', { name: 'Films rated by the Tamil audience' });
    await waitFor(() =>
      expect(within(table).getByRole('row', { name: /^Rating/ })).toHaveTextContent('6.5'),
    );
    expect(within(table).getByRole('row', { name: /^Taste fit/ })).toHaveTextContent('+0.31');
  });
});
