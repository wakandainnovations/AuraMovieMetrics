import { Link, useMatches } from '@tanstack/react-router';
import { ChevronRight } from 'lucide-react';
import { Fragment } from 'react';

import { useMovie, useMovieTitle } from '@/lib/api';

export function Breadcrumbs() {
  const matches = useMatches();
  const movieId = matches.map((m) => (m.params as { movieId?: string }).movieId).find(Boolean);
  const cached = useMovieTitle(movieId);
  const movieTitle = useMovie(movieId ? Number(movieId) : undefined).data?.title ?? cached;

  const raw = matches
    .filter((m) => m.staticData.crumb)
    .map((m) => {
      const c = m.staticData.crumb;
      const label = c === ':movie' ? (movieTitle ?? `Movie #${movieId ?? ''}`) : (c ?? '');
      return { id: m.id, label, path: m.pathname.replace(/\/$/, '') || '/' };
    });
  // A layout route and its index child share a pathname: keep the deepest label only.
  const crumbs = raw.filter((c, i) => !raw.slice(i + 1).some((x) => x.path === c.path));

  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex min-w-0 items-center gap-1.5 text-sm">
        {crumbs.map((c, i) => {
          const last = i === crumbs.length - 1;
          return (
            <Fragment key={c.id}>
              {i > 0 && <ChevronRight aria-hidden className="size-3.5 shrink-0 text-ink-subtle" />}
              <li className="min-w-0 truncate">
                {last ? (
                  <span aria-current="page" className="font-medium text-ink">
                    {c.label}
                  </span>
                ) : (
                  <Link
                    to={c.path}
                    className="text-ink-muted transition-colors duration-fast hover:text-ink"
                  >
                    {c.label}
                  </Link>
                )}
              </li>
            </Fragment>
          );
        })}
      </ol>
    </nav>
  );
}
