import { getRouteApi } from '@tanstack/react-router';
import {
  ArrowUpRight,
  Bot,
  CheckCircle2,
  CircleDashed,
  Gauge,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Wrench,
  XCircle,
} from 'lucide-react';
import { useState, type FormEvent } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, EmptyState, Field, Input, Meter, Skeleton } from '@/components/ui';
import { Moments, ReportSection } from '@/features/report/report-ui';
import {
  useCandidates,
  useOutlook,
  usePersonaOutlook,
  usePersonas,
  useSetTruth,
  type Expectation,
  type Finding,
  type Improvement,
  type Outlook,
  type PersonaImprovement,
  type RatingEstimate,
  type Strength,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { useUiStore } from '@/lib/store';

import { PersonaSelect, type AudienceOption } from './persona-select';
import {
  AcrossAudiences,
  Breakdown,
  HypeGauge,
  PersonaHeadline,
  SegmentStrip,
  SimilarFilms,
  Tastes,
} from './persona-view';
import { AudienceCheckSection } from './audience-check';
import { DirectionAppealSection } from './direction-appeal';
import { WhistleRecord } from './whistle-record';

/* /movies/:id/outlook (P22): the film's IMDb-style audience rating with its range and how it was
 * mapped (provisional until films with real ratings calibrate it), the ranked fixes with their
 * estimated rating gain and timecodes, what worked very well, what a film of its genre usually has
 * that this one lacks, the story critic's notes, and what would make the estimate more accurate
 * (real ratings for this and other films). Since P25 the page is seen through one audience persona:
 * the picker remembers the last choice and starts on the film's own language. */

const GENERAL = 'general';

const route = getRouteApi('/movies/$movieId/outlook');

const signed = (x: number) => `${x >= 0 ? '+' : '−'}${Math.abs(x).toFixed(2)}`;

export function OutlookPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const q = useOutlook(id);
  const personas = usePersonas();
  const { audience, setAudience } = useUiStore();
  const enabled = (personas.data?.items ?? []).filter((p) => p.enabled);
  const lang = q.data?.estimate?.base_rate.language;
  const own = enabled.find((p) => p.languages.length === 1 && p.languages[0] === lang);
  const known = audience === GENERAL || enabled.some((p) => p.id === audience);
  const ready = q.data != null && !personas.isPending;
  const chosen = !ready
    ? null
    : known && audience
      ? audience
      : (own?.id ?? enabled[0]?.id ?? GENERAL);
  const persona = chosen === GENERAL ? null : chosen;
  const pq = usePersonaOutlook(id, q.data?.estimate ? persona : null);
  const r = persona && !pq.isError ? pq.data?.persona_rating : undefined;
  const options: AudienceOption[] = [
    ...enabled.map((p) => ({
      id: p.id,
      label: p.label,
      hint:
        p.id === own?.id
          ? 'This film’s language'
          : p.languages.length > 1
            ? 'All four languages together'
            : undefined,
    })),
    { id: GENERAL, label: 'General', hint: 'Language average, no audience persona' },
  ];

  if (q.isError)
    return (
      <Page>
        <EmptyState
          icon={<XCircle className="size-6" aria-hidden />}
          title="The outlook is not available"
          description={q.error.message}
        />
      </Page>
    );
  const o = q.data;
  return (
    <Page>
      <PageHeader
        eyebrow="Outlook"
        title="Rating outlook"
        description="The audience rating this film is likely to get, what to change to raise it, and what already works."
      />
      {!o ? (
        <div className="mt-8 space-y-4">
          <Skeleton className="h-40" />
          <Skeleton className="h-64" />
        </div>
      ) : !o.estimate ? (
        <div className="mt-8">
          <EmptyState
            icon={<CircleDashed className="size-6" aria-hidden />}
            title="No rating yet"
            description={o.why ?? 'The scorecard has not run for this film.'}
          />
        </div>
      ) : (
        <div className="mt-8 space-y-12">
          <div className="space-y-6">
            {chosen && (
              <PersonaSelect
                label="Rate it as"
                options={options}
                value={chosen}
                onChange={setAudience}
              />
            )}
            <p role="status" className="sr-only">
              {r && !pq.isPlaceholderData
                ? `${r.persona.label}: rating ${r.rating.value.toFixed(1)}`
                : ''}
            </p>
            {persona && pq.isError && (
              <p role="alert" className="text-sm text-warn">
                No rating for this audience: {pq.error.message} Showing the general estimate.
              </p>
            )}
            {!chosen || (persona && pq.isPending) ? (
              <Skeleton className="h-56" />
            ) : r ? (
              <div
                aria-busy={pq.isPlaceholderData}
                className={cn('space-y-6', pq.isPlaceholderData && 'opacity-60')}
              >
                <PersonaHeadline o={o} r={r} own={persona === own?.id} />
                <SegmentStrip r={r} />
              </div>
            ) : (
              <Headline o={o} e={o.estimate} />
            )}
          </div>
          <Improvements
            id={id}
            items={r?.improvements ?? o.improvements}
            potential={o.potential}
            audience={r?.persona.label}
          />
          <Worked id={id} items={o.strengths} critic={o.critic.what_worked} />
          <Missing id={id} o={o} why={r?.missing.map((x) => x.persona_why).filter(Boolean)} />
          <CriticNotes id={id} items={o.critic.what_didnt} />
          {r && (
            <>
              <Tastes r={r} />
              <Breakdown r={r} />
              <HypeGauge r={r} />
              <SimilarFilms r={r} />
            </>
          )}
          <AcrossAudiences movieId={id} selected={persona} onPick={setAudience} />
          <DirectionAppealSection movieId={id} />
          <AudienceCheckSection movieId={id} />
          <WhistleRecord />
          <Accuracy id={id} o={o} />
        </div>
      )}
    </Page>
  );
}

// ---------------------------------------------------------------------------------------------
function Headline({ o, e }: { o: Outlook; e: RatingEstimate }) {
  const truth = o.truth.best;
  const lang = e.base_rate.language;
  const Lang = lang ? `${lang.charAt(0).toUpperCase()}${lang.slice(1)}` : null;
  return (
    <section
      aria-label="Predicted rating"
      className="grid gap-6 rounded-2xl border border-border bg-surface-1 p-6 md:grid-cols-[auto_1fr]"
    >
      <div className="flex flex-col items-start gap-2">
        <p className="text-xs font-medium uppercase tracking-[0.18em] text-accent-fg">
          IMDb-style rating
        </p>
        <p className="font-display text-6xl font-semibold tabular-nums tracking-tight text-ink">
          {e.value.toFixed(1)}
          <span className="ml-1 text-2xl font-normal text-ink-subtle">/ 10</span>
        </p>
        <p className="text-sm tabular-nums text-ink-muted">
          likely {e.low.toFixed(1)}–{e.high.toFixed(1)}
        </p>
        <Badge tone={e.status === 'calibrated' ? 'ok' : 'warn'}>
          {e.status === 'calibrated' ? 'Calibrated' : 'Provisional: not calibrated yet'}
        </Badge>
      </div>
      <div className="space-y-3 text-sm">
        <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-3">
          <div>
            <dt className="text-xs text-ink-subtle">Virtual audience</dt>
            <dd className="tabular-nums text-ink">
              {e.va_rating.toFixed(1)} · {o.va?.verdict ?? '—'}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-ink-subtle">Typical {Lang ? `${Lang} ` : ''}film</dt>
            <dd className="tabular-nums text-ink">
              {e.base_rate.mean.toFixed(1)}
              {e.base_rate.quartiles &&
                ` (middle half ${e.base_rate.quartiles[0]}–${e.base_rate.quartiles[2]})`}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-ink-subtle">Real rating</dt>
            <dd className="tabular-nums text-ink">
              {truth ? (
                <>
                  {truth.value.toFixed(1)}{' '}
                  <span className="text-ink-muted">
                    ({truth.label}
                    {e.vs_truth != null && `, estimate ${signed(e.vs_truth)}`})
                  </span>
                </>
              ) : (
                <span className="text-ink-muted">none yet</span>
              )}
            </dd>
          </div>
        </dl>
        {e.percentile != null && (
          <p className="text-ink-muted">
            Above {e.percentile.toFixed(0)}% of the {e.base_rate.n} well-voted{' '}
            {Lang ?? 'Indian-language'} films in AuraPredictor’s data.
          </p>
        )}
        <p className="text-xs leading-relaxed text-ink-subtle">{e.why}</p>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
function Improvements({
  id,
  items,
  potential,
  audience,
}: {
  id: number;
  items: (Improvement | PersonaImprovement)[];
  potential: Outlook['potential'];
  audience?: string | undefined;
}) {
  return (
    <ReportSection
      id="improve"
      eyebrow="What can be improved"
      title="Fixes, ranked by rating gain"
      lede={
        potential && potential.gain > 0 ? (
          <>
            With every fix landed the {audience ? 'general estimate' : 'estimate'} would reach about{' '}
            <strong className="text-ink">{potential.value.toFixed(1)}</strong> (
            {signed(potential.gain)}): {potential.why}.
            {audience && ` The gains below are ranked for ${audience} audiences.`}
          </>
        ) : (
          'Each fix is the same rating formula with one weak area raised to target or one pacing penalty removed.'
        )
      }
    >
      {items.length === 0 ? (
        <p className="text-sm text-ink-muted">No measurable fix above the threshold.</p>
      ) : (
        <ol className="space-y-3">
          {items.map((x) => (
            <li
              key={x.id}
              className="grid gap-3 rounded-2xl border border-border bg-surface-1 p-5 sm:grid-cols-[3rem_1fr_auto]"
            >
              <span
                className="font-display text-2xl font-semibold tabular-nums text-ink-subtle"
                aria-label={`Rank ${x.rank}`}
              >
                {x.rank}
              </span>
              <div className="min-w-0 space-y-1.5">
                <h3 className="flex flex-wrap items-center gap-2 font-medium text-ink">
                  <Wrench className="size-4 text-ink-subtle" aria-hidden />
                  {x.title}
                  <Badge tone="outline" size="sm">
                    {x.area}
                  </Badge>
                </h3>
                <p className="text-sm leading-relaxed text-ink-muted">{x.suggestion}</p>
                <p className="text-2xs tabular-nums text-ink-subtle">
                  {x.kind === 'component'
                    ? `${x.current.toFixed(0)} → ${x.target.toFixed(0)} / 100`
                    : `penalty −${x.current.toFixed(2)} → 0`}{' '}
                  · virtual audience {signed(x.impact_va)}
                </p>
                {'persona_why' in x && <p className="text-xs text-ink-muted">{x.persona_why}</p>}
                {x.lesson && <p className="text-xs text-ink-muted">{x.lesson}</p>}
                <Moments movieId={id} moments={x.moments} max={6} />
              </div>
              <div className="text-right">
                <p className="font-display text-xl font-semibold tabular-nums text-ok">
                  {signed('persona_impact' in x ? x.persona_impact : x.impact_rating)}
                </p>
                <p className="text-2xs text-ink-subtle">
                  {audience ? `for ${audience}` : 'rating'}
                </p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
function Worked({ id, items, critic }: { id: number; items: Strength[]; critic: Finding[] }) {
  return (
    <ReportSection
      id="worked"
      eyebrow="What worked very well"
      title="Strengths to keep"
      lede="Measured strengths (scores at or above 70, strong craft areas and the biggest audience peaks), then the story critic’s points."
    >
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section
          aria-label="Measured strengths"
          className="rounded-2xl border border-border bg-surface-1 p-5"
        >
          <h3 className="mb-3 flex items-center gap-2 font-medium text-ink">
            <Bot className="size-4 text-ink-subtle" aria-hidden /> Virtual audience
          </h3>
          {items.length === 0 ? (
            <p className="text-sm text-ink-muted">No area scores 70 or more.</p>
          ) : (
            <ul className="space-y-4">
              {items.map((s) => (
                <li key={s.id} className="space-y-1.5">
                  <p className="flex items-baseline justify-between gap-3 text-sm font-medium text-ink">
                    <span>{s.title}</span>
                    {s.value != null && (
                      <span className="tabular-nums text-ink-muted">{s.value.toFixed(0)}</span>
                    )}
                  </p>
                  {s.why && <p className="text-xs leading-relaxed text-ink-muted">{s.why}</p>}
                  {s.lesson && <p className="text-xs text-ink-muted">{s.lesson}</p>}
                  <Moments movieId={id} moments={s.moments} max={3} />
                </li>
              ))}
            </ul>
          )}
        </section>
        <NoteList id={id} title="Story critic" icon="up" items={critic} />
      </div>
    </ReportSection>
  );
}

function NoteList({
  id,
  title,
  icon,
  items,
}: {
  id: number;
  title: string;
  icon: 'up' | 'down';
  items: Finding[];
}) {
  const Icon = icon === 'up' ? ThumbsUp : ThumbsDown;
  return (
    <section aria-label={title} className="rounded-2xl border border-border bg-surface-1 p-5">
      <h3 className="mb-3 flex items-center gap-2 font-medium text-ink">
        <Icon className="size-4 text-ink-subtle" aria-hidden /> {title}
      </h3>
      {items.length === 0 ? (
        <p className="text-sm text-ink-muted">Nothing noted.</p>
      ) : (
        <ul className="space-y-4">
          {items.map((f, i) => (
            <li key={i} className="space-y-1.5">
              <p className="flex items-start gap-2 text-sm font-medium text-ink">
                {f.source === 'llm' ? (
                  <Sparkles
                    className="mt-0.5 size-3.5 shrink-0 text-ink-subtle"
                    aria-label="Story critic"
                  />
                ) : (
                  <Bot
                    className="mt-0.5 size-3.5 shrink-0 text-ink-subtle"
                    aria-label="Virtual audience"
                  />
                )}
                <span>{f.point}</span>
              </p>
              {f.why && <p className="pl-5 text-xs leading-relaxed text-ink-muted">{f.why}</p>}
              <Moments movieId={id} moments={f.moments} max={4} className="pl-5" />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
function Missing({ id, o, why }: { id: number; o: Outlook; why?: string[] | undefined }) {
  const ex = o.expectations;
  if (!ex) return null;
  const g = ex.genre;
  const items = [...ex.items].sort((a, b) => Number(a.present) - Number(b.present));
  return (
    <ReportSection
      id="missing"
      eyebrow="What is missing"
      title={g.primary ? `What a ${g.primary.replace(/_/g, ' ')} usually has` : 'Genre checklist'}
      lede={
        <>
          {ex.missing.length === 0
            ? 'Everything the genre checklist expects is there.'
            : `${ex.missing.length} of ${ex.items.length} expected elements were not found.`}{' '}
          Genre from the story synthesis
          {g.secondary.length ? ` (also ${g.secondary.join(', ').replace(/_/g, ' ')})` : ''}; the
          checklist is taxonomy/outlook.yaml.
          {why?.length ? ` ${[...new Set(why)].join(' ')}` : ''}
        </>
      }
    >
      <ul className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {items.map((x) => (
          <ExpectationItem key={`${x.kind}-${x.id}`} id={id} x={x} />
        ))}
      </ul>
    </ReportSection>
  );
}

function ExpectationItem({ id, x }: { id: number; x: Expectation }) {
  return (
    <li
      className={cn(
        'space-y-1.5 rounded-2xl border bg-surface-1 p-4',
        x.present ? 'border-border' : 'border-warn/50',
      )}
    >
      <p className="flex items-start gap-2 text-sm font-medium text-ink">
        {x.present ? (
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-ok" aria-label="Present" />
        ) : (
          <XCircle className="mt-0.5 size-4 shrink-0 text-warn" aria-label="Missing" />
        )}
        <span>{x.label}</span>
        <span className="ml-auto text-2xs font-normal text-ink-subtle">
          {x.genre === 'all' ? 'any film' : x.genre.replace(/_/g, ' ')}
        </span>
      </p>
      <p className="pl-6 text-xs leading-relaxed text-ink-muted">{x.why}</p>
      <p className="pl-6 text-2xs tabular-nums text-ink-subtle">
        {x.via
          ? `found as ${x.via}`
          : `found ${x.found ?? '—'}${x.unit ? ` ${x.unit}` : ''}, needs ${x.need}`}
      </p>
      <Moments movieId={id} moments={x.moments} max={3} className="pl-6" />
    </li>
  );
}

// ---------------------------------------------------------------------------------------------
function CriticNotes({ id, items }: { id: number; items: Finding[] }) {
  if (!items.length) return null;
  return (
    <ReportSection
      id="didnt"
      eyebrow="What didn’t work"
      title="Weak spots"
      lede="The scorecard’s weak spots and the story critic’s notes, with the scenes they rest on."
    >
      <NoteList id={id} title="Weak spots" icon="down" items={items} />
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
function Accuracy({ id, o }: { id: number; o: Outlook }) {
  const r = o.readiness;
  const cands = useCandidates(o.estimate?.base_rate.language ?? null);
  return (
    <ReportSection
      id="accuracy"
      eyebrow="Make it more accurate"
      title="Calibrate against real ratings"
      lede="The estimate becomes a fitted, tested model once enough analysed films have a real rating. Add this film’s IMDb rating once it has one, and analyse released films across the rating range."
    >
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section
          aria-label="Calibration progress"
          className="space-y-4 rounded-2xl border border-border bg-surface-1 p-5"
        >
          <h3 className="flex items-center gap-2 font-medium text-ink">
            <Gauge className="size-4 text-ink-subtle" aria-hidden /> Calibration
          </h3>
          <Meter
            value={Math.min(r.rated_films, r.needed)}
            max={r.needed}
            label="Rated films"
            showLabel
            format={() => `${r.rated_films} of ${r.needed}`}
          />
          <p className="text-sm text-ink-muted">
            {r.calibration
              ? `Active calibration ${r.calibration.version} on ${r.calibration.n_samples} films.`
              : r.still_needed > 0
                ? `${r.still_needed} more analysed film${r.still_needed === 1 ? '' : 's'} with a real rating before a calibration can be fitted (${r.needed_components} to refit the individual weights).`
                : 'Enough rated films: run “amm rating calibrate” to fit and test a calibration.'}
          </p>
          <TruthForm id={id} o={o} />
        </section>
        <section
          aria-label="Films to analyse next"
          className="rounded-2xl border border-border bg-surface-1 p-5"
        >
          <h3 className="mb-1 font-medium text-ink">Films to analyse next</h3>
          <p className="mb-3 text-xs text-ink-muted">
            Released, well-voted films from AuraPredictor’s data, spread across the rating range.
            Weak films matter as much as strong ones.
          </p>
          {cands.isLoading ? (
            <Skeleton className="h-32" />
          ) : !cands.data?.films.length ? (
            <p className="text-sm text-ink-muted">No candidates in AuraPredictor’s data.</p>
          ) : (
            <table className="w-full text-sm">
              <caption className="sr-only">Candidate films by rating band</caption>
              <thead className="text-left text-2xs uppercase tracking-wide text-ink-subtle">
                <tr>
                  <th scope="col" className="pb-1 font-medium">
                    Film
                  </th>
                  <th scope="col" className="pb-1 text-right font-medium">
                    Rating
                  </th>
                  <th scope="col" className="pb-1 text-right font-medium">
                    Box office
                  </th>
                </tr>
              </thead>
              <tbody>
                {cands.data.films.map((f) => (
                  <tr key={`${f.movie_name}-${f.release_date}`} className="border-t border-border">
                    <td className="py-1.5 text-ink">
                      {f.movie_name}{' '}
                      <span className="text-2xs text-ink-subtle">{f.release_date.slice(0, 4)}</span>
                    </td>
                    <td className="py-1.5 text-right tabular-nums text-ink-muted">
                      {f.rating_10.toFixed(1)}
                    </td>
                    <td className="py-1.5 text-right text-ink-muted">{f.box_office ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </ReportSection>
  );
}

function TruthForm({ id, o }: { id: number; o: Outlook }) {
  const save = useSetTruth(id);
  const imdb = o.truth.candidates.find((c) => c.source === 'imdb');
  const [rating, setRating] = useState(imdb ? String(imdb.value) : '');
  const [votes, setVotes] = useState(imdb?.votes != null ? String(imdb.votes) : '');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate({
      imdb_rating: rating === '' ? null : Number(rating),
      imdb_votes: votes === '' ? null : Number(votes),
    });
  };
  return (
    <form
      onSubmit={submit}
      aria-label="Real rating"
      className="space-y-3 border-t border-border pt-4"
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field id="ol-imdb" label="IMDb rating" hint="1–10; empty clears it">
          <Input
            id="ol-imdb"
            type="number"
            step="0.1"
            min={1}
            max={10}
            value={rating}
            onChange={(e) => setRating(e.target.value)}
          />
        </Field>
        <Field id="ol-votes" label="Votes" optional>
          <Input
            id="ol-votes"
            type="number"
            min={0}
            value={votes}
            onChange={(e) => setVotes(e.target.value)}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" size="sm" disabled={save.isPending}>
          Save real rating
        </Button>
        {save.isError && <span className="text-xs text-bad">{save.error.message}</span>}
        {save.isSuccess && <span className="text-xs text-ok">Saved</span>}
      </div>
      <ul className="space-y-1 text-2xs text-ink-subtle" aria-label="Rating sources">
        {o.truth.candidates.map((c) => (
          <li key={c.source} className="flex items-center gap-1.5">
            {c.usable ? (
              <CheckCircle2 className="size-3 text-ok" aria-label="Used" />
            ) : (
              <ArrowUpRight className="size-3" aria-label="Not used" />
            )}
            {c.label}: {c.value.toFixed(1)} · {c.why}
          </li>
        ))}
      </ul>
    </form>
  );
}
