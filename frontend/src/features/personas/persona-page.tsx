import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import { ArrowLeft, CircleOff, RefreshCw } from 'lucide-react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, EmptyState, Select, Skeleton, toast } from '@/components/ui';
import {
  ApiError,
  usePersona,
  usePersonaVersions,
  useRebuildPersona,
  type PersonaTraits,
} from '@/lib/api';

import { fmt } from './format';
import { FreshnessSection, ImageBreakSection } from './freshness-sections';
import { FanbaseSection, ReceptionSection } from './reception-sections';
import { SEGMENT_IDS, type PersonaSearch, type SegmentId } from './search';
import { AlertList, TrackRecordSection } from './track-record';
import {
  BaseSection,
  ChangesSection,
  CoverageSection,
  CrossLanguageSection,
  EmotionsSection,
  FlagsSection,
  FormatSection,
  GenresSection,
  LikesSection,
  PeopleSection,
  ProfileSection,
  RatingVsHitSection,
  SegmentSection,
  SplitsSection,
  ThemesSection,
} from './persona-sections';

/* One persona (P23): the profile, what it rewards and punishes in ratings and at the box office,
 * people tables, genres and their trend, format, release clashes, cross-language taste, themes,
 * emotions and aspects, fan-war and bombing flags with evidence, coverage, and what changed since
 * the previous version. The sub-audience switch narrows the post-side traits to one segment and
 * the "where they split" panel compares segments. */

const route = getRouteApi('/personas/$personaId');

const SEGMENT_LABEL: Record<SegmentId, string> = {
  all: 'All',
  mass: 'Mass',
  young_urban: 'Young urban',
  family: 'Family',
  diaspora: 'Diaspora',
};

export function PersonaPage() {
  const { personaId } = route.useParams();
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/personas/$personaId' });
  const q = usePersona(personaId, search.version);
  const versions = usePersonaVersions(personaId);
  const rebuild = useRebuildPersona();
  const segment: SegmentId = search.segment ?? 'all';

  if (q.isPending) {
    return (
      <Page>
        <Skeleton className="h-24 w-full" />
        <Skeleton className="mt-6 h-96 w-full" />
      </Page>
    );
  }
  if (q.isError || !q.data) {
    const notBuilt = q.error instanceof ApiError && q.error.status === 404;
    return (
      <Page>
        <EmptyState
          className="mt-8"
          icon={<CircleOff />}
          title={notBuilt ? 'No version to show' : 'Persona unavailable'}
          description={q.error instanceof ApiError ? q.error.message : 'The API did not answer.'}
          action={
            <Button asChild variant="secondary">
              <Link to="/personas">
                <ArrowLeft aria-hidden /> All personas
              </Link>
            </Button>
          }
        />
      </Page>
    );
  }
  const { persona, version, traits } = q.data;
  const t: PersonaTraits = traits;
  const vs = versions.data?.items.filter((v) => v.status === 'ready') ?? [version];

  const setSegment = (s: SegmentId) =>
    void navigate({
      search: (prev: PersonaSearch) => ({ ...prev, segment: s === 'all' ? undefined : s }),
      replace: true,
    });

  return (
    <Page wide>
      <PageHeader
        eyebrow={
          <Link
            to="/personas"
            className="inline-flex items-center gap-1 rounded hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
          >
            <ArrowLeft className="size-3.5" aria-hidden /> Personas
          </Link>
        }
        title={`${persona.label} audience`}
        description={`Window ${t.window.start} → ${t.window.end} · ${fmt(t.coverage.rated_films)} rated films · ${fmt(t.coverage.genuine_opinion_posts)} genuine opinion posts · recency half-life ${t.recency_half_life_months} months`}
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <Select
              label="Version"
              size="sm"
              value={version.version}
              onValueChange={(v) =>
                void navigate({
                  search: (prev: PersonaSearch) => ({
                    ...prev,
                    version: v === vs[0]?.version ? undefined : v,
                  }),
                })
              }
              options={vs.map((v) => ({
                value: v.version,
                label: `${v.version}${v === vs[0] ? ' (latest)' : ''}`,
              }))}
            />
            <Button
              size="sm"
              onClick={() =>
                rebuild.mutate(
                  { id: persona.id, force: true },
                  {
                    onSuccess: (r) => toast.success(`Rebuild queued (job #${r.job_id})`),
                    onError: (e) =>
                      toast.error(e instanceof ApiError ? e.message : 'Could not queue a rebuild'),
                  },
                )
              }
              loading={rebuild.isPending}
            >
              <RefreshCw aria-hidden /> Rebuild
            </Button>
          </div>
        }
      />

      <AlertList
        label="Track record alerts"
        items={persona.alerts.map((alert) => ({ key: alert.kind, alert }))}
      />

      <div
        role="radiogroup"
        aria-label="Sub-audience"
        className="mt-6 inline-flex flex-wrap gap-1 rounded-xl bg-surface-2 p-1"
        onKeyDown={(e) => radioKeys(e, segment, setSegment)}
      >
        {SEGMENT_IDS.map((s) => {
          const n =
            s === 'all' ? t.coverage.genuine_opinion_posts : t.coverage.posts_per_segment[s];
          const on = s === segment;
          return (
            <button
              key={s}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on ? 0 : -1}
              data-segment={s}
              onClick={() => setSegment(s)}
              className={`inline-flex h-8 items-center gap-2 rounded-lg px-3 text-sm font-medium transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg ${on ? 'bg-surface-1 text-ink shadow-1' : 'text-ink-muted hover:text-ink'}`}
            >
              {SEGMENT_LABEL[s]}
              <span className="tabular text-2xs text-ink-subtle">{fmt(n ?? 0)}</span>
            </button>
          );
        })}
      </div>
      {version.taxonomy_version && (
        <Badge tone="outline" size="sm" className="ml-3 align-middle">
          personas.yaml {version.taxonomy_version}
        </Badge>
      )}

      <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-6">
          {segment === 'all' ? (
            <>
              <ProfileSection t={t} />
              <LikesSection t={t} />
              <ReceptionSection t={t} />
              <RatingVsHitSection t={t} />
              <FormatSection t={t} />
              <CrossLanguageSection t={t} />
              <ThemesSection t={t} />
              <EmotionsSection t={t} />
            </>
          ) : (
            <SegmentSection t={t} segment={segment} />
          )}
        </div>
        <aside className="flex min-w-0 flex-col gap-6" aria-label="Persona summary">
          <BaseSection t={t} />
          <ChangesSection version={version} />
          <SplitsSection t={t} />
          <FlagsSection t={t} />
          <CoverageSection t={t} />
        </aside>
      </div>
      {segment === 'all' && (
        <div className="mt-6 flex flex-col gap-6">
          <TrackRecordSection personaId={persona.id} />
          <FreshnessSection t={t} />
          <PeopleSection t={t} />
          <FanbaseSection t={t} />
          <ImageBreakSection t={t} />
          <GenresSection t={t} />
        </div>
      )}
    </Page>
  );
}

function radioKeys(e: React.KeyboardEvent, cur: SegmentId, set: (s: SegmentId) => void) {
  const i = SEGMENT_IDS.indexOf(cur);
  const n = SEGMENT_IDS.length;
  const to =
    e.key === 'ArrowRight' || e.key === 'ArrowDown'
      ? (i + 1) % n
      : e.key === 'ArrowLeft' || e.key === 'ArrowUp'
        ? (i - 1 + n) % n
        : e.key === 'Home'
          ? 0
          : e.key === 'End'
            ? n - 1
            : null;
  if (to == null) return;
  e.preventDefault();
  const next = SEGMENT_IDS[to] ?? 'all';
  set(next);
  const group = e.currentTarget as HTMLElement;
  requestAnimationFrame(() =>
    group.querySelector<HTMLElement>(`[data-segment="${next}"]`)?.focus(),
  );
}
