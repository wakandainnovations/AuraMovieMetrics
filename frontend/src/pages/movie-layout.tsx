import { Link, Outlet, getRouteApi, useRouterState } from '@tanstack/react-router';
import { useEffect, useRef } from 'react';

import { MOVIE_TABS } from '@/app/nav';
import { PartialBanner } from '@/features/library/partial-film';
import { useMovie, useMovieTitle } from '@/lib/api';

const movieRoute = getRouteApi('/movies/$movieId');

/** Layout for /movies/:id/* with the movie's section tabs. */
export function MovieLayout() {
  const { movieId } = movieRoute.useParams();
  const cached = useMovieTitle(movieId);
  const movie = useMovie(Number(movieId)).data;
  const title = movie?.title ?? cached;
  const nav = useRef<HTMLElement>(null);
  const path = useRouterState({ select: (s) => s.location.pathname });
  useEffect(() => {
    // on a phone the row of tabs scrolls: keep the current one in view
    const el = nav.current;
    const tab = el?.querySelector<HTMLElement>('[data-status=active]');
    if (el && tab) el.scrollLeft = tab.offsetLeft - (el.clientWidth - tab.offsetWidth) / 2;
  }, [path]);
  return (
    <div>
      <div className="border-b border-border bg-surface-1/60 px-4 sm:px-6 print:hidden lg:px-10">
        <div className="mx-auto flex max-w-[1800px] items-end gap-6">
          <p className="hidden py-3 font-display text-lg font-semibold lg:block">
            {title ?? `Movie #${movieId}`}
          </p>
          <nav
            ref={nav}
            aria-label="Movie sections"
            className="relative -mb-px flex gap-1 overflow-x-auto"
          >
            {MOVIE_TABS.map((t) => (
              <Link
                key={t.to}
                to={t.to}
                params={{ movieId }}
                className="whitespace-nowrap border-b-2 border-transparent px-3 py-3 text-sm font-medium text-ink-muted transition-colors duration-fast hover:text-ink data-[status=active]:border-accent data-[status=active]:text-ink"
              >
                {t.label}
              </Link>
            ))}
          </nav>
        </div>
      </div>
      {movie?.partial && <PartialBanner partial={movie.partial} />}
      <Outlet />
    </div>
  );
}

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-lg px-6 py-24 text-center">
      <p className="tabular font-mono text-sm text-accent-fg">404</p>
      <h1 className="mt-2 font-display text-3xl font-semibold">This reel is missing</h1>
      <p className="mt-3 text-ink-muted">The page you asked for doesn’t exist.</p>
      <Link
        to="/library"
        className="mt-6 inline-block text-accent-fg underline-offset-4 hover:underline"
      >
        Back to the Library
      </Link>
    </div>
  );
}
