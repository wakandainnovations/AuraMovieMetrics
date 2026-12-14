import { RotateCcw } from 'lucide-react';

import type { StageState } from '@/lib/api';
import { cn } from '@/lib/cn';

import { layoutDag, NODE_H, NODE_W } from './dag-layout';
import { formatDuration, formatEta, RESOURCE, STAGE_STATUS } from './meta';

const EDGE_CLASS: Record<string, string> = {
  done: 'stroke-ok/60',
  active: 'stroke-accent dag-flow',
  failed: 'stroke-bad/70',
  idle: 'stroke-border-strong',
};

function edgeState(from: StageState, to: StageState): keyof typeof EDGE_CLASS {
  if (to.status === 'failed' || from.status === 'failed') return 'failed';
  if (to.status === 'running' || to.status === 'waiting') return 'active';
  if (['done', 'skipped'].includes(from.status) && ['done', 'skipped'].includes(to.status))
    return 'done';
  return 'idle';
}

function stageSummary(s: StageState): string {
  const meta = STAGE_STATUS[s.status];
  const parts = [`${s.label}: ${meta.label}`];
  if (s.status === 'running') parts.push(`${Math.round(s.progress * 100)}%`, formatEta(s.eta_s));
  if (s.status === 'done' && s.runtime_s != null) parts.push(`took ${formatDuration(s.runtime_s)}`);
  if (s.message && s.status !== 'done') parts.push(s.message);
  if (s.error) parts.push(s.error);
  return parts.join(', ');
}

/**
 * The job's stage DAG: nodes in dependency columns, bezier connectors behind them. A running stage
 * pulses and its incoming edges flow; every node is a button (selects the stage: filters the log
 * and opens its details). Status is icon + label + color.
 */
export function StageDag({
  stages,
  edges,
  selected,
  onSelect,
}: {
  stages: StageState[];
  edges: [string, string][];
  selected: string | null;
  onSelect: (name: string | null) => void;
}) {
  const layout = layoutDag(stages, edges);
  return (
    <div className="overflow-x-auto pb-2">
      <div
        className="relative mx-auto"
        style={{ width: layout.width, height: layout.height, minWidth: layout.width }}
      >
        <svg
          className="pointer-events-none absolute inset-0 overflow-visible"
          width={layout.width}
          height={layout.height}
          aria-hidden
        >
          {layout.edges.map(({ from, to }) => {
            const x1 = from.x + NODE_W;
            const y1 = from.y + NODE_H / 2;
            const x2 = to.x;
            const y2 = to.y + NODE_H / 2;
            const mid = (x1 + x2) / 2;
            const state = edgeState(from.node, to.node);
            return (
              <path
                key={`${from.node.name}-${to.node.name}`}
                d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`}
                className={cn('fill-none transition-colors duration-base', EDGE_CLASS[state])}
                strokeWidth={2}
                strokeLinecap="round"
                data-state={state}
              />
            );
          })}
        </svg>
        <ol aria-label="Pipeline stages" className="contents">
          {layout.nodes.map(({ node: s, x, y }) => (
            <li key={s.name} className="absolute" style={{ left: x, top: y }}>
              <DagNode
                stage={s}
                selected={selected === s.name}
                onClick={() => onSelect(selected === s.name ? null : s.name)}
              />
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

function DagNode({
  stage: s,
  selected,
  onClick,
}: {
  stage: StageState;
  selected: boolean;
  onClick: () => void;
}) {
  const meta = STAGE_STATUS[s.status];
  const Icon = meta.icon;
  const res = RESOURCE[s.resource];
  const ResIcon = res.icon;
  const running = s.status === 'running';
  const pct = Math.round(s.progress * 100);
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={selected}
      aria-label={stageSummary(s)}
      data-status={s.status}
      className={cn(
        'group relative flex flex-col justify-between overflow-hidden rounded-xl bg-surface-2 p-3 text-left ring-1 transition-[box-shadow,transform,background-color] duration-base ease-out hover:-translate-y-0.5 hover:bg-surface-3 motion-reduce:hover:translate-y-0',
        selected ? 'ring-2 ring-accent-fg' : 'ring-border',
        s.status === 'failed' && !selected && 'ring-bad/60',
        running && !selected && 'ring-accent/70 shadow-2',
        (s.status === 'pending' || s.status === 'cancelled') && 'opacity-75',
      )}
      style={{ width: NODE_W, height: NODE_H }}
    >
      {running && (
        <span
          aria-hidden
          className="absolute inset-0 animate-pulse rounded-xl bg-accent/[0.06] motion-reduce:animate-none"
        />
      )}
      <span className="relative flex items-start justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2">
          <Icon
            aria-hidden
            className={cn(
              'size-4 shrink-0',
              meta.spin && 'animate-spin',
              {
                neutral: 'text-ink-subtle',
                info: 'text-info',
                accent: 'text-accent-fg',
                ok: 'text-ok',
                bad: 'text-bad',
                warn: 'text-warn',
                outline: 'text-ink-muted',
              }[meta.tone],
            )}
          />
          <span className="truncate text-sm font-semibold text-ink">{s.label}</span>
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 rounded-md bg-surface-1 px-1.5 py-0.5 text-2xs text-ink-muted ring-1 ring-border">
          <ResIcon aria-hidden className="size-3" />
          {res.label}
        </span>
      </span>
      <span className="relative space-y-1.5">
        <span className="flex items-baseline justify-between gap-2 text-xs">
          <span className="truncate text-ink-muted">
            {meta.label}
            {s.forced && s.status !== 'skipped' && (
              <span className="ml-1 inline-flex items-center gap-0.5 text-ink-subtle">
                · <RotateCcw aria-hidden className="size-3" /> rerun
              </span>
            )}
            {s.attempts > 1 && <span className="ml-1 text-warn">· try {s.attempts}</span>}
          </span>
          <span className="tabular shrink-0 font-mono text-ink-subtle">
            {running
              ? `${pct}%`
              : s.status === 'done' || s.status === 'failed'
                ? formatDuration(s.runtime_s)
                : `v${s.version}`}
          </span>
        </span>
        <span className="block h-1 overflow-hidden rounded-full bg-surface-1" aria-hidden>
          <span
            className={cn(
              'block h-full rounded-full transition-[width] duration-slow ease-out',
              s.status === 'failed'
                ? 'bg-bad'
                : s.status === 'done'
                  ? 'bg-ok'
                  : s.status === 'skipped'
                    ? 'bg-info/70'
                    : 'bg-accent',
              running && 'progress-sheen',
            )}
            style={{
              width: `${['done', 'skipped'].includes(s.status) ? 100 : Math.max(running ? 2 : 0, pct)}%`,
            }}
          />
        </span>
      </span>
    </button>
  );
}
