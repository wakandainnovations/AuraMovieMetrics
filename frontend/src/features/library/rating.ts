import type { MovieSummary } from '@/lib/api';

/** The rating the Library shows: by the persona of the film's main language, else (language unknown
 * or persona not built) the virtual audience's own. `by` says whose it is. */
export function libraryRating(m: MovieSummary): { value: number | null; by: string } {
  return m.main_rating
    ? { value: m.main_rating.value, by: `${m.main_rating.persona_label} persona` }
    : { value: m.overall_rating, by: 'Virtual audience' };
}
