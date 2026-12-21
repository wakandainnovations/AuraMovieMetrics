import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';

import { setMockPredictorUp } from '@/mocks/predictor';
import { renderApp } from '@/test/render';

import { formatFeature } from './format';

describe('P19 Features page', () => {
  afterEach(() => setMockPredictorUp(true));

  it('formats feature values', () => {
    expect(formatFeature(null)).toBe('—');
    expect(formatFeature(['Drama', 'Crime'])).toBe('Drama, Crime');
    expect(formatFeature(true)).toBe('Yes');
    expect(formatFeature(0.12345)).toBe('0.123');
    expect(formatFeature(3.0, { type: 'integer' })).toBe('3');
    expect(formatFeature('man_in_a_hole')).toBe('man in a hole');
  });

  it('shows the schema check, downloads, and every feature with its availability', async () => {
    renderApp('/movies/1/features');
    expect(await screen.findByRole('heading', { level: 1, name: 'Features' })).toBeInTheDocument();
    const check = await screen.findByRole('region', { name: 'Schema check' });
    expect(within(check).getByText('Valid against the schema')).toBeInTheDocument();
    expect(within(check).getByText('Schema v1.1.0')).toBeInTheDocument();

    const dl = screen.getByRole('group', { name: 'Download features' });
    expect(within(dl).getByRole('link', { name: 'CSV' })).toHaveAttribute(
      'href',
      '/api/movies/1/features?format=csv',
    );
    await userEvent.click(within(dl).getByRole('checkbox', { name: 'Pre-release only' }));
    expect(within(dl).getByRole('link', { name: 'Parquet' })).toHaveAttribute(
      'href',
      '/api/movies/1/features?format=parquet&pre_release_only=true',
    );

    const table = screen.getByRole('table', { name: /Movie features/ });
    const social = within(table).getByRole('row', { name: /social_approval/ });
    expect(social).toHaveTextContent('Post-release');
    expect(within(table).getByRole('row', { name: /va_rating/ })).toHaveTextContent(
      'Why: weighted mean',
    );
    await userEvent.click(screen.getByRole('tab', { name: 'Star & crew' }));
    expect(
      within(screen.getByRole('table', { name: /Movie features/ })).queryByText('va_rating'),
    ).toBeNull();
    await userEvent.type(screen.getByRole('textbox', { name: 'Search features' }), 'director');
    expect(screen.getByRole('table', { name: /Movie features \(1\)/ })).toBeInTheDocument();
  });

  it('sends to AuraPredictor and shows the revenue band our rating picks', async () => {
    renderApp('/movies/1/features');
    const form = await screen.findByRole('region', { name: 'Send to AuraPredictor' });
    expect(within(form).getByLabelText('Lead actor')).toHaveValue('Lead Actor 1');
    await userEvent.type(within(form).getByLabelText('Release date'), '2027-01-14');
    await userEvent.type(within(form).getByLabelText(/Budget/), '40');
    await userEvent.click(within(form).getByRole('button', { name: 'Send to AuraPredictor' }));
    const bands = await within(form).findByRole('table', {
      name: 'Revenue band per assumed rating',
    });
    // our rating is scored among AuraPredictor's default 4 / 6 / 8 and marked
    expect(within(bands).getAllByRole('row')).toHaveLength(5);
    const ours = within(bands).getByText('Our rating').closest('tr');
    expect(ours).toHaveAttribute('aria-current', 'true');
    expect(within(form).getByText(/scored our virtual-audience rating/)).toBeInTheDocument();
    expect(within(form).getByText(/Predicted gross at our rating/)).toHaveTextContent('$');
    expect(
      within(form).getByRole('heading', { name: "AuraPredictor's notes" }),
    ).toBeInTheDocument();
    expect(within(form).getByLabelText('Certificate')).toHaveValue('UA');
  });

  it('explains when AuraPredictor is not running', async () => {
    setMockPredictorUp(false);
    renderApp('/movies/2/features');
    const form = await screen.findByRole('region', { name: 'Send to AuraPredictor' });
    await userEvent.type(within(form).getByLabelText('Release date'), '2027-01-14');
    await userEvent.type(within(form).getByLabelText(/Budget/), '3500000');
    await userEvent.click(within(form).getByRole('button', { name: 'Send to AuraPredictor' }));
    await waitFor(() =>
      expect(within(form).getByText('AuraPredictor is not running')).toBeInTheDocument(),
    );
    expect(within(form).getByText(/Start its server/)).toBeInTheDocument();
  });
});
