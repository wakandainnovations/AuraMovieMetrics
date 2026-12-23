import { http, HttpResponse } from 'msw';

import type { MovieSummary } from '@/lib/api';
import type {
  AcrossMissing,
  AcrossRow,
  MoviePersonas,
  PersonaRating,
  RatingTerm,
} from '@/lib/api/persona-rating';

import { mockOutlook } from './outlook';

/* Mock P25 persona ratings: the shape of backend/amm/services/persona_rating.py with invented films.
 * Tamil's rating and hit chance disagree; Kannada has too few films to rate. */

const PEOPLE: Record<string, { label: string; base: number; taste: number; hit: number }> = {
  south_indian: { label: 'South Indian', base: 6.5, taste: 0.1, hit: 0.33 },
  tamil: { label: 'Tamil', base: 6.8, taste: 0.31, hit: 0.24 },
  telugu: { label: 'Telugu', base: 6.1, taste: -0.2, hit: 0.27 },
  malayalam: { label: 'Malayalam', base: 6.7, taste: 0.2, hit: 0.45 },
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
  hit_points: points * 0.1,
  weight: { rating: 1, hit: 1 },
  gate: null,
  why: '',
  parts: parts.map(([l, p, why], i) => ({
    id: `${id}:${i}`,
    label: l,
    points: p,
    logit: p * 0.6,
    why,
    audience_share: 1,
  })),
  ...over,
});

export function mockPersonaRating(m: MovieSummary, id: string): PersonaRating {
  const p = PEOPLE[id] ?? { label: id, base: 6, taste: 0, hit: 0.3 };
  const breakdown = [
    term('craft', 'Craft and quality', -0.4, [['Craft', -0.4, 'Our virtual audience rates it 5.2 / 10.']]),
    term('taste', 'Taste fit', p.taste, [['Drama', p.taste, 'Drama: mean 7.0 vs 6.8, n=25.']]),
    term('support', 'People support', -0.05, [['Nandini Devi (lead)', -0.05, '4 films, 210 posts.']]),
    term('buzz', 'Pre-release buzz', 0, [], { status: 'off', why: 'The film is already out.' }),
    term('hype', 'Hype against delivery', -0.2, [['Falls short of the hype', -0.2, 'expected level 70%, delivered 35%.']]),
    term('freshness', 'Freshness', 0, [], { status: 'no_data', why: 'No type of this film has a hit on record.' }),
  ]; // prettier-ignore
  const total = breakdown.reduce((s, t) => s + t.points, p.base);
  const value = Math.round(total * 10) / 10;
  const film = (key: string, title: string, rating: number, poster: string | null) => ({
    key, title, year: 2025, language: 'tamil', rating, hit_label: rating > 7 ? 'hit' : 'flop',
    similarity: 0.5, why: ['Same type: courtroom or legal drama', 'Genre: drama'], poster_url: poster,
  }); // prettier-ignore
  const o = mockOutlook(m);
  return {
    id: 1,
    movie_id: m.id,
    computed_at: '2026-12-23T09:00:00+00:00',
    persona: { id, label: p.label, version: '2026-12.5', version_id: 7, as_of: '2026-12-22' },
    basis: { mode: 'newest', why: '', as_of: '2026-12-22' },
    model: { version: null, status: { rating: 'default', hit: 'default' }, mae: 0.84, craft: 'provisional' },
    rating: { value, low: value - 1, high: value + 1, base: p.base, total, percentile: 31, films: 40, clamped: false },
    hit: { hit: p.hit, avg: 0.12, flop: 0.88 - p.hit, base: { hit: 0.36, avg: 0.12, flop: 0.52 }, films: 56 },
    disagreement:
      id === 'tamil'
        ? { rating_vs_base: 0.2, hit_vs_base: -0.12, text: 'The rating is above this audience’s average while the hit chance is below it.' }
        : null,
    breakdown,
    gate: { factor: 0.51, craft_level: 0.35, why: 'Support, buzz and freshness bonuses count in full only for a well-made film.' },
    hype: {
      expected: 0.7, delivered: 0.35, delivered_known: true, verdict: 'disappointment',
      components: [{ id: 'hero_scale', label: 'Hero scale', value: 12e6, percentile: 0.88, weight: 0.35, why: 'above 88% of 133 films' }],
      missing: ['Budget'],
    },
    segments: [
      { id: 'mass', label: 'Mass', share: 0.4, status: 'ok', posts: 844, rating: 7.4, hit: 0.31, difference: 0.9 },
      { id: 'young_urban', label: 'Young urban', share: 0.2, status: 'ok', posts: 238, rating: 6.1, hit: 0.2, difference: -0.4 },
      { id: 'diaspora', label: 'Diaspora', share: 0, status: 'not_enough_data', posts: 12, rating: null, hit: null, difference: null },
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
      status: 'ok', persona: r.persona, rating: r.rating, hit: r.hit, hype: r.hype, model: r.model, basis: r.basis,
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
    http.get('/api/movies/:id/personas', ({ params }) => {
      const m = find(params.id);
      return m
        ? HttpResponse.json(mockAcross(m))
        : HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
    }),
  ];
}
