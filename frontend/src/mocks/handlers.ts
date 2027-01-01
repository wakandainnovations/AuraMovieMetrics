/** MSW request handlers implementing the docs/API.md contract against an in-memory library. */
import { delay, http, HttpResponse } from 'msw';

import type {
  AnalyzeRequest,
  FieldError,
  Job,
  JobDetail,
  JobEvent,
  MovieDetail,
  MovieList,
  MovieListParams,
  MovieSummary,
  StageState,
} from '@/lib/api/types';
import { ANALYSIS_PROFILES, MOVIE_SORTS, MOVIE_STATUSES } from '@/lib/api/types';

import { downsampleSeries } from '@/features/timeline/series-cache';
import type { Credit, CreditNew, CreditPatch, CreditsResponse } from '@/lib/api/credits';
import type { SceneEdit } from '@/lib/api/scenes';
import { SEGMENT_KINDS, type Segment, type SegmentKindName } from '@/lib/api/timeline';

import { mockCredits } from './credits';
import { mockEmotionWindow } from './emotion';
import { mockShotDetail, mockVisualSummary } from './visual';
import { mockCosts, mockEstimate, mockStory } from './story';
import { reportHandlers } from './report';
import { archetypeHandlers } from './archetypes';
import { personaHandlers } from './personas';
import { setupHandlers } from './setup';
import { studioHandlers } from './studio';
import { trackRecordHandlers } from './track-record';
import { validationHandlers } from './validation';
import { outlookHandlers } from './outlook';
import { personaRatingHandlers } from './persona-rating';
import { predictorHandlers } from './predictor';
import { mockSongs } from './songs';
import {
  addMockRating,
  mockAnnotationRows,
  mockMoments,
  mockRatings,
  removeMockRating,
} from './screening';
import { addFeedback, feedbackFor, mockSceneScores, removeFeedback, SCORE_KEY } from './audience';
import { faceHandlers, faceStateFor, namedTranscript, speakingPeople } from './faces';
import { seedMovies } from './data';
import {
  DEMO_MEDIA_BASE,
  DEMO_MOVIE_ID,
  syntheticTimeline,
  type SyntheticTimeline,
} from './timeline';

/** Mirrors the backend DAG (amm/stages) and profiles.yaml weights. */
const STAGE_DEFS: Pick<StageState, 'name' | 'label' | 'description' | 'resource' | 'depends_on'>[] =
  [
    { name: 'ingest', label: 'Ingest', description: 'Validate, hash, probe', resource: 'io', depends_on: [] },
    { name: 'proxy', label: 'Proxy', description: 'Browser-safe H.264/AAC MP4', resource: 'cpu', depends_on: ['ingest'] },
    { name: 'audio', label: 'Audio', description: '16 kHz mono + 44.1 kHz stereo WAV', resource: 'io', depends_on: ['ingest'] },
    { name: 'thumbnails', label: 'Thumbnails', description: 'Sprite sheets + WebVTT', resource: 'cpu', depends_on: ['proxy'] },
    { name: 'waveform', label: 'Waveform', description: 'Peaks JSON', resource: 'cpu', depends_on: ['audio'] },
  ]; // prettier-ignore
const WEIGHTS: Record<string, number> = {
  ingest: 1,
  proxy: 12,
  audio: 2,
  thumbnails: 2,
  waveform: 1,
};
const STAGES = STAGE_DEFS.map((d) => d.name);
/** Mock analysis speed: a whole "analysis" takes this long, so the UI visibly moves. */
const MOCK_JOB_MS = 90_000;

interface MockJob extends Job {
  startedAt: number;
  finishedAt?: number;
  profile: MovieSummary['analysis_profile'];
  cancel_requested: boolean;
  stages: string[];
  force: string[];
  logs: JobEvent[];
  logged: Set<string>;
}

let eventSeq = 1;
function log(job: MockJob, message: string, extra: Partial<JobEvent> = {}) {
  job.logs.push({
    id: eventSeq++,
    ts: new Date().toISOString(),
    kind: 'log',
    level: 'info',
    stage: null,
    message,
    data: {},
    ...extra,
  });
}

function newJob(
  db: MockDb,
  movie: MovieSummary,
  kind: Job['kind'],
  stages = STAGES,
  force: string[] = [],
): MockJob {
  const job: MockJob = {
    id: Math.max(100, ...db.jobs.map((j) => j.id)) + 1,
    movie_id: movie.id,
    movie_title: movie.title,
    kind,
    status: 'queued',
    progress: 0,
    stage: null,
    eta_s: null,
    error: null,
    created_at: new Date().toISOString(),
    startedAt: Date.now(),
    profile: movie.analysis_profile,
    cancel_requested: false,
    stages,
    force,
    logs: [],
    logged: new Set(),
  };
  log(job, `Queued ${kind} (${job.profile} profile): ${stages.join(', ')}`, { kind: 'job' });
  return job;
}

/** Stage states derived from overall progress (stages run in order, weighted like the backend). */
function stageStates(job: MockJob): StageState[] {
  const total = job.stages.reduce((a, s) => a + (WEIGHTS[s] ?? 1), 0);
  let acc = 0;
  const at = job.progress * total;
  return job.stages.map((name) => {
    const def = STAGE_DEFS.find((d) => d.name === name) ?? {
      name,
      label: name,
      description: '',
      resource: 'cpu' as const,
      depends_on: [],
    };
    const w = WEIGHTS[name] ?? 1;
    const local = Math.max(0, Math.min(1, (at - acc) / w));
    acc += w;
    let status: StageState['status'] = 'pending';
    if (job.status === 'done' || local >= 1) status = 'done';
    else if (local > 0 || (job.status === 'running' && at === acc - w))
      status =
        job.status === 'running' ? 'running' : job.status === 'failed' ? 'failed' : 'cancelled';
    else if (job.status === 'cancelled') status = 'cancelled';
    const runtime = status === 'done' ? (w / total) * (MOCK_JOB_MS / 1000) : null;
    return {
      ...def,
      version: '1',
      status,
      progress: status === 'done' ? 1 : local,
      message: status === 'running' ? 'working…' : null,
      attempts: status === 'pending' ? 0 : 1,
      forced: job.force.includes(name),
      started_at: status === 'pending' ? null : new Date(job.startedAt).toISOString(),
      finished_at: status === 'done' ? new Date().toISOString() : null,
      runtime_s: runtime,
      peak_rss_mb: status === 'pending' ? null : 180 + w * 20,
      eta_s:
        status === 'running' ? Math.round(((1 - local) * w * MOCK_JOB_MS) / total / 1000) : null,
      error: status === 'failed' ? 'mock failure' : null,
      metrics: {},
      outputs: {},
    } satisfies StageState;
  });
}

function publicJob(j: MockJob): Job {
  return {
    id: j.id,
    movie_id: j.movie_id,
    movie_title: j.movie_title,
    label: j.label ?? null,
    kind: j.kind,
    status: j.status,
    progress: j.progress,
    stage: j.stage,
    eta_s: j.eta_s,
    error: j.error,
    created_at: j.created_at,
  };
}

function jobDetail(j: MockJob, db: MockDb): JobDetail {
  const movie = db.movies.find((m) => m.id === j.movie_id);
  return {
    ...publicJob(j),
    profile: j.profile,
    params: { profile: j.profile, stages: j.stages, force: j.force },
    attempts: j.status === 'queued' ? 0 : 1,
    worker_id: j.status === 'running' ? 'mock:1' : null,
    cancel_requested: j.cancel_requested,
    started_at: j.status === 'queued' ? null : new Date(j.startedAt).toISOString(),
    finished_at: j.finishedAt ? new Date(j.finishedAt).toISOString() : null,
    heartbeat_at: null,
    movie_duration_s: movie?.duration_s ?? null,
    stages: stageStates(j),
    edges: STAGE_DEFS.flatMap((d) =>
      d.depends_on.filter((x) => j.stages.includes(x)).map((x) => [x, d.name] as [string, string]),
    ).filter(([, to]) => j.stages.includes(to)),
    last_event_id: j.logs.at(-1)?.id ?? 0,
  };
}

export interface MockDb {
  movies: MovieSummary[];
  jobs: MockJob[];
  latencyMs: number;
}

/** P13 mock LLM state per mock DB: custom budgets and spend so far, by movie id. */
const llmState = new WeakMap<MockDb, { budget: Map<number, number>; spent: Map<number, number> }>();
function llm(db: MockDb) {
  let st = llmState.get(db);
  if (!st) {
    st = { budget: new Map(), spent: new Map() };
    llmState.set(db, st);
  }
  return st;
}

export function createDb(opts: { latencyMs?: number } = {}): MockDb {
  const movies = seedMovies();
  const db: MockDb = { movies, jobs: [], latencyMs: opts.latencyMs ?? 350 };
  for (const m of movies.filter((x) => ['analyzing', 'queued', 'failed'].includes(x.status))) {
    const j = newJob(db, m, 'analyze');
    j.created_at = m.created_at;
    if (m.status === 'analyzing') {
      j.status = 'running';
      j.progress = m.progress ?? 0;
      j.startedAt = Date.now() - j.progress * MOCK_JOB_MS;
    } else if (m.status === 'failed') {
      j.status = 'failed';
      j.progress = 0.3;
      j.error = 'proxy: mock failure';
      j.finishedAt = Date.now();
      log(j, 'proxy: attempt 3 failed: mock failure', { level: 'error', stage: 'proxy' });
    }
    db.jobs.push(j);
  }
  return db;
}

/** Advance job progress from wall-clock time; one job runs at a time (one GPU-heavy model). */
function tick(db: MockDb, now = Date.now()) {
  let running = db.jobs.find((j) => j.status === 'running');
  if (!running) {
    running = db.jobs.find((j) => j.status === 'queued');
    if (running) {
      running.status = 'running';
      running.startedAt = now;
    }
  }
  if (!running) return;
  const p = Math.min(1, (now - running.startedAt) / MOCK_JOB_MS);
  running.progress = p;
  const states = stageStates(running);
  running.stage = states.find((st) => st.status === 'running')?.name ?? null;
  running.eta_s = Math.round(((1 - p) * MOCK_JOB_MS) / 1000);
  for (const st of states)
    for (const phase of st.status === 'done'
      ? ['running', 'done']
      : st.status === 'running'
        ? ['running']
        : [])
      if (!running.logged.has(`${st.name}:${phase}`)) {
        running.logged.add(`${st.name}:${phase}`);
        log(running, `${st.name}: ${phase}`, { kind: 'stage', stage: st.name });
      }
  const movie = db.movies.find((m) => m.id === running.movie_id);
  if (movie) {
    movie.status = p >= 1 ? 'analyzed' : 'analyzing';
    movie.progress = p >= 1 ? null : p;
    movie.updated_at = new Date(now).toISOString();
    if (p >= 1) {
      movie.overall_rating = (60 + ((movie.id * 37) % 35)) / 10;
      movie.verdict = 'Fresh analysis: open the report for details';
      movie.top_emotions = [
        { family: 'joy', share: 0.3 },
        { family: 'tension', share: 0.2 },
        { family: 'love', share: 0.15 },
      ];
    }
  }
  for (const m of db.movies) {
    const j = db.jobs.find((x) => x.movie_id === m.id && x.status === 'queued');
    if (j) m.progress = 0;
  }
  if (p >= 1) {
    running.status = 'done';
    running.finishedAt = now;
    log(running, 'Job complete', { kind: 'job' });
    tick(db, now);
  }
}

function filterSort(movies: MovieSummary[], p: MovieListParams): MovieSummary[] {
  const q = p.q?.trim().toLowerCase();
  let out = movies.filter(
    (m) =>
      (!q ||
        m.title.toLowerCase().includes(q) ||
        (m.original_title ?? '').toLowerCase().includes(q)) &&
      (!p.status || m.status === p.status) &&
      (!p.language || m.languages.includes(p.language)) &&
      (!p.year || m.year === p.year),
  );
  const sort = p.sort ?? 'recent';
  const key: Record<string, (m: MovieSummary) => number | string> = {
    recent: (m) => m.created_at,
    title: (m) => m.title.toLowerCase(),
    year: (m) => m.year ?? 0,
    rating: (m) => m.main_rating?.value ?? m.overall_rating ?? -1,
    runtime: (m) => m.duration_s ?? 0,
  };
  const k = key[sort] ?? ((m: MovieSummary) => m.created_at);
  const dir = (p.order ?? (sort === 'title' ? 'asc' : 'desc')) === 'asc' ? 1 : -1;
  out = [...out].sort((a, b) => (k(a) < k(b) ? -dir : k(a) > k(b) ? dir : 0));
  return out;
}

function parseParams(url: URL): MovieListParams {
  const g = (k: string) => url.searchParams.get(k) ?? undefined;
  const p: MovieListParams = {};
  const q = g('q');
  if (q) p.q = q;
  const status = g('status');
  if (status && (MOVIE_STATUSES as readonly string[]).includes(status))
    p.status = status as MovieSummary['status'];
  const lang = g('language');
  if (lang) p.language = lang;
  const year = Number(g('year'));
  if (year) p.year = year;
  const sort = g('sort');
  if (sort && (MOVIE_SORTS as readonly string[]).includes(sort))
    p.sort = sort as NonNullable<MovieListParams['sort']>;
  const order = g('order');
  if (order === 'asc' || order === 'desc') p.order = order;
  return p;
}

const MEDIA_EXT = /\.(mp4|mkv|mov|avi|webm|m4v|ts|m2ts|mpg|mpeg|wmv|flv)$/i;

function validate(body: Partial<AnalyzeRequest>): FieldError[] {
  const errs: FieldError[] = [];
  const path = body.source_path?.trim() ?? '';
  if (!path.startsWith('/'))
    errs.push({ loc: ['body', 'source_path'], msg: 'Must be an absolute path' });
  else if (!MEDIA_EXT.test(path))
    errs.push({ loc: ['body', 'source_path'], msg: 'Not a supported video file' });
  else if (path.includes('missing'))
    errs.push({ loc: ['body', 'source_path'], msg: 'File not found' });
  if (!body.profile || !(ANALYSIS_PROFILES as readonly string[]).includes(body.profile))
    errs.push({ loc: ['body', 'profile'], msg: 'Choose fast, standard or deep' });
  if (body.tmdb_id !== undefined && (!Number.isInteger(body.tmdb_id) || body.tmdb_id <= 0))
    errs.push({ loc: ['body', 'tmdb_id'], msg: 'TMDB id must be a positive integer' });
  return errs;
}

function titleFromPath(path: string): string {
  const file = path.split('/').pop() ?? path;
  return file
    .replace(MEDIA_EXT, '')
    .replace(/[._]+/g, ' ')
    .replace(/\b(19|20)\d{2}\b.*$/, '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Demo media for the mock movie 1 (generated by `npm run demo-media` into e2e/media/). */
function demoMedia(): MovieDetail['media'] {
  const b = DEMO_MEDIA_BASE;
  return {
    proxy: `${b}/demo.mp4`,
    proxy_info: { width: 160, height: 90, fps: 24, encoder: 'libx264', bytes: 0 },
    thumbnails_vtt: `${b}/sprites/thumbs.vtt`,
    thumbnails: { count: 0, interval_s: 2, tile_width: 160, tile_height: 90 },
    waveform: [
      { file: 'waveform.json', peaks_per_s: 50, length: 0, url: `${b}/waveform.json` },
      {
        file: 'waveform_overview.json',
        peaks_per_s: 2,
        length: 0,
        url: `${b}/waveform_overview.json`,
      },
    ],
    audio: { mono_16k: null, stereo_44k: null },
    subtitles: [
      { language: 'eng', title: 'English', kind: 'text', default: true, forced: false, url: null },
    ],
    chapters: [],
    stems: {
      sample_rate: 8000,
      model: 'demo-clicks',
      approximate: false,
      items: ['dialogue', 'music', 'vocals', 'other'].map((name) => ({
        name,
        url: `${b}/stems/${name}.flac`,
      })),
    },
  };
}

function timelineFor(db: MockDb, id: number) {
  const m = db.movies.find((x) => x.id === id);
  return m && m.id === DEMO_MOVIE_ID && m.duration_s ? syntheticTimeline(m.duration_s) : null;
}

function songsFor(db: MockDb, id: number) {
  const tl = timelineFor(db, id);
  if (!tl) return db.movies.some((x) => x.id === id) ? [] : null;
  const scenes = tl.segments.scene.filter(
    (sc) => (sc.data.scene_types as { type: string }[] | undefined)?.[0]?.type === 'song',
  );
  return mockSongs(scenes, tl.transcript);
}

function timelineHandlers(db: MockDb) {
  return [
    http.get('/api/movies/:id/series/catalog', ({ params }) => {
      const tl = timelineFor(db, Number(params.id));
      return HttpResponse.json({ movie_id: Number(params.id), items: tl?.catalog ?? [] });
    }),
    http.get('/api/movies/:id/series', ({ params, request }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      const q = new URL(request.url).searchParams;
      const keys = (q.get('keys') ?? '').split(',').filter(Boolean);
      const from = Number(q.get('from') ?? 0);
      const to = Number(q.get('to') ?? tl?.duration ?? 0);
      const res = Number(q.get('resolution') ?? 1000);
      const series = [];
      const missing: string[] = [];
      for (const k of keys) {
        const d = tl?.series[k];
        if (!d) missing.push(k);
        else series.push(downsampleSeries(k, d.t, d.columns, d.dt, from, to, res));
      }
      return HttpResponse.json({
        movie_id: id,
        from_s: from,
        to_s: to,
        resolution: res,
        series,
        missing,
      });
    }),
    http.get('/api/movies/:id/segments', ({ params, request }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      const q = new URL(request.url).searchParams;
      const kinds = (q.get('kinds') ?? '').split(',').filter(Boolean);
      const bad = kinds.filter((k) => !(SEGMENT_KINDS as readonly string[]).includes(k));
      if (!kinds.length || bad.length)
        return HttpResponse.json({ detail: `unknown kind(s): ${bad.join(', ')}` }, { status: 422 });
      const from = q.has('from') ? Number(q.get('from')) : null;
      const to = q.has('to') ? Number(q.get('to')) : null;
      const out: Record<string, unknown> = {};
      const st = kinds.includes('utterance') ? faceStateFor(id, (x) => timelineFor(db, x)) : null;
      const names = st
        ? new Map(namedTranscript(st, tl?.transcript ?? []).map((u) => [u.id, u]))
        : null;
      for (const k of kinds as SegmentKindName[]) {
        let items = (tl?.segments[k] ?? []).filter(
          (s) => (from === null || s.end_s > from) && (to === null || s.start_s < to),
        );
        if (k === 'utterance' && names)
          items = items.map((s) => {
            const u = names.get(Number(String(s.id).split(':')[1]));
            return u?.speaker_key
              ? { ...s, group: u.character ?? s.group, data: { ...s.data, speaker_key: u.speaker_key } }
              : s;
          }); // prettier-ignore
        out[k] = {
          count: items.length,
          truncated: false,
          items,
          meta:
            k === 'subtitle' ? { track: items.length ? 0 : null, language: 'eng', tracks: [] } : {},
        };
      }
      return HttpResponse.json({ movie_id: id, from_s: from, to_s: to, kinds: out });
    }),
    http.get('/api/movies/:id/emotion', ({ params, request }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      const q = new URL(request.url).searchParams;
      const from = Number(q.get('from') ?? 0);
      const to = Number(q.get('to') ?? 0);
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json(mockEmotionWindow(tl.segments.scene, from, to, tl.duration));
    }),
    http.get('/api/movies/:id/emotion/summary', ({ params }) => {
      const tl = timelineFor(db, Number(params.id));
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json({
        status: 'ok', summary: null,
        scenes: tl.segments.scene.map((s) => ({ idx: s.data.idx, start_s: s.start_s, end_s: s.end_s, emotion: s.data.expressed_emotion })),
      }); // prettier-ignore
    }),
    // ---- P13 LLM + story
    http.get('/api/movies/:id/llm/estimate', ({ params }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json(
        mockEstimate(
          id,
          tl.segments.scene.length,
          llm(db).spent.get(id) ?? 1.58,
          llm(db).budget.get(id) ?? 10,
        ),
      );
    }),
    http.put('/api/movies/:id/llm/budget', async ({ params, request }) => {
      const id = Number(params.id);
      const body = (await request.json()) as { budget_usd: number | null };
      if (body.budget_usd == null) llm(db).budget.delete(id);
      else llm(db).budget.set(id, body.budget_usd);
      return HttpResponse.json({
        movie_id: id,
        budget_usd: llm(db).budget.get(id) ?? 10,
        custom: body.budget_usd != null,
        spent_usd: llm(db).spent.get(id) ?? 1.58,
      });
    }),
    http.post('/api/movies/:id/llm/run', async ({ params, request }) => {
      const m = db.movies.find((x) => x.id === Number(params.id));
      const tl = m && timelineFor(db, m.id);
      if (!m || !tl) return HttpResponse.json({ detail: 'Movie not found' }, { status: 404 });
      const body = (await request.json()) as { max_cost_usd?: number };
      const est = mockEstimate(
        m.id,
        tl.segments.scene.length,
        llm(db).spent.get(m.id) ?? 1.58,
        llm(db).budget.get(m.id) ?? 10,
      );
      if (!est.within_budget)
        return HttpResponse.json(
          {
            detail: 'Estimated cost would pass the budget. Raise the budget first.',
            estimate: est,
          },
          { status: 402 },
        );
      if (body.max_cost_usd != null && est.total_usd > body.max_cost_usd * 1.05 + 0.01)
        return HttpResponse.json(
          { detail: `The estimate is now $${est.total_usd.toFixed(2)}.`, estimate: est },
          { status: 409 },
        );
      const active = db.jobs.find(
        (j) => j.movie_id === m.id && (j.status === 'queued' || j.status === 'running'),
      );
      if (active)
        return HttpResponse.json(
          {
            detail: `“${m.title}” already has job #${active.id} ${active.status}`,
            job_id: active.id,
          },
          { status: 409 },
        );
      const nj = newJob(db, m, 'llm');
      db.jobs.push(nj);
      return HttpResponse.json({ job: publicJob(nj), estimate: est }, { status: 201 });
    }),
    // ---- P15 songs
    http.get('/api/movies/:id/songs', ({ params }) => {
      const id = Number(params.id);
      const songs = songsFor(db, id);
      if (!songs) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      const items = songs.map(
        ({
          lines: _l,
          audio_features: _a,
          video_features: _v,
          lyrics: _y,
          score_detail: _s,
          detection: _d,
          ...b
        }) => b,
      );
      return HttpResponse.json({ movie_id: id, count: items.length, items });
    }),
    http.get('/api/movies/:id/songs/lyrics', ({ params }) => {
      const id = Number(params.id);
      const songs = songsFor(db, id) ?? [];
      return HttpResponse.json({
        movie_id: id,
        songs: songs.map((s) => ({
          idx: s.idx,
          title: s.title,
          start_s: s.start_s,
          end_s: s.end_s,
          language: s.lyrics_language,
          lines: s.lines,
        })),
      });
    }),
    http.get('/api/movies/:id/songs/:idx', ({ params }) => {
      const song = songsFor(db, Number(params.id))?.find((s) => s.idx === Number(params.idx));
      if (!song) return HttpResponse.json({ detail: 'song not found' }, { status: 404 });
      return HttpResponse.json(song);
    }),
    // ---- P14 virtual audience + scores
    http.get('/api/movies/:id/audience', ({ params }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      const rx = tl.segments.reaction;
      return HttpResponse.json({
        movie_id: id, available: true,
        summary: { markers: rx.filter((x) => x.group !== 'drop').length, drops: rx.filter((x) => x.group === 'drop').length },
      }); // prettier-ignore
    }),
    http.get('/api/movies/:id/scenes/:idx/scores', ({ params }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      const sc = tl?.segments.scene.find((s) => s.data.idx === Number(params.idx));
      if (!tl || !sc) return HttpResponse.json({ detail: 'scene not found' }, { status: 404 });
      const available = !!sc.data.scores;
      return HttpResponse.json({
        movie_id: id,
        scene: { idx: sc.data.idx, start_s: sc.start_s, end_s: sc.end_s, summary: null },
        available,
        scores: available ? mockSceneScores(sc) : {},
        engagement: sc.data.engagement ?? {},
        audience_emotion: sc.data.audience ?? {},
        feedback: feedbackFor(id).filter((f) => f.scene_idx === sc.data.idx),
      });
    }),
    http.get('/api/movies/:id/scores/feedback', ({ params }) =>
      HttpResponse.json({ movie_id: Number(params.id), items: feedbackFor(Number(params.id)) }),
    ),
    http.post('/api/movies/:id/scores/feedback', async ({ params, request }) => {
      const id = Number(params.id);
      const b = (await request.json()) as { scene_idx: number; score: string; verdict: 'confirm' | 'correct'; value?: number; note?: string }; // prettier-ignore
      if (!SCORE_KEY.test(b.score))
        return HttpResponse.json({ detail: `unknown score: ${b.score}` }, { status: 422 });
      if (b.verdict === 'correct' && b.value == null)
        return HttpResponse.json({ detail: 'a correction needs a value' }, { status: 422 });
      const row = addFeedback(id, {
        scene_idx: b.scene_idx, score: b.score, verdict: b.verdict, model_value: null,
        value: b.value ?? null, note: b.note ?? null,
      }); // prettier-ignore
      return HttpResponse.json(row, { status: 201 });
    }),
    http.delete('/api/movies/:id/scores/feedback/:fid', ({ params }) =>
      removeFeedback(Number(params.id), Number(params.fid))
        ? HttpResponse.json({ ok: true })
        : HttpResponse.json({ detail: 'feedback not found' }, { status: 404 }),
    ),
    http.get('/api/movies/:id/moments', ({ params }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json(mockMoments(id, tl));
    }),
    http.get('/api/movies/:id/ratings', ({ params }) =>
      HttpResponse.json(mockRatings(Number(params.id))),
    ),
    http.post('/api/movies/:id/ratings', async ({ params, request }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      const b = (await request.json()) as import('@/lib/api/screening').RatingBody;
      if (!(b.intensity >= 1 && b.intensity <= 5))
        return HttpResponse.json({ detail: 'intensity must be 1-5' }, { status: 422 });
      const scene = tl?.segments.scene.find((s) => s.data.idx === b.scene_idx);
      if (!scene) return HttpResponse.json({ detail: 'scene not found' }, { status: 404 });
      return HttpResponse.json(addMockRating(id, scene, b), { status: 201 });
    }),
    http.delete('/api/movies/:id/ratings/:rid', ({ params }) =>
      removeMockRating(Number(params.id), Number(params.rid))
        ? HttpResponse.json({ deleted: Number(params.rid) })
        : HttpResponse.json({ detail: 'rating not found' }, { status: 404 }),
    ),
    http.get('/api/movies/:id/annotations', ({ params, request }) => {
      const id = Number(params.id);
      const rows = [
        ...mockAnnotationRows(id),
        ...feedbackFor(id).map((f) => ({
          id: 10_000 + f.id, target_type: 'scene_score', target_id: null, scene_idx: f.scene_idx,
          at_s: null, field: f.score, verdict: f.verdict, old_value: { value: f.model_value },
          new_value: { value: f.value }, note: f.note, author: 'local', created_at: f.created_at,
        })),
      ]; // prettier-ignore
      if (new URL(request.url).searchParams.get('format') === 'csv') {
        const cols = ['id', 'target_type', 'scene_idx', 'at_s', 'field', 'verdict', 'old_value', 'new_value', 'note'] as const; // prettier-ignore
        const cell = (v: unknown) => (v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v)); // prettier-ignore
        const csv = [cols.join(','), ...rows.map((r) => cols.map((c) => JSON.stringify(cell(r[c]))).join(','))].join('\n'); // prettier-ignore
        return new HttpResponse(csv, { headers: { 'Content-Type': 'text/csv', 'Content-Disposition': `attachment; filename="movie-${id}-annotations.csv"` } }); // prettier-ignore
      }
      const counts: Record<string, number> = {};
      for (const r of rows) counts[r.target_type] = (counts[r.target_type] ?? 0) + 1;
      return HttpResponse.json({ movie_id: id, title: 'Mock', counts, items: rows });
    }),
    http.get('/api/movies/:id/story', ({ params }) => {
      const id = Number(params.id);
      const tl = timelineFor(db, id);
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json(mockStory(id, tl.segments.scene));
    }),
    http.get('/api/llm/costs', ({ request }) =>
      HttpResponse.json(mockCosts(Number(new URL(request.url).searchParams.get('days') ?? 30))),
    ),
    http.get('/api/movies/:id/visual/summary', ({ params }) => {
      const tl = timelineFor(db, Number(params.id));
      if (!tl) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      return HttpResponse.json(mockVisualSummary(tl.segments.shot));
    }),
    http.get('/api/movies/:id/visual/shots/:idx', ({ params }) => {
      const tl = timelineFor(db, Number(params.id));
      const s = tl?.segments.shot[Number(params.idx)];
      if (!s) return HttpResponse.json({ detail: 'shot not found' }, { status: 404 });
      return HttpResponse.json(mockShotDetail(s));
    }),
    http.get('/api/movies/:id/transcript', ({ params, request }) => {
      const id = Number(params.id);
      if (!db.movies.some((m) => m.id === id))
        return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      const tl = timelineFor(db, id);
      const q = new URL(request.url).searchParams;
      const from = q.has('from') ? Number(q.get('from')) : null;
      const to = q.has('to') ? Number(q.get('to')) : null;
      const kind = q.get('kind') ?? 'all';
      const cursor = q.has('cursor') ? Number(q.get('cursor')) : null;
      const limit = Number(q.get('limit') ?? 2000);
      const needle = (q.get('q') ?? '').toLowerCase();
      const all = (tl?.transcript ?? []).filter(
        (u) =>
          (from === null || u.end_s > from) &&
          (to === null || u.start_s < to) &&
          (kind === 'all' || u.kind === kind) &&
          (cursor === null || u.idx >= cursor) &&
          (!needle ||
            [u.text_original, u.text_roman, u.text_en].some((t) =>
              t?.toLowerCase().includes(needle),
            )),
      );
      const st = faceStateFor(id, (x) => timelineFor(db, x));
      const named = st ? namedTranscript(st, all) : all;
      const whoQ = q.get('who');
      const filtered = whoQ ? named.filter((u) => (whoQ === 'unresolved' ? u.kind === 'dialogue' && !u.speaker_key : u.speaker_key === whoQ)) : named; // prettier-ignore
      const items = filtered.slice(0, limit);
      const next = filtered[limit];
      const speakers = ['S1', 'S2', 'S3'].map((sid) => {
        const mine = (tl?.transcript ?? []).filter((u) => u.speaker === sid);
        return {
          id: sid,
          talk_s: mine.reduce((acc, u) => acc + u.end_s - u.start_s, 0),
          lines: mine.length,
          first_s: mine[0]?.start_s ?? 0,
        };
      });
      return HttpResponse.json({
        movie_id: id, from_s: from, to_s: to, count: items.length, items,
        next_cursor: next ? next.idx : null, next_from_s: next ? next.start_s : null,
        speakers: tl ? speakers : [], languages: tl ? { te: 0.8, en: 0.2 } : {},
        film_language: tl ? 'te' : null, asr_backend: tl ? 'mlx:whisper-large-v3-mlx' : null,
        diarization_backend: tl ? 'wespeaker' : null, translation_provider: tl ? 'whisper' : null,
        subtitle_check: [], people: st ? speakingPeople(st) : [], resolved_share: st ? 0.8 : null,
      }); // prettier-ignore
    }),
  ];
}

/* Scene corrections (P05) on the synthetic timeline: the edits replay over the detected scenes,
 * like the backend's re-derive (split snaps to a shot start within 1 s; merge removes the scene
 * boundary nearest at_s within 0.5 s). */
const baseScenes = new WeakMap<SyntheticTimeline, Segment[]>();
const mockEdits = new Map<number, SceneEdit[]>();
let nextEditId = 1;

function rederiveScenes(tl: SyntheticTimeline, edits: SceneEdit[]): SceneEdit[] {
  const base = baseScenes.get(tl) ?? tl.segments.scene;
  baseScenes.set(tl, base);
  let bounds = base.slice(1).map((s) => s.start_s);
  const cuts = tl.segments.shot.map((s) => s.start_s);
  const out = edits.map((e) => {
    if (e.op === 'split') {
      const near = cuts.reduce(
        (b, c) => (Math.abs(c - e.at_s) < Math.abs(b - e.at_s) ? c : b),
        -1e9,
      );
      const t = Math.abs(near - e.at_s) <= 1 ? near : e.at_s;
      const ok = t > 0 && t < tl.duration && !bounds.some((b) => Math.abs(b - t) < 1e-6);
      if (ok) bounds = [...bounds, t].sort((a, b) => a - b);
      return { ...e, applied_s: ok ? t : null, snapped: ok && t !== e.at_s };
    }
    const near = bounds.reduce(
      (b, c) => (Math.abs(c - e.at_s) < Math.abs(b - e.at_s) ? c : b),
      -1e9,
    );
    const ok = Math.abs(near - e.at_s) <= 0.5;
    if (ok) bounds = bounds.filter((b) => b !== near);
    return { ...e, applied_s: ok ? near : null, snapped: false };
  });
  const edges = [0, ...bounds, tl.duration];
  tl.segments.scene = edges.slice(0, -1).map((a, k) => {
    const b = edges[k + 1] ?? tl.duration;
    const same = base.find((s) => s.start_s === a && s.end_s === b);
    if (same) return { ...same, id: `scene:${k}`, data: { ...same.data, idx: k } };
    const from = base.find((s) => s.start_s <= a && s.end_s > a) ?? base[0];
    return {
      id: `scene:${k}`, kind: 'scene', start_s: a, end_s: b, label: `Scene ${k + 1}`, group: null,
      data: { ...from?.data, idx: k, source: 'human', boundary_source: 'human', confidence: 1,
              rationale: 'edited by a person', shot_count: cuts.filter((c) => c >= a && c < b).length },
    } satisfies Segment;
  }); // prettier-ignore
  return out;
}

function sceneEditHandlers(db: MockDb) {
  const tlOr404 = (id: number) => timelineFor(db, id);
  return [
    http.get('/api/movies/:id/scenes/edits', ({ params }) => {
      const id = Number(params.id);
      const tl = tlOr404(id);
      const items = tl ? rederiveScenes(tl, mockEdits.get(id) ?? []) : [];
      return HttpResponse.json({ movie_id: id, items });
    }),
    http.post('/api/movies/:id/scenes/edits', async ({ params, request }) => {
      const id = Number(params.id);
      const tl = tlOr404(id);
      if (!tl) return HttpResponse.json({ detail: 'no scenes for this film yet' }, { status: 409 });
      const body = (await request.json()) as { op: 'split' | 'merge'; at_s: number; note?: string };
      const edit: SceneEdit = {
        id: nextEditId++, op: body.op, at_s: body.at_s, note: body.note ?? null,
        created_at: new Date().toISOString(), applied_s: null, snapped: false,
      }; // prettier-ignore
      const prev = mockEdits.get(id) ?? [];
      const out = rederiveScenes(tl, [...prev, edit]);
      const mine = out[out.length - 1];
      if (!mine || mine.applied_s == null) {
        rederiveScenes(tl, prev);
        const detail =
          body.op === 'merge' ? 'no scene boundary near there to merge' : 'cannot split there';
        return HttpResponse.json({ detail }, { status: 422 });
      }
      mockEdits.set(id, [...prev, edit]);
      const probe = body.op === 'merge' ? body.at_s : mine.applied_s;
      const sc = tl.segments.scene.find((s) => s.start_s <= probe + 1e-6 && s.end_s > probe + 1e-6);
      return HttpResponse.json(
        {
          edit: mine,
          scenes: tl.segments.scene.length,
          scene: sc ? { idx: sc.data.idx, start_s: sc.start_s, end_s: sc.end_s, source: sc.data.source, confidence: sc.data.confidence } : null,
        },
        { status: 201 },
      ); // prettier-ignore
    }),
    http.delete('/api/movies/:id/scenes/edits/:editId', ({ params }) => {
      const id = Number(params.id);
      const tl = tlOr404(id);
      const prev = mockEdits.get(id) ?? [];
      const keep = prev.filter((e) => e.id !== Number(params.editId));
      if (!tl || keep.length === prev.length)
        return HttpResponse.json(
          { detail: `Edit ${String(params.editId)} not found` },
          { status: 404 },
        );
      mockEdits.set(id, keep);
      return HttpResponse.json({ movie_id: id, items: rederiveScenes(tl, keep) });
    }),
  ];
}

function creditHandlers(db: MockDb) {
  const store = new Map<number, CreditsResponse>();
  const get = (id: number) => {
    const m = db.movies.find((x) => x.id === id);
    if (!m) return null;
    let d = store.get(id);
    if (!d) store.set(id, (d = mockCredits(id, m.title)));
    return d;
  };
  const find = (d: CreditsResponse, cid: number) =>
    d.groups.flatMap((g) => g.credits).find((c) => c.id === cid);
  return [
    http.get('/api/movies/:id/credits', ({ params }) => {
      const d = get(Number(params.id));
      return d
        ? HttpResponse.json(d)
        : HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
    }),
    http.patch('/api/movies/:id/credits/:cid', async ({ params, request }) => {
      const d = get(Number(params.id));
      const c = d && find(d, Number(params.cid));
      if (!d || !c) return HttpResponse.json({ detail: 'credit not found' }, { status: 404 });
      const body = (await request.json()) as CreditPatch;
      if (body.action === 'confirm') c.status = 'confirmed';
      else if (body.action === 'reject') c.status = 'rejected';
      else if (body.action === 'restore') c.status = 'auto';
      else {
        if (body.name) c.name = body.name;
        if (body.character !== undefined) c.character = body.character || null;
        if (body.billing_order !== undefined) c.billing_order = body.billing_order;
        if (body.role) c.role = body.role;
        c.status = 'confirmed';
        c.source = 'manual';
        if (!c.sources.includes('manual')) c.sources = [...c.sources, 'manual'];
        c.confidence = 1;
      }
      return HttpResponse.json(c);
    }),
    http.post('/api/movies/:id/credits', async ({ params, request }) => {
      const d = get(Number(params.id));
      if (!d) return HttpResponse.json({ detail: 'movie not found' }, { status: 404 });
      const body = (await request.json()) as CreditNew;
      const g = d.roles.find((r) => r.id === body.role)?.group;
      const group = d.groups.find((x) => x.id === g);
      if (!group)
        return HttpResponse.json({ detail: `unknown role ${body.role}` }, { status: 422 });
      const id = Math.max(0, ...d.groups.flatMap((x) => x.credits.map((c) => c.id))) + 1;
      const c: Credit = {
        id, role: body.role, department: null, name: body.name, raw_name: body.name,
        character: body.character ?? null, billing_order: body.billing_order ?? null,
        source: 'manual', sources: ['manual'], status: 'confirmed', confidence: 1,
        rationale: 'Added by hand', match_score: null, conflict: null, song: null, ocr: null,
        tmdb: null, person: { id: 9999 + id, tmdb_id: null, name: body.name, original_name: null,
          known_for: null, popularity: null, photo_url: null, aliases: [] },
        track_record: null,
      }; // prettier-ignore
      group.credits.push(c);
      return HttpResponse.json(c, { status: 201 });
    }),
  ];
}

export function createHandlers(db: MockDb) {
  return [
    ...timelineHandlers(db),
    ...sceneEditHandlers(db),
    ...creditHandlers(db),
    ...faceHandlers((id) => timelineFor(db, id)),
    ...reportHandlers(
      (id) => db.movies.find((m) => m.id === id),
      (id) => timelineFor(db, id),
    ),
    ...validationHandlers(() => db.movies),
    ...setupHandlers,
    ...archetypeHandlers((id) => db.movies.some((m) => m.id === id)),
    ...personaHandlers(),
    ...studioHandlers(),
    ...trackRecordHandlers(),
    ...predictorHandlers(() => db.movies),
    ...personaRatingHandlers(() => db.movies),
    ...outlookHandlers(() => db.movies),
    http.get('/api/movies', async ({ request }) => {
      await delay(db.latencyMs);
      tick(db);
      const items = filterSort(db.movies, parseParams(new URL(request.url)));
      const body: MovieList = {
        items,
        total: items.length,
        facets: {
          languages: [...new Set(db.movies.flatMap((m) => m.languages))].sort(),
          years: [
            ...new Set(db.movies.map((m) => m.year).filter((y): y is number => y != null)),
          ].sort((a, b) => b - a),
        },
      };
      return HttpResponse.json(body);
    }),

    http.post('/api/movies', async ({ request }) => {
      await delay(db.latencyMs);
      const body = (await request.json()) as Partial<AnalyzeRequest>;
      const errs = validate(body);
      if (errs.length) return HttpResponse.json({ detail: errs }, { status: 422 });
      const dup = db.movies.find(
        (m) => m.title.toLowerCase() === titleFromPath(body.source_path ?? '').toLowerCase(),
      );
      if (dup)
        return HttpResponse.json(
          { detail: `Already in the library as “${dup.title}” (#${dup.id})`, movie_id: dup.id },
          { status: 409 },
        );
      const now = new Date().toISOString();
      const id = Math.max(0, ...db.movies.map((m) => m.id)) + 1;
      const path = (body.source_path ?? '').trim();
      const year = /\b((?:19|20)\d{2})\b/.exec(path)?.[1];
      const movie: MovieSummary = {
        id,
        title: titleFromPath(path) || `Movie ${id}`,
        original_title: null,
        year: year ? Number(year) : null,
        languages: body.language_hint ? [body.language_hint] : [],
        duration_s: null,
        partial: null,
        status: 'queued',
        analysis_profile: body.profile ?? 'standard',
        tmdb_id: body.tmdb_id ?? null,
        poster_url: null,
        overall_rating: null,
        main_rating: null,
        verdict: null,
        progress: 0,
        top_emotions: [],
        created_at: now,
        updated_at: now,
      };
      db.movies.unshift(movie);
      const job = newJob(db, movie, 'analyze');
      db.jobs.push(job);
      tick(db);
      return HttpResponse.json({ movie, job: publicJob(job) }, { status: 201 });
    }),

    http.get('/api/jobs', async ({ request }) => {
      await delay(Math.min(db.latencyMs, 150));
      tick(db);
      const url = new URL(request.url);
      const status = url.searchParams.get('status') ?? 'active';
      const movieId = Number(url.searchParams.get('movie_id')) || null;
      const items = db.jobs
        .filter((j) =>
          status === 'active'
            ? j.status === 'queued' || j.status === 'running'
            : status === 'all' || j.status === status,
        )
        .filter((j) => movieId == null || j.movie_id === movieId)
        .sort((a, b) =>
          status === 'active'
            ? Number(b.status === 'running') - Number(a.status === 'running')
            : b.id - a.id,
        )
        .map(publicJob);
      return HttpResponse.json({ items });
    }),

    http.get('/api/jobs/:id', async ({ params }) => {
      await delay(Math.min(db.latencyMs, 150));
      tick(db);
      const j = db.jobs.find((x) => x.id === Number(params.id));
      if (!j) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
      return HttpResponse.json(jobDetail(j, db));
    }),

    http.get('/api/jobs/:id/logs', ({ params, request }) => {
      const j = db.jobs.find((x) => x.id === Number(params.id));
      if (!j) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
      const after = Number(new URL(request.url).searchParams.get('after') ?? 0);
      const items = j.logs.filter((e) => e.id > after);
      return HttpResponse.json({ items, last_id: items.at(-1)?.id ?? after });
    }),

    // No SSE in the mock: the client falls back to polling the two endpoints above.
    http.get('/api/jobs/:id/events', () => new HttpResponse(null, { status: 503 })),

    http.post('/api/jobs/:id/cancel', ({ params }) => {
      const j = db.jobs.find((x) => x.id === Number(params.id));
      if (!j) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
      if (j.status === 'queued' || j.status === 'running') {
        j.cancel_requested = true;
        j.status = 'cancelled';
        j.finishedAt = Date.now();
        log(j, 'Job cancelled', { kind: 'job', level: 'warning' });
        const m = db.movies.find((x) => x.id === j.movie_id);
        if (m) {
          m.status = 'new';
          m.progress = null;
        }
      }
      return HttpResponse.json(publicJob(j));
    }),

    http.post('/api/jobs/:id/retry', ({ params }) => {
      const j = db.jobs.find((x) => x.id === Number(params.id));
      const m = db.movies.find((x) => x.id === j?.movie_id);
      if (!j || !m) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
      if (j.status !== 'failed' && j.status !== 'cancelled')
        return HttpResponse.json({ detail: `Job #${j.id} is ${j.status}` }, { status: 409 });
      const nj = newJob(db, m, j.kind, j.stages, j.force);
      db.jobs.push(nj);
      m.status = 'queued';
      return HttpResponse.json(publicJob(nj), { status: 201 });
    }),

    http.post('/api/movies/:id/rerun', async ({ params, request }) => {
      const m = db.movies.find((x) => x.id === Number(params.id));
      if (!m) return HttpResponse.json({ detail: 'Movie not found' }, { status: 404 });
      const body = (await request.json()) as { stage: string; downstream?: boolean };
      const active = db.jobs.find(
        (j) => j.movie_id === m.id && (j.status === 'queued' || j.status === 'running'),
      );
      if (active)
        return HttpResponse.json(
          {
            detail: `“${m.title}” already has job #${active.id} ${active.status}`,
            job_id: active.id,
          },
          { status: 409 },
        );
      const down = (name: string): string[] =>
        STAGE_DEFS.filter((d) => d.depends_on.includes(name)).flatMap((d) => [
          d.name,
          ...down(d.name),
        ]);
      const up = (name: string): string[] =>
        (STAGE_DEFS.find((d) => d.name === name)?.depends_on ?? []).flatMap((d) => [...up(d), d]);
      const forced = [body.stage, ...(body.downstream ? down(body.stage) : [])];
      const plan = STAGES.filter(
        (s) => forced.includes(s) || forced.some((f) => up(f).includes(s)),
      );
      const nj = newJob(db, m, 'rerun_stage', plan, forced);
      db.jobs.push(nj);
      return HttpResponse.json(publicJob(nj), { status: 201 });
    }),

    http.get('/api/movies/:id', ({ params }) => {
      const m = db.movies.find((x) => x.id === Number(params.id));
      if (!m) return HttpResponse.json({ detail: 'Movie not found' }, { status: 404 });
      const jobs = db.jobs
        .filter((j) => j.movie_id === m.id)
        .sort((a, b) => b.id - a.id)
        .map(publicJob);
      const detail: MovieDetail = {
        ...m,
        source_path: `/Volumes/Films/${m.title.replace(/ /g, '.')}.mkv`,
        source_available: true,
        file_size_bytes: null,
        fps: null,
        width: null,
        height: null,
        codec_info: {},
        jobs,
        latest_job_id: jobs[0]?.id ?? null,
        stages: {},
        media:
          m.id === DEMO_MOVIE_ID
            ? demoMedia()
            : {
                proxy: null,
                proxy_info: null,
                thumbnails_vtt: null,
                thumbnails: null,
                waveform: [],
                audio: { mono_16k: null, stereo_44k: null },
                subtitles: [],
                chapters: [],
              },
      };
      return HttpResponse.json(detail);
    }),
  ];
}
