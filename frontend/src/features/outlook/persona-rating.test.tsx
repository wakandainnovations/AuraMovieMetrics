import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import type { MovieSummary } from '@/lib/api';
import { useUiStore } from '@/lib/store';
import { mockOutlook } from '@/mocks/outlook';
import { mockPersonaRating, mockWhistle } from '@/mocks/persona-rating';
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

  it('measures accuracy only on watched films and calls the range untested until then', async () => {
    renderApp('/movies/1/outlook');
    const rec = await screen.findByRole('region', { name: 'Our ratings against the real ones' });
    const table = await within(rec).findByRole('table', {
      name: 'Predicted rating against Whistle and IMDb',
    });
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent(
      'Monsoon Ledger Tamil6.57.2 (−0.7)7.8 (−1.3)',
    );
    expect(rec).toHaveTextContent(
      'Whistle: 1 film, missed by 0.7. IMDb: 2 films, average miss 0.9. Out of 10.',
    );
    expect(rec).toHaveTextContent('Too few to judge');
    await screen.findByText('Tamil rating');
    const head = screen.getByRole('region', { name: 'Predicted rating' });
    expect(head).toHaveTextContent('likely 5.5–7.5 (untested)');
    expect(head).toHaveTextContent(/Typical Tamil film6\.80/);
    expect(head).toHaveTextContent(/Known without watching\+0\.05/);
    expect(head).toHaveTextContent(/What watching this film changed−0\.39/);
  });

  it('shows what the watched films taught and whether it helped', async () => {
    renderApp('/movies/1/outlook');
    const box = await screen.findByRole('region', { name: 'What it has learned' });
    expect(box).toHaveTextContent('average miss 0.51, against 0.77 without learning');
    expect(within(box).getByRole('row', { name: /Paper Boats/ })).toHaveTextContent(
      'Paper Boats16.55.9 (−0.6)6.2 (−0.3)',
    );
    expect(box).toHaveTextContent('we had said 14 of 22 clear audience points');
    expect(box).toHaveTextContent('Interval: Audiences agreed with this score in 0 of 2 films.');
    expect(box).not.toHaveTextContent('Climax:'); // nothing to change there
  });

  it('adds the learned step to the rating only when there is one', async () => {
    server.use(
      http.get('/api/movies/:id/outlook', ({ request }) => {
        const id = new URL(request.url).searchParams.get('persona');
        const m = { id: 1, title: 'x' } as MovieSummary;
        const r = id && mockPersonaRating(m, id);
        return HttpResponse.json({
          ...mockOutlook(m),
          ...(r && {
            persona_rating: {
              ...r,
              model: { ...r.model, learned: { films: 2, why: 'We rated 2 films too low.' } },
              rating: { ...r.rating, learned: 0.43 },
            },
          }),
        });
      }),
    );
    renderApp('/movies/1/outlook');
    const steps = await screen.findByLabelText('Where the rating comes from');
    expect(steps).toHaveTextContent(/Learned from other films\+0\.43We rated 2 films too low\./);
  });

  it('says which audience points our strengths and fixes had already made', async () => {
    renderApp('/movies/1/outlook');
    const sec = await screen.findByRole('region', { name: 'Did the audience agree?' });
    const table = await within(sec).findByRole('table');
    expect(sec).toHaveTextContent('had already said 1 of 3 clear audience points');
    expect(sec).toHaveTextContent('the rest do not count against us');
    expect(within(table).getByRole('row', { name: /^Climax/ })).toHaveTextContent(
      'Yes“Climax payoff”',
    );
    expect(within(table).getByRole('row', { name: /^Comedy/ })).toHaveTextContent('Missed');
  });

  it('takes the range from watched films once enough have tested it', async () => {
    server.use(
      http.get('/api/whistle', () =>
        HttpResponse.json({ watched: { ...mockWhistle.watched, n: 8, range: 0.5 } }),
      ),
    );
    renderApp('/movies/1/outlook');
    expect(await screen.findByText(/likely 6\.0–7\.0/)).not.toHaveTextContent('untested');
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

  it('checks our scores against the real audience, and shows IMDb beside Whistle', async () => {
    renderApp('/movies/1/outlook');
    const table = await screen.findByRole('table', { name: 'Our scores against the audience' });
    const row = (name: string) => within(table).getByRole('rowheader', { name }).closest('tr')!;
    expect(row('Climax')).toHaveTextContent('Agrees');
    expect(row('Pacing')).toHaveTextContent('Differs');
    expect(row('Pacing')).toHaveTextContent('Boring stretches in the first half.');
    expect(row('Comedy')).toHaveTextContent('Not measured');
    expect(screen.getByRole('region', { name: 'Did the audience agree?' })).toHaveTextContent(
      'We agree with the audience on 1 of 2 aspects',
    );
    const watched = await screen.findByRole('table', {
      name: 'Predicted rating against Whistle and IMDb',
    });
    expect(watched).toHaveTextContent('7.8 (−1.3)');
    expect(watched).toHaveTextContent(/Harbour Lights Telugu\s*6.9\s*None yet\s*6.4 \(\+0.5\)/);
    expect(screen.getByText(/On the same 31 films it misses by 1.06/)).toBeInTheDocument();
  });

  it('shows how viewers will take the direction beside our score', async () => {
    renderApp('/movies/1/outlook');
    const box = await screen.findByRole('region', { name: 'How will viewers take the direction?' });
    await waitFor(() => expect(box).toHaveTextContent('84% Likely liked'));
    expect(box).toHaveTextContent('Execution of the big scenes 4.7/10');
  });

  it('says so when the audience has not been summarised', async () => {
    server.use(
      http.get('/api/movies/:id/audience-check', () =>
        HttpResponse.json({ status: 'no_summary', why: 'There is no summary yet.' }),
      ),
    );
    renderApp('/movies/1/outlook');
    expect(await screen.findByText('No audience summary yet')).toBeInTheDocument();
  });

  it('leaves the audience check out for a film nobody has seen', async () => {
    server.use(
      http.get('/api/movies/:id/audience-check', () =>
        HttpResponse.json({ status: 'not_released', why: 'Nobody has seen this film yet.' }),
      ),
    );
    renderApp('/movies/1/outlook');
    await screen.findByRole('region', { name: 'Our ratings against the real ones' });
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Did the audience agree?' })).toBeNull(),
    );
  });
});
