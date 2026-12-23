import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/mocks/node';
import { TRACK } from '@/mocks/track-record';
import { renderApp } from '@/test/render';

describe('P26 persona track record', () => {
  it('shows accuracy against the average guess, by group and sub-audience', async () => {
    renderApp('/personas/tamil');
    const sec = await screen.findByRole('region', { name: 'Track record' });
    const table = await within(sec).findByRole('table', {
      name: 'Accuracy by group and sub-audience',
    });
    const row = (name: RegExp) => within(table).getByRole('row', { name });
    expect(row(/^All forward films/)).toHaveTextContent('140.920.81−0.11 worse71%');
    expect(row(/^Watched before release/)).toHaveTextContent('+0.10 better');
    expect(row(/^Mass sub-audience/)).toHaveTextContent('1.10');
    expect(sec).toHaveTextContent('1 film predicted and not out yet, the next on 2027-04-09');
    expect(sec).toHaveTextContent('14 forward films: #31 proposed');

    // the chart: readable by keyboard and as a table
    const chart = within(sec).getByRole('group', { name: /Average miss over months/ });
    chart.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(within(chart).getByRole('status')).toHaveTextContent('2027-01This persona0.60');
    await userEvent.click(within(sec).getByRole('button', { name: 'Show as table' }));
    expect(within(sec).getByRole('row', { name: /^2027-03/ })).toHaveTextContent('0.920.81');
  });

  it('lists the misses with their terms and expands a prediction from the keyboard', async () => {
    renderApp('/personas/tamil');
    const misses = await screen.findByRole('list', { name: 'Biggest misses' });
    expect(misses).toHaveTextContent('Iravu Rail 6.9 against 4.4 (+2.5)Taste fit +0.30 (Horror)');
    const table = await screen.findByRole('table', { name: 'Forward predictions' });
    expect(within(table).getByRole('row', { name: /Kadal Veedu/ })).toHaveTextContent('not out');
    const miss = within(table).getByRole('row', { name: /Iravu Rail/ });
    expect(miss).toHaveTextContent('outside range');
    const button = within(miss).getByRole('button', { name: 'Iravu Rail' });
    button.focus();
    await userEvent.keyboard('{Enter}');
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(within(table).getByRole('list', { name: 'Terms for Iravu Rail' })).toHaveTextContent(
      '+0.30 Taste fit: Horror +0.30',
    );
  });

  it('raises drift alerts on the persona page and the Analysis Monitor', async () => {
    renderApp('/personas/tamil');
    expect(await screen.findByRole('list', { name: 'Track record alerts' })).toHaveTextContent(
      'a better guess than this persona',
    );
  });

  it('names the persona in the Analysis Monitor', async () => {
    renderApp('/analysis');
    const list = await screen.findByRole('list', { name: 'Persona alerts' });
    expect(within(list).getByRole('link', { name: 'Tamil persona' })).toHaveAttribute(
      'href',
      '/personas/tamil',
    );
  });

  it('says so before anything is scored', async () => {
    renderApp('/personas/telugu');
    const sec = await screen.findByRole('region', { name: 'Track record' });
    expect(await within(sec).findByText(/No forward film has a Whistle yet/)).toBeInTheDocument();
    expect(within(sec).queryByRole('list', { name: 'Biggest misses' })).toBeNull();
    expect(screen.queryByRole('list', { name: 'Track record alerts' })).toBeNull();
  });

  it('puts the accuracy next to the Outlook chip, and only once it is earned', async () => {
    const first = renderApp('/movies/1/outlook');
    const head = await screen.findByRole('region', { name: 'Predicted rating' });
    expect(await within(head).findByText(/^Not enough forward films yet/)).toHaveTextContent(
      '1 of 8',
    );
    first.unmount();
    const text = 'Persona accuracy: ±0.6 over 14 watched forward films';
    server.use(
      http.get('/api/personas/:id/track-record', () =>
        HttpResponse.json({ ...TRACK, accuracy: { ...TRACK.accuracy, status: 'ok', text } }),
      ),
    );
    renderApp('/movies/1/outlook');
    expect(await screen.findByText(text)).toBeInTheDocument();
  });
});
