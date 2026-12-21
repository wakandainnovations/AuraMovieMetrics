import { http, HttpResponse } from 'msw';

import type { MovieSummary } from '@/lib/api';
import type { Outlook, TruthIn } from '@/lib/api/outlook';

/* Mock P22 outlook, same shape as backend/amm/services/rating_outlook.py: a provisional estimate,
 * strengths, ranked fixes with timecodes, a genre checklist with one gap, the critic's notes, and a
 * real-rating form that turns `best` into the entered IMDb rating. */

const truths = new Map<number, TruthIn>();

export function mockOutlook(m: MovieSummary): Outlook {
  const t = truths.get(m.id);
  const best =
    t?.imdb_rating != null
      ? {
          source: 'imdb' as const,
          label: 'IMDb (entered)',
          value: t.imdb_rating,
          votes: t.imdb_votes ?? null,
          usable: true,
          why: 'entered by a user',
        }
      : null;
  const value = 6.4;
  return {
    movie_id: m.id,
    outlook_version: '1.0.0',
    truth: {
      best,
      candidates: [
        ...(best ? [best] : []),
        {
          source: 'tmdb', label: 'TMDB vote average', value: 8.0, votes: 1, usable: false,
          why: '1 TMDB votes (< 50: too few to trust)',
        },
      ],
    },
    readiness: {
      rated_films: best ? 1 : 0, needed: 8, needed_components: 30, still_needed: best ? 7 : 8,
      calibration: null, this_film_has_truth: best != null,
    },
    critic: {
      what_worked: [
        { point: 'The cross-examination is a strong first-half payoff.', why: 'Clues planted early pay off.', source: 'llm', moments: [{ t: 2794, label: 'S31', scene: 30 }] },
      ],
      what_didnt: [
        { point: 'The first act takes its time.', why: 'Set-up scenes repeat information.', source: 'llm', moments: [{ t: 783, label: 'S13', scene: 12 }] },
      ],
    },
    estimate: {
      value, low: 5.2, high: 7.6, status: 'provisional', model_version: null, va_rating: 5.2,
      base_rate: { mean: 6.82, sd: 1.18, mae: 0.95, n: 170, language: 'tamil', basis: '170 tamil films, ≥ 1000 votes, AuraPredictor rating_10', quartiles: [6.1, 7.0, 7.7] },
      percentile: 35,
      why: 'base rate 6.8 - 0.40 for a virtual-audience rating of 5.2. Not calibrated yet.',
      ...(best ? { vs_truth: Math.round((value - best.value) * 100) / 100 } : {}),
    },
    va: {
      value: 5.2, verdict: 'Mixed', rationale: 'weighted mean 6.0; -0.4 sagging middle; -0.5 drag share',
      components: { engagement: { value: 54.9, weight: 0.22 }, climax: { value: 72, weight: 0.16 } },
      penalties: { drag_share: 0.45, sagging_middle: 0.4, second_half_drop: 0 },
    },
    strengths: [
      { id: 'variety', title: 'Emotional variety', value: 73.7, why: '9 audience emotions each ≥ 3% of story time', moments: [{ t: 2794, label: 'tension', scene: 30 }], source: 'metric' },
      { id: 'climax', title: 'Climax payoff', value: 72, why: 'climax mean 63 (+10 vs median), peak 84', moments: [{ t: 7308, label: 'climax begins', scene: 75 }], source: 'metric' },
    ],
    improvements: [
      { rank: 1, id: 'drag_share', kind: 'penalty', title: 'Trim the drag scenes', area: 'Pacing', current: 0.45, target: 0, suggestion: '10 scenes (40 min) are where the audience drifts: S13 13:03 (exposition), S14 16:31 (hero build-up). Trim each to its plot beat, or cut it.', moments: [{ t: 783, label: 'drag: Exposition', scene: 12 }, { t: 991, label: 'drag: Hero build-up', scene: 13 }], evidence: null, impact_va: 0.45, impact_rating: 0.22 },
      { rank: 2, id: 'sagging_middle', kind: 'penalty', title: 'Tighten the sagging middle', area: 'Pacing', current: 0.4, target: 0, suggestion: "The stretch 26:22-33:01 runs 6.7 min under the film's median.", moments: [{ t: 1582, label: 'Transition / filler', scene: 17 }], evidence: 'sag', impact_va: 0.4, impact_rating: 0.2 },
      { rank: 3, id: 'first_act', kind: 'component', title: 'Open faster', area: 'First act', current: 48.6, target: 65, suggestion: 'The first act scores 49/100. Bring the inciting incident earlier.', moments: [{ t: 0, label: 'Opening', scene: 0 }], evidence: 'steady', impact_va: 0.16, impact_rating: 0.08 },
    ],
    potential: { value: 7.2, gain: 0.76, sum_of_fixes: 0.5, why: 'every component at ≥ 65 and no pacing penalties' },
    expectations: {
      genre: { primary: 'thriller', secondary: ['drama'], why: 'built on twist reveals' },
      items: [
        { genre: 'all', kind: 'type', id: 'climax', label: 'A climax', why: 'The story needs a decisive confrontation.', need: 1, found: 5, unit: 'scenes', via: null, present: true, moments: [{ t: 7308, label: 'Climax', scene: 75 }] },
        { genre: 'thriller', kind: 'type', id: 'villain_intro', label: 'A defined antagonist', why: 'The threat needs a face.', need: 1, found: 0, unit: 'scenes', via: 'role villain: Deepak', present: true, moments: [] },
        { genre: 'thriller', kind: 'type', id: 'pre_interval_bang', label: 'A pre-interval bang', why: 'A reversal before the interval keeps the audience in their seats.', need: 1, found: 0, unit: 'scenes', via: null, present: false, moments: [] },
      ],
      missing: [
        { genre: 'thriller', kind: 'type', id: 'pre_interval_bang', label: 'A pre-interval bang', why: 'A reversal before the interval keeps the audience in their seats.', need: 1, found: 0, unit: 'scenes', via: null, present: false, moments: [] },
      ],
    },
  }; // prettier-ignore
}

export function outlookHandlers(movies: () => MovieSummary[]) {
  const find = (id: number) => movies().find((m) => m.id === id);
  const notFound = () => HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
  return [
    http.get('/api/movies/:id/outlook', ({ params }) => {
      const m = find(Number(params.id));
      return m ? HttpResponse.json(mockOutlook(m)) : notFound();
    }),
    http.put('/api/movies/:id/outlook/truth', async ({ params, request }) => {
      const m = find(Number(params.id));
      if (!m) return notFound();
      const body = (await request.json()) as TruthIn;
      if (body.imdb_rating != null && (body.imdb_rating < 1 || body.imdb_rating > 10))
        return HttpResponse.json({ detail: [{ msg: 'between 1 and 10' }] }, { status: 422 });
      if (body.imdb_rating == null) truths.delete(m.id);
      else truths.set(m.id, body);
      return HttpResponse.json(mockOutlook(m));
    }),
    http.get(
      '/api/outlook/candidates',
      () =>
      HttpResponse.json({
        films: [
          { band: '<= 5.5', movie_name: 'Low One', release_date: '2025-05-16', language: 'tamil', rating_10: 5.1, rating_range: 1000, box_office: 'flop' },
          { band: '> 7.5', movie_name: 'High One', release_date: '2026-02-06', language: 'tamil', rating_10: 7.6, rating_range: 1000, box_office: 'hit' },
        ],
      }), // prettier-ignore
    ),
  ];
}

export function resetMockOutlook() {
  truths.clear();
}
