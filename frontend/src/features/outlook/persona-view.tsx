import { Link } from '@tanstack/react-router';
import {
  ArrowDownRight,
  ArrowUpRight,
  Film,
  Minus,
  ThumbsDown,
  ThumbsUp,
  Users,
} from 'lucide-react';

import { Badge, EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import {
  useMoviePersonas,
  useTrackRecord,
  useWhistle,
  type AcrossRow,
  type AudienceNote,
  type HypeGaugeData,
  type Outlook,
  type PersonaRating,
  type RatingBefore,
  type RatingTerm,
  type SimilarFilm,
} from '@/lib/api';
import { cn } from '@/lib/cn';

import { signed } from './format';

/* The film under one audience (P25): the rating against the film's Whistle, its sub-audiences, what
 * was expected against what was delivered, every term with its reason, the closest films this
 * audience loved and disliked, and all the audiences next to each other. */

const pct = (x: number | null | undefined) => (x == null ? '—' : `${Math.round(x * 100)}%`);

function Points({ v, className }: { v: number | null; className?: string }) {
  const flat = v == null || Math.abs(v) < 0.005;
  const Icon = flat ? Minus : v > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-0.5 tabular-nums',
        flat ? 'text-ink-muted' : v > 0 ? 'text-ok' : 'text-bad',
        className,
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      {signed(v)}
    </span>
  );
}

// ---------------------------------------------------------------------------------------------
export function PersonaHeadline({ o, r, own }: { o: Outlook; r: PersonaRating; own: boolean }) {
  const truth = o.truth.best;
  const x = r.rating;
  const half = useWhistle().data?.watched.range;
  const accuracy = useTrackRecord(r.persona.id).data?.accuracy;
  const low = half == null ? x.low : Math.max(1, x.value - half);
  const high = half == null ? x.high : Math.min(10, x.value + half);
  return (
    <section
      aria-label="Predicted rating"
      className="grid gap-6 rounded-2xl border border-border bg-surface-1 p-6 lg:grid-cols-[auto_minmax(14rem,1fr)_1fr]"
    >
      <div className="flex flex-col items-start gap-2">
        <p className="text-xs font-medium uppercase tracking-[0.18em] text-accent-fg">
          {r.persona.label} rating
        </p>
        <p className="font-display text-6xl font-semibold tabular-nums tracking-tight text-ink">
          {x.value.toFixed(1)}
          <span className="ml-1 text-2xl font-normal text-ink-subtle">/ 10</span>
        </p>
        <p className="text-sm tabular-nums text-ink-muted">
          likely {low.toFixed(1)}–{high.toFixed(1)}
          {half == null && <span className="text-warn"> (untested)</span>}
        </p>
        <Badge tone={r.model.craft === 'calibrated' ? 'ok' : 'warn'}>
          {r.model.craft === 'calibrated'
            ? 'Craft calibrated'
            : 'Provisional: craft not calibrated'}
        </Badge>
      </div>
      <Real truth={truth} value={x.value} own={own} />
      <div className="space-y-3 text-sm">
        <Link
          to="/personas/$personaId"
          params={{ personaId: r.persona.id }}
          className="inline-flex h-7 items-center gap-1.5 rounded-full bg-accent/15 px-3 text-xs font-medium text-accent-fg hover:bg-accent/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
        >
          <Users className="size-3.5" aria-hidden />
          {r.persona.label} audience · {r.persona.version}
        </Link>
        {accuracy && (
          <p className={accuracy.status === 'ok' ? 'text-ink' : 'text-ink-muted'}>
            {accuracy.text}
          </p>
        )}
        {x.percentile != null && (
          <p className="text-ink-muted">
            {x.scale === 'whistle'
              ? `At or above ${x.percentile.toFixed(0)}% of the ${x.films} released films with a Whistle score here. Their average is ${x.base.toFixed(1)}.`
              : `At or above ${x.percentile.toFixed(0)}% of the ${x.films} films this audience has rated. Its average is ${x.base.toFixed(1)}.`}
          </p>
        )}
        <p className="text-ink-muted">Virtual audience {o.estimate?.va_rating.toFixed(1) ?? '—'}</p>
        <p className="text-xs leading-relaxed text-ink-subtle">
          {r.basis.mode === 'release'
            ? `Uses only what was known before ${r.basis.as_of}. `
            : `Audience data up to ${r.basis.as_of}. `}
          {r.model.status === 'whistle'
            ? r.model.note
            : r.model.status === 'fitted'
              ? `Term weights fitted on this audience’s ratings (${r.model.version}).`
              : 'Default term weights: no fit is active for this audience.'}
        </p>
      </div>
      <Split r={r} />
    </section>
  );
}

/** How much of the rating is a starting point and how much comes from watching this film. */
function Split({ r }: { r: PersonaRating }) {
  const x = r.rating;
  const steps = [
    {
      label: `Typical ${r.persona.label} film`,
      note: 'Average of other films. The starting point, not from this film.',
      value: <span className="text-ink">{x.base.toFixed(2)}</span>,
    },
    {
      label: 'Known without watching',
      note: 'Genre, cast, length, timing and how much is expected of it.',
      value: <Points v={x.announced} />,
    },
    {
      label: 'What watching this film changed',
      note: 'Craft, emotions, themes and story type.',
      value: <Points v={x.watched} />,
    },
  ];
  if (r.model.learned)
    steps.push({
      label: 'Learned from other films',
      note: r.model.learned.why,
      value: <Points v={x.learned} />,
    });
  return (
    <dl
      aria-label="Where the rating comes from"
      className={cn(
        'grid gap-4 border-t border-border pt-5 lg:col-span-3',
        steps.length > 3 ? 'sm:grid-cols-2 xl:grid-cols-4' : 'sm:grid-cols-3',
      )}
    >
      {steps.map((s) => (
        <div key={s.label}>
          <dt className="text-sm font-medium text-ink">{s.label}</dt>
          <dd className="font-display text-2xl font-semibold tabular-nums">{s.value}</dd>
          <dd className="text-xs text-ink-muted">{s.note}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The film's real score beside the prediction: the closer, the better the prediction. */
function Real({
  truth,
  value,
  own,
}: {
  truth: Outlook['truth']['best'];
  value: number;
  own: boolean;
}) {
  const whistle = truth?.source === 'whistle';
  const miss = truth && Math.round((value - truth.value) * 10) / 10;
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium uppercase tracking-[0.18em] text-accent-fg">
        {whistle ? 'Whistle' : 'Real rating'}
      </p>
      {truth ? (
        <>
          <p className="font-display text-4xl font-semibold tabular-nums tracking-tight text-ink">
            {truth.value.toFixed(1)}
            <span className="ml-1 text-lg font-normal text-ink-subtle">/ 10</span>
          </p>
          <p className="text-sm text-ink">
            {miss === 0
              ? 'The prediction matches it.'
              : `The prediction is ${Math.abs(miss ?? 0).toFixed(1)} too ${(miss ?? 0) > 0 ? 'high' : 'low'}.`}
          </p>
          <p className="text-xs text-ink-muted">
            {whistle ? truth.why : `${truth.label}: ${truth.why}`}. Not used in the prediction.
            {!own && ' It comes mostly from the film’s own-language audience.'}
          </p>
        </>
      ) : (
        <p className="text-sm text-ink-muted">
          No score yet. After the release, the film’s Whistle appears here to check the prediction.
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
export function SegmentStrip({ r }: { r: PersonaRating }) {
  return (
    <section aria-label="Sub-audiences" className="space-y-3">
      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {r.segments.map((s) => (
          <li key={s.id} className="rounded-xl border border-border bg-surface-1 p-3">
            <p className="text-xs text-ink-muted">{s.label}</p>
            {s.rating == null ? (
              <p className="mt-1 text-sm text-ink-subtle">Not enough data ({s.posts ?? 0} posts)</p>
            ) : (
              <>
                <p className="font-display text-2xl font-semibold tabular-nums text-ink">
                  {s.rating.toFixed(1)}
                </p>
                <p className="text-2xs tabular-nums text-ink-muted">
                  {pct(s.share)} of the audience
                </p>
              </>
            )}
          </li>
        ))}
      </ul>
      {r.split && <p className="text-sm text-ink-muted">{r.split.text}</p>}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
const VERDICT: Record<HypeGaugeData['verdict'], string> = {
  disappointment: 'Falls short of what was expected',
  sleeper: 'Beats what was expected',
  as_expected: 'About what was expected',
  unknown: 'No expectation to compare with',
};

export function HypeGauge({ r }: { r: PersonaRating }) {
  const g = r.hype;
  const term = r.breakdown.find((t) => t.id === 'hype');
  return (
    <section
      aria-label="Expected against delivered"
      className="space-y-3 rounded-2xl border border-border bg-surface-1 p-5"
    >
      <h2 className="flex items-baseline justify-between gap-3 font-medium text-ink">
        <span>{VERDICT[g.verdict]}</span>
        <Points v={term?.points ?? 0} />
      </h2>
      <Level label="Expected" v={g.expected} hollow />
      <Level label="Delivered" v={g.delivered} />
      <ul className="space-y-1 text-xs text-ink-muted">
        {g.components.map((c) => (
          <li key={c.id}>
            <span className="text-ink">{c.label}:</span> {c.why}.
          </li>
        ))}
        {g.missing.length > 0 && <li>Not known: {g.missing.join(', ').toLowerCase()}.</li>}
        {g.components.length === 1 && (
          <li className="text-warn">The expected level rests on one signal: weak evidence.</li>
        )}
      </ul>
    </section>
  );
}

function Level({ label, v, hollow }: { label: string; v: number | null; hollow?: boolean }) {
  return (
    <div className="grid grid-cols-[5.5rem_1fr_3rem] items-center gap-3 text-sm">
      <span className="text-ink-muted">{label}</span>
      <div
        role="meter"
        aria-label={`${label} level`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={v == null ? 0 : Math.round(v * 100)}
        aria-valuetext={v == null ? 'unknown' : pct(v)}
        className="h-2.5 overflow-hidden rounded-full bg-surface-3"
      >
        <div
          className={cn(
            'h-full rounded-full',
            hollow ? 'border-2 border-accent-fg' : 'bg-accent-fg',
          )}
          style={{ width: pct(v ?? 0) }}
        />
      </div>
      <span className="text-right tabular-nums text-ink">{pct(v)}</span>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
export function Breakdown({ r }: { r: PersonaRating }) {
  return (
    <ReportSection
      id="breakdown"
      eyebrow="How the rating is built"
      title={`Why ${r.persona.label} audiences would give it ${r.rating.value.toFixed(1)}`}
      lede="The audience’s average rating plus one term at a time. Open a term for its parts and reasons."
    >
      <div className="overflow-x-auto rounded-2xl border border-border bg-surface-1">
        <table className="w-full text-sm">
          <caption className="sr-only">Rating by term</caption>
          <thead className="bg-surface-2 text-left text-xs text-ink-muted">
            <tr>
              <th scope="col" className="px-4 py-2 font-medium">
                Term
              </th>
              <th scope="col" className="px-4 py-2 text-right font-medium">
                Rating
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row" className="px-4 py-3 text-left font-medium text-ink">
                {r.rating.scale === 'whistle'
                  ? 'This audience’s average Whistle'
                  : 'This audience’s average'}
              </th>
              <td className="px-4 py-3 text-right tabular-nums text-ink">
                {r.rating.base.toFixed(2)}
              </td>
            </tr>
            {r.breakdown.map((t) => (
              <TermRow key={t.id} t={t} />
            ))}
            <tr className="border-t border-border-strong">
              <th scope="row" className="px-4 py-3 text-left font-semibold text-ink">
                Total
              </th>
              <td className="px-4 py-3 text-right font-semibold tabular-nums text-ink">
                {r.rating.total.toFixed(2)}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-ink-subtle">
        {r.gate.why} Here they count {pct(r.gate.factor)}.
      </p>
    </ReportSection>
  );
}

function TermRow({ t }: { t: RatingTerm }) {
  const parts = t.parts.filter((p) => Math.abs(p.points) >= 0.005 || p.why);
  return (
    <tr className="border-t border-border align-top">
      <th scope="row" className="px-4 py-3 text-left font-normal text-ink">
        {parts.length ? (
          <details>
            <summary className="cursor-pointer rounded font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg">
              {t.label}
              <span className="ml-2 text-xs font-normal text-ink-muted">{parts[0]?.label}</span>
            </summary>
            <ul className="mt-2 space-y-2">
              {parts.map((p) => (
                <li key={p.id} className="text-xs leading-relaxed text-ink-muted">
                  <span className="font-medium text-ink">{p.label}</span>{' '}
                  <span className="tabular-nums">{signed(p.points)}</span>. {p.why}
                </li>
              ))}
              {t.why && <li className="text-xs text-ink-muted">{t.why}</li>}
            </ul>
          </details>
        ) : (
          <>
            <span className="font-medium">{t.label}</span>
            <span className="block text-xs text-ink-muted">
              {t.why || 'Not enough data for this audience.'}
            </span>
          </>
        )}
      </th>
      <td className="px-4 py-3 text-right">
        {t.status === 'ok' ? <Points v={t.points} /> : <NotUsed t={t} />}
      </td>
    </tr>
  );
}

const NotUsed = ({ t }: { t: RatingTerm }) => (
  <span className="text-xs text-ink-muted">{t.status === 'off' ? 'not used' : 'no data'}</span>
);

// ---------------------------------------------------------------------------------------------
export function Tastes({ r }: { r: PersonaRating }) {
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Notes title={`What ${r.persona.label} audiences will love`} up items={r.loves} />
      <Notes title={`What ${r.persona.label} audiences will dislike`} items={r.dislikes} />
    </div>
  );
}

function Notes({ title, up, items }: { title: string; up?: boolean; items: AudienceNote[] }) {
  const Icon = up ? ThumbsUp : ThumbsDown;
  return (
    <section aria-label={title} className="rounded-2xl border border-border bg-surface-1 p-5">
      <h3 className="mb-3 flex items-center gap-2 font-medium text-ink">
        <Icon className="size-4 text-ink-subtle" aria-hidden /> {title}
      </h3>
      {items.length === 0 ? (
        <p className="text-sm text-ink-muted">Nothing stands out for this audience.</p>
      ) : (
        <ul className="space-y-3">
          {items.map((x) => (
            <li key={`${x.term}-${x.id}`}>
              <p className="flex items-baseline justify-between gap-3 text-sm font-medium text-ink">
                <span>{x.label}</span>
                <Points v={x.points} />
              </p>
              <p className="text-xs leading-relaxed text-ink-muted">{x.why}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
export function SimilarFilms({ r }: { r: PersonaRating }) {
  const s = r.similar;
  return (
    <ReportSection
      id="similar"
      eyebrow="What this audience did before"
      title="Similar films"
      lede={s.rule}
    >
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <FilmRow title="Rated highest" items={s.loved} />
        <FilmRow title="Rated lowest" items={s.disliked} />
      </div>
    </ReportSection>
  );
}

function FilmRow({ title, items }: { title: string; items: SimilarFilm[] }) {
  return (
    <section aria-label={title}>
      <h3 className="mb-3 font-medium text-ink">{title}</h3>
      {items.length === 0 ? (
        <p className="text-sm text-ink-muted">None of these films is close enough to this one.</p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {items.map((f) => (
            <li key={f.key} className="rounded-xl border border-border bg-surface-1 p-3">
              {f.poster_url ? (
                <img
                  src={f.poster_url}
                  alt=""
                  loading="lazy"
                  className="aspect-[2/3] w-full rounded-lg object-cover"
                />
              ) : (
                <div className="grid aspect-[2/3] w-full place-items-center rounded-lg bg-surface-2">
                  <Film className="size-8 text-ink-subtle" aria-hidden />
                </div>
              )}
              <p className="mt-2 text-sm font-medium text-ink">
                {f.title} <span className="font-normal text-ink-muted">({f.year})</span>
              </p>
              <p className="text-sm tabular-nums text-ink">{f.rating.toFixed(1)}</p>
              <ul className="mt-1 space-y-0.5 text-2xs text-ink-muted">
                {f.why.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
export function AcrossAudiences({
  movieId,
  selected,
  before,
  onPick,
}: {
  movieId: number;
  selected: string | null;
  before?: RatingBefore;
  onPick: (id: string) => void;
}) {
  const q = useMoviePersonas(movieId, before);
  const d = q.data;
  const ok = (d?.items ?? []).filter((x): x is AcrossRow => x.status === 'ok');
  const col = (id: string) => (id === selected ? 'bg-accent/10' : '');
  return (
    <ReportSection
      id="across"
      eyebrow="Across audiences"
      title="The same film, every audience"
      lede="Rows are ordered by how far apart the audiences are, so the first ones explain most of the difference."
    >
      {q.isPending ? (
        <Skeleton className="h-56" />
      ) : q.isError || !d ? (
        <EmptyState title="Could not rate the other audiences" description={q.error?.message} />
      ) : (
        <>
          <div className="overflow-x-auto rounded-2xl border border-border bg-surface-1">
            <table className="w-full text-sm">
              <caption className="sr-only">Rating and terms per audience</caption>
              <thead className="bg-surface-2">
                <tr>
                  <td className="px-4 py-2" />
                  {ok.map((x) => (
                    <th
                      key={x.persona.id}
                      scope="col"
                      className={cn('px-4 py-2 text-right font-medium', col(x.persona.id))}
                    >
                      <button
                        type="button"
                        aria-pressed={x.persona.id === selected}
                        aria-label={`Show ${x.persona.label}`}
                        onClick={() => onPick(x.persona.id)}
                        className="rounded text-ink underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
                      >
                        {x.persona.label}
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr className="border-t border-border">
                  <th scope="row" className="px-4 py-2 text-left font-medium text-ink">
                    Rating
                  </th>
                  {ok.map((x) => (
                    <td
                      key={x.persona.id}
                      className={cn('px-4 py-2 text-right tabular-nums', col(x.persona.id))}
                    >
                      <span className="font-display text-2xl font-semibold text-ink">
                        {x.rating.value.toFixed(1)}
                      </span>
                    </td>
                  ))}
                </tr>
                {d.differences
                  .filter((t) => t.spread >= 0.01)
                  .map((t) => (
                    <tr key={t.id} className="border-t border-border">
                      <th scope="row" className="px-4 py-2 text-left font-normal text-ink-muted">
                        {t.label}
                      </th>
                      {ok.map((x) => (
                        <td
                          key={x.persona.id}
                          className={cn('px-4 py-2 text-right tabular-nums', col(x.persona.id))}
                        >
                          {t.id === 'base' ? (
                            <span className="text-ink">{x.rating.base.toFixed(2)}</span>
                          ) : (
                            <Points v={t.points[x.persona.id] ?? 0} />
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          {d.items.map(
            (x) =>
              x.status !== 'ok' && (
                <p key={x.persona.id} className="mt-2 text-sm text-ink-muted">
                  {x.persona.label}: {x.why}
                </p>
              ),
          )}
        </>
      )}
    </ReportSection>
  );
}
