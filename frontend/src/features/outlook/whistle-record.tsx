import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useWhistle, type WatchedFilm, type WatchedLearning } from '@/lib/api';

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

/** What the watched films taught, and whether the misses shrink. */
function Lessons({ d }: { d: WatchedLearning }) {
  const p = d.points;
  const moved = Object.entries(d.scores).filter(([, v]) => v.shift !== 0);
  return (
    <section
      aria-label="What it has learned"
      className="space-y-3 rounded-2xl border border-border bg-surface-1 p-5 text-sm"
    >
      <h3 className="font-medium text-ink">What it has learned</h3>
      <p className="text-ink">{d.why}</p>
      {d.steps.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full tabular-nums">
            <caption className="pb-2 text-left text-xs text-ink-muted">
              Each film rated with only the films learned from before it. The miss should shrink as
              the list grows, but one film can always surprise.
            </caption>
            <thead className="text-left text-xs text-ink-muted">
              <tr>
                {['Film', 'Learned from', 'Whistle', 'Without learning', 'With learning'].map(
                  (h, i) => (
                    <th
                      key={h}
                      scope="col"
                      className={`py-1 pr-4 font-medium ${i ? 'text-right' : ''}`}
                    >
                      {h}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {d.steps.map((x) => (
                <tr key={x.movie_id} className="border-t border-border text-right text-ink">
                  <th scope="row" className="py-1.5 pr-4 text-left font-normal">
                    {x.title}
                  </th>
                  <td className="pr-4">{x.learned_from}</td>
                  <td className="pr-4">{x.whistle.toFixed(1)}</td>
                  <td className="pr-4 text-ink-muted">
                    {x.plain.toFixed(1)} ({signed(x.plain_miss, 1)})
                  </td>
                  <td className="pr-4">
                    {x.rating.toFixed(1)} ({signed(x.miss, 1)})
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {p.compared > 0 && (
        <p className="text-ink">
          Strengths and fixes: we had said {p.said} of {p.compared} clear audience points, the
          opposite on {p.opposite}, and missed {p.missed}.
          {p.often_missed.length > 0 &&
            ` Missed most: ${p.often_missed.map((x) => x.label.toLowerCase()).join(', ')}.`}
        </p>
      )}
      {moved.length > 0 && (
        <ul className="space-y-1 text-ink-muted">
          {moved.map(([k, v]) => (
            <li key={k}>
              <span className="text-ink">
                {cap(k.replace('craft.', 'craft: ').replaceAll('_', ' '))}:
              </span>{' '}
              {v.why}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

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
          {q.data?.watched_learning && <Lessons d={q.data.watched_learning} />}
          {step && (
            <p className="text-sm text-ink-muted">
              <span className="text-ink">Starting level, last lesson from Whistle:</span> {step.why}
            </p>
          )}
        </div>
      )}
    </ReportSection>
  );
}
