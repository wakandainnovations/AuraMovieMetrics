import { getRouteApi, Link, useNavigate } from '@tanstack/react-router';
import { Activity, Plus } from 'lucide-react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, Card, EmptyState, Meter, Skeleton } from '@/components/ui';
import { AlertList } from '@/features/personas/track-record';
import { useJobs, useMovie, usePersonas, type Job } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatRelative } from '@/lib/format';
import { useUiStore } from '@/lib/store';

import { LlmRunDialog } from '@/features/story/llm-run-dialog';

import { JobMonitor } from './job-monitor';
import { formatEta, JOB_STATUS, KIND_LABEL } from './meta';

const analysisRoute = getRouteApi('/analysis');
const movieAnalysisRoute = getRouteApi('/movies/$movieId/analysis');

/** /analysis: every job (active first), the selected one monitored live. */
export function AnalysisPage() {
  const { job: selected } = analysisRoute.useSearch();
  const navigate = useNavigate();
  const jobs = useJobs('all');
  const personas = usePersonas();
  const items = jobs.data?.items ?? [];
  const current =
    selected ??
    (
      items.find((j) => j.status === 'running') ??
      items.find((j) => j.status === 'queued') ??
      items[0]
    )?.id;
  const select = (id: number) => void navigate({ to: '/analysis', search: { job: id } });

  return (
    <Page wide>
      <PageHeader
        eyebrow="Analysis"
        title="Analysis Monitor"
        description="Live stage DAG, progress, ETA and logs for every analysis. Retry, rerun or cancel any job."
        actions={<AnalyzeButton />}
      />
      <AlertList
        label="Persona alerts"
        items={(personas.data?.items ?? []).flatMap((persona) =>
          persona.alerts.map((alert) => ({ key: `${persona.id}-${alert.kind}`, persona, alert })),
        )}
      />
      <div className="mt-8 grid gap-6 lg:grid-cols-[300px_minmax(0,1fr)]">
        <JobRail jobs={items} loading={jobs.isLoading} current={current} onSelect={select} />
        <div className="min-w-0">
          {current != null ? (
            <JobMonitor key={current} jobId={current} onJobCreated={select} />
          ) : jobs.isLoading ? (
            <Skeleton className="h-96" />
          ) : (
            <EmptyState
              icon={<Activity />}
              title="No analyses yet"
              description="Add a movie and its analysis shows up here, live."
              action={<AnalyzeButton />}
            />
          )}
        </div>
      </div>
    </Page>
  );
}

/** /movies/:id/analysis: this movie's latest (or chosen) job + its history. */
export function MovieAnalysisPage() {
  const { movieId } = movieAnalysisRoute.useParams();
  const { job: selected } = movieAnalysisRoute.useSearch();
  const navigate = useNavigate();
  const id = Number(movieId);
  const movie = useMovie(id);
  const jobs = useJobs('all', id);
  const current = selected ?? movie.data?.latest_job_id ?? jobs.data?.items[0]?.id;
  const select = (j: number) =>
    void navigate({ to: '/movies/$movieId/analysis', params: { movieId }, search: { job: j } });

  if (movie.isError)
    return (
      <Page>
        <EmptyState title="Movie not found" description={`There is no movie #${movieId}.`} />
      </Page>
    );
  return (
    <Page wide>
      <h1 className="sr-only">Analysis Monitor</h1>
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_280px]">
        <div className="min-w-0 space-y-3">
          <div className="flex justify-end">
            <LlmRunDialog movieId={id} onJobCreated={select} />
          </div>
          {current != null ? (
            <JobMonitor key={current} jobId={current} onJobCreated={select} showMovieLink={false} />
          ) : movie.isLoading || jobs.isLoading ? (
            <Skeleton className="h-96" />
          ) : (
            <EmptyState
              icon={<Activity />}
              title="Not analyzed yet"
              description="This movie has no analysis jobs."
            />
          )}
        </div>
        <JobRail
          title="This movie's jobs"
          jobs={jobs.data?.items ?? []}
          loading={jobs.isLoading}
          current={current}
          onSelect={select}
          compact
        />
      </div>
    </Page>
  );
}

function AnalyzeButton() {
  const open = useUiStore((s) => s.setAnalyzeOpen);
  return (
    <Button variant="primary" onClick={() => open(true)}>
      <Plus aria-hidden /> Analyze a movie
    </Button>
  );
}

function JobRail({
  jobs,
  loading,
  current,
  onSelect,
  title = 'Jobs',
  compact,
}: {
  jobs: Job[];
  loading: boolean;
  current: number | undefined;
  onSelect: (id: number) => void;
  title?: string;
  compact?: boolean;
}) {
  return (
    <Card className="h-fit overflow-hidden">
      <h2 className="border-b border-border px-4 py-3 text-sm font-semibold">{title}</h2>
      {loading ? (
        <div className="space-y-2 p-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-14" />
          ))}
        </div>
      ) : jobs.length === 0 ? (
        <p className="px-4 py-6 text-sm text-ink-muted">No jobs.</p>
      ) : (
        <ul className="max-h-[70vh] divide-y divide-border overflow-y-auto">
          {jobs.map((j) => {
            const meta = JOB_STATUS[j.status];
            const Icon = meta.icon;
            const sel = j.id === current;
            return (
              <li key={j.id}>
                <button
                  type="button"
                  onClick={() => onSelect(j.id)}
                  aria-current={sel ? 'true' : undefined}
                  className={cn(
                    'w-full space-y-1.5 px-4 py-3 text-left transition-colors duration-fast hover:bg-surface-2',
                    sel && 'bg-accent/10 hover:bg-accent/10',
                  )}
                >
                  <span className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium text-ink">
                      {compact
                        ? (KIND_LABEL[j.kind] ?? j.kind)
                        : (j.movie_title ?? j.label ?? `Job #${j.id}`)}
                    </span>
                    <Badge tone={meta.tone} size="sm">
                      <Icon aria-hidden className={meta.spin ? 'animate-spin' : undefined} />
                      {meta.label}
                    </Badge>
                  </span>
                  {j.status === 'running' && (
                    <Meter value={j.progress * 100} label={`Job ${j.id} progress`} size="sm" />
                  )}
                  <span className="flex justify-between gap-2 text-2xs text-ink-subtle">
                    <span>
                      #{j.id}
                      {!compact && ` · ${KIND_LABEL[j.kind] ?? j.kind}`}
                    </span>
                    <span>
                      {j.status === 'running'
                        ? `${j.stage ?? 'starting'} · ${formatEta(j.eta_s)}`
                        : formatRelative(j.created_at)}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {!compact && (
        <div className="border-t border-border p-2">
          <Button asChild variant="ghost" size="sm" className="w-full">
            <Link to="/library">Back to the Library</Link>
          </Button>
        </div>
      )}
    </Card>
  );
}
