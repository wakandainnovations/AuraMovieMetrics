import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';

import { listTracks, palette } from '@/features/timeline/registry';
import '@/features/timeline/tracks/builtin';
import type { SceneLLM, Segment } from '@/lib/api';
import { server } from '@/mocks/node';
import { mockEstimate } from '@/mocks/story';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderApp, renderUi } from '@/test/render';

import { LlmRunDialog } from './llm-run-dialog';
import { GenreMixBar, ImpactChips, SceneStory, SceneTypeBadges } from './story-ui';
import { impactKinds, typeGroupColor, usd } from './story-vocab';

const LLM: SceneLLM = {
  summary: 'Veera trains his students while Ratnavel races his dogs.',
  narrative_function: 'character_moment',
  narrative_secondary: ['setup'],
  narrative_why: 'Introduces both leads side by side.',
  expressed: { family: 'tension', nuance: 'unease', intensity: 62, why: 'Faces.' },
  induced: { family: 'joy', nuance: 'pride', intensity: 70, why: 'The hero wins.' },
  tonality: ['tense', 'inspirational'],
  key_characters: ['Veera', 'Ratnavel'],
  links: [{ scene: 3, kind: 'payoff', why: 'The threat from scene 3 lands.' }],
  open_threads: [],
  model: 'claude-sonnet-5-5',
  prompt: 'scene_understanding-v1',
};

describe('P13 scene understanding UI', () => {
  it('scene type badges carry label, confidence and the why', () => {
    renderUi(
      <SceneTypeBadges
        types={[
          { type: 'hero_intro', confidence: 0.8, label: 'Hero intro', group: 'lead', why: 'Crowd + theme.' },
          { type: 'fight', confidence: 0.4, label: 'Fight', group: 'action', why: null },
        ]}
      />,
    ); // prettier-ignore
    const list = screen.getByRole('list', { name: 'Scene types' });
    const items = within(list).getAllByRole('listitem');
    expect(items.map((i) => i.textContent)).toEqual(['Hero intro 80%', 'Fight 40%']);
    expect(within(items[0]!).getByTitle('Crowd + theme.')).toBeInTheDocument();
  });

  it('the genre mix bar names every genre and share in text (not colour alone)', () => {
    renderUi(<GenreMixBar mix={{ drama: 0.5, action: 0.3, social_message: 0.2 }} />);
    expect(
      screen.getByRole('img', { name: 'Genre mix: drama 50%, action 30%, social message 20%' }),
    ).toBeInTheDocument();
    expect(screen.getByText('social message', { exact: false })).toBeInTheDocument();
  });

  it('the scene story shows summary, narrative function, both emotions, and links jump', async () => {
    const onScene = vi.fn();
    renderUi(<SceneStory llm={LLM} onScene={onScene} />);
    const region = screen.getByRole('region', { name: 'Scene understanding' });
    expect(within(region).getByText(LLM.summary)).toBeInTheDocument();
    expect(within(region).getByText('Character moment')).toBeInTheDocument();
    expect(within(region).getByText('On screen').nextSibling).toHaveTextContent(
      'tension · unease62',
    );
    expect(within(region).getByText('Audience').nextSibling).toHaveTextContent('joy · pride70');
    await userEvent.click(within(region).getByRole('button', { name: 'scene 3' }));
    expect(onScene).toHaveBeenCalledWith(3);
  });

  it('impact chips show the strongest kinds above the threshold, why in the title', () => {
    const impact = {
      kinds: { punch: 0.9, quotable: 0.7, exposition: 0.2, humor: 0.55 },
      top: 'punch',
      why: 'A mass line.',
    };
    expect(impactKinds(impact).map(([k]) => k)).toEqual(['punch', 'quotable', 'humor']);
    renderUi(<ImpactChips impact={impact} />);
    const chips = screen.getByTestId('line-impact');
    expect(chips).toHaveTextContent('PunchQuotable');
    expect(within(chips).getByTitle('Punch 90% · A mass line.')).toBeInTheDocument();
    expect(impactKinds(null)).toEqual([]);
  });

  it('formats money and colours type groups stably', () => {
    expect(usd(1.7334)).toBe('$1.73');
    expect(usd(0.02456, 4)).toBe('$0.0246');
    expect(typeGroupColor('lead', 'dark')).toBe(typeGroupColor('lead', 'dark'));
    expect(typeGroupColor('lead', 'dark')).not.toBe(typeGroupColor('action', 'dark'));
  });
});

describe('P13 timeline tracks', () => {
  it('registers the scene-type strip and the key segments, labelled and coloured by group', () => {
    const byId = new Map(listTracks().map((t) => [t.id, t]));
    const st = byId.get('scene-types');
    expect(st?.type).toBe('segments');
    expect(byId.get('key-segments')?.type).toBe('lanes');
    const s = {
      id: 'scene:0', kind: 'scene', start_s: 0, end_s: 10, label: 'x', group: null,
      data: { scene_types: [{ type: 'climax', confidence: 0.7, label: 'Climax', group: 'structure' }] },
    } as Segment; // prettier-ignore
    const o = st?.options as {
      colorOf: (s: Segment, p: unknown) => string;
      labelOf: (s: Segment) => string;
    };
    expect(o.labelOf(s)).toBe('Climax');
    expect(o.colorOf(s, palette('dark'))).toBe(typeGroupColor('structure', 'dark'));
  });
});

describe('P13 LLM run dialog', () => {
  it('shows the dry-run estimate before anything runs, then queues a job for that amount', async () => {
    const onJob = vi.fn();
    let posted: unknown = null;
    server.use(
      http.post('/api/movies/:id/llm/run', async ({ request }) => {
        posted = await request.json();
        const est = mockEstimate(DEMO_MOVIE_ID, 40, 1.58, 10);
        return HttpResponse.json({ job: { id: 777, kind: 'llm' }, estimate: est }, { status: 201 });
      }),
    );
    renderUi(<LlmRunDialog movieId={DEMO_MOVIE_ID} onJobCreated={onJob} />);
    await userEvent.click(screen.getByRole('button', { name: /LLM understanding/ }));
    const dialog = await screen.findByRole('dialog', { name: 'LLM scene understanding' });
    const table = await within(dialog).findByRole('table');
    expect(within(table).getByText('Scene understanding')).toBeInTheDocument();
    expect(within(table).getByText('Movie synthesis')).toBeInTheDocument();
    const total = within(table).getByText('Estimated total').closest('tr')!;
    const run = within(dialog).getByRole('button', { name: /^Run for ≈ \$/ });
    expect(run).toBeEnabled();
    expect(run.textContent).toContain(within(total).getAllByRole('cell').at(-1)!.textContent);
    await userEvent.click(run);
    await waitFor(() => expect(onJob).toHaveBeenCalledWith(777));
    expect(posted).toEqual({ max_cost_usd: expect.any(Number) });
  });

  it('blocks a run past the budget until the budget is raised', async () => {
    renderUi(<LlmRunDialog movieId={DEMO_MOVIE_ID} />);
    await userEvent.click(screen.getByRole('button', { name: /LLM understanding/ }));
    const dialog = await screen.findByRole('dialog');
    const budget = await within(dialog).findByLabelText('Budget for this movie');
    await userEvent.clear(budget);
    await userEvent.type(budget, '1');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/pass the movie's budget/);
    expect(within(dialog).getByRole('button', { name: /^Run for/ })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('button', { name: /Use default/ }));
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: /^Run for/ })).toBeEnabled(),
    );
  });
});

describe('P13 cost dashboard', () => {
  it('Settings shows totals, spend by movie against budget, by purpose and recent calls', async () => {
    renderApp('/settings');
    const section = await screen.findByRole('region', { name: 'LLM costs' });
    await within(section).findByText('Cache hit rate');
    expect(within(section).getByText('$1.73', { selector: 'dd' })).toBeInTheDocument();
    expect(within(section).getByRole('grid', { name: 'LLM spend by movie' })).toBeInTheDocument();
    // virtualized: rows don't mount without layout in jsdom, so check the row count
    expect(within(section).getByRole('grid', { name: 'LLM spend by purpose' })).toHaveAttribute(
      'aria-rowcount',
      '5',
    );
    expect(within(section).getByRole('grid', { name: 'Recent LLM calls' })).toBeInTheDocument();
    await userEvent.click(within(section).getByRole('radio', { name: '7 days' }));
    expect(within(section).getByRole('radio', { name: '7 days' })).toBeChecked();
  });
});
