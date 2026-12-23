import { http, HttpResponse } from 'msw';

import type { ForwardPrediction, ForwardStats, PersonaTrackRecord } from '@/lib/api/track-record';

/* Mock P26 track records: the shape of backend/amm/services/persona_record.py with invented films.
 * Tamil has enough scored films to chart and one alert; the others only wait for releases. */

const st = (n: number, mae: number, base: number, coverage: number, bias = 0.1): ForwardStats => ({
  n,
  mae,
  bias,
  coverage,
  baseline_mae: base,
  gain: Math.round((base - mae) * 1000) / 1000,
});
const NONE: ForwardStats = {
  n: 0,
  mae: null,
  bias: null,
  coverage: null,
  baseline_mae: null,
  gain: null,
};

function film(
  id: number,
  title: string,
  release: string,
  predicted: number,
  actual: number | null,
  over: Partial<ForwardPrediction> = {},
): ForwardPrediction {
  const error = actual == null ? null : Math.round((predicted - actual) * 100) / 100;
  const taste = {
    id: 'taste', kind: 'taste', label: 'Taste fit', status: 'ok' as const, points: 0.3, weight: 0.6,
    gate: null, why: '',
    parts: [{ id: 'g', label: 'Horror', points: 0.3, why: 'Horror films rate +0.5 here.', audience_share: 1 }],
  }; // prettier-ignore
  return {
    id, title, language: 'tamil', release_date: release,
    status: actual == null ? 'pending' : 'scored',
    watched: false, movie_id: null, predicted, low: predicted - 1.2, high: predicted + 1.2,
    baseline: 6.5, actual, first_actual: actual, error,
    covered: error == null ? null : Math.abs(error) <= 1.2,
    predicted_at: '2026-12-23T12:00:00+00:00', persona_version: '2026-12', model_version: null,
    earlier_predictions: 0,
    segments: [{ id: 'mass', label: 'Mass', share: 0.5, rating: predicted + 0.4 }],
    terms: [taste],
    drivers: [{ id: 'taste', label: 'Taste fit', points: 0.3, top: 'Horror' }],
    ...over,
  }; // prettier-ignore
}

const ahead = film(5, 'Kadal Veedu', '2027-04-09', 6.6, null);
const miss = film(4, 'Iravu Rail', '2027-03-12', 6.9, 4.4);
const hit = film(3, 'Nila Mazhai', '2027-02-12', 6.4, 6.3, { watched: true, movie_id: 1 });
export const PREDICTIONS: ForwardPrediction[] = [ahead, miss, hit];

export const TRACK: PersonaTrackRecord = {
  persona: { id: 'tamil', label: 'Tamil' },
  accuracy: {
    basis: 'watched', status: 'not_enough', n: 1, needed: 8, mae: null,
    text: 'Not enough forward films yet: 1 of 8 watched forward films scored',
  },
  needed: 8,
  rolling_months: 6,
  pending: { upcoming: 1, waiting: 0, next_release: '2027-04-09', last_release: '2027-04-09' },
  groups: [
    { id: 'all', label: 'All forward films', ...st(14, 0.92, 0.81, 0.71) },
    { id: 'watched', label: 'Watched before release', ...st(1, 0.1, 0.2, 1) },
    { id: 'announced', label: 'Announced facts only', ...st(13, 0.98, 0.86, 0.69) },
  ],
  segments: [{ id: 'mass', label: 'Mass', ...st(14, 1.1, 0.81, 0.6, 0.5) }],
  months: [
    { month: '2027-01', ...st(4, 0.6, 0.8, 1), rolling: st(4, 0.6, 0.8, 1) },
    { month: '2027-02', ...st(4, 0.8, 0.8, 0.75), rolling: st(8, 0.7, 0.8, 0.88) },
    { month: '2027-03', ...st(6, 1.2, 0.83, 0.5), rolling: st(14, 0.92, 0.81, 0.71) },
  ],
  hits: [hit],
  misses: [miss],
  alerts: [
    {
      kind: 'below_baseline',
      text: "The audience's average Whistle is a better guess than this persona: it misses by 0.81, the persona by 0.92 (14 films over 6 months).",
    },
  ],
  proposal: {
    id: 31, version: 'pr-tamil-x', status: 'proposed', created_at: null, forward_films: 14,
    why: 'Leave-one-out error 0.800 against 0.900 for the base rate alone.',
  },
}; // prettier-ignore

export function trackRecordHandlers() {
  return [
    http.get('/api/personas/:id/track-record', ({ params }) => {
      const id = String(params.id);
      if (id === 'tamil') return HttpResponse.json(TRACK);
      return HttpResponse.json({
        ...TRACK,
        persona: { id, label: id },
        accuracy: {
          ...TRACK.accuracy,
          n: 0,
          text: 'Not enough forward films yet: 0 of 8 watched forward films scored',
        },
        groups: TRACK.groups.map((g) => ({ ...g, ...NONE })),
        segments: [],
        months: [],
        hits: [],
        misses: [],
        alerts: [],
        proposal: null,
      } satisfies PersonaTrackRecord);
    }),
    http.get('/api/personas/:id/predictions', ({ params }) =>
      HttpResponse.json({ items: params.id === 'tamil' ? PREDICTIONS : [ahead] }),
    ),
  ];
}
