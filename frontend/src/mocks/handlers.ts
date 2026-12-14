/** MSW request handlers implementing the docs/API.md contract against an in-memory library. */
import { delay, http, HttpResponse } from 'msw';

import type {
  AnalyzeRequest,
  FieldError,
  Job,
  MovieList,
  MovieListParams,
  MovieSummary,
} from '@/lib/api/types';
import { ANALYSIS_PROFILES, MOVIE_SORTS, MOVIE_STATUSES } from '@/lib/api/types';

import { seedMovies } from './data';

const STAGES = ['ingest', 'shots', 'audio', 'asr', 'faces', 'emotion', 'scenes', 'audience'];
/** Mock analysis speed: a whole "analysis" takes this long, so the UI visibly moves. */
const MOCK_JOB_MS = 90_000;

interface MockJob extends Job {
  startedAt: number;
}

export interface MockDb {
  movies: MovieSummary[];
  jobs: MockJob[];
  latencyMs: number;
}

export function createDb(opts: { latencyMs?: number } = {}): MockDb {
  const movies = seedMovies();
  const jobs: MockJob[] = movies
    .filter((m) => m.status === 'analyzing' || m.status === 'queued')
    .map((m, i) => ({
      id: 100 + i,
      movie_id: m.id,
      movie_title: m.title,
      kind: 'analyze',
      status: m.status === 'analyzing' ? 'running' : 'queued',
      progress: m.progress ?? 0,
      stage: null,
      eta_s: null,
      error: null,
      created_at: m.created_at,
      startedAt: Date.now() - (m.progress ?? 0) * MOCK_JOB_MS,
    }));
  return { movies, jobs, latencyMs: opts.latencyMs ?? 350 };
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
  running.stage = STAGES[Math.min(STAGES.length - 1, Math.floor(p * STAGES.length))] ?? null;
  running.eta_s = Math.round(((1 - p) * MOCK_JOB_MS) / 1000);
  const movie = db.movies.find((m) => m.id === running.movie_id);
  if (movie) {
    movie.status = p >= 1 ? 'analyzed' : 'analyzing';
    movie.progress = p >= 1 ? null : p;
    movie.updated_at = new Date(now).toISOString();
    if (p >= 1) {
      movie.overall_rating = 60 + ((movie.id * 37) % 35);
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
    rating: (m) => m.overall_rating ?? -1,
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

function validate(body: Partial<AnalyzeRequest>, db: MockDb): FieldError[] {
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
  if (db.movies.some((m) => m.title.toLowerCase() === titleFromPath(path).toLowerCase()))
    errs.push({ loc: ['body', 'source_path'], msg: 'This movie is already in the library' });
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

export function createHandlers(db: MockDb) {
  return [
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
      const errs = validate(body, db);
      if (errs.length) return HttpResponse.json({ detail: errs }, { status: 422 });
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
        status: 'queued',
        analysis_profile: body.profile ?? 'standard',
        tmdb_id: body.tmdb_id ?? null,
        poster_url: null,
        overall_rating: null,
        verdict: null,
        progress: 0,
        top_emotions: [],
        created_at: now,
        updated_at: now,
      };
      const job: MockJob = {
        id: Math.max(100, ...db.jobs.map((j) => j.id)) + 1,
        movie_id: id,
        movie_title: movie.title,
        kind: 'analyze',
        status: 'queued',
        progress: 0,
        stage: null,
        eta_s: null,
        error: null,
        created_at: now,
        startedAt: Date.now(),
      };
      db.movies.unshift(movie);
      db.jobs.push(job);
      tick(db);
      const { startedAt: _s, ...publicJob } = job;
      return HttpResponse.json({ movie, job: publicJob }, { status: 201 });
    }),

    http.get('/api/jobs', async () => {
      await delay(Math.min(db.latencyMs, 150));
      tick(db);
      const items = db.jobs
        .filter((j) => j.status === 'queued' || j.status === 'running')
        .map(({ startedAt: _s, ...j }) => j);
      return HttpResponse.json({ items });
    }),
  ];
}
