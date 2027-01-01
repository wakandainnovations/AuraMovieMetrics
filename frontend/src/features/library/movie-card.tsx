import { Link } from '@tanstack/react-router';

import { Card, Meter, ScoreRing } from '@/components/ui';
import type { MovieSummary } from '@/lib/api';
import { formatRuntime, languageName } from '@/lib/format';

import { EmotionMix } from './emotion-mix';
import { movieHref } from './links';
import { MoviePoster } from './movie-poster';
import { PartialNote } from './partial-film';
import { libraryRating } from './rating';
import { StatusBadge } from './status';

export function MovieCard({ movie }: { movie: MovieSummary }) {
  const rating = libraryRating(movie);
  const meta = [
    movie.year,
    formatRuntime(movie.duration_s),
    movie.languages.map(languageName).join(' · '),
  ]
    .filter((x) => x && x !== '—')
    .join('  •  ');
  return (
    <Card interactive className="group overflow-hidden">
      <Link
        {...movieHref(movie)}
        className="block focus-visible:outline-offset-[-2px]"
        aria-label={`${movie.title}${movie.year ? ` (${movie.year})` : ''}`}
      >
        <div className="relative aspect-[2/3] overflow-hidden">
          <div className="size-full transition-transform duration-slow ease-out group-hover:scale-[1.03] motion-reduce:group-hover:scale-100">
            <MoviePoster movie={movie} />
          </div>
          {movie.status !== 'analyzed' && (
            <StatusBadge movie={movie} size="sm" className="glass absolute left-3 top-3" />
          )}
          {movie.status === 'analyzed' && (
            <div className="glass absolute right-3 top-3 rounded-full p-1 shadow-2">
              <ScoreRing
                value={rating.value}
                max={10}
                size={44}
                label={`${movie.title} rating, ${rating.by}`}
              />
            </div>
          )}
          {(movie.status === 'analyzing' || movie.status === 'queued') && (
            <div className="absolute inset-x-3 bottom-3">
              <Meter
                value={(movie.progress ?? 0) * 100}
                label={`${movie.title} analysis progress`}
                size="sm"
              />
            </div>
          )}
        </div>
        <div className="space-y-2.5 p-4">
          <div className="min-w-0">
            <h3 className="truncate font-semibold text-ink">{movie.title}</h3>
            <p className="tabular mt-0.5 truncate text-xs text-ink-subtle">
              {meta || 'Metadata after ingest'}
            </p>
          </div>
          {movie.status === 'analyzed' ? (
            <>
              {movie.partial && <PartialNote partial={movie.partial} />}
              {rating.value != null && (
                <p className="text-xs text-ink-subtle">
                  {rating.by} rating{' '}
                  <span className="tabular font-mono text-ink">{rating.value.toFixed(1)}</span>
                </p>
              )}
              {movie.verdict && (
                <p className="line-clamp-2 min-h-[2.5rem] text-sm text-ink-muted">
                  {movie.verdict}
                </p>
              )}
              <EmotionMix shares={movie.top_emotions} />
            </>
          ) : (
            <p className="min-h-[2.5rem] text-sm text-ink-subtle">
              {movie.status === 'failed'
                ? 'Analysis stopped with an error. Open to retry.'
                : movie.status === 'new'
                  ? 'Added but not analyzed yet.'
                  : 'Scores appear when analysis finishes.'}
            </p>
          )}
        </div>
      </Link>
    </Card>
  );
}

export function MovieCardSkeleton() {
  return (
    <Card className="overflow-hidden" aria-hidden>
      <div className="skeleton-shimmer aspect-[2/3] animate-shimmer" />
      <div className="space-y-2.5 p-4">
        <div className="skeleton-shimmer h-4 w-3/4 animate-shimmer rounded" />
        <div className="skeleton-shimmer h-3 w-1/2 animate-shimmer rounded" />
        <div className="skeleton-shimmer h-8 animate-shimmer rounded" />
      </div>
    </Card>
  );
}
