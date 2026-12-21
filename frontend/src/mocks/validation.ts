import { http, HttpResponse } from 'msw';

import type { MovieSummary } from '@/lib/api';
import type {
  LinkedPost,
  ModelVersion,
  MovieValidation,
  Reception,
  SocialResponse,
  ValidationLevel,
  ValidationOverview,
  ValidationPoint,
} from '@/lib/api/validation';

/* Mock P18 data: a deterministic social match + reception for each mock movie (songs, scenes,
 * characters, segments with sample posts), predicted vs observed levels with misses, and a model
 * version history the tuner actions edit in memory. Same shapes as backend/amm/api/validation.py. */

const SONGS = ['Kanmani', 'Theeye', 'Vaa Vaa', 'Kutti Paattu'];
const SCENES = [
  'Courtroom face-off',
  'Temple festival',
  'Market chase',
  'B&W flashback',
  'Warehouse climax',
  'Station kidnap',
];

const post = (i: number, text: string, label: string, method: string): LinkedPost => ({
  key: `x_posts_all:m${i}`,
  platform: i % 3 ? 'x' : 'youtube',
  kind: i % 3 ? 'post' : 'comment',
  posted_at: '2026-11-21T10:00:00',
  text,
  author: `fan${i}`,
  permalink: null,
  intent: 'opinion',
  weight: 1,
  engagement: { likes: 10 * i },
  sentiment: {
    label,
    polarity: label === 'POSITIVE' ? 0.8 : label === 'NEGATIVE' ? -0.6 : 0,
    score: 80,
    source: 'analyser',
  },
  link: { method, confidence: 0.9, evidence: {} },
  data: {},
});

const rec = (type: Reception['type'], key: string, label: string, i: number, start: number | null, approval: number): Reception => ({
  type, key, id: Number(key) || null, label, start_s: start, end_s: start == null ? null : start + 180,
  posts: 40 - i * 4, labelled: 30 - i * 3, weighted: 20 - i, buzz: 30 - i * 4,
  approval, approval_raw: approval, readme_score: approval - 8, pct_positive: approval - 5,
  counts: { positive: 20 - i, neutral: 5, negative: 3 + i }, methods: { name: 3 }, platforms: { x: 10 },
  samples: [post(i * 10 + 1, `${label} was ${approval > 60 ? 'brilliant' : 'boring'}`, approval > 60 ? 'POSITIVE' : 'NEGATIVE', type === 'song' ? 'song_title' : 'description')],
}); // prettier-ignore

function social(m: MovieSummary): SocialResponse {
  const songs = SONGS.map((s, i) =>
    rec('song', String(i + 1), s, i, 900 + i * 1500, [86, 42, 70, 64][i] ?? 50),
  );
  const scenes = SCENES.map((s, i) =>
    rec('scene', String(100 + i), s, i, 300 + i * 900, [88, 61, 35, 82, 90, 40][i] ?? 50),
  );
  return {
    status: 'linked',
    match: {
      tracked_release_id: 95, managed_entity_id: 9000033, entity_name: m.title, title: m.title,
      original_title: null, tmdb_id: null, release_date: '2026-11-20', language: 'tamil',
      confidence: 1, method: 'title',
    }, // prettier-ignore
    candidates: [
      { tracked_release_id: 95, managed_entity_id: 9000033, entity_name: m.title, title: m.title, original_title: null, tmdb_id: null, release_date: '2026-11-20', language: 'tamil', confidence: 1, method: 'title' },
      { tracked_release_id: 12, managed_entity_id: null, entity_name: `${m.title} (2011)`, title: m.title, original_title: null, tmdb_id: null, release_date: '2011-04-01', language: 'tamil', confidence: 0.6, method: 'title' },
    ], // prettier-ignore
    manual: false,
    linked_at: '2026-12-21T10:00:00',
    corpus: { posts: 2154, labelled: 702, with_text: 0, videos: 26, feedback: 26 },
    links: 2770,
    ready: true,
    link_stats: { by_type: { movie: 2180, song: 64, scene: 2 }, llm: { asked: 0, decided: 0 } },
    film: rec('movie', 'film', m.title, 0, null, 71.7),
    songs,
    top_scenes: scenes,
    characters: [
      rec('character', '1', 'Savithri (Keerthy Suresh)', 0, null, 89.9),
      rec('character', '2', 'Mysskin', 1, null, 85.2),
    ],
    segments: [
      rec('segment', 'first_half', 'First half', 1, 0, 62.1),
      rec('segment', 'climax', 'Climax', 0, 6800, 82.3),
    ],
    aspects: [rec('aspect', 'performance', 'Performance', 0, null, 76.9)],
  };
}

const pts = (type: ValidationPoint['type'], labels: string[], pred: number[], obs: number[], start: (i: number) => number): ValidationPoint[] =>
  labels.map((label, i) => {
    const rp = ((pred.filter((v) => v < (pred[i] ?? 0)).length) / Math.max(1, labels.length - 1)) * 100;
    const ro = ((obs.filter((v) => v < (obs[i] ?? 0)).length) / Math.max(1, labels.length - 1)) * 100;
    return { type, key: String(i + 1), id: i + 1, label, start_s: start(i), end_s: start(i) + 180,
             predicted: pred[i] ?? 0, observed: obs[i] ?? 0, n_posts: 10 + i, rank_pred: rp, rank_obs: ro, miss: Math.round(rp - ro) };
  }); // prettier-ignore

function level(
  lv: ValidationLevel['level'],
  metric: ValidationLevel['metric'],
  predictor: string,
  points: ValidationPoint[],
  rho: number,
): ValidationLevel {
  return {
    level: lv, metric, observed: metric, predictor, points,
    stats: { n: points.length, spearman: rho, spearman_p: 0.04, spearman_ci90: [rho - 0.3, Math.min(1, rho + 0.2)], kendall: rho * 0.8, pearson: rho },
    calibration: null,
    misses: points.filter((p) => Math.abs(p.miss ?? 0) >= 25).map((p) => ({ ...p, direction: (p.miss ?? 0) > 0 ? 'over-predicted' : 'under-predicted', samples: [post(99, `${p.label}: not what I expected`, 'NEGATIVE', 'description')] })),
  }; // prettier-ignore
}

function validation(m: MovieSummary): MovieValidation {
  return {
    movie_id: m.id, title: m.title, ready: true, model_version: 'baseline', release_date: '2026-11-20',
    film: rec('movie', 'film', m.title, 0, null, 71.7),
    levels: [
      level('song', 'approval', 'song_overall', pts('song', SONGS, [82, 60, 66, 55], [86, 42, 70, 64], (i) => 900 + i * 1500), 0.8),
      level('scene', 'approval', 'scene_emotion', pts('scene', SCENES, [70, 40, 66, 52, 88, 45], [88, 61, 35, 82, 90, 40], (i) => 300 + i * 900), 0.43),
      level('scene', 'buzz', 'scene_memorability', pts('scene', SCENES, [70, 40, 66, 52, 88, 45], [30, 4, 2, 18, 22, 5], (i) => 300 + i * 900), 0.6),
      { level: 'character', metric: 'approval', observed: 'approval', predictor: 'character_performance', points: [], stats: { n: 2, spearman: null, kendall: null, note: 'needs ≥ 3 targets with posts' }, calibration: null, misses: [] },
    ],
  }; // prettier-ignore
}

export function validationHandlers(movies: () => MovieSummary[]) {
  const versions: ModelVersion[] = [];
  const active = new Map<string, string>();
  const models = () => ({
    active: Object.fromEntries(active),
    baselines: {
      scene_emotion: { induced_intensity: 0.4, engagement_p90: 0.35, reaction_peak: 0.25 },
    },
    versions: [...versions].reverse(),
  });
  const byId = (id: number) => movies().find((m) => m.id === id);
  const notFound = () => HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
  return [
    http.get('/api/validation', () => {
      const body: ValidationOverview = {
        films: movies().slice(0, 4).map((m, i) => ({
          movie_id: m.id, title: m.title, year: m.year ?? null, status: i === 3 ? 'none' : 'linked',
          entity: i === 3 ? null : m.title, ready: i !== 3, posts: i === 3 ? null : 2154 - i * 300,
          approval: i === 3 ? null : 71.7 - i * 6, readme_score: i === 3 ? null : 58.9 - i * 5,
          model_version: 'baseline', levels: i === 3 ? {} : { 'song.approval': { n: 4, spearman: 0.8, kendall: 0.67 }, 'scene.approval': { n: 6, spearman: 0.43, kendall: 0.33 } },
        })), // prettier-ignore
        across: { approval: { points: [], stats: { n: 3, spearman: 0.5, kendall: 0.33 } } },
        models: models(),
      };
      return HttpResponse.json(body);
    }),
    http.get('/api/movies/:id/social', ({ params }) => {
      const m = byId(Number(params.id));
      return m ? HttpResponse.json(social(m)) : notFound();
    }),
    http.get('/api/movies/:id/validation', ({ params }) => {
      const m = byId(Number(params.id));
      return m ? HttpResponse.json(validation(m)) : notFound();
    }),
    http.get('/api/movies/:id/social/posts', ({ request }) => {
      const target = new URL(request.url).searchParams.get('target') ?? '';
      return HttpResponse.json({
        target,
        total: 1,
        offset: 0,
        items: [post(1, 'a linked post', 'POSITIVE', 'name')],
      });
    }),
    http.put('/api/movies/:id/social/match', async ({ request }) => {
      const b = (await request.json()) as { release_id?: number; clear?: boolean };
      return HttpResponse.json({
        status: b.clear ? 'unmatched' : 'matched',
        match: null,
        manual: true,
      });
    }),
    http.post('/api/validation/tune', () => {
      const n = versions.length + 1;
      versions.push({
        id: n, kind: 'scene_emotion', version: `scene_emotion-2026122${n}`, status: 'proposed',
        weights: { induced_intensity: 0.52, engagement_p90: 0.3, reaction_peak: 0.18 },
        baseline: { induced_intensity: 0.4, engagement_p90: 0.35, reaction_peak: 0.25 },
        n_samples: 14, note: null, created_at: '2026-12-21T10:00:00', activated_at: null,
        report: { status: 'improves', rationale: 'leave-one-out mean rho 0.41 → 0.47 (+0.06) on 14 samples', gain_loo: 0.06,
                  changes: { induced_intensity: { from: 0.4, to: 0.52 }, reaction_peak: { from: 0.25, to: 0.18 } } },
      }); // prettier-ignore
      return HttpResponse.json(models(), { status: 201 });
    }),
    http.post('/api/validation/versions/:vid/activate', ({ params }) => {
      const v = versions.find((x) => x.id === Number(params.vid));
      if (!v) return HttpResponse.json({ detail: 'no such model version' }, { status: 404 });
      for (const o of versions)
        if (o.kind === v.kind && o.status === 'active') o.status = 'retired';
      v.status = 'active';
      active.set(v.kind, v.version);
      return HttpResponse.json(models());
    }),
    http.post('/api/validation/rollback', async ({ request }) => {
      const { kind } = (await request.json()) as { kind: string };
      for (const o of versions) if (o.kind === kind && o.status === 'active') o.status = 'retired';
      active.delete(kind);
      return HttpResponse.json(models());
    }),
  ];
}
