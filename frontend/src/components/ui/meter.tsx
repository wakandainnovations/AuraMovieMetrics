import { cn } from '@/lib/cn';

export interface MeterProps {
  value: number;
  max?: number;
  label: string;
  /** Show "label … value" above the bar. */
  showLabel?: boolean;
  /** CSS color of the fill; defaults to the accent. */
  color?: string;
  format?: (v: number, max: number) => string;
  size?: 'sm' | 'md';
  className?: string;
}

/** Horizontal bar for a bounded value (progress, confidence, share). Value is always in text. */
export function Meter({
  value,
  max = 100,
  label,
  showLabel,
  color,
  format,
  size = 'md',
  className,
}: MeterProps) {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  const text = format ? format(value, max) : `${Math.round(pct)}%`;
  return (
    <div className={cn('w-full', className)}>
      {showLabel && (
        <div className="mb-1.5 flex items-baseline justify-between gap-2 text-xs">
          <span className="text-ink-muted">{label}</span>
          <span className="tabular font-mono text-ink">{text}</span>
        </div>
      )}
      <div
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={text}
        className={cn('overflow-hidden rounded-full bg-surface-3', size === 'sm' ? 'h-1' : 'h-1.5')}
      >
        <div
          className="h-full rounded-full transition-[width] duration-slow ease-out"
          style={{ width: `${pct}%`, backgroundColor: color ?? 'rgb(var(--accent))' }}
        />
      </div>
    </div>
  );
}
