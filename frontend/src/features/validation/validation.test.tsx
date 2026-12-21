import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@/test/render';

import { validateValidationSearch } from './search';

describe('P18 validation page', () => {
  it('validates the search params', () => {
    expect(validateValidationSearch({ movie: '3' })).toEqual({ movie: 3 });
    expect(validateValidationSearch({ movie: 'x; drop' })).toEqual({});
    expect(validateValidationSearch({ movie: '-1' })).toEqual({});
  });

  it('shows the match, rank correlation, scatter, misses, songs and model history', async () => {
    renderApp('/validation');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Social validation' }),
    ).toBeInTheDocument();
    // the match card notes that post text is archived
    expect(await screen.findByText(/Post text has been archived/)).toBeInTheDocument();

    const cards = await screen.findByRole('list', { name: 'Rank correlation per level' });
    expect(within(cards).getByLabelText('Spearman rho 0.80')).toBeInTheDocument();
    expect(within(cards).getByText('needs ≥ 3 targets with posts')).toBeInTheDocument();

    // the scatter: every point is a keyboard-reachable button that names its numbers
    const fig = screen.getByRole('figure', { name: /song approval: predicted vs observed/ });
    const dot = within(fig).getByRole('button', { name: /^Kanmani: predicted 82, observed 86\.0/ });
    expect(dot).toHaveAccessibleName(/Opens the Screening Room at/);
    await userEvent.hover(dot);
    expect(within(fig).getByText('click to watch', { exact: false })).toBeInTheDocument();
    expect(within(fig).getByRole('table', { hidden: true })).toBeInTheDocument();

    const misses = screen.getByRole('list', { name: 'Biggest misses' });
    expect(within(misses).getAllByRole('link').length).toBeGreaterThan(0);
    expect(within(misses).getAllByText(/predicted/).length).toBeGreaterThan(0);

    const songs = screen.getByRole('list', { name: 'Songs' });
    expect(within(songs).getByRole('link', { name: 'Kanmani' })).toHaveAttribute(
      'href',
      expect.stringContaining('/screening?t=900'),
    );
    expect(within(songs).getByRole('list', { name: 'Posts about Kanmani' })).toBeInTheDocument();

    // the tuner: propose, activate, roll back
    expect(screen.getByText(/No proposals yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Propose new weights/ }));
    const history = await screen.findByRole('list', { name: 'Model version history' });
    expect(within(history).getByText(/leave-one-out mean rho/)).toBeInTheDocument();
    expect(within(history).getByText('0.40 → 0.52')).toBeInTheDocument();
    await userEvent.click(within(history).getByRole('button', { name: 'Activate' }));
    await waitFor(() => expect(within(history).getByText('active')).toBeInTheDocument());
    await userEvent.click(within(history).getByRole('button', { name: /Roll back/ }));
    await waitFor(() => expect(within(history).getByText('retired')).toBeInTheDocument());
  });

  it('lists every film across films and switches film from the table', async () => {
    const { router } = renderApp('/validation');
    const table = await screen.findByRole('table', { name: 'Validation per film' });
    const links = within(table).getAllByRole('link');
    expect(links.length).toBeGreaterThanOrEqual(2);
    expect(within(table).getByText('none')).toBeInTheDocument(); // a film without social data
    await userEvent.click(links[1]!);
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ movie: expect.any(Number) }),
    );
  });
});
