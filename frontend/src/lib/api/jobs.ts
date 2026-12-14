import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { getJson, postJson } from './client';
import { jobKeys, movieKeys } from './movies';
import type { Job, JobDetail, JobEvent, MovieDetail, RerunRequest } from './types';

export const jobDetailKey = (id: number) => ['jobs', 'detail', id] as const;
export const movieDetailKey = (id: number) => ['movies', 'detail', id] as const;
export const jobListKey = (status: string, movieId?: number) =>
  ['jobs', 'list', status, movieId ?? null] as const;

export const fetchJob = (id: number) => getJson<JobDetail>(`/api/jobs/${id}`);
export const fetchJobs = (status = 'all', movieId?: number, limit = 50) =>
  getJson<{ items: Job[] }>('/api/jobs', { status, movie_id: movieId, limit });
export const fetchJobLogs = (id: number, after = 0, limit = 2000) =>
  getJson<{ items: JobEvent[]; last_id: number }>(`/api/jobs/${id}/logs`, { after, limit });
export const fetchMovie = (id: number) => getJson<MovieDetail>(`/api/movies/${id}`);
export const cancelJob = (id: number) => postJson<Job>(`/api/jobs/${id}/cancel`, {});
export const retryJob = (id: number) => postJson<Job>(`/api/jobs/${id}/retry`, {});
export const rerunStage = (movieId: number, body: RerunRequest) =>
  postJson<Job>(`/api/movies/${movieId}/rerun`, body);

const TERMINAL = new Set(['done', 'failed', 'cancelled']);
export const isTerminal = (status: string) => TERMINAL.has(status);

export function useMovie(id: number | undefined) {
  return useQuery({
    queryKey: movieDetailKey(id ?? -1),
    queryFn: () => fetchMovie(Number(id)),
    enabled: id != null && Number.isFinite(id),
    refetchInterval: (q) =>
      q.state.data && ['queued', 'analyzing'].includes(q.state.data.status) ? 3000 : false,
  });
}

/** Jobs list (all statuses by default) for the monitor's job picker; polls while any is active. */
export function useJobs(status = 'all', movieId?: number) {
  return useQuery({
    queryKey: jobListKey(status, movieId),
    queryFn: () => fetchJobs(status, movieId),
    refetchInterval: (q) => (q.state.data?.items.some((j) => !isTerminal(j.status)) ? 2000 : 10000),
  });
}

export function useJobActions() {
  const qc = useQueryClient();
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['jobs'] });
    void qc.invalidateQueries({ queryKey: movieKeys.all });
    void qc.invalidateQueries({ queryKey: jobKeys.active });
  };
  return {
    cancel: useMutation({ mutationFn: cancelJob, onSuccess: refresh }),
    retry: useMutation({ mutationFn: retryJob, onSuccess: refresh }),
    rerun: useMutation({
      mutationFn: (v: { movieId: number } & RerunRequest) =>
        rerunStage(v.movieId, { stage: v.stage, downstream: v.downstream ?? false }),
      onSuccess: refresh,
    }),
  };
}

export type StreamMode = 'connecting' | 'live' | 'polling' | 'closed';

const MAX_LOG_LINES = 5000;

interface StreamState {
  jobId: number | undefined;
  job: JobDetail | undefined;
  logs: JobEvent[];
  mode: StreamMode;
  error: string | null;
}
const initial = (jobId: number | undefined): StreamState => ({
  jobId,
  job: undefined,
  logs: [],
  mode: 'connecting',
  error: null,
});

/**
 * Live job state: the SSE stream `/api/jobs/:id/events` (snapshot + log events; the browser
 * reconnects and resumes after Last-Event-ID). Falls back to polling the detail + logs endpoints
 * where EventSource is unavailable (tests) or the stream keeps failing.
 */
export function useJobStream(jobId: number | undefined) {
  const qc = useQueryClient();
  const [state, setState] = useState<StreamState>(() => initial(jobId));
  const lastId = useRef(0);

  useEffect(() => {
    if (jobId == null) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let es: EventSource | undefined;
    lastId.current = 0;
    // Updates for this job only; a new jobId starts from a fresh state.
    const update = (fn: (s: StreamState) => Partial<StreamState>) =>
      setState((prev) => {
        const base = prev.jobId === jobId ? prev : initial(jobId);
        return { ...base, ...fn(base) };
      });

    const addLogs = (items: JobEvent[]) => {
      const fresh = items.filter((e) => e.id > lastId.current);
      if (!fresh.length) return;
      lastId.current = fresh.at(-1)?.id ?? lastId.current;
      update((s) => {
        const next = s.logs.concat(fresh);
        return { logs: next.length > MAX_LOG_LINES ? next.slice(-MAX_LOG_LINES) : next };
      });
    };
    const onSnapshot = (d: JobDetail) => {
      update((s) => {
        if (s.job && s.job.status !== d.status) {
          void qc.invalidateQueries({ queryKey: ['jobs'] });
          void qc.invalidateQueries({ queryKey: movieKeys.all });
        }
        return { job: d };
      });
      qc.setQueryData(jobDetailKey(d.id), d);
    };

    const poll = async () => {
      try {
        const [d, l] = await Promise.all([fetchJob(jobId), fetchJobLogs(jobId, lastId.current)]);
        if (cancelled) return;
        onSnapshot(d);
        addLogs(l.items);
        update(() => ({ error: null }));
        if (isTerminal(d.status)) {
          update(() => ({ mode: 'closed' }));
          return;
        }
      } catch (e) {
        if (cancelled) return;
        update(() => ({ error: e instanceof Error ? e.message : 'Could not load the job' }));
      }
      timer = setTimeout(() => void poll(), 1500);
    };
    const startPolling = () => {
      update(() => ({ mode: 'polling' }));
      void poll();
    };

    if (typeof window.EventSource !== 'function') {
      startPolling();
    } else {
      let failures = 0;
      es = new EventSource(`/api/jobs/${jobId}/events`);
      es.addEventListener('open', () => {
        failures = 0;
        update(() => ({ mode: 'live', error: null }));
      });
      es.addEventListener('snapshot', (ev) =>
        onSnapshot(JSON.parse((ev as MessageEvent<string>).data) as JobDetail),
      );
      es.addEventListener('log', (ev) =>
        addLogs([JSON.parse((ev as MessageEvent<string>).data) as JobEvent]),
      );
      es.addEventListener('end', () => {
        es?.close();
        update(() => ({ mode: 'closed' }));
      });
      es.addEventListener('error', () => {
        if (es?.readyState === EventSource.CLOSED || ++failures >= 3) {
          es?.close();
          if (!cancelled) startPolling();
        }
      });
    }
    return () => {
      cancelled = true;
      es?.close();
      if (timer) clearTimeout(timer);
    };
  }, [jobId, qc]);

  const current = state.jobId === jobId ? state : initial(jobId);
  return { job: current.job, logs: current.logs, mode: current.mode, error: current.error };
}
