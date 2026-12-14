import type { MovieSummary } from '@/lib/api';

/** Where a movie opens: the report once analyzed, otherwise its analysis monitor. */
export function movieHref(m: MovieSummary) {
  return {
    to:
      m.status === 'analyzed'
        ? ('/movies/$movieId/report' as const)
        : ('/movies/$movieId/analysis' as const),
    params: { movieId: String(m.id) },
  };
}
