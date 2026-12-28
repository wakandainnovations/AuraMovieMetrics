import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';

import { useUiStore } from '@/lib/store';
import { mockDb, server } from '@/mocks/node';
import { resetMockSetup } from '@/mocks/setup';
import { PageError } from '@/pages/page-states';
import { renderApp } from '@/test/render';

describe('Settings', () => {
  it('shows set-up, profiles, models with licences, the server and preferences', async () => {
    renderApp('/settings');
    const setup = await screen.findByRole('region', { name: 'Set-up' });
    expect(await within(setup).findByText('Hugging Face token')).toBeInTheDocument();
    expect(within(setup).getByRole('img', { name: 'Not set up' })).toBeInTheDocument();
    const models = screen.getByRole('region', { name: 'Models' });
    expect(within(models).getByText('Licence: Non-commercial research only')).toBeInTheDocument();
    const srv = screen.getByRole('region', { name: 'Server' });
    expect(await within(srv).findByText('/srv/amm-data')).toBeInTheDocument();
    expect(within(srv).getByText('Hugging Face: not set')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show keyboard shortcuts' }));
    expect(useUiStore.getState().shortcutsOpen).toBe(true);
  });

  it('downloads a missing model with visible progress', async () => {
    resetMockSetup(['panns']);
    renderApp('/settings');
    await userEvent.click(await screen.findByRole('button', { name: 'Download PANNs CNN14' }));
    expect(await screen.findByText(/Downloading PANNs CNN14: 10%/)).toBeInTheDocument();
  });

  it('says when the backend is down and offers to try again', async () => {
    server.use(http.get('/api/setup', () => HttpResponse.error()));
    renderApp('/settings');
    expect(await screen.findByText('The backend did not answer')).toBeInTheDocument();
    server.resetHandlers();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('region', { name: 'Set-up' })).toBeInTheDocument();
  });
});

describe('First run', () => {
  it('an empty library starts with the checklist', async () => {
    mockDb.current.movies.length = 0;
    resetMockSetup(['panns']);
    renderApp('/library');
    expect(await screen.findByRole('heading', { name: 'Before your first film' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Download 327 MB' })).toBeInTheDocument();
  });

  it('with films it is one line that can be hidden', async () => {
    resetMockSetup(['panns']);
    renderApp('/library');
    const note = await screen.findByRole('region', { name: 'Set-up' });
    expect(note).toHaveTextContent('Set-up is not finished: Models');
    await userEvent.click(within(note).getByRole('button', { name: 'Hide' }));
    expect(screen.queryByRole('region', { name: 'Set-up' })).not.toBeInTheDocument();
  });

  it('says nothing when all is in place', async () => {
    renderApp('/library');
    await screen.findByText('14 movies');
    expect(screen.queryByRole('region', { name: 'Set-up' })).not.toBeInTheDocument();
  });
});

describe('Analyze dialog: what the file holds', () => {
  it('shows special handling and lets the user pick the audio track', async () => {
    let sent: Record<string, unknown> = {};
    server.events.on('request:start', ({ request }) => {
      if (request.method === 'POST' && new URL(request.url).pathname === '/api/movies')
        void request
          .clone()
          .json()
          .then((b: Record<string, unknown>) => (sent = b));
    });
    renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.click(screen.getByRole('button', { name: 'Analyze new movie' }));
    const dialog = await screen.findByRole('dialog', { name: 'Analyze a movie' });
    await userEvent.type(within(dialog).getByLabelText('Movie file'), '/f/Nila.HDR.Dual.mkv');
    expect(await within(dialog).findByText(/HDR10 \(PQ\) picture/)).toBeInTheDocument();
    expect(within(dialog).getByText('≈ 3h 27m')).toBeInTheDocument(); // standard, 1.5×
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Audio track' }));
    await userEvent.click(await screen.findByRole('option', { name: 'hin · stereo' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));
    await waitFor(() => expect(sent.audio_stream).toBe(2));
  });

  it('shows a disk-space refusal from the server', async () => {
    server.use(
      http.post('/api/movies', () =>
        HttpResponse.json(
          {
            detail: [{ loc: ['body', 'disk'], msg: 'Not enough disk space', type: 'value_error' }],
          },
          { status: 422 },
        ),
      ),
    );
    renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.click(screen.getByRole('button', { name: 'Analyze new movie' }));
    const dialog = await screen.findByRole('dialog', { name: 'Analyze a movie' });
    await userEvent.type(within(dialog).getByLabelText('Movie file'), '/f/Nila.mkv');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Start analysis' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Not enough disk space');
  });
});

describe('A page that breaks', () => {
  it('says so and recovers on “Try again”', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    let broken = true;
    const Page = () => {
      if (broken) throw new Error('bad series');
      return <p>All good</p>;
    };
    const root = createRootRoute({ component: Page, errorComponent: PageError });
    const router = createRouter({
      routeTree: root,
      history: createMemoryHistory({ initialEntries: ['/'] }),
    });
    render(<RouterProvider router={router as never} />);
    expect(await screen.findByText('This page could not be shown')).toBeInTheDocument();
    expect(screen.getByText(/bad series/)).toBeInTheDocument();
    broken = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('All good')).toBeInTheDocument();
  });
});
