import { Link } from '@tanstack/react-router';
import { AlertTriangle, ChevronDown, ChevronRight } from 'lucide-react';
import { Fragment, useState, type ReactNode } from 'react';

import { Badge, EmptyState, Skeleton } from '@/components/ui';
import { OverlayChart } from '@/features/compare/overlay-chart';
import {
  usePersonaPredictions,
  useTrackRecord,
  type ForwardPrediction,
  type ForwardStats,
  type PersonaAlert,
  type PersonaTrackRecord,
} from '@/lib/api';

import { fmt, humanize, pct, signed } from './format';
import { Section } from './persona-sections';

/* The persona's track record (P26): predictions frozen before release against the Whistle the films
 * got, next to the naive guess (the audience's average Whistle). Films we had watched and films
 * predicted from announced facts only are never mixed without saying so. */

const FOCUS =
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent-fg';
const TH = 'px-3 py-2 font-medium';
const TD = 'px-3 py-2 text-right tabular-nums';

export function AlertList({
  items,
  label,
}: {
  items: { key: string; persona?: { id: string; label: string }; alert: PersonaAlert }[];
  label: string;
}) {
  if (!items.length) return null;
  return (
    <ul aria-label={label} className="mt-6 space-y-2">
      {items.map(({ key, persona, alert }) => (
        <li
          key={key}
          className="flex items-start gap-2 rounded-xl bg-warn/15 px-4 py-3 text-sm text-ink"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
          <span>
            {persona && (
              <>
                <Link
                  to="/personas/$personaId"
                  params={{ personaId: persona.id }}
                  className="font-medium text-ink underline underline-offset-4 hover:decoration-2"
                >
                  {persona.label} persona
                </Link>
                {': '}
              </>
            )}
            {alert.text}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Scroll({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="region"
      aria-label={label}
      tabIndex={0}
      className={`max-h-[28rem] overflow-auto rounded-xl border border-border ${FOCUS}`}
    >
      {children}
    </div>
  );
}

export function TrackRecordSection({ personaId }: { personaId: string }) {
  const q = useTrackRecord(personaId);
  const d = q.data;
  return (
    <Section
      title="Track record"
      id="track-record"
      description="Ratings frozen before each release, against the Whistle the film then got (out of 10). The average guess is this audience’s average Whistle on the day of the prediction."
    >
      {q.isPending ? (
        <Skeleton className="h-48" />
      ) : !d ? (
        <EmptyState title="Could not load the track record" description={q.error?.message} />
      ) : (
        <>
          <Status d={d} />
          {d.months.length > 0 && <Accuracy d={d} />}
          {(d.misses.length > 0 || d.hits.length > 0) && (
            <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
              <Examples title="Biggest misses" items={d.misses} />
              <Examples title="Closest predictions" items={d.hits} />
            </div>
          )}
          <Predictions personaId={personaId} />
          {d.proposal && (
            <p className="text-xs text-ink-muted">
              Weights fitted with {d.proposal.forward_films} forward films: #{d.proposal.id}{' '}
              {d.proposal.status}. {d.proposal.why} It is never activated by itself.
            </p>
          )}
        </>
      )}
    </Section>
  );
}

function Status({ d }: { d: PersonaTrackRecord }) {
  const all = d.groups.find((g) => g.id === 'all');
  const p = d.pending;
  return (
    <p className="text-sm text-ink">
      {!all?.n ? (
        'No forward film has a Whistle yet. '
      ) : all.n < d.needed ? (
        <span className="text-warn">
          {all.n} of the {d.needed} scored films needed to judge this persona.{' '}
        </span>
      ) : null}
      <span className="text-ink-muted">
        {p.upcoming} {p.upcoming === 1 ? 'film' : 'films'} predicted and not out yet
        {p.next_release && `, the next on ${p.next_release}`}
        {p.waiting > 0 && `; ${p.waiting} released without a Whistle so far`}.
      </span>
    </p>
  );
}

function Accuracy({ d }: { d: PersonaTrackRecord }) {
  const persona = d.months.map((m) => m.rolling.mae);
  const base = d.months.map((m) => m.rolling.baseline_mae);
  const top = Math.max(1, ...[...persona, ...base].map((v) => Math.ceil((v ?? 0) * 2) / 2));
  const n = d.months.length;
  return (
    <>
      <div>
        <h3 className="text-sm font-medium text-ink">Average miss over months</h3>
        <p className="text-xs text-ink-subtle">
          All forward films released in the {d.rolling_months} months up to each month. Lower is
          better.
        </p>
        <OverlayChart
          title="Average miss over months"
          x={d.months.map((_, i) => (n > 1 ? i / (n - 1) : 0))}
          labels={d.months.map((m) => m.month)}
          series={[
            { id: 1, slot: 0, label: 'This persona', values: persona },
            { id: 2, slot: 1, label: 'Average guess', values: base },
          ]}
          domain={[0, top]}
          format={(v) => v.toFixed(2)}
        />
      </div>
      <Scroll label="Accuracy by group">
        <table className="w-full text-sm">
          <caption className="sr-only">Accuracy by group and sub-audience</caption>
          <thead className="sticky top-0 bg-surface-2 text-xs text-ink-muted">
            <tr>
              <th scope="col" className={`${TH} text-left`}>
                Films
              </th>
              {['Scored', 'Average miss', 'Average guess', 'Gain', 'In likely range'].map((h) => (
                <th key={h} scope="col" className={`${TH} text-right`}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d.groups.map((g) => (
              <StatRow key={g.id} label={g.label} s={g} />
            ))}
            {d.segments.map((g) => (
              <StatRow key={g.id} label={`${g.label} sub-audience`} s={g} />
            ))}
          </tbody>
        </table>
      </Scroll>
      <p className="text-xs text-ink-subtle">
        “Announced facts only” films were never watched here: they test the persona, not how well
        the software judges a film. Whistle has no sub-audiences, so each one is compared with the
        whole film’s score.
      </p>
    </>
  );
}

function StatRow({ label, s }: { label: string; s: ForwardStats }) {
  return (
    <tr className="border-t border-border">
      <th scope="row" className="px-3 py-2 text-left font-normal text-ink">
        {label}
      </th>
      <td className={TD}>{s.n}</td>
      <td className={TD}>{fmt(s.mae, 2)}</td>
      <td className={TD}>{fmt(s.baseline_mae, 2)}</td>
      <td className={TD}>
        {s.gain == null ? (
          '—'
        ) : (
          <span className={s.gain < 0 ? 'text-bad' : 'text-ok'}>
            {signed(s.gain)} {s.gain < 0 ? 'worse' : 'better'}
          </span>
        )}
      </td>
      <td className={TD}>{pct(s.coverage)}</td>
    </tr>
  );
}

function Examples({ title, items }: { title: string; items: ForwardPrediction[] }) {
  return (
    <div>
      <h3 className="mb-2 text-sm font-medium text-ink">{title}</h3>
      {items.length === 0 ? (
        <p className="text-xs text-ink-subtle">None yet.</p>
      ) : (
        <ul aria-label={title} className="space-y-3 text-sm">
          {items.map((x) => (
            <li key={x.id}>
              <span className="text-ink">{x.title}</span>{' '}
              <span className="tabular-nums text-ink-muted">
                {fmt(x.predicted, 1)} against {fmt(x.actual, 1)} ({signed(x.error, 1)})
              </span>
              <span className="block text-xs text-ink-muted">
                {x.drivers.length
                  ? x.drivers
                      .map((t) => `${t.label} ${signed(t.points)}${t.top ? ` (${t.top})` : ''}`)
                      .join(', ')
                  : 'No term explains it: the starting level was off.'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Predictions({ personaId }: { personaId: string }) {
  const q = usePersonaPredictions(personaId);
  const [open, setOpen] = useState<number | null>(null);
  const items = q.data?.items ?? [];
  if (q.isPending) return <Skeleton className="h-32" />;
  if (q.isError)
    return <EmptyState title="Could not load the predictions" description={q.error.message} />;
  if (!items.length)
    return (
      <EmptyState
        title="No predictions yet"
        description="They are made at every rebuild and daily for newly announced films."
      />
    );
  return (
    <div>
      <h3 className="mb-2 text-sm font-medium text-ink">Predictions</h3>
      <Scroll label="Predictions, newest release first">
        <table className="w-full text-sm">
          <caption className="sr-only">Forward predictions</caption>
          <thead className="sticky top-0 bg-surface-2 text-xs text-ink-muted">
            <tr>
              <th scope="col" className={`${TH} text-left`}>
                Film
              </th>
              <th scope="col" className={`${TH} text-left`}>
                Release
              </th>
              {['Predicted', 'Actual', 'Error'].map((h) => (
                <th key={h} scope="col" className={`${TH} text-right`}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {items.map((x) => {
              const on = open === x.id;
              const Icon = on ? ChevronDown : ChevronRight;
              return (
                <Fragment key={x.id}>
                  <tr className="border-t border-border">
                    <th scope="row" className="px-3 py-2 text-left font-normal text-ink">
                      <button
                        type="button"
                        aria-expanded={on}
                        aria-controls={`prediction-${x.id}`}
                        onClick={() => setOpen(on ? null : x.id)}
                        className={`inline-flex items-center gap-1.5 rounded text-left hover:text-accent-fg ${FOCUS}`}
                      >
                        <Icon className="size-4 shrink-0 text-ink-subtle" aria-hidden />
                        {x.title}
                      </button>
                      <Badge size="sm" tone="outline" className="ml-2">
                        {x.watched ? 'Watched' : 'Not watched'}
                      </Badge>
                    </th>
                    <td className="whitespace-nowrap px-3 py-2 tabular-nums text-ink-muted">
                      {x.release_date}
                    </td>
                    <td className={`${TD} whitespace-nowrap text-ink`}>
                      {fmt(x.predicted, 1)}{' '}
                      <span className="text-xs text-ink-subtle">
                        {fmt(x.low, 1)}–{fmt(x.high, 1)}
                      </span>
                    </td>
                    <td className={`${TD} text-ink`}>
                      {x.actual != null ? (
                        fmt(x.actual, 1)
                      ) : (
                        <span className="text-xs text-ink-subtle">
                          {x.status === 'waiting' ? 'no Whistle yet' : 'not out'}
                        </span>
                      )}
                    </td>
                    <td className={`${TD} whitespace-nowrap text-ink-muted`}>
                      {signed(x.error, 1)}
                      {x.covered === false && (
                        <span className="block text-2xs text-warn">outside range</span>
                      )}
                    </td>
                  </tr>
                  <tr id={`prediction-${x.id}`} hidden={!on}>
                    <td colSpan={5} className="bg-surface-2 px-4 py-3">
                      {on && <Details x={x} />}
                    </td>
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </Scroll>
    </div>
  );
}

function Details({ x }: { x: ForwardPrediction }) {
  const terms = x.terms.filter((t) => Math.abs(t.points) >= 0.005);
  return (
    <div className="space-y-2 text-xs text-ink-muted">
      <p>
        Frozen {x.predicted_at.slice(0, 10)} with persona {x.persona_version}
        {x.earlier_predictions > 0 && `, replacing ${x.earlier_predictions} earlier`}.{' '}
        {humanize(x.language)} film. Average guess {fmt(x.baseline, 1)}.
      </p>
      {terms.length === 0 ? (
        <p>No term moved it from the starting level.</p>
      ) : (
        <ul aria-label={`Terms for ${x.title}`} className="space-y-1">
          {terms.map((t) => (
            <li key={t.id}>
              <span className="tabular-nums text-ink">
                {signed(t.points)} {t.label}
              </span>
              {t.parts.length > 0 &&
                `: ${t.parts
                  .slice(0, 3)
                  .map((p) => `${p.label} ${signed(p.points)}`)
                  .join(', ')}`}
            </li>
          ))}
        </ul>
      )}
      {x.segments.length > 0 && (
        <p>{x.segments.map((g) => `${g.label} ${fmt(g.rating, 1)}`).join(' · ')}</p>
      )}
    </div>
  );
}
