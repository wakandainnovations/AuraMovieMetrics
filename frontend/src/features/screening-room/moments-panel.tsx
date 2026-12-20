import {
  Clapperboard,
  CornerDownRight,
  MessageSquareQuote,
  Music,
  Sparkles,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Skeleton } from '@/components/ui';
import { reactionMeta } from '@/features/audience/reactions';
import { usePlaybackDerived, usePlayer } from '@/features/player/context';
import type { PlayerController } from '@/features/player/controller';
import { MOMENT_CATEGORIES, useMoments, type Moment, type MomentCategory } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';

import { useScreening } from './context';
import { PanelEmpty, registerPanel } from './rail';

/* Moments feed (P16): reaction peaks, punch lines, BGM drops, scene-type entries and song starts
 * in one time-sorted list (GET /moments). Each row jumps there (with a short pre-roll so you see it
 * arrive); the moment just played is highlighted and the list keeps it in view. ; and ' step to
 * the previous / next moment from anywhere in the room. */

export const CATEGORY_META: Record<MomentCategory, { label: string; icon: LucideIcon }> = {
  reaction: { label: 'Reactions', icon: Sparkles },
  line: { label: 'Lines', icon: MessageSquareQuote },
  bgm_drop: { label: 'BGM drops', icon: Zap },
  scene: { label: 'Scenes', icon: Clapperboard },
  song: { label: 'Songs', icon: Music },
};

/** Index of the last moment at or before t (−1 before the first). */
export function lastMomentAt(items: Moment[], t: number): number {
  let lo = 0;
  let hi = items.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if ((items[mid]?.t ?? Infinity) <= t + 1e-3) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return ans;
}

/**
 * The moment to jump to from t in direction `dir`. "Next" is the first moment more than the
 * pre-roll ahead (so pressing it twice moves on); "previous" skips the one just jumped to.
 */
export function neighbourMoment(
  items: Moment[],
  t: number,
  dir: -1 | 1,
  preroll: number,
): Moment | null {
  if (dir > 0) return items.find((m) => jumpTarget(m, preroll) > t + 0.25) ?? null;
  for (let i = items.length - 1; i >= 0; i--) {
    const m = items[i];
    if (m && jumpTarget(m, preroll) < t - 0.75) return m;
  }
  return null;
}

/** Scenes and songs start exactly at their first frame; point events get the pre-roll. */
export function jumpTarget(m: Moment, preroll: number): number {
  return Math.max(0, m.category === 'scene' || m.category === 'song' ? m.t : m.t - preroll);
}

const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();

export function jumpTo(player: PlayerController, m: Moment, preroll: number): void {
  player.seekStart(jumpTarget(m, preroll));
}

function glyph(m: Moment) {
  if (m.category === 'reaction')
    return (
      <span aria-hidden className="grid size-5 place-items-center text-sm leading-none">
        {reactionMeta(m.kind).glyph}
      </span>
    );
  const Icon = CATEGORY_META[m.category].icon;
  return <Icon aria-hidden className="size-4 text-ink-muted" />;
}

export function MomentsPanel() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const q = useMoments(movieId);
  const [off, setOff] = useState<Partial<Record<MomentCategory, boolean>>>({});
  const items = useMemo(() => (q.data?.items ?? []).filter((m) => !off[m.category]), [q.data, off]);
  const cur = usePlaybackDerived((t) => lastMomentAt(items, t), 4, [items]);
  const listRef = useRef<HTMLDivElement>(null);
  // A 3 h film can have hundreds of moments: only the rows in view are mounted.
  // TanStack Virtual returns fresh functions each render; React Compiler skips this component.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virt = useVirtualizer({
    count: items.length,
    getScrollElement: () => listRef.current,
    estimateSize: () => 44,
    overscan: 6,
    initialRect: { width: 300, height: 288 },
  });
  // keep the current moment in view by scrolling the list only (never the rail around it)
  useEffect(() => {
    const list = listRef.current;
    if (!list || cur < 0) return;
    const row = virt.measurementsCache[cur];
    if (!row) return;
    if (row.start < list.scrollTop || row.end > list.scrollTop + list.clientHeight)
      list.scrollTo({ top: Math.max(0, row.start - list.clientHeight / 3) });
  }, [cur, virt]);

  if (q.isLoading)
    return (
      <div className="space-y-1.5" aria-busy>
        {[0, 1, 2].map((k) => (
          <Skeleton key={k} className="h-9" />
        ))}
      </div>
    );
  if (q.isError)
    return <p className="text-xs text-bad">Could not load the moments feed. Try reloading.</p>;
  const all = q.data?.items ?? [];
  if (!all.length)
    return (
      <PanelEmpty icon={Sparkles} prompt="P13–P15 (reactions, line impact, scene types, songs)">
        Reaction peaks, punch lines, BGM drops and scene entries, with jump-to buttons.
      </PanelEmpty>
    );
  const counts = q.data?.counts ?? { reaction: 0, line: 0, bgm_drop: 0, scene: 0, song: 0 };
  const preroll = q.data?.preroll_s ?? 2;
  return (
    <div className="space-y-2">
      <div role="group" aria-label="Show moment types" className="flex flex-wrap gap-1">
        {MOMENT_CATEGORIES.filter((c) => counts[c]).map((c) => {
          const on = !off[c];
          const Icon = CATEGORY_META[c].icon;
          return (
            <button
              key={c}
              type="button"
              aria-pressed={on}
              onClick={() => setOff((o) => ({ ...o, [c]: on }))}
              className={cn(
                'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs ring-1 transition-colors duration-fast',
                on
                  ? 'bg-surface-3 text-ink ring-border-strong'
                  : 'text-ink-subtle ring-border hover:text-ink-muted',
              )}
            >
              <Icon aria-hidden className="size-3" />
              {CATEGORY_META[c].label}
              <span className="tabular font-mono text-ink-subtle">{counts[c]}</span>
            </button>
          );
        })}
      </div>
      <div ref={listRef} className="max-h-72 overflow-y-auto pr-1">
        <ol aria-label="Moments" className="relative" style={{ height: virt.getTotalSize() }}>
          {virt.getVirtualItems().map((v) => {
            const m = items[v.index];
            if (!m) return null;
            const i = v.index;
            return (
              <li
                key={`${m.category}:${m.ref ?? m.t}:${i}`}
                data-idx={i}
                data-index={i}
                ref={virt.measureElement}
                aria-setsize={items.length}
                aria-posinset={i + 1}
                className="absolute inset-x-0 top-0 pb-0.5"
                style={{ transform: `translateY(${v.start}px)` }}
              >
                <button
                  type="button"
                  onClick={() => jumpTo(player, m, preroll)}
                  aria-current={i === cur ? 'true' : undefined}
                  title={m.why}
                  className={cn(
                    'group flex w-full items-start gap-2 rounded-lg px-1.5 py-1 text-left transition-colors duration-fast hover:bg-surface-2',
                    i === cur && 'bg-surface-2 ring-1 ring-accent/40',
                  )}
                >
                  <span className="sr-only">Jump to </span>
                  <span className="mt-0.5 shrink-0">{glyph(m)}</span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline gap-2">
                      <span className="truncate text-xs font-medium text-ink">
                        {sentence(m.label)}
                      </span>
                      <StrengthDots v={m.strength} />
                    </span>
                    {m.category === 'line' && m.data.text ? (
                      <span className="line-clamp-2 text-2xs text-ink-muted">
                        {m.data.speaker ? `${m.data.speaker}: ` : ''}“{m.data.text}”
                      </span>
                    ) : (
                      <span className="line-clamp-1 text-2xs text-ink-subtle">{m.why}</span>
                    )}
                  </span>
                  <span className="tabular mt-0.5 shrink-0 font-mono text-2xs text-ink-muted group-hover:text-ink">
                    {formatTimecode(m.t)}
                  </span>
                  <CornerDownRight
                    aria-hidden
                    className="mt-0.5 size-3 shrink-0 text-ink-subtle opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
                  />
                </button>
              </li>
            );
          })}
        </ol>
      </div>
      <p className="text-2xs text-ink-subtle">
        <kbd className="font-mono">;</kbd> / <kbd className="font-mono">'</kbd> previous / next
        moment
      </p>
    </div>
  );
}

function StrengthDots({ v }: { v: number }) {
  const n = Math.max(1, Math.min(3, Math.ceil(v * 3)));
  return (
    <span aria-hidden className="flex shrink-0 gap-0.5">
      {[1, 2, 3].map((k) => (
        <span
          key={k}
          aria-hidden
          className={cn('size-1 rounded-full', k <= n ? 'bg-accent-fg' : 'bg-border-strong')}
        />
      ))}
    </span>
  );
}

registerPanel({
  id: 'moments',
  title: 'Moments',
  icon: Sparkles,
  component: MomentsPanel,
  order: 2.5,
});
