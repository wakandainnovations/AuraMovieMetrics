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

export interface MovieSummary {
  id: number;
  title: string;
  original_title: string | null;
  year: number | null;
  languages: string[];
  duration_s: number | null;
  status: MovieStatus;
  analysis_profile: AnalysisProfile;
  tmdb_id: number | null;
  poster_url: string | null;
  /** Overall rating 0–100 from `movie_scorecards`; null until analyzed. */
  overall_rating: number | null;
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
}

export type JobStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled';

export interface Job {
  id: number;
  movie_id: number | null;
  movie_title: string | null;
  kind: 'analyze' | 'rerun_stage' | 'export' | 'studio';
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
