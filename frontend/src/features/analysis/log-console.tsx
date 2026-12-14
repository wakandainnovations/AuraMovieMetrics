import { ArrowDownToLine, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Badge, Button, Select } from '@/components/ui';
import type { JobEvent, LogLevel } from '@/lib/api';
import { cn } from '@/lib/cn';

const LEVEL_RANK: Record<LogLevel, number> = { debug: 0, info: 1, warning: 2, error: 3 };
const LEVEL_TAG: Record<LogLevel, { tag: string; cls: string }> = {
  debug: { tag: 'DBG', cls: 'text-ink-subtle' },
  info: { tag: 'INF', cls: 'text-ink-subtle' },
  warning: { tag: 'WRN', cls: 'text-warn' },
  error: { tag: 'ERR', cls: 'text-bad' },
};
type MinLevel = 'all' | 'warning' | 'error';

function time(ts: string): string {
  const d = new Date(ts);
  return d.toLocaleTimeString('en-GB', { hour12: false });
}

/**
 * Live log console: job + stage events and stage log lines. Follows the tail unless you scroll
 * up (then "Jump to latest"). Filter by level, or by stage (set from the DAG / stage list).
 */
export function LogConsole({
  events,
  stage,
  onClearStage,
  className,
}: {
  events: JobEvent[];
  stage: string | null;
  onClearStage: () => void;
  className?: string;
}) {
  const [minLevel, setMinLevel] = useState<MinLevel>('all');
  const [follow, setFollow] = useState(true);
  const box = useRef<HTMLDivElement>(null);

  const shown = useMemo(() => {
    const min = minLevel === 'all' ? 0 : LEVEL_RANK[minLevel];
    return events.filter(
      (e) => LEVEL_RANK[e.level] >= min && (!stage || e.stage === stage || e.kind === 'job'),
    );
  }, [events, minLevel, stage]);

  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [shown, follow]);

  const onScroll = () => {
    const el = box.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    if (atBottom !== follow) setFollow(atBottom);
  };

  const warnings = events.filter((e) => e.level === 'warning').length;
  const errors = events.filter((e) => e.level === 'error').length;

  return (
    <section aria-label="Job log" className={cn('flex min-h-0 flex-col', className)}>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-2.5">
        <h2 className="mr-auto text-sm font-semibold">Log</h2>
        {errors > 0 && (
          <Badge tone="bad" size="sm">
            {errors} error{errors > 1 ? 's' : ''}
          </Badge>
        )}
        {warnings > 0 && (
          <Badge tone="warn" size="sm">
            {warnings} warning{warnings > 1 ? 's' : ''}
          </Badge>
        )}
        {stage && (
          <Badge tone="accent" size="sm" className="pr-0.5">
            stage: {stage}
            <button
              type="button"
              onClick={onClearStage}
              aria-label="Show all stages"
              className="ml-0.5 grid size-4 place-items-center rounded-full hover:bg-accent/20"
            >
              <X aria-hidden className="size-3" />
            </button>
          </Badge>
        )}
        <Select<MinLevel>
          size="sm"
          label="Minimum log level"
          value={minLevel}
          onValueChange={setMinLevel}
          className="w-36"
          options={[
            { value: 'all', label: 'All levels' },
            { value: 'warning', label: 'Warnings +' },
            { value: 'error', label: 'Errors only' },
          ]}
        />
      </div>
      <div className="relative min-h-0 flex-1">
        <div
          ref={box}
          onScroll={onScroll}
          role="log"
          aria-live="off"
          aria-label="Log lines"
          tabIndex={0}
          className="h-full overflow-y-auto bg-base/60 px-4 py-3 font-mono text-xs leading-relaxed"
        >
          {shown.length === 0 ? (
            <p className="text-ink-subtle">
              {events.length ? 'No lines match the filter.' : 'Waiting for log lines…'}
            </p>
          ) : (
            <ol>
              {shown.map((e) => {
                const lvl = LEVEL_TAG[e.level];
                return (
                  <li
                    key={e.id}
                    className={cn(
                      'grid grid-cols-[auto_auto_minmax(0,1fr)] gap-x-2',
                      e.kind !== 'log' && 'text-ink',
                      e.level === 'error' && 'bg-bad/5',
                    )}
                  >
                    <time dateTime={e.ts} className="tabular text-ink-subtle">
                      {time(e.ts)}
                    </time>
                    <span className={cn('font-semibold', lvl.cls)}>{lvl.tag}</span>
                    <span
                      className={cn(
                        'break-words',
                        e.kind === 'log' ? 'text-ink-muted' : 'font-medium',
                        e.level === 'error' && 'text-bad',
                        e.level === 'warning' && 'text-warn',
                      )}
                    >
                      {e.stage && e.kind === 'log' && (
                        <span className="text-accent-fg">[{e.stage}] </span>
                      )}
                      {e.message}
                    </span>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
        {!follow && (
          <Button
            size="sm"
            variant="secondary"
            className="absolute bottom-3 right-4 shadow-2"
            onClick={() => setFollow(true)}
          >
            <ArrowDownToLine aria-hidden /> Jump to latest
          </Button>
        )}
      </div>
    </section>
  );
}
