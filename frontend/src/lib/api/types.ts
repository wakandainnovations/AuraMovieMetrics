/**
 * API contract for the Library + job indicator (documented in docs/API.md). P02 serves it from MSW
 * mocks (src/mocks); P03 implements it in FastAPI. Field names match the `movies` / `jobs` tables.
 */
import type { EmotionFamilyId } from '@/design/emotions';

export const MOVIE_STATUSES = ['new', 'queued', 'analyzing', 'analyzed', 'failed'] as const;
export type MovieStatus = (typeof MOVIE_STATUSES)[number];

export const ANALYSIS_PROFILES = ['fast', 'standard', 'deep'] as const;
export type AnalysisProfile = (typeof ANALYSIS_PROFILES)[number];

export interface EmotionShare {
  family: EmotionFamilyId;
  /** Share of runtime where this family dominates the audience emotion, 0–1. */
  share: number;
}

export interface MainRating {
  value: number;
  low: number;
  high: number;
  persona_id: string;
  persona_label: string;
}

/** Only a part of the film was analysed, as when a download is cut short. */
export interface PartialFilm {
  analysed_s: number;
  full_s: number;
  /** 0–1 */
  share: number;
  why: string;
}

export interface MovieSummary {
  id: number;
  title: string;
  original_title: string | null;
  year: number | null;
  languages: string[];
  duration_s: number | null;
  /** Null when the whole film was analysed, or its length is unknown. */
  partial: PartialFilm | null;
  status: MovieStatus;
  analysis_profile: AnalysisProfile;
  tmdb_id: number | null;
  poster_url: string | null;
  /** The virtual audience's rating (0–10) from `movie_scorecards`; null until analyzed. */
  overall_rating: number | null;
  /** The rating (0–10) by the persona of the film's main language; null when it has none. */
  main_rating: MainRating | null;
  /** One-line verdict that goes with the rating. */
  verdict: string | null;
  /** Analysis progress 0–1 while queued/analyzing. */
  progress: number | null;
  top_emotions: EmotionShare[];
  created_at: string;
  updated_at: string;
}

export const MOVIE_SORTS = ['recent', 'title', 'year', 'rating', 'runtime'] as const;
export type MovieSort = (typeof MOVIE_SORTS)[number];

export interface MovieListParams {
  q?: string;
  status?: MovieStatus;
  language?: string;
  year?: number;
  sort?: MovieSort;
  order?: 'asc' | 'desc';
}

export interface MovieList {
  items: MovieSummary[];
  total: number;
  /** Values present in the whole library, for filter menus. */
  facets: { languages: string[]; years: number[] };
}

export interface AnalyzeRequest {
  /** Absolute path to the source file on the server machine. Read only; never modified. */
  source_path: string;
  language_hint?: string;
  profile: AnalysisProfile;
  tmdb_id?: number;
  /** ffprobe index of the audio track to analyse; left out = the server's pick. */
  audio_stream?: number;
}

export type JobStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled';

export interface Job {
  id: number;
  movie_id: number | null;
  movie_title: string | null;
  kind: 'analyze' | 'rerun_stage' | 'llm' | 'export' | 'studio' | 'persona_rebuild';
  /** Set for system jobs that have no movie, e.g. "Persona rebuild: tamil". */
  label?: string | null;
  status: JobStatus;
  progress: number;
  stage: string | null;
  eta_s: number | null;
  error: string | null;
  created_at: string;
}

export interface AnalyzeResponse {
  movie: MovieSummary;
  job: Job;
}

/** FastAPI-style validation error item (422). */
export interface FieldError {
  loc: (string | number)[];
  msg: string;
}

// --- P03: pipeline, jobs, movie detail -------------------------------------------------------

export const STAGE_STATUSES = [
  'pending',
  'waiting',
  'running',
  'done',
  'skipped',
  'failed',
  'cancelled',
] as const;
export type StageStatus = (typeof STAGE_STATUSES)[number];
export type ResourceClass = 'gpu-heavy' | 'cpu' | 'io';

export interface StageState {
  name: string;
  label: string;
  description: string;
  resource: ResourceClass;
  depends_on: string[];
  version: string;
  status: StageStatus;
  progress: number;
  message: string | null;
  attempts: number;
  /** Forced to run even if up to date (a rerun). */
  forced: boolean;
  started_at: string | null;
  finished_at: string | null;
  runtime_s: number | null;
  peak_rss_mb: number | null;
  eta_s: number | null;
  error: string | null;
  metrics: Record<string, unknown>;
  outputs: Record<string, unknown>;
}

export interface JobDetail extends Job {
  profile: AnalysisProfile | null;
  params: { profile?: string; stages?: string[]; force?: string[] };
  attempts: number;
  worker_id: string | null;
  cancel_requested: boolean;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  movie_duration_s: number | null;
  stages: StageState[];
  /** [from, to] dependency edges between the job's stages. */
  edges: [string, string][];
  last_event_id: number;
}

export type LogLevel = 'debug' | 'info' | 'warning' | 'error';

export interface JobEvent {
  id: number;
  ts: string;
  kind: 'log' | 'stage' | 'job';
  level: LogLevel;
  stage: string | null;
  message: string;
  data: Record<string, unknown>;
}

export interface MovieMedia {
  proxy: string | null;
  proxy_info: { width: number; height: number; fps: number; encoder: string; bytes: number } | null;
  thumbnails_vtt: string | null;
  thumbnails: { count: number; interval_s: number; tile_width: number; tile_height: number } | null;
  waveform: { file: string; peaks_per_s: number; length: number; url: string | null }[];
  audio: { mono_16k: string | null; stereo_44k: string | null };
  subtitles: {
    language: string | null;
    title: string | null;
    kind: 'text' | 'bitmap' | 'unsupported';
    default: boolean;
    forced: boolean;
    url: string | null;
  }[];
  chapters: { start_s: number; end_s: number; title: string | null }[];
  /** Separated stems (P06): dialogue, music, then the four Demucs sources. Null before P06. */
  stems?: MovieStems | null;
}

export interface MovieStems {
  sample_rate: number;
  model: string;
  /** True for the weight-free HPSS fallback (rough stems, not Demucs). */
  approximate: boolean;
  items: { name: string; url: string }[];
}

export interface MovieDetail extends MovieSummary {
  source_path: string;
  source_available: boolean;
  file_size_bytes: number | null;
  fps: number | null;
  width: number | null;
  height: number | null;
  codec_info: Record<string, unknown>;
  jobs: Job[];
  latest_job_id: number | null;
  stages: Record<string, { done: boolean }>;
  media: MovieMedia;
}

export interface RerunRequest {
  stage: string;
  downstream?: boolean;
}
