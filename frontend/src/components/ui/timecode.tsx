import { formatTimecode } from '@/lib/format';
import { cn } from '@/lib/cn';

export interface TimecodeProps {
  seconds: number;
  fps?: number;
  forceHours?: boolean;
  /** Make it a seek button. */
  onSeek?: (seconds: number) => void;
  className?: string;
}

/** Tabular mono timecode; optionally a button that seeks the player. */
export function Timecode({ seconds, fps, forceHours, onSeek, className }: TimecodeProps) {
  const text = formatTimecode(seconds, {
    ...(fps ? { fps } : {}),
    ...(forceHours ? { forceHours } : {}),
  });
  const cls = cn('tabular font-mono text-xs text-ink-muted', className);
  if (onSeek)
    return (
      <button
        type="button"
        onClick={() => onSeek(seconds)}
        aria-label={`Seek to ${text}`}
        className={cn(
          cls,
          'rounded px-1 transition-colors duration-fast hover:bg-surface-2 hover:text-accent-fg',
        )}
      >
        {text}
      </button>
    );
  return (
    <time dateTime={`PT${Math.max(0, seconds).toFixed(2)}S`} className={cls}>
      {text}
    </time>
  );
}
