import { Link } from '@tanstack/react-router';
import { CircleCheck, LoaderCircle } from 'lucide-react';
import { useEffect, useRef } from 'react';

import { Button, Meter, Popover, PopoverContent, PopoverTrigger, toast } from '@/components/ui';
import { useActiveJobs, type Job } from '@/lib/api';
import { cn } from '@/lib/cn';

function eta(s: number | null) {
  if (s == null) return 'estimating…';
  if (s < 60) return `${s}s left`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min left` : `${Math.floor(m / 60)}h ${m % 60}m left`;
}

/** Global job indicator (top bar): spinner + count, popover with per-job progress. */
export function JobIndicator() {
  const { data } = useActiveJobs();
  const jobs = data?.items ?? [];
  const running = jobs.filter((j) => j.status === 'running');
  useCompletionToasts(jobs, data !== undefined);

  const summary =
    jobs.length === 0 ? 'No active jobs' : `${jobs.length} active job${jobs.length > 1 ? 's' : ''}`;

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={`Jobs: ${summary}`}
          className={cn(
            'inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm transition-colors duration-fast hover:bg-surface-2',
            jobs.length ? 'text-ink' : 'text-ink-muted',
          )}
        >
          {jobs.length ? (
            <LoaderCircle className="size-4 animate-spin text-accent-fg" aria-hidden />
          ) : (
            <CircleCheck className="size-4" aria-hidden />
          )}
          <span className="tabular hidden font-mono text-xs sm:inline" aria-hidden>
            {jobs.length ? `${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}` : 'Idle'}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <p className="text-sm font-semibold">Jobs</p>
          <span className="text-xs text-ink-subtle" aria-live="polite">
            {summary}
          </span>
        </div>
        {jobs.length === 0 ? (
          <p className="px-4 py-6 text-center text-sm text-ink-muted">
            Nothing running. Analyses you start appear here.
          </p>
        ) : (
          <ul className="max-h-80 divide-y divide-border overflow-y-auto">
            {jobs.map((j) => (
              <li key={j.id} className="space-y-2 px-4 py-3">
                <div className="flex items-baseline justify-between gap-2">
                  {j.movie_id != null ? (
                    <Link
                      to="/movies/$movieId/analysis"
                      params={{ movieId: String(j.movie_id) }}
                      search={{ job: j.id }}
                      className="truncate text-sm font-medium underline-offset-4 hover:underline"
                    >
                      {j.movie_title ?? j.label ?? `Job #${j.id}`}
                    </Link>
                  ) : (
                    <p className="truncate text-sm font-medium">
                      {j.movie_title ?? j.label ?? `Job #${j.id}`}
                    </p>
                  )}
                  <span className="shrink-0 text-xs text-ink-subtle">
                    {j.status === 'queued' ? 'Queued' : eta(j.eta_s)}
                  </span>
                </div>
                <Meter
                  value={j.progress * 100}
                  label={`${j.movie_title ?? 'Job'} progress`}
                  size="sm"
                />
                <p className="text-xs text-ink-subtle">
                  {j.status === 'running'
                    ? `Stage: ${j.stage ?? 'starting'}`
                    : `Waiting for ${running[0]?.movie_title ?? 'the current job'}`}
                </p>
              </li>
            ))}
          </ul>
        )}
        <div className="border-t border-border p-2">
          <Button asChild variant="ghost" size="sm" className="w-full">
            <Link to="/analysis">Open Analysis Monitor</Link>
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** Toast when a job we saw running leaves the active list. */
function useCompletionToasts(jobs: Job[], loaded: boolean) {
  const prev = useRef<Map<number, Job> | null>(null);
  useEffect(() => {
    if (!loaded) return;
    const now = new Map(jobs.map((j) => [j.id, j]));
    if (prev.current) {
      for (const [id, j] of prev.current) {
        if (!now.has(id) && j.status === 'running') {
          toast.success('Analysis complete', {
            description: `${j.movie_title ?? `Job #${id}`} is ready to explore.`,
          });
        }
      }
    }
    prev.current = now;
  }, [jobs, loaded]);
}
