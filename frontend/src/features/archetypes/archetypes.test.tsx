import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderApp } from '@/test/render';

describe('P24 archetypes and freshness', () => {
  it('shows the board, and says plainly when freshness has no weight', async () => {
    renderApp('/personas/tamil');
    const table = await screen.findByRole('table', { name: 'Archetypes by freshness' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent(/Period or kingdom epic.*Overdue.*0\.92.*Kaveri Vendhan/);
    expect(rows[1]).toHaveTextContent(/Horror-comedy.*Saturated.*0\.11.*19.*41/);
    expect(rows[2]).toHaveTextContent(/Anthology.*Unproven.*—.*no hit on record/);
    expect(screen.getByText(/so its weight is 0/)).toBeInTheDocument();
    const val = screen.getByRole('list', { name: 'Freshness validation' });
    expect(val).toHaveTextContent('+0.12 (95% CI −0.31 to +0.55, n=164). Not credible: weight 0.');
    expect(val).toHaveTextContent('Hit rate: not enough data (n=31); weight 0');
    expect(screen.getByRole('list', { name: 'Freshness spot checks' })).toHaveTextContent(
      'Pei Veedu (2011-07): overdue, freshness 0.70',
    );
  });

  it('shows how the audience takes a hero outside their usual type', async () => {
    renderApp('/personas/tamil');
    const t = await screen.findByRole('table', { name: 'Hero image break' });
    const row = within(t).getAllByRole('row')[1]!;
    expect(row).toHaveTextContent(/Karikalan Chola.*Hero-glorifying mass action 61%/);
    expect(row).toHaveTextContent(/\+0\.42 \(3 vs 8\).*−19 pts \(3 vs 8\).*Mouna Nadhi \(2024\)/);
    expect(row).toHaveTextContent('Mass −0.35');
  });

  it('says so for a version built before freshness', async () => {
    renderApp('/personas/tamil?version=2026-11');
    expect(await screen.findByText(/built before freshness existed/)).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Hero image break' })).toBeNull();
  });

  it('explains each archetype chip on the movie page and lets the user correct them', async () => {
    renderApp(`/movies/${DEMO_MOVIE_ID}/report`);
    const list = await screen.findByRole('list', { name: 'Archetypes' }, { timeout: 5000 });
    const chip = within(list).getByRole('button', { name: /Hero-glorifying mass action 70%/ });
    chip.focus();
    await userEvent.keyboard('{Enter}');
    const pop = await screen.findByRole('dialog', { name: /Why Hero-glorifying/ });
    expect(pop).toHaveTextContent('beats every opponent alone');
    expect(pop).toHaveTextContent('86% confident');
    expect(pop).toHaveTextContent(/Tamil.*Unproven.*information only: weight 0/);
    await userEvent.keyboard('{Escape}');

    await userEvent.click(screen.getByRole('button', { name: 'Edit archetypes' }));
    const dlg = await screen.findByRole('dialog', { name: 'Edit archetypes' });
    const w = within(dlg).getByRole('spinbutton', { name: 'Weight 1 (percent)' });
    await userEvent.clear(w);
    expect(within(dlg).getByRole('alert')).toHaveTextContent('between 1 and 100');
    expect(within(dlg).getByRole('button', { name: 'Save' })).toBeDisabled();
    await userEvent.type(w, '90');
    await userEvent.type(within(dlg).getByLabelText('Why (optional)'), 'checked by hand');
    await userEvent.click(within(dlg).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Set by hand')).toBeInTheDocument();
    expect(within(list).getByRole('button', { name: /mass action 75%/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Edit archetypes' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Use automatic' }));
    await waitFor(() => expect(screen.queryByText('Set by hand')).toBeNull());
  });
});
