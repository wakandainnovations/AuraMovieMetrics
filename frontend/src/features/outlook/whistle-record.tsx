import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useWhistle } from '@/lib/api';

import { signed } from './format';

/* How close the ratings come to Whistle, the score they are judged against: every released film,
 * predicted without its own score, largest misses first. */

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function WhistleRecord() {
  const q = useWhistle();
  const c = q.data?.calibration;
  const rep = c?.report;
  const films = [...(rep?.films ?? [])].sort((a, b) => Math.abs(b.miss) - Math.abs(a.miss));
  return (
    <ReportSection
      id="whistle"
      eyebrow="How accurate it is"
      title="Predictions against Whistle"
      lede="Every released film with a Whistle score, predicted without its own score. These films were not analysed, so craft plays no part here."
    >
      {q.isPending ? (
        <Skeleton className="h-56" />
      ) : q.isError || !rep || !films.length ? (
        <EmptyState
          title="No track record yet"
          description={
            q.error?.message ?? rep?.why ?? 'Run “amm whistle sync” and “amm whistle fit”.'
          }
        />
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-ink">
            On {rep.n} films the average miss is{' '}
            <strong className="tabular-nums">{rep.mae?.toFixed(1)}</strong> points out of 10;{' '}
            {Math.round((rep.within_1 ?? 0) * 100)}% are within 1 point.
            {rep.loo_mae && (
              <span className="text-ink-muted">
                {' '}
                Without learning from Whistle it was {rep.loo_mae.plain.toFixed(2)}, now{' '}
                {rep.mae?.toFixed(2)}.
              </span>
            )}
            {c?.status !== 'active' && (
              <span className="text-warn"> This calibration is not in use.</span>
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
                </tr>
              </thead>
              <tbody>
                {films.map((f) => (
                  <tr key={f.slug} className="border-t border-border">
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
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </ReportSection>
  );
}
