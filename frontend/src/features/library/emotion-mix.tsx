import { EMOTION_BY_ID, EMOTION_STACK_ORDER } from '@/design/emotions';
import { EmotionIcon } from '@/components/ui';
import type { EmotionShare } from '@/lib/api';
import { cn } from '@/lib/cn';

/**
 * Dominant audience emotions as a thin stacked bar (fixed stack order, 2px surface gaps) with the
 * top families named beside it, so identity never rests on color alone.
 */
export function EmotionMix({
  shares,
  className,
  labels = 2,
}: {
  shares: EmotionShare[];
  className?: string;
  labels?: number;
}) {
  if (!shares.length) return null;
  const total = shares.reduce((a, s) => a + s.share, 0) || 1;
  const ordered = [...shares].sort(
    (a, b) => EMOTION_STACK_ORDER.indexOf(a.family) - EMOTION_STACK_ORDER.indexOf(b.family),
  );
  const top = [...shares].sort((a, b) => b.share - a.share).slice(0, labels);
  const summary = top
    .map((s) => `${EMOTION_BY_ID[s.family].label} ${Math.round(s.share * 100)}%`)
    .join(', ');
  return (
    <div
      className={cn('space-y-1.5', className)}
      role="img"
      aria-label={`Dominant audience emotions: ${summary}`}
    >
      <div className="flex h-1.5 gap-[2px] overflow-hidden rounded-full" aria-hidden>
        {ordered.map((s) => (
          <span
            key={s.family}
            className="h-full first:rounded-l-full last:rounded-r-full"
            style={{
              width: `${(s.share / total) * 100}%`,
              backgroundColor: `rgb(var(--emo-${s.family}))`,
            }}
          />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-2xs text-ink-muted" aria-hidden>
        {top.map((s) => (
          <span key={s.family} className="inline-flex items-center gap-1">
            <EmotionIcon
              family={s.family}
              className="size-3"
              style={{ color: `rgb(var(--emo-${s.family}))` }}
            />
            {EMOTION_BY_ID[s.family].label.split(' / ')[0]}
            <span className="tabular font-mono text-ink-subtle">{Math.round(s.share * 100)}%</span>
          </span>
        ))}
      </div>
    </div>
  );
}
