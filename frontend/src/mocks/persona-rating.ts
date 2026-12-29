import { http, HttpResponse } from 'msw';

import type { MovieSummary } from '@/lib/api';
import type {
  AcrossMissing,
  AcrossRow,
  MoviePersonas,
  PersonaRating,
  RatingTerm,
  AudienceCheck,
  DirectionAppeal,
  WhistleStatus,
} from '@/lib/api/persona-rating';

import { mockOutlook } from './outlook';

/* Mock P25 persona ratings: the shape of backend/amm/services/persona_rating.py with invented films.
 * Kannada has too few films to rate. */

const PEOPLE: Record<string, { label: string; base: number; taste: number }> = {
  south_indian: { label: 'South Indian', base: 6.5, taste: 0.1 },
  tamil: { label: 'Tamil', base: 6.8, taste: 0.31 },
  telugu: { label: 'Telugu', base: 6.1, taste: -0.2 },
  malayalam: { label: 'Malayalam', base: 6.7, taste: 0.2 },
};

const term = (
  id: string,
  label: string,
  points: number,
  parts: [string, number, string][],
  over: Partial<RatingTerm> = {},
): RatingTerm => ({
  id,
  kind: id,
  label,
  status: 'ok',
  points,
  weight: 1,
  gate: null,
  why: '',
  parts: parts.map(([l, p, why], i) => ({
    id: `${id}:${i}`,
    label: l,
    points: p,
    why,
    audience_share: 1,
  })),
  ...over,
});

export function mockPersonaRating(m: MovieSummary, id: string): PersonaRating {
  const p = PEOPLE[id] ?? { label: id, base: 6, taste: 0 };
  const breakdown = [
    term('craft', 'Craft and quality', -0.4, [['Craft', -0.4, 'Our virtual audience rates it 5.2 / 10.']]),
    term('taste', 'Taste fit', p.taste, [['Drama', p.taste, 'Drama: mean 7.0 vs 6.8, n=25.']]),
    term('support', 'People support', -0.05, [['Nandini Devi (lead)', -0.05, '4 films, 210 posts.']]),
    term('hype', 'Hype against delivery', -0.2, [['Falls short of the hype', -0.2, 'expected level 70%, delivered 35%.']]),
    term('freshness', 'Freshness', 0, [], { status: 'no_data', why: 'No type of this film has a hit on record.' }),
  ]; // prettier-ignore
  const total = breakdown.reduce((s, t) => s + t.points, p.base);
  const value = Math.round(total * 10) / 10;
  const film = (key: string, title: string, rating: number, poster: string | null) => ({
    key, title, year: 2025, language: 'tamil', rating,
    similarity: 0.5, why: ['Same type: courtroom or legal drama', 'Genre: drama'], poster_url: poster,
  }); // prettier-ignore
  const o = mockOutlook(m);
  return {
    id: 1,
    movie_id: m.id,
    computed_at: '2026-12-23T09:00:00+00:00',
    persona: { id, label: p.label, version: '2026-12.5', version_id: 7, as_of: '2026-12-22' },
    basis: { mode: 'newest', why: '', as_of: '2026-12-22' },
    model: { version: 'whistle-20261223', status: 'whistle', note: 'Starts from the Whistle of 27 other films, not watched here; this film’s own score is left out.', mae: 0.84, craft: 'provisional' },
    rating: { value, low: value - 1, high: value + 1, base: p.base, total, announced: 0.05, watched: total - p.base - 0.05, learned: 0, scale: 'whistle', percentile: 31, films: 9, clamped: false },
    breakdown,
    gate: { factor: 0.51, craft_level: 0.35, why: 'Support and freshness bonuses count in full only for a well-made film.' },
    hype: {
      expected: 0.7, delivered: 0.35, delivered_known: true, verdict: 'disappointment',
      components: [{ id: 'hero_scale', label: 'Hero scale', value: 12e6, percentile: 0.88, weight: 0.35, why: 'above 88% of 133 films' }],
      missing: ['Budget'],
    },
    segments: [
      { id: 'mass', label: 'Mass', share: 0.4, status: 'ok', posts: 844, rating: 7.4, difference: 0.9 },
      { id: 'young_urban', label: 'Young urban', share: 0.2, status: 'ok', posts: 238, rating: 6.1, difference: -0.4 },
      { id: 'diaspora', label: 'Diaspora', share: 0, status: 'not_enough_data', posts: 12, rating: null, difference: null },
    ],
    split: { is_split: true, gap: 1.3, high: 'mass', low: 'young_urban', text: 'Mass 7.4, young urban 6.1: the second half’s pace makes the biggest difference (+0.60).' },
    similar: {
      loved: [film('a', 'High Court', 8.1, '/api/images/tmdb/w342/a.jpg'), film('b', 'The Witness', 7.6, null)],
      disliked: [],
      pool: 40,
      rule: 'The closest films in the top and bottom 34% of this audience’s 40 rated films.',
    },
    loves: p.taste > 0 ? [{ term: 'taste', id: 'g', label: 'Drama', points: p.taste, why: 'Drama rates above average here.' }] : [],
    dislikes: [{ term: 'support', id: 's', label: 'Nandini Devi (lead)', points: -0.05, why: '210 posts.' }],
    improvements: [...o.improvements].reverse().map((x, i) => ({
      ...x, general_rank: x.rank, rank: i + 1, factor: 1.4,
      persona_impact: Math.round((0.3 - i * 0.1) * 100) / 100,
      persona_why: 'Story and screenplay takes 35% of this audience’s talk (an even split is 25%).',
    })),
    missing: (o.expectations?.missing ?? []).map((x) => ({ ...x, genre_delta: -0.2, persona_why: 'Thriller films rate -0.20 against this audience’s average.' })),
    coverage: { rated_films: 40, opinion_posts: 9081 },
  }; // prettier-ignore
}

function mockAcross(m: MovieSummary): MoviePersonas {
  const rows = Object.keys(PEOPLE).map((id): AcrossRow => {
    const r = mockPersonaRating(m, id);
    return {
      status: 'ok', persona: r.persona, rating: r.rating, hype: r.hype, model: r.model, basis: r.basis,
      terms: r.breakdown.map((t) => ({ id: t.id, label: t.label, status: t.status, points: t.points, top: t.parts[0]?.label ?? null })),
    }; // prettier-ignore
  });
  const kannada: AcrossMissing = {
    status: 'not_ratable',
    persona: { id: 'kannada', label: 'Kannada' },
    why: 'Too few rated Kannada films.',
  };
  const by = (f: (r: AcrossRow) => number) =>
    Object.fromEntries(rows.map((r) => [r.persona.id, f(r)]));
  return {
    movie_id: m.id,
    default: 'tamil',
    language: 'tamil',
    items: [...rows, kannada],
    differences: [
      { id: 'base', label: 'Base rate', points: by((r) => r.rating.base), spread: 0.7 },
      { id: 'taste', label: 'Taste fit', points: by((r) => r.terms[1]?.points ?? 0), spread: 0.51 },
      { id: 'craft', label: 'Craft and quality', points: by(() => -0.4), spread: 0 },
    ],
  };
}

export const mockWhistle: WhistleStatus = {
  watched: {
    n: 1, needed: 8, mae: 0.7, range: null, imdb_n: 2, imdb_mae: 0.9,
    films: [{ movie_id: 1, title: 'Monsoon Ledger', language: 'tamil', whistle: 7.2, predicted: 6.5, plain: 6.1, miss: -0.7, imdb: 7.8, imdb_miss: -1.3 },
      { movie_id: 2, title: 'Harbour Lights', language: 'telugu', whistle: null, predicted: 6.9, plain: 6.6, miss: null, imdb: 6.4, imdb_miss: 0.5 }],
  },
  learning: [
    { version: 'whistle-20261224', created_at: '2026-12-24T01:45:05Z', films: 31, new_mae: 1.06, active_mae: 1.08, adopted: true,
      why: 'On the same 31 films it misses by 1.06, the version in use by 1.08: now in use.', fanbase: null },
  ],
  watched_learning: {
    version: 'watched-20261225', learned_at: '2026-12-25T06:00:00Z', films: 2, kind: 'level',
    why: 'Each of 2 watched films rated with what the others taught: average miss 0.51, against 0.77 without learning.',
    steps: [
      { movie_id: 1, title: 'Monsoon Ledger', learned_from: 0, whistle: 7.2, plain: 6.1, rating: 6.1, plain_miss: -1.1, miss: -1.1 },
      { movie_id: 3, title: 'Paper Boats', learned_from: 1, whistle: 6.5, plain: 5.9, rating: 6.2, plain_miss: -0.6, miss: -0.3 },
    ],
    scores: {
      interval: { shift: 4, films: 2, agreed: 0, why: 'Audiences agreed with this score in 0 of 2 films. We are too harsh here, so it is read as 4 points higher.' },
      climax: { shift: 0, films: 2, agreed: 2, why: 'Audiences agreed with this score in 2 of 2 films.' },
    },
    points: { films: 2, compared: 22, said: 14, opposite: 4, missed: 4, often_missed: [{ label: 'Supporting cast', films: 2 }] },
  },
}; // prettier-ignore

const line = (text: string, posts: number) => ({ film: null, subject: null, text, posts });

export const mockDirectionAppeal: DirectionAppeal = {
  status: 'ok', value: 84.2, liked: true, liked_from: 60, score: 54, usual: 81, usual_films: 14, average_score: 50.3,
  films: 3, learned: false, errors: { usual: 9.1, set: 8.4 },
  why: 'Viewers who mention the direction praise it 81% of the time over 14 other films. Our direction score of 54 is above the average of 50.',
  criteria: [
    { id: 'vision', label: 'Vision and style', score: 6.1, why: 'The harbour is shot in one cold palette throughout.', scenes: [2, 9] },
    { id: 'execution', label: 'Execution of the big scenes', score: 4.7, why: 'The interval fight is cut too fast to follow.', scenes: [14] },
  ],
}; // prettier-ignore

export const mockAudienceCheck: AudienceCheck = {
  status: 'ok', analysed_at: '2026-12-15T02:35:53', posts: 187, liked: 166, disliked: 21, net: 0.78,
  compared: 2, agreed: 1, good_at: 65,
  fans: { fan_posts: 14, other_posts: 44, fan_net: 0.86, other_net: 0.83, gap: 0.03, driver: 'everyone' },
  points: {
    method: 'llm', compared: 3, said: 1, opposite: 1, missed: 1, ours: 30,
    items: [
      { aspect: 'climax', label: 'Climax', status: 'said', ours: 'Climax payoff', why: 'Both praise the climax.' },
      { aspect: 'pacing', label: 'Pacing', status: 'opposite', ours: null, why: 'Our score is 81.' },
      { aspect: 'comedy', label: 'Comedy', status: 'missed', ours: null, why: 'No point is about the comedy.' },
    ],
  },
  aspects: [
    { aspect: 'climax', label: 'Climax', liked: 18, disliked: 3, audience: 'liked', score: 72, verdict: 'works', agree: true,
      praise: [line('A surprising and satisfying peak.', 18)], criticism: [line('Predictable for some.', 3)] },
    { aspect: 'pacing', label: 'Pacing', liked: 0, disliked: 3, audience: 'disliked', score: 80.8, verdict: 'works', agree: false,
      praise: [], criticism: [line('Boring stretches in the first half.', 3)] },
    { aspect: 'comedy', label: 'Comedy', liked: 9, disliked: 0, audience: 'liked', score: null, verdict: null, agree: null,
      praise: [line('The one-liners worked.', 9)], criticism: [] },
  ],
}; // prettier-ignore

export function personaRatingHandlers(movies: () => MovieSummary[]) {
  const find = (id: unknown) => movies().find((m) => m.id === Number(id));
  return [
    // falls through to the P22 handler without ?persona=
    http.get('/api/movies/:id/outlook', ({ params, request }) => {
      const id = new URL(request.url).searchParams.get('persona');
      const m = find(params.id);
      if (!id || !m) return undefined;
      if (!PEOPLE[id])
        return HttpResponse.json({ detail: 'Too few rated Kannada films.' }, { status: 409 });
      return HttpResponse.json({ ...mockOutlook(m), persona_rating: mockPersonaRating(m, id) });
    }),
    http.get('/api/movies/:id/direction-appeal', () => HttpResponse.json(mockDirectionAppeal)),
    http.get('/api/movies/:id/audience-check', () => HttpResponse.json(mockAudienceCheck)),
    http.get('/api/whistle', () => HttpResponse.json(mockWhistle)),
    http.get('/api/movies/:id/personas', ({ params }) => {
      const m = find(params.id);
      return m
        ? HttpResponse.json(mockAcross(m))
        : HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
    }),
  ];
}
