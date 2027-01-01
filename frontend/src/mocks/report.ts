import { http, HttpResponse } from 'msw';

import type { EmotionFamilyId } from '@/design/emotions';
import type { MovieSummary } from '@/lib/api';
import type {
  Act,
  Metric,
  ReportMoment,
  PeopleResponse,
  ReportResponse,
  SceneRow,
  Scorecard,
  ScenesTable,
} from '@/lib/api/report';
import type { Segment } from '@/lib/api/timeline';

import { faceStateFor } from './faces';
import type { SyntheticTimeline } from './timeline';

/* Mock P17 data, deterministic from the synthetic timeline (scenes with their P14 briefs, the
 * engagement curve) and the mock faces: the movie report + scorecard, the scenes table with
 * facets, and the people list. Same shapes as backend/amm/api/report.py. */

const r1 = (v: number) => Math.round(v * 10) / 10;
const typeOf = (sc: Segment) =>
  ((sc.data.scene_types as { type: string; confidence: number }[] | undefined) ?? [])[0];

type Brief = {
  engagement: { mean: number; min: number; max: number; peak: number };
  audience: { family: string; nuance: string };
  scores: {
    emotion: number; craft: number; memorability: number; skippable: number; novelty: number; drag: boolean;
    rubric: { id: string; label: string; value: number };
  };
}; // prettier-ignore
function at<T>(xs: readonly T[], i: number): T {
  const v = xs[Math.max(0, Math.min(xs.length - 1, i))];
  if (v === undefined) throw new Error('empty mock list');
  return v;
}
const brief = (sc: Segment) => sc.data as unknown as Brief;
const momentOf = (sc: Segment, label: string): ReportMoment => ({
  t: r1(sc.start_s),
  scene: sc.data.idx as number,
  label,
});
const metric = (value: number | null, rationale: string, moments: ReportMoment[], extra: Partial<Metric> = {}): Metric =>
  ({ value, unit: null, band: null, inputs: {}, rationale, moments, ...extra }); // prettier-ignore

export function mockScorecard(tl: SyntheticTimeline): Scorecard {
  const scenes = tl.segments.scene;
  const dur = tl.duration;
  const eng = tl.series['audience.engagement']?.columns.engagement ?? new Float64Array();
  const N = 240;
  const t: number[] = [];
  const e: number[] = [];
  const es: number[] = [];
  const fortune: number[] = [];
  for (let i = 0; i < N; i++) {
    const x = (i / (N - 1)) * dur;
    t.push(r1(x));
    const v = eng[Math.min(eng.length - 1, Math.floor(x))] ?? 50;
    e.push(r1(v));
    const u = i / (N - 1);
    fortune.push(r1(-0.3 + 0.6 * u + 0.15 * Math.sin(u * 9)));
  }
  for (let i = 0; i < N; i++) {
    let s = 0;
    let n = 0;
    for (let k = Math.max(0, i - 4); k <= Math.min(N - 1, i + 4); k++) {
      s += e[k] ?? 0;
      n++;
    }
    es.push(r1(s / n));
  }
  const sorted = [...e].sort((a, b) => a - b);
  const median = sorted[Math.floor(N / 2)] ?? 50;
  const peaksIdx = [0.12, 0.38, 0.5, 0.72, 0.9].map((u) => Math.round(u * (N - 1)));
  const peaks = peaksIdx.map((i, k) => {
    const pt = t[i] ?? 0;
    const sc = scenes.find((s) => s.start_s <= pt && s.end_s > pt) ?? at(scenes, 0);
    return {
      t: pt, value: (es[i] ?? 60) + 12, smoothed: es[i] ?? 60, prominence: 14 - k,
      scene: sc.data.idx as number, label: typeOf(sc)?.type.replace(/_/g, ' ') ?? 'Scene',
      reaction: k === 4 ? 'whistle' : k === 1 ? 'gasp' : null, summary: (sc.data.summary as string) ?? null,
      why: `engagement ${Math.round((es[i] ?? 60) + 12)}, ${14 - k} above its surroundings`,
    }; // prettier-ignore
  });
  const q = dur / 4;
  const labels = ['Act I: setup', 'Act IIa: rising', 'Act IIb: complications', 'Act III: climax'];
  const ids = ['act_1', 'act_2a', 'act_2b', 'act_3'];
  const acts: Act[] = labels.map((label, i) => ({
    id: ids[i] ?? 'act', label, start_s: i * q, end_s: (i + 1) * q, scenes: null,
    summary: `Mock summary of ${label.toLowerCase()}.`, source: 'llm',
    engagement_mean: r1(56 + ((i * 7) % 12)), peak: null,
  })); // prettier-ignore
  const sm = (i: number, l: string) => momentOf(at(scenes, i), l);
  const songScenes = scenes.filter((s) => typeOf(s)?.type === 'song');
  const m = {
    first_act_grip: metric(61.2, 'first 20 min average 61 against the film’s 58', [sm(1, 'hook')], { band: 'good', score: 61.2 }),
    sagging_middle: metric(0, 'no stretch between Act I and Act III stays under 48 for 8 min', [], { band: 'none', unit: 'min' }),
    second_half_drop: metric(-2.4, 'second half averages 2.4 above the first', [sm(8, 'second half')], { band: 'rises', unit: 'pts' }),
    first_half: metric(57.1, 'mean engagement 55 before the interval (film median 56)', []),
    second_half: metric(63.7, 'mean engagement 57 after the interval (film median 56)', []),
    pacing: metric(62, 'scene lengths and cutting fit their type 78/100; 18% of the film drags; longest lull in the middle 8.0 min', []),
    judged_action: metric(61, 'Thrill 5.8/10: The market fight has one big moment. Staging 6.4/10: Clear and inventive.', [sm(5, 'Thrill (5.8)')]),
    judged_comedy: metric(null, 'Only 1.2 min of comedy track scenes; scored from 3 min.', [], { band: 'n/a' }),
    judged_villain: metric(54.3, 'Motive and depth 4.9/10: He is cruel because the plot needs it.', [sm(6, 'Motive and depth (4.9)')]),
    judged_visuals: metric(66.7, 'Photography 7/10: Warm light carries the village scenes.', [sm(2, 'Photography (7)')]),
    interval_hook: metric(68.5, 'interval block lift 9, interval rubric 72, a gasp at the block', [sm(Math.floor(scenes.length / 2), 'interval block')], { band: 'good', score: 68.5 }),
    climax_payoff: metric(78.4, 'climax lift 14, peak 88, a whistle', [sm(scenes.length - 2, 'climax')], { band: 'good', score: 78.4 }),
    variety: metric(57.3, '7 families, entropy 0.73', [], { band: 'good', inputs: { families: { tension: 0.31, joy: 0.22, sadness: 0.14, love: 0.1 } } }),
    repeat_value: metric(55, 'peaks, whistles and song virality', [], { band: 'mixed' }),
    whistle_moments: metric(3, '3 whistle reactions with p ≥ 0.5', [sm(3, 'whistle'), sm(9, 'whistle')]),
    elevation_moments: metric(4, '4 hero intro / build-up scenes', [sm(0, 'hero intro')]),
    lead_screen_share: metric(31, 'Hero is on screen 31% of the story', [], { unit: '%' }),
    hero_villain_balance: metric(0.62, 'villain on screen 0.62x the hero', [], { band: 'balanced' }),
    heroine_screen_share: metric(9, 'heroine 9% of the story', [], { unit: '%' }),
    certification: {
      ...metric(null, 'violence 48, language 12, sensuality 8, disturbing 20', [], { band: 'UA 13+' }), value: null, band: 'UA 13+',
      dimensions: {
        violence: { value: 48, rationale: '4 fights, gunshots', moments: [sm(5, 'fight')] },
        language: { value: 12, rationale: '2 flagged words', moments: [] },
        sensuality: { value: 8, rationale: 'no intimate scenes', moments: [] },
        disturbing: { value: 20, rationale: 'one tense death scene', moments: [] },
      },
    },
    arc: { value: 'rags_to_riches', rationale: 'r = 0.71', moments: [] },
    songs: {
      count: songScenes.length,
      minutes: r1(songScenes.reduce((s, x) => s + x.end_s - x.start_s, 0) / 60),
      mean_overall: 64,
      speed_breakers: songScenes.length > 1 ? 1 : 0,
      rationale: `${songScenes.length} songs; one breaks the pace after the interval`,
      moments: songScenes.map((s, i) => momentOf(s, `song ${i + 1}`)),
      map: songScenes.map((s, i) => ({
        idx: i, title: `Mock Song ${i + 1}`, start_s: s.start_s, end_s: s.end_s, position: s.start_s / dur,
        band: s.start_s / dur < 0.5 ? 'first half' : 'second half', presentation: 'lip_sync',
        overall: i % 2 ? 48 : 76, virality: i % 2 ? 31 : 69, speed_breaker: i === 1 ? 0.52 : 0.1,
        is_speed_breaker: i === 1, scene: s.data.idx as number,
      })), // prettier-ignore
    },
    craft: {
      overall: 66,
      rationale: 'P14 craft parts averaged over the scenes',
      parts: {
        pacing: metric(62, 'cut rate near the type norms', [sm(2, 'best paced')]),
        cinematography: metric(71, 'composition and light', []),
        performance: metric(74, 'face intensity matches the scene', []),
        sound: metric(58, 'mix and events', []),
      },
    },
    stats: {
      fights: metric(4, '4 fight scenes', []),
      comedy_minutes: metric(11, '11 minutes of comedy', []),
      dialogue_density: metric(92, '92 words a minute of story', []),
      languages: { te: 0.82, en: 0.18 },
    },
  } satisfies Scorecard['metrics']; // prettier-ignore
  const st = {
    runtime_s: dur,
    story_s: dur * 0.96,
    scenes: scenes.length,
    songs: songScenes.length,
  };
  return {
    version: '1', taxonomy: '1.0.0', stats: st,
    arc: {
      t, engagement: e, engagement_smooth: es, fortune, fortune_z: fortune,
      shape: { id: 'rags_to_riches', label: 'Rags to riches', gloss: 'a steady rise', fit: 0.71, fits: { rags_to_riches: 0.71, cinderella: 0.42 }, clear: true, template: fortune.map((_, i) => r1(-1 + (2 * i) / (N - 1))), rationale: 'fortune climbs across the film (r = 0.71)' },
      peaks, median, mean: r1(e.reduce((a, b) => a + b, 0) / N), p90: sorted[Math.floor(N * 0.9)] ?? null,
      story_span: [0, dur * 0.96], smooth_s: 60,
    },
    acts, metrics: m,
    segments: [
      { kind: 'hero_intro', label: 'Hero intro', start_s: at(scenes, 0).start_s, end_s: at(scenes, 0).end_s, scenes: [0, 0], confidence: 0.8, why: 'the hero walks in to a whistle', source: 'roles',
        rubric: { id: 'hero_intro', value: 72, coverage: 1, rationale: 'build-up and reveal land', strengths: ['build-up', 'reveal'], weaknesses: ['dialogue'], criteria: [{ label: 'Build-up', score: 80 }, { label: 'Dialogue', score: 44 }], scene: 0 },
        engagement: { mean: 64, peak: { t: at(scenes, 0).start_s + 5, value: 82 } }, audience_family: 'joy' as EmotionFamilyId },
      { kind: 'climax', label: 'Climax', start_s: at(scenes, scenes.length - 2).start_s, end_s: at(scenes, scenes.length - 1).end_s, scenes: [scenes.length - 2, scenes.length - 1], confidence: 0.9, why: 'the final fight', source: 'synthesis',
        rubric: null, engagement: { mean: 71, peak: null }, audience_family: 'tension' as EmotionFamilyId },
    ],
    characters: [],
    rating: {
      value: 7.2, out_of: 10, base: 7.6,
      components: { engagement: { value: 63, weight: 0.22 }, first_act: { value: 61.2, weight: 0.1 }, interval: { value: 68.5, weight: 0.1 }, climax: { value: 78.4, weight: 0.16 }, craft: { value: 66, weight: 0.14 }, songs: { value: 64, weight: 0.08 }, variety: { value: 57.3, weight: 0.06 }, repeat: { value: 55, weight: 0.14 } },
      penalties: { drag_share: 0.4 }, drag_scenes: [4, 7],
      verdict: 'Strong', verdict_line: 'Strong: the climax is its strength (78); the variety is the weak spot (57).',
      rationale: 'weighted mean 7.6 of the components, minus 0.4 for drag', moments: [sm(4, 'drag'), sm(7, 'drag')],
    },
    what_worked: [
      { point: 'A climax that pays off', why: 'lift 14 over the film, peak 88', moments: [sm(scenes.length - 2, 'climax')], source: 'model', metric: 'climax_payoff' },
      { point: 'The interval twist lands', why: 'the story critic cites the reveal', moments: [sm(Math.floor(scenes.length / 2), 'twist')], source: 'llm' },
    ],
    what_didnt: [
      { point: 'Song 2 stalls the second half', why: 'speed-breaker 0.52', moments: [sm(7, 'song 2')], source: 'model', metric: 'songs' },
    ],
    verdict: 'Strong: the climax is its strength (78); the variety is the weak spot (57).',
    top_emotions: [{ family: 'tension', share: 0.31 }, { family: 'joy', share: 0.22 }],
  } as Scorecard; // prettier-ignore
}

export function mockSceneRows(
  tl: SyntheticTimeline,
  chars: { id: number; name: string | null; label: string; scenes: number[] }[],
): ScenesTable {
  const rows: SceneRow[] = tl.segments.scene.map((sc) => {
    const b = brief(sc);
    const idx = sc.data.idx as number;
    const ty = typeOf(sc);
    const fam = (sc.data.dominant_emotion as string) ?? null;
    return {
      idx, start_s: sc.start_s, end_s: sc.end_s, duration_s: r1(sc.end_s - sc.start_s), region: null,
      types: ty ? [{ type: ty.type, label: ty.type.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase()), confidence: ty.confidence }] : [],
      summary: (sc.data.summary as string) ?? null, location: (sc.data.location as string) ?? null,
      time_of_day: (sc.data.time_of_day as string) ?? null, narrative: (sc.data.narrative_function as string) ?? null,
      expressed: { family: fam as EmotionFamilyId | null, nuance: null, intensity: null },
      audience: { family: (b.audience?.family as EmotionFamilyId) ?? null, nuance: b.audience?.nuance ?? null },
      engagement: { mean: b.engagement?.mean ?? null, peak: b.engagement ? { t: b.engagement.peak, value: b.engagement.max } : null, min: b.engagement?.min ?? null },
      scores: {
        emotion: b.scores?.emotion ?? null, rubric: b.scores?.rubric.value ?? null, rubric_id: b.scores?.rubric.id ?? null,
        rubric_label: b.scores?.rubric.label ?? null, craft: b.scores?.craft ?? null, memorability: b.scores?.memorability ?? null,
        novelty: b.scores?.novelty ?? null, skippable: b.scores?.skippable ?? null, drag: b.scores?.drag ?? false,
      },
      characters: chars.filter((c) => c.scenes.includes(idx)).slice(0, 4).map((c) => ({ id: c.id, name: c.name ?? c.label, screen_s: null })),
      flags: { song: ty?.type === 'song', fight: ty?.type === 'fight' || ty?.type === 'action', comedy: ty?.type === 'comedy' },
      song_idx: null,
    }; // prettier-ignore
  });
  const types = [
    ...new Map(
      rows.flatMap((r) => r.types).map((t) => [t.type, { type: t.type, label: t.label }]),
    ).values(),
  ];
  const families = [
    ...new Set(rows.flatMap((r) => [r.audience.family, r.expressed.family]).filter(Boolean)),
  ] as EmotionFamilyId[];
  const nuances: Record<string, string[]> = {};
  for (const r of rows) {
    if (!r.audience.family || !r.audience.nuance) continue;
    const list = (nuances[r.audience.family] ??= []);
    if (!list.includes(r.audience.nuance)) list.push(r.audience.nuance);
  }
  const characters = chars
    .map((c) => ({
      id: c.id,
      name: c.name ?? c.label,
      scenes: rows.filter((r) => r.characters.some((x) => x.id === c.id)).length,
    }))
    .filter((c) => c.scenes > 0);
  return { movie_id: 0, rows, facets: { types, families, nuances, characters } }; // prettier-ignore
}

export function reportHandlers(
  movieFor: (id: number) => MovieSummary | undefined,
  timelineFor: (id: number) => SyntheticTimeline | null,
) {
  const notFound = () => HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
  return [
    http.get('/api/movies/:id/report', ({ params }) => {
      const id = Number(params.id);
      const m = movieFor(id);
      if (!m) return notFound();
      const tl = timelineFor(id);
      const sc = tl ? mockScorecard(tl) : null;
      const st = tl ? faceStateFor(id, timelineFor) : null;
      const body: ReportResponse = {
        movie: {
          id, title: m.title, original_title: m.original_title ?? null, year: m.year, languages: m.languages,
          duration_s: m.duration_s, poster_url: m.poster_url, backdrop_url: null, genres: ['Action', 'Drama'],
          release_date: null, overview: null, tmdb_vote: null, tmdb_votes: null,
        },
        ready: !!sc, computed_at: sc ? '2026-12-20T10:00:00Z' : null, scorecard: sc,
        synthesis: sc ? { logline: 'A small-town mechanic takes on the cartel that runs his river.', plot_summary: null, genre: null, tone: null, target_audience: null, themes: null } : null,
        cast: (st?.characters ?? []).slice(0, 4).map((c, i) => ({
          character_id: c.id, character: c.name ?? c.label, role: ['hero', 'heroine', 'villain', 'mentor'][i] ?? null,
          lead_rank: c.lead_rank, screen_time_s: c.screen_time_s, screen_share: c.screen_share, dialogue_s: c.dialogue_s,
          first_appearance_s: c.first_appearance_s, why: null,
          actor: c.person ? { credit_id: 100 + i, person_id: c.person.id, name: c.person.name, role: 'actor', character: c.name, photo_url: null, popularity: null,
            track_record: { basis: 'films released before this one', before: '2026-01-01', films: 12 - i * 3, lead_films: 6 - i, mean_rating: 6.8 - i * 0.3, hit_rate: 0.45, recent: [{ date: '2024-05-01', title: 'Mock Hit', rating: 7.1 }] } } : null,
        })),
        crew: [{ credit_id: 900, person_id: 900, name: 'Mock Director', role: 'director', character: null, photo_url: null, popularity: null, track_record: { basis: 'films released before this one', before: null, films: 4, mean_rating: 7.2, hit_rate: 0.5 } }],
        comparables: { ready: false, scored_movies: 1, needed: 2, items: [] },
      }; // prettier-ignore
      return HttpResponse.json(body);
    }),
    http.get('/api/movies/:id/scenes/table', ({ params }) => {
      const id = Number(params.id);
      if (!movieFor(id)) return notFound();
      const tl = timelineFor(id);
      const st = tl ? faceStateFor(id, timelineFor) : null;
      const t = tl
        ? mockSceneRows(tl, st?.characters ?? [])
        : {
            movie_id: id,
            rows: [],
            facets: { types: [], families: [], nuances: {}, characters: [] },
          };
      return HttpResponse.json({ ...t, movie_id: id });
    }),
    http.get('/api/movies/:id/people', ({ params }) => {
      const id = Number(params.id);
      const m = movieFor(id);
      if (!m) return notFound();
      const tl = timelineFor(id);
      const st = tl ? faceStateFor(id, timelineFor) : null;
      const body: PeopleResponse = {
        movie_id: id, duration_s: m.duration_s, ready: !!st, scorecard: !!tl, dialogue_source: 'named',
        characters: (st?.characters ?? []).map((c, i) => ({
          id: c.id, label: c.label, name: c.name, person: c.person ? { id: c.person.id, name: c.person.name, photo_url: null } : null,
          thumb_url: c.thumb_url, screen_time_s: c.screen_time_s, screen_share: c.screen_share, first_appearance_s: c.first_appearance_s,
          scenes: c.scenes, dialogue_s: c.dialogue_s, lead_rank: c.lead_rank, is_lead: c.is_lead, confidence: c.confidence, rationale: null,
          dialogue: { lines: 20 - i * 3 },
          story_role: ['hero', 'heroine', 'villain', 'mentor'][i] ?? null, story_why: null,
          emotional_range: { nuances: 9 - i, families: 5 - Math.min(i, 3), entropy: 0.7, readings: 400, intensity: 0.5, rationale: 'mock',
            top: [{ family: 'joy' as EmotionFamilyId, nuance: 'amusement', share: 0.3 }, { family: 'tension' as EmotionFamilyId, nuance: 'determination', share: 0.2 }] },
          presence: Array.from({ length: 160 }, (_, k) => (((k * (i + 3)) % 7) < 3 ? r1(0.2 + ((k * 13) % 8) / 10) : 0)),
          credit: c.person ? { credit_id: 100 + i, person_id: c.person.id, name: c.person.name, role: 'actor', character: c.name, photo_url: null, popularity: null, track_record: { basis: 'prior films', before: null, films: 10 - i, mean_rating: 6.5, hit_rate: 0.4 } } : null,
        })),
      }; // prettier-ignore
      return HttpResponse.json(body);
    }),
  ];
}
