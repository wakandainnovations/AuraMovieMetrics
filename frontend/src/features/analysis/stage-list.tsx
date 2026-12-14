import { RotateCcw } from 'lucide-react';

import {
  Badge,
  Button,
  Meter,
  Popover,
  PopoverClose,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui';
import type { StageState } from '@/lib/api';
import { cn } from '@/lib/cn';

import { formatDuration, formatEta, RESOURCE, STAGE_STATUS } from './meta';

const BAR_COLOR: Partial<Record<StageState['status'], string>> = {
  failed: 'rgb(var(--bad))',
  done: 'rgb(var(--ok))',
  skipped: 'rgb(var(--info) / 0.7)',
};

/** Per-stage progress bars with runtime, peak memory, attempts, ETA and rerun actions. */
export function StageList({
  stages,
  selected,
  onSelect,
  canRerun,
  rerunDisabledReason,
  onRerun,
}: {
  stages: StageState[];
  selected: string | null;
  onSelect: (name: string | null) => void;
  canRerun: boolean;
  rerunDisabledReason?: string;
  onRerun: (stage: string, downstream: boolean) => void;
}) {
  return (
    <ul className="divide-y divide-border" aria-label="Stage progress">
      {stages.map((s) => {
        const meta = STAGE_STATUS[s.status];
        const Icon = meta.icon;
        const res = RESOURCE[s.resource];
        const isSel = selected === s.name;
        return (
          <li
            key={s.name}
            className={cn(
              'grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-2 px-5 py-3.5 transition-colors duration-fast',
              isSel && 'bg-accent/[0.06]',
            )}
          >
            <div className="min-w-0 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="truncate rounded text-sm font-semibold text-ink underline-offset-4 hover:underline"
                  onClick={() => onSelect(isSel ? null : s.name)}
                  aria-pressed={isSel}
                  title="Show this stage's log"
                >
                  {s.label}
                </button>
                <Badge tone={meta.tone} size="sm">
                  <Icon aria-hidden className={meta.spin ? 'animate-spin' : undefined} />
                  {meta.label}
                </Badge>
                <span className="text-2xs text-ink-subtle" title={res.hint}>
                  {res.label} · v{s.version}
                  {s.forced && ' · forced'}
                </span>
              </div>
              <Meter
                value={['done', 'skipped'].includes(s.status) ? 100 : s.progress * 100}
                label={`${s.label} progress`}
                size="sm"
                {...(BAR_COLOR[s.status] ? { color: BAR_COLOR[s.status] } : {})}
              />
              <p className="truncate text-xs text-ink-muted">
                {s.status === 'running' || s.status === 'waiting'
                  ? (s.message ?? s.description)
                  : s.status === 'skipped'
                    ? 'Reused: same version and config as an earlier run'
                    : s.description}
              </p>
              {s.error && (
                <p className="break-words rounded-md bg-bad/10 px-2 py-1 font-mono text-2xs text-bad">
                  {s.error}
                </p>
              )}
            </div>
            <div className="flex flex-col items-end justify-between gap-1 text-right">
              <dl className="tabular grid grid-cols-[auto_auto] gap-x-2 font-mono text-2xs text-ink-subtle">
                <dt className="sr-only">Progress</dt>
                <dd className="col-span-2 text-sm text-ink">
                  {['done', 'skipped'].includes(s.status)
                    ? '100%'
                    : `${Math.round(s.progress * 100)}%`}
                </dd>
                {s.status === 'running' ? (
                  <>
                    <dt>eta</dt>
                    <dd>{formatEta(s.eta_s)}</dd>
                  </>
                ) : null}
                <dt>time</dt>
                <dd>{formatDuration(s.runtime_s)}</dd>
                <dt>peak</dt>
                <dd>{s.peak_rss_mb != null ? `${Math.round(s.peak_rss_mb)} MB` : '—'}</dd>
                {s.attempts > 1 && (
                  <>
                    <dt>tries</dt>
                    <dd className="text-warn">{s.attempts}</dd>
                  </>
                )}
              </dl>
              <RerunMenu
                stage={s}
                disabled={!canRerun}
                disabledReason={rerunDisabledReason}
                onRerun={onRerun}
              />
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function RerunMenu({
  stage,
  disabled,
  disabledReason,
  onRerun,
}: {
  stage: StageState;
  disabled: boolean;
  disabledReason?: string | undefined;
  onRerun: (stage: string, downstream: boolean) => void;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          title={disabled ? disabledReason : undefined}
          aria-label={`Rerun ${stage.label}`}
          className="h-7 px-2 text-xs"
        >
          <RotateCcw aria-hidden /> Rerun
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64 p-2">
        <p className="px-2 pb-2 pt-1 text-xs text-ink-muted">
          Run <span className="font-medium text-ink">{stage.label}</span> again, even if it is up to
          date.
        </p>
        <PopoverClose asChild>
          <Button
            variant="ghost"
            size="sm"
            className="w-full justify-start"
            onClick={() => onRerun(stage.name, false)}
          >
            Only this stage
          </Button>
        </PopoverClose>
        <PopoverClose asChild>
          <Button
            variant="ghost"
            size="sm"
            className="w-full justify-start"
            onClick={() => onRerun(stage.name, true)}
          >
            This stage and everything downstream
          </Button>
        </PopoverClose>
      </PopoverContent>
    </Popover>
  );
}
