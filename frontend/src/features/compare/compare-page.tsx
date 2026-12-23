import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import { ArrowDown, ArrowUp, GitCompareArrows, Minus, X } from 'lucide-react';
import { useMemo, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Card,
  CardBody,
  EmptyState,
  Input,
  Skeleton,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui';
import { seriesDash, seriesVar } from '@/design/series';
import {
  useCompare,
  useMovies,
  type CompareMovie,
  type CompareResponse,
  type CompareRow,
  type FeatureGroupId,
} from '@/lib/api';
import { cn } from '@/lib/cn';

import { formatFeature } from '@/features/predictor/format';

import { OverlayChart } from './overlay-chart';
import { PersonaCompare } from './persona-compare';
import { MAX_COMPARE, parseIds, type CompareSearch } from './search';

/* /compare?ids=… (P19, PLAN.md §9): 2–4 analysed films side by side. Overlaid emotional arcs
 * (audience fortune) and engagement curves on a common story axis, scorecard deltas against the
 * first film, song scores, and a feature diff table ranked by how far apart the films are.
 * Each film keeps one categorical slot (color + dash) everywhere on the page. */

const route = getRouteApi('/compare');

export function ComparePage() {
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/compare' });
  const ids = useMemo(() => parseIds(search.ids), [search.ids]);
  const setIds = (next: number[]) =>
    void navigate({
      search: ({ persona }: CompareSearch) => ({
        ...(next.length ? { ids: next.join(',') } : {}),
        ...(persona ? { persona } : {}),
      }),
      replace: true,
    });
  const setPersona = (persona: string | undefined) =>
    void navigate({
      search: ({ ids }: CompareSearch) => ({
        ...(ids ? { ids } : {}),
        ...(persona ? { persona } : {}),
      }),
      replace: true,
    });
  const cmp = useCompare(ids);
  return (
    <Page wide>
      <PageHeader
        eyebrow="Compare"
        title="Compare movies"
        description="Overlay the emotional arcs and engagement curves of two to four analysed films, with scorecard, song and feature differences. The first film is the baseline for deltas."
      />
      <Picker ids={ids} onChange={setIds} />
      {ids.length < 2 ? (
        <EmptyState
          className="mt-10"
          icon={<GitCompareArrows className="size-6" aria-hidden />}
          title="Pick two to four films"
          description="Choose analysed films above. The first one you pick is the baseline."
        />
      ) : cmp.isError ? (
        <EmptyState
          className="mt-10"
          title="Could not compare these films"
          description={cmp.error.message}
        />
      ) : !cmp.data ? (
        <div className="mt-8 space-y-4">
          <Skeleton className="h-72" />
          <Skeleton className="h-48" />
        </div>
      ) : (
        <>
          <PersonaCompare
            movies={cmp.data.movies}
            persona={search.persona}
            onPersona={setPersona}
          />
          <Results data={cmp.data} />
        </>
      )}
    </Page>
  );
}

function Picker({ ids, onChange }: { ids: number[]; onChange: (ids: number[]) => void }) {
  const movies = useMovies({ status: 'analyzed', sort: 'title', order: 'asc' });
  const [q, setQ] = useState('');
  const items = movies.data?.items ?? [];
  const byId = new Map(items.map((m) => [m.id, m]));
  const needle = q.trim().toLowerCase();
  const options = items.filter(
    (m) => !ids.includes(m.id) && (!needle || m.title.toLowerCase().includes(needle)),
  );
  const full = ids.length >= MAX_COMPARE;
  return (
    <section aria-label="Films to compare" className="mt-6">
      <ul aria-label="Selected films" className="flex flex-wrap gap-2">
        {ids.map((id, slot) => (
          <li
            key={id}
            className="flex items-center gap-2 rounded-full bg-surface-2 py-1 pl-3 pr-1 text-sm text-ink"
          >
            <svg width="22" height="8" aria-hidden>
              <line
                x1="0"
                x2="22"
                y1="4"
                y2="4"
                stroke={seriesVar(slot)}
                strokeWidth="3"
                strokeDasharray={seriesDash(slot)}
              />
            </svg>
            {byId.get(id)?.title ?? `Movie ${id}`}
            {slot === 0 && (
              <Badge size="sm" tone="outline">
                baseline
              </Badge>
            )}
            <button
              type="button"
              aria-label={`Remove ${byId.get(id)?.title ?? `movie ${id}`}`}
              onClick={() => onChange(ids.filter((x) => x !== id))}
              className="grid size-6 place-items-center rounded-full text-ink-muted hover:bg-surface-3 hover:text-ink"
            >
              <X className="size-3.5" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <div className="w-64">
          <Input
            aria-label="Filter films"
            placeholder="Filter analysed films"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        {full && (
          <p className="text-sm text-ink-muted">
            Up to {MAX_COMPARE} films: remove one to add another.
          </p>
        )}
      </div>
      <ul aria-label="Analysed films" className="mt-3 flex flex-wrap gap-2">
        {options.slice(0, 24).map((m) => (
          <li key={m.id}>
            <button
              type="button"
              disabled={full}
              onClick={() => onChange([...ids, m.id])}
              className="rounded-full border border-border-strong px-3 py-1 text-sm text-ink hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-50"
            >
              + {m.title}
              {m.year ? <span className="text-ink-subtle"> ({m.year})</span> : null}
            </button>
          </li>
        ))}
        {movies.data && options.length === 0 && (
          <li className="text-sm text-ink-muted">No other analysed films.</li>
        )}
      </ul>
    </section>
  );
}

function Results({ data }: { data: CompareResponse }) {
  const [measure, setMeasure] = useState<'fortune' | 'engagement'>('fortune');
  const label = (m: CompareMovie) => m.title;
  const series = data.movies.map((m, slot) => ({
    id: m.id,
    slot,
    label: label(m),
    values: data.arcs.series.find((s) => s.movie_id === m.id)?.[measure] ?? null,
  }));
  const fortuneAbs = Math.max(
    1,
    ...data.arcs.series.flatMap((s) => (s.fortune ?? []).map((v) => Math.abs(v ?? 0))),
  );
  const notReady = data.movies.filter((m) => !m.ready);
  return (
    <>
      {notReady.length > 0 && (
        <p role="status" className="mt-6 text-sm text-ink-muted">
          {notReady.map((m) => m.title).join(', ')} {notReady.length > 1 ? 'have' : 'has'} no
          scorecard yet: run the analysis to see {notReady.length > 1 ? 'their' : 'its'} arc and
          scores.
        </p>
      )}
      <Card className="mt-6">
        <CardBody>
          <Tabs value={measure} onValueChange={(v) => setMeasure(v as typeof measure)}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="font-display text-xl font-semibold text-ink">
                {measure === 'fortune' ? 'Emotional arcs' : 'Engagement curves'}
              </h2>
              <TabsList aria-label="Measure">
                <TabsTrigger value="fortune">Emotional arc</TabsTrigger>
                <TabsTrigger value="engagement">Engagement</TabsTrigger>
              </TabsList>
            </div>
            <TabsContent value={measure} className="mt-0">
              <p className="mt-1 text-sm text-ink-muted">
                {measure === 'fortune'
                  ? "The audience's fortune (induced valence, z-scored within each film): rises are good news for the audience, falls are bad news."
                  : 'Smoothed virtual-audience engagement, 0–100.'}{' '}
                The x axis is the share of each film's story, so films of different length line up.
              </p>
              {measure === 'fortune' ? (
                <OverlayChart
                  title="Emotional arcs"
                  x={data.arcs.x}
                  series={series}
                  domain={[-Math.ceil(fortuneAbs), Math.ceil(fortuneAbs)]}
                  reference={0}
                  format={(v) => v.toFixed(1)}
                />
              ) : (
                <OverlayChart
                  title="Engagement curves"
                  x={data.arcs.x}
                  series={series}
                  domain={[0, 100]}
                  format={(v) => String(Math.round(v))}
                />
              )}
            </TabsContent>
          </Tabs>
        </CardBody>
      </Card>
      <Scorecard data={data} />
      <Songs data={data} />
      <FeatureDiff data={data} />
    </>
  );
}

function DeltaCell({
  d,
  better,
  unit,
}: {
  d: number | null;
  better?: 'up' | 'down' | undefined;
  unit: string;
}) {
  if (d == null) return null;
  if (Math.abs(d) < 1e-9)
    return (
      <span className="ml-2 inline-flex items-center gap-0.5 text-xs text-ink-subtle">
        <Minus className="size-3" aria-hidden />
        same
      </span>
    );
  const good = better ? (better === 'up' ? d > 0 : d < 0) : null;
  const Icon = d > 0 ? ArrowUp : ArrowDown;
  const text = `${d > 0 ? '+' : ''}${formatFeature(d)}`;
  return (
    <span
      className={cn(
        'ml-2 inline-flex items-center gap-0.5 text-xs',
        good == null ? 'text-ink-muted' : good ? 'text-ok' : 'text-bad',
      )}
    >
      <Icon className="size-3" aria-hidden />
      {text}
      {good != null && (
        <span className="sr-only">
          {' '}
          {unit}, {good ? 'better' : 'worse'} than the baseline
        </span>
      )}
      {good != null && <span aria-hidden> {good ? 'better' : 'worse'}</span>}
    </span>
  );
}

function FilmHeaders({ movies }: { movies: CompareMovie[] }) {
  return (
    <>
      {movies.map((m, slot) => (
        <th key={m.id} scope="col" className="px-4 py-2 text-right font-medium">
          <span className="inline-flex items-center gap-2">
            <span
              className="inline-block h-0.5 w-4"
              style={{ background: seriesVar(slot) }}
              aria-hidden
            />
            <Link
              to="/movies/$movieId/report"
              params={{ movieId: String(m.id) }}
              className="hover:underline"
            >
              {m.title}
            </Link>
          </span>
        </th>
      ))}
    </>
  );
}

function Scorecard({ data }: { data: CompareResponse }) {
  return (
    <section aria-labelledby="cmp-scorecard" className="mt-10">
      <h2 id="cmp-scorecard" className="font-display text-xl font-semibold text-ink">
        Scorecard
      </h2>
      <p className="mt-1 text-sm text-ink-muted">Deltas are against {data.movies[0]?.title}.</p>
      <div className="mt-4 overflow-x-auto rounded-xl border border-border">
        <table className="w-full text-sm">
          <caption className="sr-only">Scorecard per film with deltas against the baseline</caption>
          <thead className="bg-surface-2 text-xs uppercase tracking-wide text-ink-subtle">
            <tr>
              <th scope="col" className="px-4 py-2 text-left font-medium">
                Metric
              </th>
              <FilmHeaders movies={data.movies} />
            </tr>
          </thead>
          <tbody>
            {data.scorecard.map((r) => (
              <tr key={r.key} className="border-t border-border">
                <th scope="row" className="px-4 py-2 text-left font-normal text-ink">
                  {r.label}
                  {r.unit && <span className="ml-1 text-xs text-ink-subtle">{r.unit}</span>}
                </th>
                {r.values.map((v, i) => (
                  <td key={i} className="px-4 py-2 text-right tabular-nums text-ink">
                    {formatFeature(v)}
                    <DeltaCell d={r.deltas[i] ?? null} better={r.better} unit={r.unit} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Songs({ data }: { data: CompareResponse }) {
  return (
    <section aria-labelledby="cmp-songs" className="mt-10">
      <h2 id="cmp-songs" className="font-display text-xl font-semibold text-ink">
        Songs
      </h2>
      <p className="mt-1 text-sm text-ink-muted">
        Overall song score (bar, 0–100) and predicted virality per song.
      </p>
      <div
        className={cn(
          'mt-4 grid gap-4',
          data.movies.length > 2 ? 'lg:grid-cols-2 2xl:grid-cols-4' : 'md:grid-cols-2',
        )}
      >
        {data.movies.map((m, slot) => {
          const songs = data.songs.find((s) => s.movie_id === m.id)?.songs ?? [];
          return (
            <Card key={m.id}>
              <CardBody>
                <h3 className="flex items-center gap-2 text-sm font-medium text-ink">
                  <span
                    className="inline-block h-0.5 w-4"
                    style={{ background: seriesVar(slot) }}
                    aria-hidden
                  />
                  {m.title}
                  <span className="text-ink-subtle">· {songs.length} songs</span>
                </h3>
                {songs.length === 0 ? (
                  <p className="mt-3 text-sm text-ink-muted">No songs detected.</p>
                ) : (
                  <ul aria-label={`Songs in ${m.title}`} className="mt-3 space-y-3">
                    {songs.map((s) => (
                      <li key={s.idx}>
                        <div className="flex items-baseline justify-between gap-2 text-sm">
                          <span className="truncate text-ink">
                            {s.title ?? `Song ${s.idx + 1}`}
                          </span>
                          <span className="shrink-0 tabular-nums text-ink-muted">
                            {formatFeature(s.overall)}
                            <span className="text-ink-subtle">
                              {' '}
                              · viral {formatFeature(s.virality)}
                            </span>
                          </span>
                        </div>
                        <div
                          role="meter"
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={s.overall ?? 0}
                          aria-label={`${s.title ?? `Song ${s.idx + 1}`} overall score`}
                          aria-valuetext={
                            s.overall == null ? 'not scored' : `${Math.round(s.overall)} of 100`
                          }
                          className="mt-1 h-1.5 rounded-full bg-surface-3"
                        >
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.max(0, Math.min(100, s.overall ?? 0))}%`,
                              background: seriesVar(slot),
                            }}
                          />
                        </div>
                        {(s.song_type || s.presentation) && (
                          <p className="mt-0.5 text-xs text-ink-subtle">
                            {[s.song_type, s.presentation].filter(Boolean).join(' · ')}
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </CardBody>
            </Card>
          );
        })}
      </div>
    </section>
  );
}

function FeatureDiff({ data }: { data: CompareResponse }) {
  const [group, setGroup] = useState<'all' | FeatureGroupId>('all');
  const [onlyDiff, setOnlyDiff] = useState(true);
  const rows = data.features.filter(
    (r: CompareRow) => (group === 'all' || r.group === group) && (!onlyDiff || (r.spread ?? 0) > 0),
  );
  return (
    <section aria-labelledby="cmp-features" className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="cmp-features" className="font-display text-xl font-semibold text-ink">
            Feature differences
          </h2>
          <p className="mt-1 text-sm text-ink-muted">
            AuraPredictor features (schema v{data.schema_version}), largest differences first:
            spread is the gap between the films as a share of the feature's range.
          </p>
        </div>
        <label className="inline-flex items-center gap-2 text-sm text-ink-muted">
          <input
            type="checkbox"
            className="size-4 accent-[rgb(var(--accent))]"
            checked={onlyDiff}
            onChange={(e) => setOnlyDiff(e.target.checked)}
          />
          Only features that differ
        </label>
      </div>
      <Tabs value={group} onValueChange={(v) => setGroup(v as typeof group)} className="mt-4">
        <TabsList aria-label="Feature group">
          <TabsTrigger value="all">All</TabsTrigger>
          {(Object.keys(data.groups) as FeatureGroupId[]).map((g) => (
            <TabsTrigger key={g} value={g}>
              {data.groups[g]}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value={group} className="mt-0">
          <div className="mt-4 overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <caption className="sr-only">Feature differences ({rows.length})</caption>
              <thead className="bg-surface-2 text-xs uppercase tracking-wide text-ink-subtle">
                <tr>
                  <th scope="col" className="px-4 py-2 text-left font-medium">
                    Feature
                  </th>
                  <FilmHeaders movies={data.movies} />
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Spread
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={data.movies.length + 2}
                      className="px-4 py-6 text-center text-ink-muted"
                    >
                      No differences in this group.
                    </td>
                  </tr>
                )}
                {rows.map((r) => (
                  <tr key={r.key} className="border-t border-border align-top">
                    <th scope="row" className="px-4 py-2 text-left font-normal">
                      <code className="font-mono text-xs text-ink">{r.key}</code>
                      {r.avail === 'post' && (
                        <Badge size="sm" tone="outline" className="ml-2">
                          post-release
                        </Badge>
                      )}
                      <p className="text-xs text-ink-muted">{r.definition}</p>
                    </th>
                    {r.values.map((v, i) => (
                      <td key={i} className="px-4 py-2 text-right tabular-nums text-ink">
                        {formatFeature(v, r.type ? { type: r.type } : undefined)}
                        {r.deltas[i] != null && r.deltas[i] !== 0 && (
                          <span className="ml-1 text-xs text-ink-muted">
                            ({(r.deltas[i] ?? 0) > 0 ? '+' : ''}
                            {formatFeature(r.deltas[i] ?? null)})
                          </span>
                        )}
                      </td>
                    ))}
                    <td className="px-4 py-2 text-right tabular-nums text-ink-muted">
                      {r.spread == null ? '—' : `${Math.round(r.spread * 100)}%`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </TabsContent>
      </Tabs>
    </section>
  );
}
