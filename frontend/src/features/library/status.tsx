import { Badge } from '@/components/ui';
import type { MovieSummary } from '@/lib/api';

import { STATUS_META } from './status-meta';

/** Status is always icon + label (never color alone). */
export function StatusBadge({
  movie,
  size = 'md',
  className,
}: {
  movie: Pick<MovieSummary, 'status' | 'progress'>;
  size?: 'sm' | 'md';
  className?: string;
}) {
  const meta = STATUS_META[movie.status];
  const Icon = meta.icon;
  const pct =
    movie.status === 'analyzing' && movie.progress != null
      ? ` ${Math.round(movie.progress * 100)}%`
      : '';
  return (
    <Badge tone={meta.tone} size={size} className={className}>
      <Icon aria-hidden className={movie.status === 'analyzing' ? 'animate-spin' : undefined} />
      {meta.label}
      {pct && <span className="tabular font-mono">{pct}</span>}
    </Badge>
  );
}
