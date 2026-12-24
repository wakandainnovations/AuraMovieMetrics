import { Link } from '@tanstack/react-router';
import { Ban, Radio, RefreshCw, RotateCcw, Timer, WifiOff } from 'lucide-react';
import { useEffect, useState } from 'react';

import { Badge, Button, Card, EmptyState, Meter, Skeleton, toast } from '@/components/ui';
import {
  ApiError,
  isTerminal,
  useJobActions,
  useJobStream,
  useMovie,
  type JobDetail,
  type StreamMode,
} from '@/lib/api';
import { cn } from '@/lib/cn';

import { LogConsole } from './log-console';
import { MediaPreview } from './media-preview';
import { formatDuration, formatEta, JOB_STATUS, KIND_LABEL } from './meta';
import { StageDag } from './stage-dag';
import { StageList } from './stage-list';

/** Everything about one job, live: header + controls, DAG, per-stage bars, log, preview. */
export function JobMonitor({
  jobId,
  onJobCreated,
  showMovieLink = true,
}: {
  jobId: number;
  onJobCreated?: (id: number) => void;
  showMovieLink?: boolean;
}) {
  const { job, logs, mode, error } = useJobStream(jobId);
  const [selected, setSelected] = useState<string | null>(null);
  const movie = useMovie(job?.movie_id ?? undefined);
  const { cancel, retry, rerun } = useJobActions();

  // Refresh the movie (media links) whenever a stage finishes.
  const doneCount = job?.stages.filter((s) => s.status === 'done').length ?? 0;
  const refetchMovie = movie.refetch;
  useEffect(() => {
    if (doneCount) void refetchMovie();
  }, [doneCount, refetchMovie]);

  if (!job) {
    return error ? (
      <EmptyState
        icon={<WifiOff />}
        title="Can't load this job"
        description={error}
        action={
          <Button asChild variant="secondary">
            <Link to="/analysis">All jobs</Link>
          </Button>
        }
      />
    ) : (
      <div className="space-y-4" aria-busy>
        <Skeleton className="h-24" />
        <Skeleton className="h-64" />
      </div>
    );
  }

  const active = !isTerminal(job.status);
  const hasStages = job.stages.length > 0; // persona jobs only have a log
  const fail = (what: string) => (e: unknown) =>
    toast.error(`${what} failed`, {
      description: e instanceof ApiError ? e.message : 'Could not reach the backend.',
    });

  const onCancel = () =>
    cancel.mutate(job.id, {
      onSuccess: () => toast(`Cancelling job #${job.id}`),
      onError: fail('Cancel'),
    });
  const onRetry = () =>
    retry.mutate(job.id, {
      onSuccess: (j) => {
        toast.success('Retry queued', { description: `Job #${j.id}: finished stages are kept.` });
        onJobCreated?.(j.id);
      },
      onError: fail('Retry'),
    });
  const onRerun = (stage: string, downstream: boolean) => {
    if (job.movie_id == null) return;
    rerun.mutate(
      { movieId: job.movie_id, stage, downstream },
      {
        onSuccess: (j) => {
          toast.success(`Rerunning ${stage}${downstream ? ' + downstream' : ''}`, {
            description: `Job #${j.id} queued.`,
          });
          onJobCreated?.(j.id);
        },
        onError: fail('Rerun'),
      },
    );
  };

  return (
    <div className="space-y-5">
      <JobHeader
        job={job}
        mode={mode}
        showMovieLink={showMovieLink}
        onCancel={onCancel}
        onRetry={onRetry}
        onRerunAll={() => onRerun(job.stages[0]?.name ?? 'ingest', true)}
        busy={cancel.isPending || retry.isPending || rerun.isPending}
      />

      {hasStages && (
        <Card className="p-5">
          <div className="mb-4 flex items-center justify-between gap-3">
            <h2 className="text-sm font-semibold">Pipeline</h2>
            <p className="text-xs text-ink-subtle">
              Select a stage to filter the log. Stages already up to date are reused.
            </p>
          </div>
          <StageDag
            stages={job.stages}
            edges={job.edges}
            selected={selected}
            onSelect={setSelected}
          />
        </Card>
      )}

      <div
        className={cn('grid gap-5', hasStages && 'xl:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]')}
      >
        {hasStages && (
          <Card className="overflow-hidden">
            <div className="border-b border-border px-5 py-3">
              <h2 className="text-sm font-semibold">Stages</h2>
            </div>
            <StageList
              stages={job.stages}
              selected={selected}
              onSelect={setSelected}
              canRerun={!active && job.movie_id != null}
              rerunDisabledReason="Wait for this job to finish (or cancel it) first"
              onRerun={onRerun}
            />
          </Card>
        )}
        <Card className="flex h-[560px] flex-col overflow-hidden">
          <LogConsole
            events={logs}
            stage={selected}
            onClearStage={() => setSelected(null)}
            className="flex-1"
          />
        </Card>
      </div>

      {movie.data && <MediaPreview movie={movie.data} />}
    </div>
  );
}

function useElapsed(job: JobDetail): number | null {
  const [now, setNow] = useState(() => Date.now());
  const running = job.status === 'running';
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (!job.started_at) return null;
  const end = job.finished_at ? new Date(job.finished_at).getTime() : now;
  return Math.max(0, (end - new Date(job.started_at).getTime()) / 1000);
}

function JobHeader({
  job,
  mode,
  showMovieLink,
  onCancel,
  onRetry,
  onRerunAll,
  busy,
}: {
  job: JobDetail;
  mode: StreamMode;
  showMovieLink: boolean;
  onCancel: () => void;
  onRetry: () => void;
  onRerunAll: () => void;
  busy: boolean;
}) {
  const meta = JOB_STATUS[job.status];
  const Icon = meta.icon;
  const elapsed = useElapsed(job);
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(false), 4000);
    return () => clearTimeout(t);
  }, [confirming]);
  const active = !isTerminal(job.status);
  const pct = job.status === 'done' ? 100 : Math.round(job.progress * 100);

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={meta.tone}>
              <Icon aria-hidden className={meta.spin ? 'animate-spin' : undefined} />
              {job.cancel_requested && active ? 'Cancelling…' : meta.label}
            </Badge>
            <span className="text-xs text-ink-subtle">
              {KIND_LABEL[job.kind] ?? job.kind} · job #{job.id}
              {job.profile && ` · ${job.profile} profile`}
              {job.attempts > 1 && ` · resumed ×${job.attempts - 1}`}
            </span>
            <LiveDot mode={mode} />
          </div>
          <h2 className="truncate font-display text-2xl font-semibold">
            {showMovieLink && job.movie_id != null ? (
              <Link
                to="/movies/$movieId/analysis"
                params={{ movieId: String(job.movie_id) }}
                className="underline-offset-4 hover:underline"
              >
                {job.movie_title ?? job.label ?? `Movie #${job.movie_id}`}
              </Link>
            ) : (
              (job.movie_title ?? job.label ?? `Job #${job.id}`)
            )}
          </h2>
          {job.error && (
            <p role="alert" className="text-sm text-bad">
              {job.error}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {active &&
            (confirming ? (
              <Button
                variant="danger"
                onClick={() => {
                  setConfirming(false);
                  onCancel();
                }}
                loading={busy}
              >
                <Ban aria-hidden /> Confirm cancel
              </Button>
            ) : (
              <Button
                variant="outline"
                onClick={() => setConfirming(true)}
                disabled={job.cancel_requested}
              >
                <Ban aria-hidden /> Cancel
              </Button>
            ))}
          {(job.status === 'failed' || job.status === 'cancelled') && (
            <Button variant="primary" onClick={onRetry} loading={busy}>
              <RotateCcw aria-hidden /> Retry
            </Button>
          )}
          {!active && job.movie_id != null && (
            <Button variant="ghost" onClick={onRerunAll} loading={busy}>
              <RefreshCw aria-hidden /> Rerun all stages
            </Button>
          )}
        </div>
      </div>

      <div className="mt-5 grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto]">
        <Meter value={pct} label="Overall progress" showLabel />
        <dl className="tabular flex gap-6 self-end font-mono text-xs">
          <div>
            <dt className="text-ink-subtle">Elapsed</dt>
            <dd className="text-sm text-ink">{formatDuration(elapsed)}</dd>
          </div>
          <div>
            <dt className="flex items-center gap-1 text-ink-subtle">
              <Timer aria-hidden className="size-3" /> ETA
            </dt>
            <dd className="text-sm text-ink" aria-live="polite">
              {job.status === 'queued'
                ? 'queued'
                : active
                  ? formatEta(job.eta_s)
                  : job.status === 'done'
                    ? 'done'
                    : '—'}
            </dd>
          </div>
          <div>
            <dt className="text-ink-subtle">Stage</dt>
            <dd className="text-sm text-ink">{job.stage ?? (active ? 'starting' : '—')}</dd>
          </div>
        </dl>
      </div>
    </Card>
  );
}

function LiveDot({ mode }: { mode: StreamMode }) {
  const label = {
    connecting: 'Connecting…',
    live: 'Live',
    polling: 'Polling',
    closed: 'Final',
  }[mode];
  return (
    <span className="inline-flex items-center gap-1 text-2xs text-ink-subtle" title="Update mode">
      <Radio
        aria-hidden
        className={mode === 'live' ? 'size-3 animate-pulse text-ok' : 'size-3 text-ink-subtle'}
      />
      {label}
    </span>
  );
}
