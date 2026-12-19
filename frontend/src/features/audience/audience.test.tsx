import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { getTrackType, listTracks } from '@/features/timeline/registry';
import '@/features/timeline/tracks/builtin';
import { segmentsData } from '@/features/timeline/tracks/types';
import type { SceneScoresBrief, Segment } from '@/lib/api';
import { server } from '@/mocks/node';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderUi } from '@/test/render';

import { reactionMeta, REACTION_ORDER } from './reactions';
import { SceneScoreSummary } from './scene-score';

const BRIEF: SceneScoresBrief = {
  emotion: 72.4,
  craft: 61,
  rubric: { id: 'hero_buildup', label: 'Hero build-up', value: 78.9 },
  memorability: 66.8,
  skippable: 7.1,
  novelty: 67.3,
  drag: true,
};

describe('P14 virtual audience UI', () => {
  it('every reaction has a label and an icon', () => {
    for (const k of [...REACTION_ORDER, 'drop']) {
      const m = reactionMeta(k);
      expect(m.label.length).toBeGreaterThan(2);
      expect(m.glyph).not.toBe('•');
    }
    expect(reactionMeta('unknown').label).toBe('unknown');
  });

  it('the engagement track draws the curve, drops and reaction icons, and names them on hover', () => {
    const def = listTracks().find((t) => t.id === 'audience-engagement');
    expect(def?.type).toBe('engagement');
    expect(def?.claims).toContain('series:audience.engagement');
    const items = [
      { id: 'reaction:0', kind: 'reaction', start_s: 50, end_s: 50, label: 'whistle', group: 'whistle', data: { p: 0.78, why: 'hero theme + BGM drop' } },
      { id: 'reaction:1', kind: 'reaction', start_s: 100, end_s: 160, label: 'attention drop', group: 'drop', data: { risk: 0.6 } },
    ] as Segment[]; // prettier-ignore
    const type = getTrackType('engagement')!;
    const hit = type.hit!({ series: null, reactions: segmentsData(items) } as never, {} as never, 51, 0, 56); // prettier-ignore
    expect(hit).toContain('Whistle / cheer 78%');
    expect(hit).toContain('hero theme + BGM drop');
    expect(type.hit!({ series: null, reactions: segmentsData(items) } as never, {} as never, 120, 0, 56)).toContain('Attention drop'); // prettier-ignore
  });

  it('the score ring is a meter with the value in text, plus the quick stats and a drag badge', () => {
    renderUi(<SceneScoreSummary movieId={DEMO_MOVIE_ID} sceneIdx={0} brief={BRIEF} />);
    expect(screen.getByRole('meter', { name: 'Emotion score' })).toHaveAttribute(
      'aria-valuetext',
      '72 of 100, Good',
    );
    const stats = screen.getByRole('region', { name: 'Scene scores' });
    expect(within(stats).getByText('Hero build-up')).toBeInTheDocument();
    expect(within(stats).getByText('7%')).toBeInTheDocument();
    expect(within(stats).getByText('Drag')).toBeInTheDocument();
  });

  it('"Why this score" expands the breakdown: rationale, inputs and rubric criteria', async () => {
    renderUi(<SceneScoreSummary movieId={DEMO_MOVIE_ID} sceneIdx={2} brief={BRIEF} />);
    const btn = screen.getByRole('button', { name: /Why this score/ });
    expect(btn).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(btn);
    expect(btn).toHaveAttribute('aria-expanded', 'true');
    const list = await screen.findByRole('list', { name: 'Score breakdown' });
    expect(within(list).getAllByRole('listitem').length).toBeGreaterThanOrEqual(12);
    expect(within(list).getByText('Craft · BGM fit')).toBeInTheDocument();
    expect(within(list).getByText('no score under this scene')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getByRole('rowheader', { name: 'Reveal delay' })).toBeInTheDocument();
    expect(within(table).getByRole('rowheader', { name: 'Theme BGM drop' }).closest('tr')).toHaveTextContent('n/a'); // prettier-ignore
  });

  it('👍 confirms a score and ✏️ posts a correction; both can be undone', async () => {
    const posted: unknown[] = [];
    server.events.on('request:start', async ({ request }) => {
      if (request.method === 'POST' && request.url.includes('/scores/feedback'))
        posted.push(await request.clone().json());
    });
    renderUi(<SceneScoreSummary movieId={DEMO_MOVIE_ID} sceneIdx={3} brief={BRIEF} />);
    await userEvent.click(screen.getByRole('button', { name: /Why this score/ }));
    await screen.findByRole('list', { name: 'Score breakdown' });

    await userEvent.click(screen.getByRole('button', { name: 'Confirm Emotion' }));
    await screen.findByText('👍 Confirmed');

    await userEvent.click(screen.getByRole('button', { name: 'Correct Memorability' }));
    const input = screen.getByLabelText('Your value for Memorability (0 to 100)');
    await userEvent.clear(input);
    await userEvent.type(input, '40');
    await userEvent.type(
      screen.getByLabelText('Note on Memorability (optional)'),
      'forgettable{Enter}',
    );
    await screen.findByText('✏️ Corrected to 40');
    expect(posted).toEqual([
      { score: 'emotion', verdict: 'confirm', scene_idx: 3 },
      { score: 'memorability', verdict: 'correct', value: 40, note: 'forgettable', scene_idx: 3 },
    ]);

    await userEvent.click(screen.getByRole('button', { name: 'Undo feedback on Emotion' }));
    await waitFor(() => expect(screen.queryByText('👍 Confirmed')).not.toBeInTheDocument());
    server.events.removeAllListeners();
  });

  it('shows a plain message when the scene is not scored yet', async () => {
    server.use(
      http.get('/api/movies/:id/scenes/:idx/scores', () =>
        HttpResponse.json({ movie_id: 1, scene: { idx: 0, start_s: 0, end_s: 1, summary: null }, available: false, scores: {}, engagement: {}, audience_emotion: {}, feedback: [] }),
      ),
    ); // prettier-ignore
    renderUi(<SceneScoreSummary movieId={DEMO_MOVIE_ID} sceneIdx={0} brief={BRIEF} />);
    await userEvent.click(screen.getByRole('button', { name: /Why this score/ }));
    expect(await screen.findByText(/Not scored yet/)).toBeInTheDocument();
  });
});
