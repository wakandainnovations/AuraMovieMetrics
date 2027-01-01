import { Link, getRouteApi } from '@tanstack/react-router';
import {
  AlertTriangle,
  Bot,
  Clapperboard,
  Crown,
  FileDown,
  Film,
  Music,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
} from 'lucide-react';

import { Page } from '@/components/layout/page-header';
import {
  Avatar,
  Badge,
  Button,
  EmotionChip,
  EmptyState,
  Meter,
  ScoreRing,
  Skeleton,
} from '@/components/ui';
import { EMOTION_BY_ID } from '@/design/emotions';
import {
  ApiError,
  useReport,
  type Finding,
  type PersonCard,
  type ReportResponse,
  type Scorecard,
  type SegmentCard,
} from '@/lib/api';
import { ArchetypeChips } from '@/features/archetypes/archetype-chips';
import { cn } from '@/lib/cn';
import { formatRuntime, formatSpan, formatTimecode, languageName } from '@/lib/format';

import { ArcChart } from './arc-chart';
import { printReport, usePrintTheme } from './print';
import { MetricTile, MomentLink, Moments, ReportSection } from './report-ui';
import { sceneNo } from './report-utils';

const route = getRouteApi('/movies/$movieId/report');

const COMPONENT_LABEL: Record<string, string> = {
  engagement: 'Overall engagement',
  first_act: 'First act',
  interval: 'Interval hook',
  climax: 'Climax payoff',
  craft: 'Craft',
  songs: 'Songs',
  variety: 'Emotional variety',
  repeat: 'Memorable moments',
  story: 'Story',
  direction: 'Direction',
  supporting: 'Supporting cast',
  emotion: 'Emotion',
};
const CRAFT_LABEL: Record<string, string> = {
  pacing: 'Pacing',
  cinematography: 'Cinematography',
  bgm_fit: 'BGM fit',
  sound: 'Sound design',
  performance: 'Performance',
  dialogue: 'Dialogue',
};
const ROLE_LABEL: Record<string, string> = {
  hero: 'Hero',
  heroine: 'Heroine',
  villain: 'Villain',
  secondary_villain: 'Henchman',
  comic_relief: 'Comic relief',
  mentor: 'Mentor',
  family: 'Family',
  director: 'Director',
  music_director: 'Music director',
  cinematographer: 'Cinematography',
  editor: 'Editor',
  writer: 'Writer',
  producer: 'Producer',
};
const SECTIONS = [
  ['verdict', 'Verdict'],
  ['arc', 'Arc'],
  ['structure', 'Structure'],
  ['notes', 'Notes'],
  ['segments', 'Key segments'],
  ['songs', 'Songs'],
  ['people', 'Cast & crew'],
  ['craft', 'Craft & risk'],
  ['comparables', 'Comparables'],
] as const;

/** /movies/:id/report: the virtual audience's screening notes. */
export function ReportPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const q = useReport(id);
  usePrintTheme();

  if (q.isError)
    return (
      <Page>
        <EmptyState
          icon={<Film />}
          title="Report unavailable"
          description={q.error instanceof ApiError ? q.error.message : 'Could not load the report.'}
        />
      </Page>
    );
  if (!q.data)
    return (
      <div aria-busy className="space-y-6">
        <Skeleton className="h-80 rounded-none" />
        <Page className="space-y-6">
          <Skeleton className="h-64" />
          <Skeleton className="h-40" />
        </Page>
      </div>
    );
  const d = q.data;
  const sc = d.scorecard;
  return (
    <article aria-label={`Movie report: ${d.movie.title}`} className="pb-16">
      <Hero d={d} />
      {!sc ? (
        <Page>
          <EmptyState
            icon={<Clapperboard />}
            title="Not scored yet"
            description="The movie scorecard appears once the analysis has run through the virtual audience and the movie_scorecard stage."
            action={
              <Button asChild variant="secondary">
                <Link to="/movies/$movieId/analysis" params={{ movieId }}>
                  Open the Analysis Monitor
                </Link>
              </Button>
            }
          />
        </Page>
      ) : (
        <Page className="space-y-14 print:space-y-8 print:px-0 print:py-4">
          <nav aria-label="Report sections" className="-mt-2 flex flex-wrap gap-1 print:hidden">
            {SECTIONS.map(([sid, label]) => (
              <a
                key={sid}
                href={`#${sid}`}
                className="rounded-full px-3 py-1 text-xs text-ink-muted hover:bg-surface-2 hover:text-ink"
              >
                {label}
              </a>
            ))}
          </nav>
          <Verdict id={id} sc={sc} />
          <ReportSection
            id="arc"
            eyebrow="Emotional arc"
            title={sc.arc.shape.clear ? sc.arc.shape.label : 'An unclear arc'}
            lede={
              <>
                {/* the rationale already names the shape and its gloss */}
                {sc.arc.shape.rationale}. Engagement mean{' '}
                <span className="tabular font-mono">{sc.arc.mean?.toFixed(0) ?? '—'}</span>, p90{' '}
                <span className="tabular font-mono">{sc.arc.p90?.toFixed(0) ?? '—'}</span>; click
                the curve to play that moment.
              </>
            }
          >
            <div className="rounded-2xl border border-border bg-surface-1 p-4">
              <ArcChart movieId={id} arc={sc.arc} acts={sc.acts} intervalS={intervalOf(sc)} />
            </div>
          </ReportSection>
          <Structure id={id} sc={sc} />
          <Elements id={id} sc={sc} />
          <Notes id={id} sc={sc} />
          <Segments id={id} segments={sc.segments} />
          <Songs id={id} sc={sc} />
          <People id={id} d={d} sc={sc} />
          <CraftRisk id={id} sc={sc} />
          <Comparables d={d} />
          <footer className="border-t border-border pt-6 text-xs text-ink-subtle">
            Scorecard v{sc.version} (taxonomy {sc.taxonomy})
            {d.computed_at && ` · computed ${new Date(d.computed_at).toLocaleString()}`}. Ratings,
            thresholds and weights are heuristic (taxonomy/scorecard.yaml) until calibrated against
            social reception. Every number links to the moment it rests on.
          </footer>
        </Page>
      )}
    </article>
  );
}

function intervalOf(sc: Scorecard): number | null {
  const v = sc.metrics.interval_hook.inputs.interval_s;
  return typeof v === 'number' ? v : null;
}

// ---------------------------------------------------------------------------------------------
function Hero({ d }: { d: ReportResponse }) {
  const m = d.movie;
  const r = d.scorecard?.rating;
  const facts = [
    m.year,
    m.duration_s ? formatRuntime(m.duration_s) : null,
    m.languages.map(languageName).join(', ') || null,
    m.genres.slice(0, 3).join(' · ') || null,
  ].filter(Boolean);
  return (
    <header className="relative isolate overflow-hidden border-b border-border print:border-0">
      {m.backdrop_url && (
        <img
          src={m.backdrop_url}
          alt=""
          className="absolute inset-0 -z-10 size-full object-cover opacity-35 print:hidden"
        />
      )}
      <div className="absolute inset-0 -z-10 bg-gradient-to-t from-base via-base/85 to-base/40 print:hidden" />
      <div className="mx-auto flex max-w-[1440px] flex-wrap items-end gap-6 px-4 pb-10 pt-10 sm:gap-8 sm:px-6 sm:pt-16 lg:px-10 print:px-0 print:pt-2">
        {m.poster_url ? (
          <img
            src={m.poster_url}
            alt={`${m.title} poster`}
            className="h-56 w-[150px] shrink-0 rounded-xl object-cover shadow-3 ring-1 ring-border print:h-40 print:w-[107px]"
          />
        ) : (
          <div className="grid h-56 w-[150px] shrink-0 place-items-center rounded-xl bg-surface-2 ring-1 ring-border">
            <Film className="size-8 text-ink-subtle" aria-hidden />
          </div>
        )}
        <div className="min-w-0 basis-full space-y-3 sm:flex-1 sm:basis-0">
          <p className="text-xs font-medium uppercase tracking-[0.18em] text-accent-fg">
            Movie report · Virtual audience
          </p>
          <h1 className="font-display text-4xl font-semibold tracking-tight text-ink lg:text-5xl">
            {m.title}
            {m.original_title && m.original_title !== m.title && (
              <span className="ml-3 align-middle text-xl font-normal text-ink-muted">
                {m.original_title}
              </span>
            )}
          </h1>
          <p className="text-sm text-ink-muted">{facts.join(' · ')}</p>
          {d.synthesis?.logline && (
            <p className="max-w-3xl font-display text-lg italic leading-snug text-ink">
              {d.synthesis.logline}
            </p>
          )}
          <ArchetypeChips movieId={m.id} />
          <div className="flex flex-wrap gap-2 pt-1 print:hidden">
            <Button variant="primary" onClick={printReport}>
              <FileDown /> Export PDF
            </Button>
            <Button asChild variant="secondary">
              <Link to="/movies/$movieId/screening" params={{ movieId: String(m.id) }}>
                <Clapperboard /> Screening Room
              </Link>
            </Button>
          </div>
        </div>
        <div className="flex min-w-0 items-center gap-5 rounded-2xl border border-border bg-surface-1/80 p-5 lg:shrink-0 backdrop-blur print:bg-transparent">
          <ScoreRing
            value={r?.value ?? null}
            max={10}
            size={112}
            showLabel
            label={`${m.title}: virtual-audience rating`}
          />
          <div className="max-w-xs space-y-1.5">
            <p className="text-2xs uppercase tracking-wider text-ink-subtle">Rating out of 10</p>
            <p className="font-display text-2xl font-semibold text-ink">
              {r?.verdict ?? 'Not rated'}
            </p>
            <p className="text-sm leading-snug text-ink-muted">
              {r?.verdict_line ?? r?.rationale ?? 'The virtual audience has not watched it yet.'}
            </p>
          </div>
        </div>
      </div>
    </header>
  );
}

// ---------------------------------------------------------------------------------------------
function Verdict({ id, sc }: { id: number; sc: Scorecard }) {
  const r = sc.rating;
  const comps = Object.entries(r.components).filter(([, c]) => c.value != null);
  const pens = Object.entries(r.penalties).filter(([, v]) => v > 0);
  return (
    <ReportSection
      id="verdict"
      eyebrow="The verdict"
      title="How the rating adds up"
      lede={r.rationale}
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1.2fr_1fr]">
        <ul className="grid gap-x-8 gap-y-3 rounded-2xl border border-border bg-surface-1 p-5 sm:grid-cols-2">
          {comps.map(([k, c]) => (
            <li key={k}>
              <Meter
                value={c.value ?? 0}
                showLabel
                label={`${COMPONENT_LABEL[k] ?? k} · weight ${c.weight.toFixed(2)}`}
                format={(v) => v.toFixed(0)}
              />
            </li>
          ))}
        </ul>
        <div className="space-y-4 rounded-2xl border border-border bg-surface-1 p-5">
          <h3 className="text-sm font-medium text-ink-muted">Penalties</h3>
          {pens.length ? (
            <ul className="space-y-2 text-sm">
              {pens.map(([k, v]) => (
                <li key={k} className="flex items-baseline justify-between gap-3">
                  <span className="inline-flex items-center gap-1.5">
                    <AlertTriangle className="size-3.5 text-warn" aria-hidden />
                    {k.replace(/_/g, ' ')}
                  </span>
                  <span className="tabular font-mono text-ink">−{v.toFixed(1)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-ink-muted">
              None: no sag, no second-half drop, little drag.
            </p>
          )}
          {r.drag_scenes && r.drag_scenes.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs text-ink-subtle">
                {r.drag_scenes.length} scenes flagged as drag (pace over their type’s norm with a
                flat or falling curve)
              </p>
              <Moments movieId={id} moments={r.moments} max={5} />
            </div>
          )}
          <p className="border-t border-border pt-3 text-xs text-ink-subtle">
            {sc.stats.scenes} scenes · story {formatRuntime(sc.stats.story_s)} of{' '}
            {formatRuntime(sc.stats.runtime_s)} · {sc.stats.songs} songs ·{' '}
            {sc.metrics.stats.fights.value} fights · {sc.metrics.stats.comedy_minutes.value} min of
            comedy · {sc.metrics.stats.dialogue_density.value} words/min
          </p>
        </div>
      </div>
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
function Structure({ id, sc }: { id: number; sc: Scorecard }) {
  const [a, b] = sc.arc.story_span;
  const span = Math.max(1, b - a);
  const m = sc.metrics;
  return (
    <ReportSection
      id="structure"
      eyebrow="Act structure"
      title="Where it holds and where it slips"
      lede={
        sc.acts[0]?.source === 'llm'
          ? 'Acts from the story synthesis; each block is its share of the story, with its mean engagement.'
          : 'No story synthesis for this film: the acts are the four quarters of the story.'
      }
    >
      <div
        className="flex h-7 w-full gap-0.5 overflow-hidden"
        role="list"
        aria-label="Acts in proportion to their length"
      >
        {sc.acts.map((ac, i) => {
          const w = ((ac.end_s - ac.start_s) / span) * 100;
          return (
            <Link
              role="listitem"
              key={ac.id + i}
              to="/movies/$movieId/screening"
              params={{ movieId: String(id) }}
              search={{ t: Math.round(ac.start_s) }}
              style={{ width: `${w}%` }}
              className={cn(
                'flex min-w-0 items-center rounded px-2 text-2xs font-medium text-ink transition-colors hover:bg-surface-3',
                i % 2 ? 'bg-surface-2' : 'bg-surface-3/70',
              )}
            >
              <span className="truncate">
                {ac.label}
                <span className="sr-only">
                  , from {formatTimecode(ac.start_s)}, mean engagement
                </span>
                {ac.engagement_mean != null && (
                  <span className="tabular ml-1 font-mono text-ink-muted">
                    {ac.engagement_mean.toFixed(0)}
                  </span>
                )}
              </span>
            </Link>
          );
        })}
      </div>
      {sc.acts.some((ac) => ac.summary) && (
        <ol className="mt-4 grid gap-4 text-sm md:grid-cols-2 xl:grid-cols-4">
          {sc.acts.map((ac) => (
            <li key={ac.id} className="space-y-1">
              <p className="font-medium text-ink">
                {ac.label}{' '}
                <span className="tabular font-mono text-xs text-ink-subtle">
                  {formatTimecode(ac.start_s)}–{formatTimecode(ac.end_s)}
                </span>
              </p>
              <p className="text-xs leading-relaxed text-ink-muted">{ac.summary}</p>
            </li>
          ))}
        </ol>
      )}
      <div className="mt-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <MetricTile movieId={id} title="First-act grip" metric={m.first_act_grip} unit="/ 100" />
        <MetricTile movieId={id} title="Sagging middle" metric={m.sagging_middle} unit="min" />
        <MetricTile
          movieId={id}
          title="Second-half drop"
          metric={m.second_half_drop}
          value={m.second_half_drop.value == null ? '—' : signed(m.second_half_drop.value)}
          unit="pts"
        />
        {m.first_half && (
          <MetricTile movieId={id} title="First half" metric={m.first_half} unit="/ 100" />
        )}
        {m.second_half && (
          <MetricTile movieId={id} title="Second half" metric={m.second_half} unit="/ 100" />
        )}
        {m.pacing && <MetricTile movieId={id} title="Pacing" metric={m.pacing} unit="/ 100" />}
        <MetricTile movieId={id} title="Interval hook" metric={m.interval_hook} unit="/ 100" />
        <MetricTile movieId={id} title="Climax payoff" metric={m.climax_payoff} unit="/ 100" />
        <MetricTile movieId={id} title="Emotional variety" metric={m.variety} unit="/ 100">
          <FamilyMix families={m.variety.inputs.families as Record<string, number> | undefined} />
        </MetricTile>
      </div>
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
const ELEMENTS = [
  ['judged_action', 'Action'],
  ['judged_comedy', 'Comedy'],
  ['judged_villain', 'Villain'],
  ['judged_visuals', 'Visuals'],
] as const;

function Elements({ id, sc }: { id: number; sc: Scorecard }) {
  const rows = ELEMENTS.flatMap(([key, title]) => {
    const metric = sc.metrics[key];
    return metric ? [{ key, title, metric }] : [];
  });
  if (!rows.length) return null;
  return (
    <ReportSection
      id="elements"
      eyebrow="Action, comedy, villain, visuals"
      title="The elements"
      lede="Judged on the whole film; 50 is an ordinary release. Shown beside the rating, not part of it. A film with too little of one is not scored on it."
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {rows.map((r) => (
          <MetricTile key={r.key} movieId={id} title={r.title} metric={r.metric} unit="/ 100" />
        ))}
      </div>
    </ReportSection>
  );
}

const signed = (v: number) => (v > 0 ? `−${v.toFixed(1)}` : `+${Math.abs(v).toFixed(1)}`);

function FamilyMix({ families }: { families: Record<string, number> | undefined }) {
  if (!families) return null;
  const rows = Object.entries(families)
    .filter(([k]) => k in EMOTION_BY_ID)
    .sort((x, y) => y[1] - x[1])
    .slice(0, 4);
  return (
    <ul className="flex flex-wrap gap-1.5">
      {rows.map(([k, v]) => (
        <li key={k}>
          <EmotionChip
            family={k as keyof typeof EMOTION_BY_ID}
            intensity={Math.round(v * 100)}
            size="sm"
          />
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------------------------
function Notes({ id, sc }: { id: number; sc: Scorecard }) {
  return (
    <ReportSection
      id="notes"
      eyebrow="Screening notes"
      title="What worked, what didn’t"
      lede="The story critic’s points (LLM synthesis, with the scenes it cites) and the virtual audience’s findings (with the numbers they rest on)."
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <FindingList
          id={id}
          title="What worked"
          icon={<ThumbsUp className="size-4 text-ok" aria-hidden />}
          items={sc.what_worked}
        />
        <FindingList
          id={id}
          title="What didn’t"
          icon={<ThumbsDown className="size-4 text-bad" aria-hidden />}
          items={sc.what_didnt}
        />
      </div>
    </ReportSection>
  );
}

function FindingList({
  id,
  title,
  icon,
  items,
}: {
  id: number;
  title: string;
  icon: React.ReactNode;
  items: Finding[];
}) {
  return (
    <section aria-label={title} className="rounded-2xl border border-border bg-surface-1 p-5">
      <h3 className="mb-3 flex items-center gap-2 font-medium text-ink">
        {icon} {title}
      </h3>
      {items.length === 0 ? (
        <p className="text-sm text-ink-muted">Nothing stands out.</p>
      ) : (
        <ul className="space-y-4">
          {items.map((f, i) => (
            <li key={i} className="space-y-1.5 break-inside-avoid">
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
function Segments({ id, segments }: { id: number; segments: SegmentCard[] }) {
  return (
    <ReportSection
      id="segments"
      eyebrow="Key segments"
      title="The set pieces, against their rubrics"
      lede="Each key segment is scored on its scene type’s rubric (taxonomy/rubrics): what a hero intro, an interval block or a climax needs, criterion by criterion."
    >
      {segments.length === 0 ? (
        <p className="text-sm text-ink-muted">
          No key segments: they come from the story stages (roles) or confidently typed scenes.
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {segments.map((s, i) => (
            <li key={`${s.kind}-${i}`}>
              <SegmentCardView id={id} s={s} />
            </li>
          ))}
        </ul>
      )}
    </ReportSection>
  );
}

function SegmentCardView({ id, s }: { id: number; s: SegmentCard }) {
  const r = s.rubric;
  // one scene: MomentLink shows it; a span: name the range in the label instead
  const [s0, s1] = s.scenes;
  const span = s0 != null && s1 != null && s1 !== s0 ? `${sceneNo(s0)}–${sceneNo(s1)}` : null;
  return (
    <article
      className="flex h-full flex-col gap-3 rounded-2xl border border-border bg-surface-1 p-4 break-inside-avoid"
      aria-label={`${s.label} segment`}
    >
      <div className="flex items-start gap-3">
        <ScoreRing value={r?.value ?? null} size={52} label={`${s.label} rubric score`} />
        <div className="min-w-0 flex-1">
          <h3 className="font-medium text-ink">{s.label}</h3>
          <p className="text-xs text-ink-subtle">
            <MomentLink
              movieId={id}
              m={{
                t: s.start_s,
                scene: span ? null : s0,
                label: `${formatSpan(s.end_s - s.start_s)}${span ? ` · ${span}` : ''}`,
              }}
              compact={false}
              className="mt-1"
            />
          </p>
        </div>
        {s.audience_family && <EmotionChip family={s.audience_family} size="sm" hideValue />}
      </div>
      {s.why && <p className="text-xs leading-relaxed text-ink-muted">{s.why}</p>}
      {r ? (
        <div className="space-y-1.5 text-xs">
          {r.strengths.length > 0 && (
            <p>
              <span className="text-ok">Strong:</span>{' '}
              <span className="text-ink-muted">{r.strengths.join(', ')}</span>
            </p>
          )}
          {r.weaknesses.length > 0 && (
            <p>
              <span className="text-bad">Weak:</span>{' '}
              <span className="text-ink-muted">{r.weaknesses.join(', ')}</span>
            </p>
          )}
          {r.criteria.length > 0 && (
            <details className="text-ink-subtle print:hidden">
              <summary className="cursor-pointer select-none hover:text-ink">
                {r.criteria.length} criteria
              </summary>
              <ul className="mt-1.5 space-y-1">
                {r.criteria.map((c) => (
                  <li key={c.label} className="flex items-center gap-2">
                    <span className="w-36 truncate text-ink-muted">{c.label}</span>
                    <Meter value={c.score} size="sm" label={c.label} className="flex-1" />
                    <span className="tabular w-8 text-right font-mono text-ink">
                      {c.score.toFixed(0)}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ) : (
        <p className="text-xs text-ink-subtle">No rubric for this segment yet.</p>
      )}
      <p className="mt-auto border-t border-border pt-2 text-xs text-ink-muted">
        Engagement mean{' '}
        <span className="tabular font-mono text-ink">{s.engagement.mean?.toFixed(0) ?? '—'}</span>
        {s.engagement.peak && (
          <>
            {' '}
            · peak{' '}
            <Link
              to="/movies/$movieId/screening"
              params={{ movieId: String(id) }}
              search={{ t: Math.round(s.engagement.peak.t) }}
              className="tabular font-mono text-ink underline-offset-2 hover:underline"
            >
              {s.engagement.peak.value.toFixed(0)} at {formatTimecode(s.engagement.peak.t)}
            </Link>
          </>
        )}
      </p>
    </article>
  );
}

// ---------------------------------------------------------------------------------------------
function Songs({ id, sc }: { id: number; sc: Scorecard }) {
  const s = sc.metrics.songs;
  const [a, b] = sc.arc.story_span;
  const span = Math.max(1, b - a);
  return (
    <ReportSection
      id="songs"
      eyebrow="Songs"
      title={
        s.count ? `${s.count} song${s.count === 1 ? '' : 's'}, ${s.minutes} minutes` : 'No songs'
      }
      lede={s.rationale}
      actions={
        s.count > 0 && (
          <Button asChild variant="ghost" size="sm" className="print:hidden">
            <Link to="/movies/$movieId/songs" params={{ movieId: String(id) }}>
              <Music /> Songs page
            </Link>
          </Button>
        )
      }
    >
      {s.count > 0 && (
        <div className="space-y-4 rounded-2xl border border-border bg-surface-1 p-5">
          <div
            className="relative h-2 w-full rounded-full bg-surface-3"
            role="img"
            aria-label={`Song placement: ${s.map.map((x) => `song ${x.idx + 1} at ${formatTimecode(x.start_s)}`).join(', ')}`}
          >
            {sc.acts.slice(1).map((ac) => (
              <span
                key={ac.id}
                className="absolute -top-1 h-4 w-px bg-border-strong"
                style={{ left: `${((ac.start_s - a) / span) * 100}%` }}
                aria-hidden
              />
            ))}
            {s.map.map((x) => (
              <span
                key={x.idx}
                className={cn(
                  'absolute top-0 h-2 rounded-full',
                  x.is_speed_breaker ? 'bg-warn' : 'bg-accent',
                )}
                style={{
                  left: `${((x.start_s - a) / span) * 100}%`,
                  width: `max(4px, ${((x.end_s - x.start_s) / span) * 100}%)`,
                }}
                aria-hidden
              />
            ))}
          </div>
          <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {s.map.map((x) => (
              <li key={x.idx} className="flex items-start gap-3">
                <ScoreRing value={x.overall} size={44} label={`Song ${x.idx + 1} overall score`} />
                <div className="min-w-0 space-y-1 text-xs">
                  <p className="text-sm font-medium text-ink">
                    Song {x.idx + 1}
                    {x.title && <span className="font-normal text-ink-muted"> “{x.title}”</span>}
                  </p>
                  <p className="text-ink-muted">
                    {x.band} · {x.presentation ?? 'song'} · {formatSpan(x.end_s - x.start_s)}
                    {x.virality != null && (
                      <>
                        {' '}
                        · virality{' '}
                        <span className="tabular font-mono">{x.virality.toFixed(0)}</span>
                      </>
                    )}
                  </p>
                  {x.is_speed_breaker && (
                    <Badge size="sm" tone="warn">
                      <AlertTriangle aria-hidden /> Speed-breaker {x.speed_breaker?.toFixed(2)}
                    </Badge>
                  )}
                  <MomentLink
                    movieId={id}
                    m={{ t: x.start_s, scene: x.scene, label: 'play the song' }}
                  />
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
function TrackLine({ p }: { p: PersonCard }) {
  const tr = p.track_record;
  if (!tr) return <p className="text-2xs text-ink-subtle">No track record on file</p>;
  return (
    <p className="text-2xs text-ink-muted">
      <span className="tabular font-mono text-ink">{tr.films}</span> prior films
      {tr.lead_films != null && tr.lead_films > 0 && <> ({tr.lead_films} as lead)</>}
      {tr.mean_rating != null && (
        <>
          {' '}
          · avg <span className="tabular font-mono text-ink">{tr.mean_rating.toFixed(1)}</span>/10
        </>
      )}
      {tr.hit_rate != null && (
        <>
          {' '}
          · <span className="tabular font-mono text-ink">
            {Math.round(tr.hit_rate * 100)}%
          </span>{' '}
          hits
        </>
      )}
      {tr.recent?.length ? (
        <span className="block truncate text-ink-subtle">
          Recent: {tr.recent.map((r) => r.title).join(', ')}
        </span>
      ) : null}
    </p>
  );
}

function People({ id, d, sc }: { id: number; d: ReportResponse; sc: Scorecard }) {
  const m = sc.metrics;
  return (
    <ReportSection
      id="people"
      eyebrow="Cast & crew strength"
      title="Who carries it"
      lede="Story roles from the roles stage, screen time from the face tracks, and each person’s record before this film (AuraPredictor’s tables)."
      actions={
        <Button asChild variant="ghost" size="sm" className="print:hidden">
          <Link to="/movies/$movieId/cast" params={{ movieId: String(id) }}>
            Cast & Crew page
          </Link>
        </Button>
      }
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricTile movieId={id} title="Lead screen time" metric={m.lead_screen_share} unit="%" />
        <MetricTile
          movieId={id}
          title="Hero–villain balance"
          metric={m.hero_villain_balance}
          value={
            m.hero_villain_balance?.value != null
              ? `${m.hero_villain_balance.value.toFixed(2)}×`
              : undefined
          }
          unit=""
        />
        <MetricTile movieId={id} title="Whistle moments" metric={m.whistle_moments} unit="" />
        <MetricTile movieId={id} title="Elevation scenes" metric={m.elevation_moments} unit="" />
      </div>
      {d.cast.length > 0 && (
        <ul className="mt-6 grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Lead cast">
          {d.cast.map((c) => (
            <li
              key={c.character_id}
              className="flex gap-3 rounded-2xl border border-border bg-surface-1 p-3 break-inside-avoid"
            >
              <Avatar
                name={c.actor?.name ?? c.character ?? '?'}
                src={c.actor?.photo_url ?? null}
                size={48}
                leadRank={c.lead_rank}
              />
              <div className="min-w-0 space-y-0.5">
                <p className="truncate text-sm font-medium text-ink">
                  {c.actor?.name ?? 'Unknown actor'}
                </p>
                <p className="truncate text-xs text-ink-muted">
                  as {c.character ?? '—'}
                  {c.role && (
                    <Badge
                      size="sm"
                      tone={c.role === 'villain' ? 'bad' : c.role === 'hero' ? 'accent' : 'neutral'}
                      className="ml-1.5"
                    >
                      {c.role === 'hero' && <Crown aria-hidden />}
                      {ROLE_LABEL[c.role] ?? c.role}
                    </Badge>
                  )}
                </p>
                <p className="text-2xs text-ink-subtle">
                  <span className="tabular font-mono text-ink-muted">
                    {(c.screen_share * 100).toFixed(0)}%
                  </span>{' '}
                  on screen
                  {c.dialogue_s != null && <> · {formatSpan(c.dialogue_s)} talking</>}
                  {c.first_appearance_s != null && (
                    <>
                      {' '}
                      · first{' '}
                      <Link
                        to="/movies/$movieId/screening"
                        params={{ movieId: String(id) }}
                        search={{ t: Math.round(c.first_appearance_s) }}
                        className="tabular font-mono underline-offset-2 hover:underline"
                      >
                        {formatTimecode(c.first_appearance_s)}
                      </Link>
                    </>
                  )}
                </p>
                {c.actor && <TrackLine p={c.actor} />}
              </div>
            </li>
          ))}
        </ul>
      )}
      {d.crew.length > 0 && (
        <ul className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="Key crew">
          {d.crew.map((p) => (
            <li
              key={p.credit_id}
              className="flex gap-3 rounded-2xl border border-border bg-surface-1 p-3 break-inside-avoid"
            >
              <Avatar name={p.name ?? '?'} src={p.photo_url} size={40} />
              <div className="min-w-0 space-y-0.5">
                <p className="truncate text-sm font-medium text-ink">{p.name}</p>
                <p className="text-xs text-ink-muted">{ROLE_LABEL[p.role] ?? p.role}</p>
                <TrackLine p={p} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
function CraftRisk({ id, sc }: { id: number; sc: Scorecard }) {
  const craft = sc.metrics.craft;
  const cert = sc.metrics.certification;
  return (
    <ReportSection id="craft" eyebrow="Craft & risk" title="How it’s made, and who can see it">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section
          aria-label="Craft averages"
          className="space-y-3 rounded-2xl border border-border bg-surface-1 p-5"
        >
          <div className="flex items-baseline justify-between">
            <h3 className="font-medium text-ink">Craft averages</h3>
            <p className="text-sm text-ink-muted">
              overall{' '}
              <span className="tabular font-mono text-ink">{craft.overall?.toFixed(0) ?? '—'}</span>
            </p>
          </div>
          <ul className="space-y-3">
            {Object.entries(craft.parts).map(([k, m]) => (
              <li key={k} className="space-y-1">
                <Meter
                  value={m.value ?? 0}
                  showLabel
                  label={CRAFT_LABEL[k] ?? k}
                  format={(v) => v.toFixed(0)}
                />
                <Moments movieId={id} moments={m.moments} max={2} />
              </li>
            ))}
          </ul>
          <p className="text-2xs text-ink-subtle">
            {craft.rationale}; each scene weighted by its length.
          </p>
        </section>
        <section
          aria-label="Certification risk"
          className="space-y-3 rounded-2xl border border-border bg-surface-1 p-5"
        >
          <div className="flex items-baseline justify-between gap-3">
            <h3 className="font-medium text-ink">Certification risk</h3>
            <Badge tone="outline">Indicative {cert.band}</Badge>
          </div>
          <p className="text-xs text-ink-muted">{cert.rationale}</p>
          <ul className="space-y-3">
            {Object.entries(cert.dimensions).map(([k, dim]) => (
              <li key={k} className="space-y-1">
                <Meter
                  value={dim.value}
                  showLabel
                  label={k.charAt(0).toUpperCase() + k.slice(1)}
                  format={(v) => v.toFixed(0)}
                />
                <p className="text-2xs text-ink-subtle">{dim.rationale}</p>
                <Moments movieId={id} moments={dim.moments} max={3} />
              </li>
            ))}
          </ul>
        </section>
      </div>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <MetricTile
          movieId={id}
          title="Memorable moments"
          metric={sc.metrics.repeat_value}
          unit="/ 100"
        />
        <MetricTile
          movieId={id}
          title="Dialogue density"
          metric={sc.metrics.stats.dialogue_density}
        >
          {Object.keys(sc.metrics.stats.languages).length > 0 && (
            <p className="text-2xs text-ink-subtle">
              Languages:{' '}
              {Object.entries(sc.metrics.stats.languages)
                .map(([l, v]) => `${languageName(l)} ${Math.round(v * 100)}%`)
                .join(', ')}
            </p>
          )}
        </MetricTile>
      </div>
    </ReportSection>
  );
}

// ---------------------------------------------------------------------------------------------
// AuraPredictor's revenue carries no currency, so show a plain compact number
const money = (v: number | null | undefined) =>
  v == null
    ? null
    : new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(v);

function Comparables({ d }: { d: ReportResponse }) {
  const c = d.comparables;
  return (
    <ReportSection
      id="comparables"
      eyebrow="Comparable films"
      title="Nearest neighbours"
      lede={
        c.ready
          ? `${c.basis}. Box office from the benchmark library or AuraPredictor (read-only).`
          : undefined
      }
    >
      {!c.ready ? (
        <p className="text-sm text-ink-muted">
          Comparables appear once {c.needed} or more films have a scorecard ({c.scored_movies} so
          far).
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {c.items.map((x) => (
            <li key={x.movie_id}>
              <Link
                to="/movies/$movieId/report"
                params={{ movieId: String(x.movie_id) }}
                className="flex gap-4 rounded-2xl border border-border bg-surface-1 p-4 transition-colors hover:border-border-strong break-inside-avoid"
              >
                {x.poster_url ? (
                  <img
                    src={x.poster_url}
                    alt=""
                    className="h-24 w-16 shrink-0 rounded-lg object-cover ring-1 ring-border"
                  />
                ) : (
                  <div className="grid h-24 w-16 shrink-0 place-items-center rounded-lg bg-surface-2">
                    <Film className="size-5 text-ink-subtle" aria-hidden />
                  </div>
                )}
                <div className="min-w-0 space-y-1">
                  <p className="font-medium text-ink">
                    {x.title}
                    {x.year && <span className="font-normal text-ink-subtle"> ({x.year})</span>}
                  </p>
                  <p className="text-xs text-ink-muted">
                    <span className="tabular font-mono text-ink">
                      {Math.round(x.similarity * 100)}%
                    </span>{' '}
                    similar · closest on {x.closest_on.join(', ')}
                  </p>
                  <p className="text-xs text-ink-muted">
                    Rated{' '}
                    <span className="tabular font-mono text-ink">
                      {x.rating?.toFixed(1) ?? '—'}
                    </span>
                    {x.verdict && <> ({x.verdict})</>}
                    {x.arc_shape && <> · {x.arc_shape}</>}
                  </p>
                  {x.outcome?.label && (
                    <p className="flex flex-wrap items-center gap-1.5 text-xs">
                      <Badge
                        size="sm"
                        tone={
                          x.outcome.label === 'hit'
                            ? 'ok'
                            : x.outcome.label === 'flop'
                              ? 'bad'
                              : 'neutral'
                        }
                      >
                        {x.outcome.label}
                      </Badge>
                      {money(x.outcome.revenue) && (
                        <span className="text-ink-muted">{money(x.outcome.revenue)} gross</span>
                      )}
                      {x.outcome.revenue_budget_ratio != null && (
                        <span className="text-ink-subtle">
                          · {x.outcome.revenue_budget_ratio.toFixed(2)}× budget
                        </span>
                      )}
                    </p>
                  )}
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </ReportSection>
  );
}
