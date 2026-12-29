import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson } from './client';
import type { AnalyzeRequest, AnalyzeResponse, Job, MovieList, MovieListParams } from './types';

export const movieKeys = {
  all: ['movies'] as const,
  list: (p: MovieListParams) => ['movies', 'list', p] as const,
};
export const jobKeys = { active: ['jobs', 'active'] as const };

export const fetchMovies = (p: MovieListParams = {}) => getJson<MovieList>('/api/movies', { ...p });
export const analyzeMovie = (body: AnalyzeRequest) =>
  postJson<AnalyzeResponse>('/api/movies', body);
export const fetchActiveJobs = () => getJson<{ items: Job[] }>('/api/jobs', { status: 'active' });

export function useMovies(params: MovieListParams) {
  return useQuery({
    queryKey: movieKeys.list(params),
    queryFn: () => fetchMovies(params),
    placeholderData: keepPreviousData,
    // ratings also change without a job in this tab: a new Whistle, a summary, another film
    refetchOnWindowFocus: 'always',
  });
}

export function useAnalyzeMovie() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: analyzeMovie,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: movieKeys.all });
      void qc.invalidateQueries({ queryKey: jobKeys.active });
    },
  });
}

/** Active jobs for the global indicator; polls while anything is running. */
export function useActiveJobs() {
  const qc = useQueryClient();
  return useQuery({
    queryKey: jobKeys.active,
    queryFn: async () => {
      const prev = qc.getQueryData<{ items: Job[] }>(jobKeys.active);
      const res = await fetchActiveJobs();
      // Movie statuses/progress change while jobs run (or just finished): keep the Library in step.
      if (res.items.length > 0 || (prev?.items.length ?? 0) > 0) {
        void qc.invalidateQueries({ queryKey: movieKeys.all });
      }
      return res;
    },
    refetchInterval: (q) => ((q.state.data?.items.length ?? 0) > 0 ? 2000 : 15000),
  });
}

/** Look up a movie title from the cached movie detail or any cached Library query. */
export function useMovieTitle(id: string | undefined): string | undefined {
  const qc = useQueryClient();
  if (!id) return undefined;
  const detail = qc.getQueryData<{ title: string }>(['movies', 'detail', Number(id)]);
  if (detail) return detail.title;
  for (const [, data] of qc.getQueriesData<MovieList>({ queryKey: ['movies', 'list'] })) {
    const m = data?.items.find((x) => String(x.id) === id);
    if (m) return m.title;
  }
  return undefined;
}
