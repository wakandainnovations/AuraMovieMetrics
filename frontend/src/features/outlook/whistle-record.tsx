import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useWhistle, type WatchedFilm } from '@/lib/api';

import { signed } from './format';

/* The software's accuracy: released films it has watched against their Whistle and IMDb ratings,
 * largest miss first. Guesses for films it has not watched never count here. */

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Whistle's miss, the target; IMDb's where a film has no Whistle. */
const size = (f: WatchedFilm) => Math.abs(f.miss ?? f.imdb_miss ?? 0);
const against = (n: number, mae: number | null, name: string) =>
  n === 0 || mae == null
    ? `No film with ${name} yet`
    : `${name}: ${n === 1 ? '1 film, missed by' : `${n} films, average miss`} ${mae.toFixed(1)}`;

export function WhistleRecord() {
  const q = useWhistle();
  const w = q.data?.watched;
  const films = [...(w?.films ?? [])].sort((a, b) => size(b) - size(a));
  const step = q.data?.learning?.[0];
  return (
    <ReportSection
      id="whistle"
      eyebrow="How accurate it is"
      title="Our ratings against the real ones"
      lede="Released films this software has watched, checked against Whistle and IMDb. An unreleased film needs neither, and a film’s own score is never used to predict it."
    >
      {q.isPending ? (
        <Skeleton className="h-40" />
      ) : q.isError || !w ? (
        <EmptyState title="Could not load the accuracy" description={q.error?.message} />
      ) : !films.length ? (
        <EmptyState
          title="Not measured yet"
          description="No watched film has a Whistle score or an IMDb rating so far."
        />
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-ink">
            <strong className="font-medium tabular-nums">{against(w.n, w.mae, 'Whistle')}</strong>.{' '}
            <span className="tabular-nums">{against(w.imdb_n, w.imdb_mae, 'IMDb')}</span>. Out of
            10.
            {w.n < w.needed && (
              <span className="text-warn">
                {' '}
                Too few to judge the accuracy or the likely range: {w.needed} films with a Whistle
                are needed.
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
              <caption className="sr-only">Predicted rating against Whistle and IMDb</caption>
              <thead className="sticky top-0 bg-surface-2 text-left text-xs text-ink-muted">
                <tr>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Film
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Predicted
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Whistle (miss)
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
                      {f.whistle == null || f.miss == null
                        ? 'None yet'
                        : `${f.whistle.toFixed(1)} (${signed(f.miss, 1)})`}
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
