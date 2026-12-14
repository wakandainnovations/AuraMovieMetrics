import {
  MOVIE_SORTS,
  MOVIE_STATUSES,
  type MovieListParams,
  type MovieSort,
  type MovieStatus,
} from '@/lib/api';

/** Library URL state (?q=&status=&language=&year=&sort=&order=&view=). Shareable and back-button friendly. */
export interface LibrarySearch {
  q?: string;
  status?: MovieStatus;
  language?: string;
  year?: number;
  sort?: MovieSort;
  order?: 'asc' | 'desc';
  view?: 'grid' | 'list';
}

export function validateLibrarySearch(raw: Record<string, unknown>): LibrarySearch {
  const out: LibrarySearch = {};
  if (typeof raw.q === 'string' && raw.q) out.q = raw.q;
  if (typeof raw.status === 'string' && (MOVIE_STATUSES as readonly string[]).includes(raw.status))
    out.status = raw.status as MovieStatus;
  if (typeof raw.language === 'string' && /^[a-z]{2,3}$/.test(raw.language))
    out.language = raw.language;
  const year = Number(raw.year);
  if (Number.isInteger(year) && year > 1880 && year < 2100) out.year = year;
  if (typeof raw.sort === 'string' && (MOVIE_SORTS as readonly string[]).includes(raw.sort))
    out.sort = raw.sort as MovieSort;
  if (raw.order === 'asc' || raw.order === 'desc') out.order = raw.order;
  if (raw.view === 'list' || raw.view === 'grid') out.view = raw.view;
  return out;
}

export function toListParams(s: LibrarySearch): MovieListParams {
  const { view: _view, ...rest } = s;
  return rest;
}

export const SORT_LABELS: Record<MovieSort, string> = {
  recent: 'Recently added',
  title: 'Title',
  year: 'Release year',
  rating: 'Overall rating',
  runtime: 'Runtime',
};

/** A partial update; `undefined` removes the key from the URL. */
export type LibrarySearchPatch = { [K in keyof LibrarySearch]?: LibrarySearch[K] | undefined };
