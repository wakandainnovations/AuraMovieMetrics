import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import {
  BadgeCheck,
  MessagesSquare,
  Music,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react';
import { useMemo, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  Select,
  Skeleton,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  toast,
} from '@/components/ui';
import {
  useJobActions,
  useMovieValidation,
  useSocial,
  useValidationActions,
  useValidationOverview,
  type LinkedPost,
  type ModelVersion,
  type Reception,
  type ValidationLevel,
} from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { ValidationScatter } from './scatter';

/* The Validation page (P18, PLAN.md §7): how the virtual audience's predictions compare with the
 * real reception in AuraSocialMediaService. Per film: the match, reception per song / scene /
 * character with sample linked posts, rank correlation per level, the predicted-vs-observed
 * scatter (a point opens the Screening Room), the biggest misses. Across films: every film's
 * headline numbers and the tuner's model versions (propose, activate, roll back). */

const route = getRouteApi('/validation');

const PREDICTOR_LABEL: Record<string, string> = {
  scene_emotion: 'Scene emotion score',
  scene_memorability: 'Scene memorability',
  song_overall: 'Song score',
  song_virality: 'Song virality',
  character_performance: 'Character intensity',
  character_presence: 'Screen presence',
  segment_score: 'Segment score',
  movie_rating: 'Movie rating',
};
const LEVEL_LABEL: Record<string, string> = {
  scene: 'Scenes',
  song: 'Songs',
  character: 'Characters',
  segment: 'Segments',
  movie: 'Film',
};
const METRIC_LABEL: Record<string, string> = {
  approval: 'approval',
  buzz: 'buzz',
  readme_score: 'README score',
};
const KIND_LABEL: Record<string, string> = {
  scene_emotion: 'Scene emotion fusion',
  audience_stimulus: 'Virtual audience stimulus',
};

const fmt = (v: number | null | undefined, d = 0) => (v == null ? '—' : v.toFixed(d));
const signed = (v: number | null | undefined, d = 2) =>
  v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(d)}`;

export function ValidationPage() {
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/validation' });
  const overview = useValidationOverview();
  const films = overview.data?.films ?? [];
  const movieId = search.movie ?? films.find((f) => f.ready)?.movie_id ?? films[0]?.movie_id;

  return (
    <Page>
      <PageHeader
        eyebrow="Validation"
        title="Social validation"
        description="How the virtual audience's predictions compare with real reception in AuraSocialMediaService: rank correlation per level, the biggest misses and the posts behind them."
        actions={
          films.length > 0 && movieId != null ? (
            <Select
              label="Film"
              value={String(movieId)}
              onValueChange={(v) => void navigate({ search: { movie: Number(v) } })}
              options={films.map((f) => ({
                value: String(f.movie_id),
                label: `${f.title}${f.year ? ` (${f.year})` : ''}${f.ready ? '' : ' · no social data'}`,
              }))}
            />
          ) : null
        }
      />
      {overview.isPending ? (
        <Skeleton className="mt-8 h-64 w-full" />
      ) : films.length === 0 ? (
        <EmptyState
          className="mt-8"
          icon={<MessagesSquare />}
          title="No films validated yet"
          description="Run an analysis: the social_link and social_validation stages match each film in AuraSocialMediaService and compare its reception."
        />
      ) : (
        movieId != null && <FilmValidation key={movieId} movieId={movieId} />
      )}
      {overview.data && films.length > 0 && (
        <>
          <AcrossFilms data={overview.data} current={movieId} />
          <ModelHistory models={overview.data.models} />
        </>
      )}
    </Page>
  );
}

function FilmValidation({ movieId }: { movieId: number }) {
  const social = useSocial(movieId);
  const val = useMovieValidation(movieId);
  const jobs = useJobActions();
  const s = social.data;
  if (social.isPending || val.isPending) return <Skeleton className="mt-8 h-96 w-full" />;
  if (!s) return null;
  const refresh = () =>
    jobs.rerun.mutate(
      { movieId, stage: 'social_link', downstream: true },
      {
        onSuccess: (j) => toast.success(`Job #${j.id} queued: re-reading AuraSocialMediaService`),
        onError: (e) => toast.error(e.message),
      },
    );
  const levels = (val.data?.levels ?? []).filter((lv) => lv.level !== 'movie');

  return (
    <div className="mt-8 space-y-8">
      <MatchCard
        movieId={movieId}
        social={s}
        onRefresh={refresh}
        refreshing={jobs.rerun.isPending}
      />
      {s.ready && (
        <>
          <section aria-labelledby="rank-h">
            <h2 id="rank-h" className="font-display text-lg font-semibold text-ink">
              Rank correlation
            </h2>
            <p className="mt-1 text-sm text-ink-muted">
              Spearman ρ between what the model predicted and what audiences said, per level. 1 is a
              perfect ranking, 0 none.
            </p>
            <ul
              className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4"
              aria-label="Rank correlation per level"
            >
              {(val.data?.levels ?? []).map((lv) => (
                <CorrelationCard key={`${lv.level}.${lv.metric}`} level={lv} />
              ))}
            </ul>
          </section>
          {levels.some((lv) => lv.points.length > 0) && (
            <ScatterSection movieId={movieId} levels={levels} />
          )}
          <Misses movieId={movieId} levels={levels} />
          <div className="grid grid-cols-1 gap-8 xl:grid-cols-2">
            <SongReception movieId={movieId} songs={s.songs} />
            <TargetList
              movieId={movieId}
              title="Top scenes by buzz"
              rows={s.top_scenes}
              id="scenes-h"
            />
          </div>
          <div className="grid grid-cols-1 gap-8 xl:grid-cols-2">
            <TargetList movieId={movieId} title="Characters" rows={s.characters} id="chars-h" />
            <TargetList
              movieId={movieId}
              title="Segments and aspects"
              rows={[...s.segments, ...s.aspects]}
              id="segs-h"
            />
          </div>
        </>
      )}
    </div>
  );
}

function MatchCard({
  movieId,
  social,
  onRefresh,
  refreshing,
}: {
  movieId: number;
  social: NonNullable<ReturnType<typeof useSocial>['data']>;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  const actions = useValidationActions();
  const m = social.match;
  const f = social.film;
  const others = social.candidates.filter((c) => c.tracked_release_id !== m?.tracked_release_id);
  return (
    <Card>
      <CardBody className="flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0 space-y-1">
          <p className="text-xs font-medium uppercase tracking-[0.14em] text-ink-subtle">
            AuraSocialMediaService
          </p>
          {m ? (
            <>
              <h2 className="font-display text-xl font-semibold text-ink">
                {m.entity_name}
                {m.original_title && (
                  <span className="ml-2 text-base font-normal text-ink-muted">
                    {m.original_title}
                  </span>
                )}
              </h2>
              <p className="text-sm text-ink-muted">
                Released {m.release_date ?? 'date unknown'} · matched by{' '}
                {m.method === 'manual' ? 'hand' : m.method}{' '}
                {m.method !== 'manual' && <>({Math.round(m.confidence * 100)}%)</>}
                {social.manual && (
                  <Badge size="sm" tone="outline" className="ml-2">
                    manual
                  </Badge>
                )}
              </p>
              {social.corpus && (
                <p className="text-sm text-ink-muted">
                  <span className="tabular font-mono text-ink">{social.corpus.posts ?? 0}</span>{' '}
                  posts,{' '}
                  <span className="tabular font-mono text-ink">{social.corpus.labelled ?? 0}</span>{' '}
                  with a sentiment label,{' '}
                  <span className="tabular font-mono text-ink">{social.corpus.videos ?? 0}</span>{' '}
                  videos · <span className="tabular font-mono text-ink">{social.links}</span> links
                  {social.corpus.with_text === 0 && (
                    <span className="block text-xs text-ink-subtle">
                      Post text has been archived for this film, so links come from analyser
                      aspects, video titles and the aspect summaries.
                    </span>
                  )}
                </p>
              )}
            </>
          ) : (
            <>
              <h2 className="font-display text-xl font-semibold text-ink">
                {social.status === 'not_run'
                  ? 'Not linked yet'
                  : 'No tracked release matches this film'}
              </h2>
              {others.length > 0 && (
                <p className="text-sm text-ink-muted">Pick one of the candidates and refresh.</p>
              )}
            </>
          )}
          {others.length > 0 && (
            <div className="flex flex-wrap gap-2 pt-2">
              {others.slice(0, 4).map((c) => (
                <Button
                  key={`${c.tracked_release_id}-${c.managed_entity_id}`}
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    actions.setMatch.mutate(
                      c.tracked_release_id != null
                        ? { movieId, release_id: c.tracked_release_id }
                        : c.managed_entity_id != null
                          ? { movieId, entity_id: c.managed_entity_id }
                          : { movieId, clear: true },
                      {
                        onSuccess: () => toast.success('Match saved: refresh to re-link the posts'),
                      },
                    )
                  }
                >
                  Use “{c.entity_name}” ({c.release_date?.slice(0, 4) ?? '?'})
                </Button>
              ))}
            </div>
          )}
        </div>
        <div className="flex items-start gap-6">
          {f && (
            <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-right">
              <dt className="text-xs text-ink-subtle">Approval</dt>
              <dt className="text-xs text-ink-subtle">README score</dt>
              <dd className="tabular font-mono text-3xl font-semibold text-ink">
                {fmt(f.approval_raw)}
              </dd>
              <dd className="tabular font-mono text-3xl font-semibold text-ink">
                {fmt(f.readme_score)}
              </dd>
            </dl>
          )}
          <Button variant="outline" onClick={onRefresh} loading={refreshing}>
            <RefreshCw aria-hidden /> Refresh
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}

function CorrelationCard({ level }: { level: ValidationLevel }) {
  const s = level.stats;
  return (
    <li className="rounded-2xl border border-border bg-surface-1 p-4">
      <p className="text-xs text-ink-muted">
        {LEVEL_LABEL[level.level] ?? level.level} · {METRIC_LABEL[level.metric] ?? level.metric}
      </p>
      <p className="mt-1 flex items-baseline gap-2">
        <span
          className="tabular font-mono text-3xl font-semibold text-ink"
          aria-label={`Spearman rho ${fmt(s.spearman, 2)}`}
        >
          {s.spearman == null ? '—' : signed(s.spearman)}
        </span>
        <span className="text-xs text-ink-subtle">ρ</span>
      </p>
      <p className="mt-1 text-xs text-ink-muted">
        {s.spearman == null ? (
          (s.note ?? 'not enough data')
        ) : (
          <>
            τ <span className="tabular font-mono">{signed(s.kendall)}</span> · n {s.n}
            {s.spearman_ci90 && (
              <>
                {' '}
                · 90% CI{' '}
                <span className="tabular font-mono">
                  {s.spearman_ci90[0].toFixed(2)}–{s.spearman_ci90[1].toFixed(2)}
                </span>
              </>
            )}
            {s.spearman_p != null && (
              <> · p {s.spearman_p < 0.001 ? '<0.001' : s.spearman_p.toFixed(3)}</>
            )}
          </>
        )}
      </p>
      <p className="mt-1 text-2xs text-ink-subtle">
        vs {PREDICTOR_LABEL[level.predictor] ?? level.predictor}
      </p>
    </li>
  );
}

function ScatterSection({ movieId, levels }: { movieId: number; levels: ValidationLevel[] }) {
  const withPts = levels.filter((lv) => lv.points.length > 0);
  const [tab, setTab] = useState(`${withPts[0]?.level}.${withPts[0]?.metric}`);
  return (
    <section aria-labelledby="scatter-h">
      <h2 id="scatter-h" className="font-display text-lg font-semibold text-ink">
        Predicted vs observed
      </h2>
      <p className="mt-1 text-sm text-ink-muted">
        Hover or focus a point for its numbers; click or press Enter to watch it.
      </p>
      <Tabs value={tab} onValueChange={setTab} className="mt-4">
        <TabsList aria-label="Level">
          {withPts.map((lv) => (
            <TabsTrigger key={`${lv.level}.${lv.metric}`} value={`${lv.level}.${lv.metric}`}>
              {LEVEL_LABEL[lv.level]} · {METRIC_LABEL[lv.metric]}
            </TabsTrigger>
          ))}
        </TabsList>
        {withPts.map((lv) => (
          <TabsContent key={`${lv.level}.${lv.metric}`} value={`${lv.level}.${lv.metric}`}>
            <ValidationScatter
              movieId={movieId}
              level={lv}
              predictedLabel={PREDICTOR_LABEL[lv.predictor] ?? lv.predictor}
            />
          </TabsContent>
        ))}
      </Tabs>
    </section>
  );
}

function PostQuote({ p }: { p: LinkedPost }) {
  const label = p.sentiment?.label?.toLowerCase();
  const tone = label === 'positive' ? 'ok' : label === 'negative' ? 'bad' : 'neutral';
  const body =
    p.text ??
    (p.kind === 'feedback'
      ? `${p.data.detail ?? ''}${p.data.post_count ? ` (${p.data.post_count} posts)` : ''}`
      : p.kind === 'video'
        ? 'Video: views, likes and comments count as buzz'
        : 'Post text archived; its sentiment label is kept');
  return (
    <li className="rounded-xl bg-surface-2 px-3 py-2 text-sm">
      <p className="line-clamp-3 text-ink">{body}</p>
      <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-2xs text-ink-subtle">
        <span className="capitalize">{p.platform}</span>
        {p.kind === 'feedback' && <span>aspect summary</span>}
        {label && (
          <Badge size="sm" tone={tone}>
            {label}
          </Badge>
        )}
        {p.link && (
          <span>
            {p.link.method.replace(/_/g, ' ')} · {Math.round(p.link.confidence * 100)}%
          </span>
        )}
        {p.permalink && (
          <a
            href={p.permalink}
            target="_blank"
            rel="noreferrer noopener"
            className="underline-offset-2 hover:text-ink hover:underline"
          >
            open
          </a>
        )}
      </p>
    </li>
  );
}

function Misses({ movieId, levels }: { movieId: number; levels: ValidationLevel[] }) {
  const misses = levels.flatMap((lv) => lv.misses.map((m) => ({ ...m, lv })));
  return (
    <section aria-labelledby="miss-h">
      <h2 id="miss-h" className="font-display text-lg font-semibold text-ink">
        Biggest misses
      </h2>
      {misses.length === 0 ? (
        <p className="mt-2 text-sm text-ink-muted">
          No target is ranked 25 or more points away from its reception.
        </p>
      ) : (
        <ul className="mt-4 grid gap-4 lg:grid-cols-2" aria-label="Biggest misses">
          {misses.map((m) => (
            <li
              key={`${m.lv.level}.${m.lv.metric}.${m.key}`}
              className="rounded-2xl border border-border bg-surface-1 p-4"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="font-medium text-ink">
                  {m.start_s != null ? (
                    <Link
                      to="/movies/$movieId/screening"
                      params={{ movieId: String(movieId) }}
                      search={{ t: Math.round(m.start_s) }}
                      className="underline-offset-2 hover:underline"
                    >
                      {m.label}{' '}
                      <span className="tabular font-mono text-sm text-ink-muted">
                        {formatTimecode(m.start_s)}
                      </span>
                    </Link>
                  ) : (
                    m.label
                  )}
                </p>
                <Badge tone={m.direction === 'over-predicted' ? 'warn' : 'info'}>
                  {m.direction === 'over-predicted' ? 'over-predicted' : 'under-predicted'}
                </Badge>
              </div>
              <p className="mt-1 text-sm text-ink-muted">
                {LEVEL_LABEL[m.lv.level]} · {METRIC_LABEL[m.lv.metric]}: predicted{' '}
                <span className="tabular font-mono text-ink">{fmt(m.predicted)}</span>, observed{' '}
                <span className="tabular font-mono text-ink">{fmt(m.observed, 1)}</span> · rank gap{' '}
                <span className="tabular font-mono text-ink">{signed(m.miss, 0)}</span> ·{' '}
                {m.n_posts} posts
              </p>
              {m.samples && m.samples.length > 0 && (
                <ul className="mt-3 space-y-2" aria-label={`Posts about ${m.label}`}>
                  {m.samples.slice(0, 3).map((p) => (
                    <PostQuote key={p.key} p={p} />
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ReceptionLine({ r }: { r: Reception }) {
  return (
    <span className="tabular font-mono text-xs text-ink-muted">
      {r.posts} posts · approval {fmt(r.approval_raw)} · README {fmt(r.readme_score)}
    </span>
  );
}

function SongReception({ movieId, songs }: { movieId: number; songs: Reception[] }) {
  return (
    <section aria-labelledby="songs-h">
      <h2
        id="songs-h"
        className="flex items-center gap-2 font-display text-lg font-semibold text-ink"
      >
        <Music className="size-4 text-accent-fg" aria-hidden /> Linked posts per song
      </h2>
      {songs.length === 0 ? (
        <p className="mt-2 text-sm text-ink-muted">No posts linked to a song.</p>
      ) : (
        <ul className="mt-4 space-y-4" aria-label="Songs">
          {songs.map((g) => (
            <li key={g.key} className="rounded-2xl border border-border bg-surface-1 p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                {g.start_s != null ? (
                  <Link
                    to="/movies/$movieId/screening"
                    params={{ movieId: String(movieId) }}
                    search={{ t: Math.round(g.start_s) }}
                    className="font-medium text-ink underline-offset-2 hover:underline"
                  >
                    {g.label}
                  </Link>
                ) : (
                  <span className="font-medium text-ink">{g.label}</span>
                )}
                <ReceptionLine r={g} />
              </div>
              {g.samples && g.samples.length > 0 && (
                <ul className="mt-3 space-y-2" aria-label={`Posts about ${g.label}`}>
                  {g.samples.slice(0, 3).map((p) => (
                    <PostQuote key={p.key} p={p} />
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function TargetList({
  movieId,
  title,
  rows,
  id,
}: {
  movieId: number;
  title: string;
  rows: Reception[];
  id: string;
}) {
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className="font-display text-lg font-semibold text-ink">
        {title}
      </h2>
      {rows.length === 0 ? (
        <p className="mt-2 text-sm text-ink-muted">Nothing linked here yet.</p>
      ) : (
        <ul
          className="mt-4 divide-y divide-border rounded-2xl border border-border bg-surface-1"
          aria-label={title}
        >
          {rows.map((r) => (
            <li key={`${r.type}.${r.key}`} className="px-4 py-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                {r.start_s != null ? (
                  <Link
                    to="/movies/$movieId/screening"
                    params={{ movieId: String(movieId) }}
                    search={{ t: Math.round(r.start_s) }}
                    className="text-sm font-medium text-ink underline-offset-2 hover:underline"
                  >
                    {r.label}
                  </Link>
                ) : (
                  <span className="text-sm font-medium text-ink">{r.label}</span>
                )}
                <ReceptionLine r={r} />
              </div>
              {r.samples?.[0] && (
                <p className="mt-1 line-clamp-1 text-xs text-ink-subtle">
                  {r.samples[0].text ?? r.samples[0].data.detail ?? ''}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function AcrossFilms({
  data,
  current,
}: {
  data: NonNullable<ReturnType<typeof useValidationOverview>['data']>;
  current?: number;
}) {
  const cross = data.across.approval;
  const keys = useMemo(
    () =>
      [...new Set(data.films.flatMap((f) => Object.keys(f.levels)))].filter(
        (k) => !k.startsWith('movie.'),
      ),
    [data.films],
  );
  return (
    <section aria-labelledby="across-h" className="mt-10">
      <h2 id="across-h" className="font-display text-lg font-semibold text-ink">
        Across films
      </h2>
      <p className="mt-1 text-sm text-ink-muted">
        Movie level: the rating against observed approval over every film with social data —{' '}
        {cross?.stats.spearman != null ? (
          <>
            ρ <span className="tabular font-mono text-ink">{signed(cross.stats.spearman)}</span>{' '}
            over {cross.stats.n} films.
          </>
        ) : (
          (cross?.stats.note ?? 'needs more analysed films with social data.')
        )}
      </p>
      <div className="mt-4 overflow-x-auto rounded-2xl border border-border">
        <table className="w-full min-w-[640px] text-left text-sm">
          <caption className="sr-only">Validation per film</caption>
          <thead className="bg-surface-2 text-xs text-ink-subtle">
            <tr>
              <th className="px-3 py-2 font-medium">Film</th>
              <th className="px-3 py-2 text-right font-medium">Posts</th>
              <th className="px-3 py-2 text-right font-medium">Approval</th>
              <th className="px-3 py-2 text-right font-medium">README</th>
              {keys.map((k) => (
                <th key={k} className="px-3 py-2 text-right font-medium">
                  ρ {k.replace('.', ' ')}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.films.map((f) => (
              <tr
                key={f.movie_id}
                className="border-t border-border"
                aria-current={f.movie_id === current ? 'true' : undefined}
              >
                <td className="px-3 py-2">
                  <Link
                    to="/validation"
                    search={{ movie: f.movie_id }}
                    className="font-medium text-ink underline-offset-2 hover:underline"
                  >
                    {f.title}
                  </Link>
                  {!f.ready && (
                    <span className="ml-2 text-xs text-ink-subtle">
                      {f.status.replace('_', ' ')}
                    </span>
                  )}
                </td>
                <td className="tabular px-3 py-2 text-right font-mono">{f.posts ?? '—'}</td>
                <td className="tabular px-3 py-2 text-right font-mono">{fmt(f.approval)}</td>
                <td className="tabular px-3 py-2 text-right font-mono">{fmt(f.readme_score)}</td>
                {keys.map((k) => (
                  <td key={k} className="tabular px-3 py-2 text-right font-mono">
                    {signed(f.levels[k]?.spearman)}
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

const STATUS_TONE: Record<ModelVersion['status'], 'ok' | 'accent' | 'neutral' | 'warn'> = {
  active: 'ok',
  proposed: 'accent',
  retired: 'neutral',
  insufficient: 'warn',
};

function ModelHistory({
  models,
}: {
  models: NonNullable<ReturnType<typeof useValidationOverview>['data']>['models'];
}) {
  const actions = useValidationActions();
  const done = (msg: string) => ({
    onSuccess: () => toast.success(msg),
    onError: (e: Error) => toast.error(e.message),
  });
  return (
    <section aria-labelledby="models-h" className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="models-h" className="font-display text-lg font-semibold text-ink">
            Model versions
          </h2>
          <p className="mt-1 max-w-2xl text-sm text-ink-muted">
            The tuner refits the scene-emotion fusion and the virtual audience's stimulus weights on
            this reception plus your Screening Room ratings. Activating a version re-scores films on
            their next run; roll back to the YAML weights at any time.
          </p>
        </div>
        <Button
          variant="primary"
          onClick={() => actions.tune.mutate({}, done('Proposals ready'))}
          loading={actions.tune.isPending}
        >
          <SlidersHorizontal aria-hidden /> Propose new weights
        </Button>
      </div>
      {models.versions.length === 0 ? (
        <p className="mt-4 text-sm text-ink-muted">
          No proposals yet: running on the baseline weights.
        </p>
      ) : (
        <ol className="mt-4 space-y-3" aria-label="Model version history">
          {models.versions.map((v) => (
            <li key={v.id} className="rounded-2xl border border-border bg-surface-1 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-ink">{KIND_LABEL[v.kind] ?? v.kind}</span>
                  <span className="tabular font-mono text-xs text-ink-subtle">{v.version}</span>
                  <Badge size="sm" tone={STATUS_TONE[v.status]}>
                    {v.status === 'active' && <BadgeCheck aria-hidden />}
                    {v.status}
                  </Badge>
                  {v.report.status === 'improves' && v.status === 'proposed' && (
                    <Badge size="sm" tone="ok">
                      improves
                    </Badge>
                  )}
                </p>
                <div className="flex gap-2">
                  {v.status === 'proposed' && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => actions.activate.mutate(v.id, done(`${v.version} active`))}
                    >
                      Activate
                    </Button>
                  )}
                  {v.status === 'active' && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        actions.rollback.mutate(v.kind, done('Back to the baseline weights'))
                      }
                    >
                      <RotateCcw aria-hidden /> Roll back
                    </Button>
                  )}
                </div>
              </div>
              <p className="mt-1 text-sm text-ink-muted">
                {v.report.rationale ?? '—'} · {v.n_samples ?? 0} samples{v.note && <> · {v.note}</>}
              </p>
              {v.report.changes && Object.keys(v.report.changes).length > 0 && (
                <ul
                  className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted"
                  aria-label="Weight changes"
                >
                  {Object.entries(v.report.changes).map(([k, c]) => (
                    <li key={k}>
                      {k.replace(/_/g, ' ')}{' '}
                      <span className="tabular font-mono text-ink">
                        {c.from.toFixed(2)} → {c.to.toFixed(2)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
