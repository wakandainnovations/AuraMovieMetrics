import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useDirectionAppeal } from '@/lib/api';

/* How the audience will take the direction, beside our stricter score of it. */

export function DirectionAppealSection({ movieId }: { movieId: number }) {
  const q = useDirectionAppeal(movieId);
  const d = q.data;
  if (d?.status === 'not_judged') return null;
  return (
    <ReportSection
      id="direction-appeal"
      eyebrow="Direction"
      title="How will viewers take the direction?"
      lede="Viewers are kinder to directors than we are, so we predict their reaction apart from our score."
    >
      {q.isPending ? (
        <Skeleton className="h-40" />
      ) : q.isError || !d ? (
        <EmptyState title="Could not load the direction" description={q.error?.message} />
      ) : (
        <div className="space-y-4">
          <dl className="grid gap-4 sm:grid-cols-2">
            <div className="rounded-xl border border-border p-4">
              <dt className="text-sm text-ink-muted">Viewers likely to praise it</dt>
              <dd>
                <span className="text-3xl font-semibold">{Math.round(d.value)}%</span>{' '}
                <span className={d.liked ? 'text-ok' : 'text-bad'}>
                  {d.liked ? 'Likely liked' : 'Not clearly liked'}
                </span>
                <span className="block text-xs text-ink-subtle">
                  Of those who mention the direction. {d.liked_from}% or more counts as liked.
                </span>
              </dd>
            </div>
            <div className="rounded-xl border border-border p-4">
              <dt className="text-sm text-ink-muted">Our strict score</dt>
              <dd>
                <span className="text-3xl font-semibold">{Math.round(d.score)}</span>{' '}
                <span className="text-ink-muted">/ 100</span>
                <span className="block text-xs text-ink-subtle">
                  50 is an ordinary film. This is the score the rating uses.
                </span>
              </dd>
            </div>
          </dl>
          <p className="text-sm text-ink-muted">{d.why}</p>
          <ul className="space-y-2">
            {d.criteria.map((c) => (
              <li key={c.id} className="text-sm">
                <span className="font-medium">{c.label}</span>{' '}
                <span className="font-mono text-ink-muted">{c.score.toFixed(1)}/10</span>
                <span className="block text-ink-muted">{c.why}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </ReportSection>
  );
}
