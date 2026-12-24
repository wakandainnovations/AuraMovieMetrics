import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { mockDb } from '@/mocks/node';
import { renderApp } from '@/test/render';

import { layoutDag } from './dag-layout';
import { formatBytes, formatDuration, formatEta } from './meta';

const movieId = (title: string) => mockDb.current.movies.find((m) => m.title === title)!.id;
const jobFor = (title: string) => mockDb.current.jobs.find((j) => j.movie_title === title)!;

describe('layoutDag', () => {
  it('puts stages in dependency columns and keeps edges', () => {
    const stages = [
      { name: 'ingest', depends_on: [] },
      { name: 'proxy', depends_on: ['ingest'] },
      { name: 'audio', depends_on: ['ingest'] },
      { name: 'thumbnails', depends_on: ['proxy'] },
      { name: 'waveform', depends_on: ['audio'] },
    ];
    const l = layoutDag(stages, [['ingest', 'proxy']]);
    const col = Object.fromEntries(l.nodes.map((n) => [n.node.name, [n.col, n.row]]));
    expect(col).toEqual({
      ingest: [0, 0],
      proxy: [1, 0],
      audio: [1, 1],
      thumbnails: [2, 0],
      waveform: [2, 1],
    });
    expect(l.edges.map((e) => `${e.from.node.name}>${e.to.node.name}`).sort()).toEqual([
      'audio>waveform',
      'ingest>audio',
      'ingest>proxy',
      'proxy>thumbnails',
    ]);
    expect(l.width).toBeGreaterThan(l.height);
  });

  it('ignores edges to unknown stages', () => {
    const l = layoutDag([{ name: 'a', depends_on: ['ghost'] }], [['ghost', 'a']]);
    expect(l.nodes).toHaveLength(1);
    expect(l.edges).toHaveLength(0);
  });
});

describe('formatters', () => {
  it('formats durations, ETAs and sizes', () => {
    expect(formatDuration(42)).toBe('42s');
    expect(formatDuration(185)).toBe('3m 05s');
    expect(formatDuration(3720)).toBe('1h 02m');
    expect(formatDuration(null)).toBe('—');
    expect(formatEta(null)).toBe('estimating…');
    expect(formatEta(2)).toBe('finishing…');
    expect(formatEta(90)).toBe('1m 30s left');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(734003200)).toBe('700 MB');
  });
});

describe('Analysis Monitor', () => {
  it('shows a running job: DAG, stage bars, ETA and live log (polling fallback)', async () => {
    const id = movieId('Antariksha');
    renderApp(`/movies/${id}/analysis`);
    const dag = await screen.findByRole('list', { name: 'Pipeline stages' });
    const nodes = within(dag).getAllByRole('button');
    expect(nodes.map((n) => n.getAttribute('aria-label')?.split(':')[0])).toEqual([
      'Ingest',
      'Proxy',
      'Audio',
      'Thumbnails',
      'Waveform',
    ]);
    // 42% through a 1:12:2:2:1 weighted plan → ingest done, proxy running
    expect(nodes[0]).toHaveAttribute('data-status', 'done');
    expect(nodes[1]).toHaveAttribute('data-status', 'running');
    expect(nodes[1]!.getAttribute('aria-label')).toMatch(/Proxy: Running, \d+%/);
    expect(screen.getByRole('meter', { name: 'Overall progress' })).toBeInTheDocument();
    expect(screen.getByText('Polling')).toBeInTheDocument();
    const log = screen.getByRole('log', { name: 'Log lines' });
    await waitFor(() => expect(log).toHaveTextContent('proxy: running'));
    expect(screen.getByRole('list', { name: 'Stage progress' })).toHaveTextContent('peak');
    // rerun is disabled while the job is active
    expect(screen.getByRole('button', { name: 'Rerun Proxy' })).toBeDisabled();
  });

  it('cancel is two-step, then retry queues a new job', async () => {
    const id = movieId('Antariksha');
    const { router } = renderApp(`/movies/${id}/analysis`);
    await screen.findByRole('list', { name: 'Pipeline stages' });
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm cancel' }));
    await waitFor(() => expect(jobFor('Antariksha').status).toBe('cancelled'));
    // the monitor picks the new state up on its next poll (1.5 s)
    const retry = await screen.findByRole('button', { name: 'Retry' }, { timeout: 4000 });
    await userEvent.click(retry);
    await waitFor(() => expect(router.state.location.search).toMatchObject({ job: 104 }));
    expect(mockDb.current.jobs.find((j) => j.id === 104)).toMatchObject({ status: 'queued' });
  });

  it('a failed job offers retry and per-stage rerun (+ downstream)', async () => {
    const id = movieId('Raat Ke Saaye');
    renderApp(`/movies/${id}/analysis`);
    await screen.findByRole('list', { name: 'Pipeline stages' });
    expect(screen.getByRole('alert')).toHaveTextContent('proxy: mock failure');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
    await waitFor(() =>
      expect(screen.getByRole('log', { name: 'Log lines' })).toHaveTextContent('attempt 3 failed'),
    );

    await userEvent.click(screen.getByRole('button', { name: 'Rerun Audio' }));
    await userEvent.click(
      await screen.findByRole('button', { name: 'This stage and everything downstream' }),
    );
    await waitFor(() =>
      expect(mockDb.current.jobs.at(-1)).toMatchObject({
        kind: 'rerun_stage',
        stages: ['ingest', 'audio', 'waveform'],
        force: ['audio', 'waveform'],
      }),
    );
  });

  it('selecting a stage filters the log; the index page lists all jobs', async () => {
    renderApp('/analysis');
    const rail = await screen.findByRole('heading', { name: 'Jobs' });
    const railCard = rail.closest('div')!;
    expect(await within(railCard).findByRole('button', { name: /Antariksha/ })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(within(railCard).getByRole('button', { name: /Raat Ke Saaye/ })).toBeInTheDocument();

    const dag = await screen.findByRole('list', { name: 'Pipeline stages' });
    const log = screen.getByRole('log', { name: 'Log lines' });
    await waitFor(() => expect(log).toHaveTextContent('ingest: done'));
    await userEvent.click(within(dag).getAllByRole('button')[1]!);
    expect(screen.getByText('stage: proxy')).toBeInTheDocument();
    expect(log).not.toHaveTextContent('ingest: done');
    await userEvent.click(screen.getByRole('button', { name: 'Show all stages' }));
    expect(log).toHaveTextContent('ingest: done');
  });

  it('a job without pipeline stages (a persona rebuild) shows its log only', async () => {
    const base = jobFor('Raat Ke Saaye');
    mockDb.current.jobs.push({
      ...base,
      id: 900,
      movie_id: null,
      movie_title: null,
      label: 'Persona rebuild: tamil',
      kind: 'persona_rebuild',
      status: 'done',
      error: null,
      stages: [],
      force: [],
    });
    renderApp('/analysis?job=900');
    expect(
      await screen.findByRole('heading', { name: 'Persona rebuild: tamil' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('log', { name: 'Log lines' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Pipeline' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Stages' })).not.toBeInTheDocument();
  });
});
