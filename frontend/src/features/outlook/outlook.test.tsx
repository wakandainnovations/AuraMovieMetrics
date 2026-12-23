import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { useUiStore } from '@/lib/store';
import { resetMockOutlook } from '@/mocks/outlook';
import { renderApp } from '@/test/render';

describe('P22 Outlook page', () => {
  beforeEach(() => useUiStore.setState({ audience: 'general' })); // no persona: P22's estimate
  afterEach(() => {
    resetMockOutlook();
    useUiStore.setState({ audience: null });
  });

  it('shows the estimate, ranked fixes, strengths and the genre gaps', async () => {
    renderApp('/movies/1/outlook');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Rating outlook' }),
    ).toBeInTheDocument();
    const head = await screen.findByRole('region', { name: 'Predicted rating' });
    expect(within(head).getByText('6.4')).toBeInTheDocument();
    expect(within(head).getByText('likely 5.2–7.6')).toBeInTheDocument();
    expect(within(head).getByText('Provisional: not calibrated yet')).toBeInTheDocument();

    const fixes = screen.getByRole('region', { name: 'Fixes, ranked by rating gain' });
    const items = within(fixes)
      .getAllByRole('listitem')
      .filter((li) => li.closest('ol'));
    expect(within(items[0]!).getByText('Trim the drag scenes')).toBeInTheDocument();
    expect(within(fixes).getByText('+0.22')).toBeInTheDocument();
    expect(within(fixes).getAllByRole('link', { name: /13:03|drag/ }).length).toBeGreaterThan(0);

    const worked = screen.getByRole('region', { name: 'Strengths to keep' });
    expect(within(worked).getByText('Emotional variety')).toBeInTheDocument();
    expect(within(worked).getByText(/cross-examination/)).toBeInTheDocument();

    const missing = screen.getByRole('region', { name: 'What a thriller usually has' });
    expect(
      within(missing).getByText('1 of 3 expected elements were not found.', { exact: false }),
    ).toBeInTheDocument();
    expect(within(missing).getByLabelText('Missing')).toBeInTheDocument();
    expect(within(missing).getByText('found as role villain: Deepak')).toBeInTheDocument();
  });

  it('records a real IMDb rating and lists films to analyse next', async () => {
    const user = userEvent.setup();
    renderApp('/movies/1/outlook');
    const form = await screen.findByRole('form', { name: 'Real rating' });
    expect(
      within(await screen.findByRole('region', { name: 'Predicted rating' })).getByText('none yet'),
    ).toBeInTheDocument();
    await user.type(within(form).getByLabelText('IMDb rating'), '7.1');
    await user.click(within(form).getByRole('button', { name: 'Save real rating' }));
    expect(await within(form).findByText('Saved')).toBeInTheDocument();
    const head = screen.getByRole('region', { name: 'Predicted rating' });
    expect(within(head).getByText(/IMDb \(entered\), estimate −0\.70/)).toBeInTheDocument();
    expect(screen.getByText('1 of 8')).toBeInTheDocument();

    const next = screen.getByRole('region', { name: 'Films to analyse next' });
    expect(await within(next).findByText('High One')).toBeInTheDocument();
  });
});
