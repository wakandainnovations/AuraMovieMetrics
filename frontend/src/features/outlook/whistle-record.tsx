import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useWhistle } from '@/lib/api';

import { signed } from './format';

/* The software's accuracy: films it has watched against their Whistle, largest miss first. Guesses
 * for films it has not watched never count here. */

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function WhistleRecord() {
  const q = useWhistle();
  const w = q.data?.watched;
  const films = [...(w?.films ?? [])].sort((a, b) => Math.abs(b.miss) - Math.abs(a.miss));
  const step = q.data?.learning?.[0];
  return (
    <ReportSection
      id="whistle"
      eyebrow="How accurate it is"
      title="Watched films against Whistle"
      lede="Only films this software has watched and that have a Whistle score. A film’s own score is never used to predict it."
    >
      {q.isPending ? (
        <Skeleton className="h-40" />
      ) : q.isError || !w ? (
        <EmptyState title="Could not load the accuracy" description={q.error?.message} />
      ) : !films.length ? (
        <EmptyState
          title="Not measured yet"
          description="No watched film has a Whistle score so far."
        />
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-ink">
            {w.n === 1 ? '1 film watched, missed by ' : `${w.n} films watched, average miss `}
            <strong className="tabular-nums">{w.mae?.toFixed(1)}</strong> out of 10.
            {w.n < w.needed && (
              <span className="text-warn">
                {' '}
                Too few to judge the accuracy or the likely range: {w.needed} are needed.
              </span>
            )}
          </p>
          <div
            role="region"
            aria-label="Films, largest miss first"
            tabIndex={0}
            className="max-h-96 overflow-auto rounded-2xl border border-border bg-surface-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
          >
            <table className="w-full text-sm">
              <caption className="sr-only">Predicted rating against Whistle</caption>
              <thead className="sticky top-0 bg-surface-2 text-left text-xs text-ink-muted">
                <tr>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Film
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Predicted
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Whistle
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Miss
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    IMDb (miss)
                  </th>
                </tr>
              </thead>
              <tbody>
                {films.map((f) => (
                  <tr key={f.movie_id} className="border-t border-border">
                    <th scope="row" className="px-4 py-2 text-left font-normal text-ink">
                      {f.title} <span className="text-xs text-ink-muted">{cap(f.language)}</span>
                    </th>
                    <td className="px-4 py-2 text-right tabular-nums text-ink">
                      {f.predicted.toFixed(1)}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums text-ink">
                      {f.whistle.toFixed(1)}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums text-ink-muted">
                      {signed(f.miss, 1)}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums text-ink-muted">
                      {f.imdb == null || f.imdb_miss == null
                        ? 'Too few votes'
                        : `${f.imdb.toFixed(1)} (${signed(f.imdb_miss, 1)})`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {step && (
            <p className="text-sm text-ink-muted">
              <span className="text-ink">Last lesson from Whistle:</span> {step.why}
            </p>
          )}
        </div>
      )}
    </ReportSection>
  );
}
