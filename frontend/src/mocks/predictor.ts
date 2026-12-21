import { http, HttpResponse } from 'msw';

import type { MovieSummary } from '@/lib/api';
import type {
  CompareResponse,
  CompareRow,
  FeatureMeta,
  FeaturesResponse,
  FeatureValue,
  Prediction,
  PredictorInputs,
  PredictorSchemaSummary,
} from '@/lib/api/predictor';

/* Mock P19 data, same shapes as backend/amm/api/predictor.py: a small slice of the feature schema
 * (every group, pre and post), deterministic per-film values, the /v1/predict/upcoming inputs, a
 * mock AuraPredictor that can be "down" (`setMockPredictorUp(false)`), and Compare. */

const f = (
  key: string,
  group: FeatureMeta['group'],
  type: FeatureMeta['type'],
  unit: string,
  range: [number, number] | null,
  definition: string,
  avail: 'pre' | 'post' = 'pre',
  source = 'movie_scorecard',
  aura: string | null = null,
): FeatureMeta => ({
  key,
  group,
  type,
  unit,
  range,
  values: null,
  avail,
  source,
  aura,
  definition,
});

const MOVIE: FeatureMeta[] = [
  f('runtime_min', 'content', 'number', 'min', [0, 400], 'Film runtime from the media file.', 'pre', 'ingest', 'runtime'),
  f('language', 'content', 'string', '', null, 'Primary spoken language.', 'pre', 'ingest', 'language'),
  f('genres', 'content', 'string_list', '', null, 'TMDB genres.', 'pre', 'tmdb_enrich', 'genres'),
  f('engagement_mean', 'content', 'number', 'score 0-100', [0, 100], 'Mean virtual-audience engagement.', 'pre', 'audience_model'),
  f('first_act_grip', 'content', 'number', 'score 0-100', [0, 100], 'Mean engagement over the first 20 minutes.'),
  f('sagging_middle_min', 'content', 'number', 'min', [0, 400], 'Longest sag between Act I and Act III.'),
  f('climax_payoff', 'content', 'number', 'score 0-100', [0, 100], 'Climax lift, peak, rubric and reactions.'),
  f('arc_shape', 'content', 'category', '', null, 'Best-fitting arc shape.'),
  f('song_count', 'music', 'integer', 'songs', [0, 40], 'Songs in the film.', 'pre', 'songs_detect'),
  f('song_mean_overall', 'music', 'number', 'score 0-100', [0, 100], 'Mean overall song score.', 'pre', 'song_scores'),
  f('lead_actor_name', 'star_crew', 'string', '', null, 'The lead actor.', 'pre', 'characters', 'lead_actor_name'),
  f('lead_actor_hits_last3', 'star_crew', 'integer', 'films', [0, 3], 'Hits among the last 3 prior films.', 'pre', 'tmdb_enrich', 'lead_actor_hits_last3'),
  f('director_name', 'star_crew', 'string', '', null, 'The credited director.', 'pre', 'credits_parse', 'director_name'),
  f('craft_overall', 'craft', 'number', 'score 0-100', [0, 100], 'Mean of the six craft averages.', 'pre', 'scene_scores'),
  f('va_rating', 'audience', 'number', 'rating 0-10', [0, 10], 'The virtual-audience rating.'),
  f('va_verdict', 'audience', 'string', '', null, 'The rating verdict.'),
  f('drop_risk_share', 'audience', 'number', 'fraction', [0, 1], 'Share of story time at drop risk.', 'pre', 'audience_model'),
  f('social_approval', 'social', 'number', 'score 0-100', [0, 100], 'Observed film approval.', 'post', 'social_validation'),
  f('tmdb_vote_average', 'social', 'number', 'rating 0-10', [0, 10], 'TMDB vote average.', 'post', 'tmdb_enrich', 'tmdb_vote_average'),
]; // prettier-ignore

export const mockPredictorSchema: PredictorSchemaSummary = {
  version: '1.1.0',
  hash: 'mockhash',
  groups: {
    content: { label: 'Content', description: 'Story shape, structure and audience emotions.' },
    music: { label: 'Music', description: 'Songs and background score.' },
    star_crew: { label: 'Star & crew', description: 'Lead, director, music director.' },
    craft: { label: 'Craft', description: 'Sound, pacing, performance, cinematography.' },
    audience: { label: 'Audience model', description: 'Virtual-audience outputs.' },
    social: {
      label: 'Social (post-release)',
      description: 'Observed reception. Post-release only.',
    },
  },
  levels: { movie: MOVIE, scene: [], song: [] },
};

const r1 = (x: number) => Math.round(x * 10) / 10;
const SHAPES = ['rags_to_riches', 'man_in_a_hole', 'icarus', 'tragedy'];

export function mockFeatureValues(m: MovieSummary): Record<string, FeatureValue> {
  const k = m.id;
  const rating = m.overall_rating ?? null;
  return {
    runtime_min: m.duration_s ? r1(m.duration_s / 60) : null,
    language: m.languages[0] ?? null,
    genres: ['Action', 'Drama'],
    engagement_mean: r1(48 + ((k * 7) % 15)),
    first_act_grip: r1(45 + ((k * 11) % 20)),
    sagging_middle_min: r1((k * 3) % 9),
    climax_payoff: r1(55 + ((k * 13) % 30)),
    arc_shape: SHAPES[k % SHAPES.length] ?? null,
    song_count: 3 + (k % 3),
    song_mean_overall: r1(50 + ((k * 5) % 25)),
    lead_actor_name: `Lead Actor ${k}`,
    lead_actor_hits_last3: k % 4 === 3 ? null : k % 4,
    director_name: `Director ${k}`,
    craft_overall: r1(55 + ((k * 9) % 25)),
    va_rating: rating,
    va_verdict: m.verdict ? 'Mixed' : null,
    drop_risk_share: r1(((k * 17) % 30) / 100),
    social_approval: k % 2 ? r1(60 + k) : null,
    tmdb_vote_average: null,
  };
}

let predictorUp = true;
/** Tests flip the mock AuraPredictor server up or down. */
export function setMockPredictorUp(up: boolean) {
  predictorUp = up;
}
const predictions = new Map<number, Prediction>();

const arc = (k: number, n: number) => ({
  engagement: Array.from({ length: n }, (_, i) => r1(50 + 18 * Math.sin((i / (n - 1)) * Math.PI * (1 + (k % 3)) + k))),
  fortune: Array.from({ length: n }, (_, i) => Math.round((Math.sin((i / (n - 1)) * Math.PI * 2 + k) * (k % 2 ? 1 : -1)) * 100) / 100),
}); // prettier-ignore

const SCORECARD: [string, string, 'up' | 'down'][] = [
  ['va_rating', 'Rating', 'up'],
  ['engagement_mean', 'Engagement (mean)', 'up'],
  ['first_act_grip', 'First-act grip', 'up'],
  ['sagging_middle_min', 'Sagging middle', 'down'],
  ['climax_payoff', 'Climax payoff', 'up'],
  ['craft_overall', 'Craft', 'up'],
  ['song_mean_overall', 'Songs (mean)', 'up'],
];

const delta = (v: FeatureValue, b: FeatureValue) =>
  typeof v === 'number' && typeof b === 'number' ? r1(v - b) : null;

const round1 = (x: number | null) => (x == null ? null : Math.round(x * 10) / 10);
const mockRatings = (rating: number | null) =>
  [...new Set([4, 6, 8, ...(rating == null ? [] : [round1(rating) ?? 0])])].sort((a, b) => a - b);

export function predictorHandlers(movies: () => MovieSummary[]) {
  const find = (id: number) => movies().find((m) => m.id === id);
  const notFound = () => HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
  return [
    http.get('/api/predictor/schema', () => HttpResponse.json(mockPredictorSchema)),
    http.get('/api/predictor/health', () =>
      HttpResponse.json({ reachable: predictorUp, url: 'http://127.0.0.1:8082' }),
    ),
    http.get('/api/movies/:id/features', ({ params }) => {
      const m = find(Number(params.id));
      if (!m) return notFound();
      const features = mockFeatureValues(m);
      const filled = Object.values(features).filter((v) => v != null).length;
      const body: FeaturesResponse = {
        schema_version: '1.1.0', schema_hash: 'mockhash', movie_id: m.id, title: m.title,
        computed_at: '2026-12-21T10:00:00Z', pre_release_only: false,
        post_release_keys: ['social_approval', 'tmdb_vote_average'], stored: m.status === 'analyzed',
        features,
        provenance: {
          va_rating: { source: 'movie_scorecard', rationale: 'weighted mean 6.0 minus penalties' },
          climax_payoff: { source: 'movie_scorecard', rationale: 'climax mean 63 (+10 vs median)' },
        },
        validation: {
          valid: true, schema_version: '1.1.0', errors: [], scene_errors: [], song_errors: [],
          coverage: { filled, total: MOVIE.length, by_group: {} },
        },
        scenes: [], songs: [], prediction: predictions.get(m.id) ?? null,
      }; // prettier-ignore
      return HttpResponse.json(body);
    }),
    http.get('/api/movies/:id/predictor', ({ params }) => {
      const m = find(Number(params.id));
      if (!m) return notFound();
      const rating = m.overall_rating;
      const body: PredictorInputs = {
        movie_id: m.id,
        inputs: {
          title: m.title, release_date: null, language: 'telugu', budget: null,
          runtime_min: m.duration_s ? Math.round(m.duration_s / 60) : null, genre: 'Action, Drama',
          cbfc_rating: 'UA', production_company: 'Mock Studios', lead_actor: `Lead Actor ${m.id}`,
          supporting_actors: ['Support A', 'Support B'], director: `Director ${m.id}`, music_director: null,
        },
        sources: {
          genre: 'TMDB genres', lead_actor: "AuraPredictor's spelling",
          director: "credited name; not in AuraPredictor's data, so it is unknown there",
          cbfc_rating: 'our indicative band UA 13+, not a real certificate',
        },
        missing: ['release_date', 'budget'], user_keys: ['release_date', 'budget'],
        rating, verdict: m.verdict,
        request_fields: { movieName: 'title', releaseDate: 'release_date', language: 'language', budget: 'budget', runtime: 'runtime_min', leadActor: 'lead_actor' },
        endpoint: 'http://127.0.0.1:8082/v1/predict/upcoming', budget_unit: 'USD',
        required: ['title', 'release_date', 'language', 'budget', 'runtime_min'],
        ratings: mockRatings(rating), rating_ceiling: 8.05,
        last: predictions.get(m.id) ?? null,
      }; // prettier-ignore
      return HttpResponse.json(body);
    }),
    http.post('/api/movies/:id/predictor/predict', async ({ params, request }) => {
      const m = find(Number(params.id));
      if (!m) return notFound();
      const body = (await request.json()) as { release_date?: string; budget?: number };
      const rating = m.overall_rating;
      const base = {
        request: { movieName: m.title, releaseDate: body.release_date, budget: body.budget, leadActor: `Lead Actor ${m.id}`, ratings: mockRatings(rating) },
        rating, bands: [], chosen: null, currency: 'USD',
      }; // prettier-ignore
      const missing = [
        ...(body.release_date ? [] : ['release_date']),
        ...(body.budget ? [] : ['budget']),
      ];
      if (missing.length)
        return HttpResponse.json({
          ...base,
          status: 'incomplete',
          message: `fill in ${missing.join(', ')} first`,
          missing,
        });
      if (!predictorUp)
        return HttpResponse.json({
          ...base,
          status: 'unavailable',
          message:
            'AuraPredictor is not reachable at http://127.0.0.1:8082 (ConnectError). Start its server (python scripts/serve_api.py) and try again.',
        });
      const budget = body.budget ?? 1;
      const bands = mockRatings(rating).map((r) => ({
        rating: r, revenue: budget * r * 0.45, low: budget * r * 0.25, high: budget * r * 0.8, currency: 'USD',
      })); // prettier-ignore
      const chosen = rating == null ? null : bands.findIndex((b) => b.rating === round1(rating));
      const p: Prediction = {
        ...base, status: 'ok', bands, chosen, at: '2026-12-21T10:00:00Z', model_version: '2026-11-14',
        notes: ['No --rating-range given -- assumed 1000, typical for a well-received telugu film.'],
        why: rating == null ? 'no virtual-audience rating yet (run the analysis): default scenarios' : `AuraPredictor scored our virtual-audience rating ${round1(rating)?.toFixed(1)} itself`,
      }; // prettier-ignore
      predictions.set(m.id, p);
      return HttpResponse.json(p);
    }),
    http.get('/api/compare', ({ request }) => {
      const ids = (new URL(request.url).searchParams.get('ids') ?? '')
        .split(',')
        .map(Number)
        .filter((n) => Number.isInteger(n) && n > 0);
      if (ids.length < 2 || ids.length > 4)
        return HttpResponse.json({ detail: 'pick 2 to 4 movies' }, { status: 422 });
      const ms = ids.map(find);
      if (ms.some((m) => !m)) return notFound();
      const list = ms as MovieSummary[];
      const feats = list.map(mockFeatureValues);
      const n = 101;
      const row = (key: string): Pick<CompareRow, 'values' | 'deltas'> => {
        const values = feats.map((x) => x[key] ?? null);
        return {
          values,
          deltas: values.map((v, i) => (i === 0 ? null : delta(v, values[0] ?? null))),
        };
      };
      const body: CompareResponse = {
        schema_version: '1.1.0',
        movies: list.map((m) => ({
          id: m.id, title: m.title, year: m.year, poster_url: m.poster_url, ready: m.status === 'analyzed',
          rating: m.overall_rating, verdict: m.verdict, arc_shape: mockFeatureValues(m).arc_shape as string | null,
          runtime_min: m.duration_s ? r1(m.duration_s / 60) : null,
        })), // prettier-ignore
        arcs: {
          x: Array.from({ length: n }, (_, i) => i / (n - 1)),
          series: list.map((m) =>
            m.status === 'analyzed'
              ? { movie_id: m.id, ...arc(m.id, n) }
              : { movie_id: m.id, engagement: null, fortune: null },
          ),
        },
        scorecard: SCORECARD.map(([key, label, better]) => ({
          key, label, better, unit: MOVIE.find((x) => x.key === key)?.unit ?? '', ...row(key),
        })), // prettier-ignore
        songs: list.map((m) => ({
          movie_id: m.id,
          songs: Array.from({ length: 2 + (m.id % 2) }, (_, i) => ({
            idx: i, title: i === 0 ? `${m.title} Theme` : null, start_s: 600 + i * 1500, duration_s: 210,
            song_type: i === 0 ? 'mass' : 'melody', presentation: 'performance',
            overall: r1(50 + ((m.id * 7 + i * 11) % 35)), audio_score: r1(55 + i * 4), lyrics_score: r1(48 + i * 3),
            video_score: r1(60 - i * 2), placement_score: r1(70 - i * 5), virality: r1(45 + ((m.id * 3 + i * 9) % 40)),
          })),
        })), // prettier-ignore
        features: MOVIE.map((meta) => {
          const r = row(meta.key);
          const nums = r.values.filter((v): v is number => typeof v === 'number');
          const known = r.values.filter((v) => v != null);
          const spread =
            meta.range && nums.length >= 2
              ? r1((Math.max(...nums) - Math.min(...nums)) / (meta.range[1] - meta.range[0]) * 100) / 100
              : known.length >= 2
                ? new Set(known.map((v) => JSON.stringify(v))).size > 1 ? 1 : 0
                : null; // prettier-ignore
          return { key: meta.key, group: meta.group, type: meta.type, unit: meta.unit, avail: meta.avail, definition: meta.definition, spread, ...r };
        }).sort((a, b) => (a.spread == null ? 1 : 0) - (b.spread == null ? 1 : 0) || (b.spread ?? 0) - (a.spread ?? 0)), // prettier-ignore
        groups: Object.fromEntries(
          Object.entries(mockPredictorSchema.groups).map(([k, g]) => [k, g.label]),
        ) as CompareResponse['groups'],
      };
      return HttpResponse.json(body);
    }),
  ];
}
