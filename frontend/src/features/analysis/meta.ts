import {
  Ban,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  Clock,
  Cpu,
  HardDrive,
  Hourglass,
  LoaderCircle,
  SkipForward,
  Zap,
  type LucideIcon,
} from 'lucide-react';

import type { BadgeProps } from '@/components/ui';
import type { JobStatus, ResourceClass, StageStatus } from '@/lib/api';

type Tone = NonNullable<BadgeProps['tone']>;
interface Meta {
  label: string;
  icon: LucideIcon;
  tone: Tone;
  spin?: boolean;
}

/** Stage status: always icon + label (never color alone). */
export const STAGE_STATUS: Record<StageStatus, Meta> = {
  pending: { label: 'Pending', icon: CircleDashed, tone: 'neutral' },
  waiting: { label: 'Waiting', icon: Hourglass, tone: 'info' },
  running: { label: 'Running', icon: LoaderCircle, tone: 'accent', spin: true },
  done: { label: 'Done', icon: CircleCheck, tone: 'ok' },
  skipped: { label: 'Up to date', icon: SkipForward, tone: 'info' },
  failed: { label: 'Failed', icon: CircleAlert, tone: 'bad' },
  cancelled: { label: 'Cancelled', icon: Ban, tone: 'warn' },
};

export const JOB_STATUS: Record<JobStatus, Meta> = {
  queued: { label: 'Queued', icon: Clock, tone: 'info' },
  running: { label: 'Running', icon: LoaderCircle, tone: 'accent', spin: true },
  done: { label: 'Complete', icon: CircleCheck, tone: 'ok' },
  failed: { label: 'Failed', icon: CircleAlert, tone: 'bad' },
  cancelled: { label: 'Cancelled', icon: Ban, tone: 'warn' },
};

export const RESOURCE: Record<ResourceClass, { label: string; icon: LucideIcon; hint: string }> = {
  'gpu-heavy': { label: 'GPU', icon: Zap, hint: 'GPU-heavy: one at a time across workers' },
  cpu: { label: 'CPU', icon: Cpu, hint: 'CPU-bound' },
  io: { label: 'I/O', icon: HardDrive, hint: 'Disk / I/O-bound' },
};

export const KIND_LABEL: Record<string, string> = {
  analyze: 'Analysis',
  rerun_stage: 'Stage rerun',
  llm: 'LLM understanding',
  export: 'Export',
  studio: 'Studio',
  persona_rebuild: 'Personas',
};

/** "1h 02m", "3m 05s", "42s". */
export function formatDuration(s: number | null | undefined): string {
  if (s == null || !Number.isFinite(s)) return '—';
  const t = Math.max(0, Math.round(s));
  if (t < 60) return `${t}s`;
  const m = Math.floor(t / 60);
  if (m < 60) return `${m}m ${String(t % 60).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
}

export function formatEta(s: number | null | undefined): string {
  if (s == null) return 'estimating…';
  if (s < 5) return 'finishing…';
  return `${formatDuration(s)} left`;
}

export function formatBytes(n: number | null | undefined): string {
  if (n == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}
