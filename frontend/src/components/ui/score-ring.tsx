import { useEffect, useRef, useState } from 'react';

import { cn } from '@/lib/cn';
import { useReducedMotion } from '@/lib/store';

export interface ScoreRingProps {
  /** 0–`max`, or null for "not scored yet". */
  value: number | null;
  /** The top of the scale: 100 (scores) or 10 (the movie rating, shown with one decimal). */
  max?: number;
  size?: number;
  stroke?: number;
  label?: string;
  className?: string;
  /** Show the band's word under the number. Rings under 72 px have no room and leave it out. */
  showLabel?: boolean;
}

/** Score band → token. Bands are a UI convention (docs/DESIGN.md), the number is always shown. */
export function scoreTone(v: number): { color: string; band: string } {
  if (v >= 80) return { color: 'rgb(var(--ok))', band: 'Excellent' };
  if (v >= 65) return { color: 'rgb(var(--accent-fg))', band: 'Good' };
  if (v >= 50) return { color: 'rgb(var(--warn))', band: 'Mixed' };
  return { color: 'rgb(var(--bad))', band: 'Weak' };
}

/** Animated 0–100 (or 0–`max`) ring with a number ticker. Respects reduced motion. */
export function ScoreRing({
  value,
  max = 100,
  size = 56,
  stroke,
  label = 'Overall rating',
  className,
  showLabel,
}: ScoreRingProps) {
  const reduced = useReducedMotion();
  const shown = useAnimatedNumber(value ?? 0, reduced ? 0 : 900);
  const sw = stroke ?? Math.max(3, Math.round(size / 12));
  const r = (size - sw) / 2;
  const circ = 2 * Math.PI * r;
  const pct = (x: number) => Math.max(0, Math.min(100, (100 * x) / max));
  const v = value == null ? 0 : Math.max(0, Math.min(max, value));
  const tone = scoreTone(pct(v));
  const fmt = (x: number) => (max <= 10 ? x.toFixed(1) : String(Math.round(x)));
  const fontSize = Math.round(size * (showLabel ? 0.3 : 0.34));

  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={value ?? undefined}
      aria-valuetext={value == null ? 'Not scored yet' : `${fmt(v)} of ${max}, ${tone.band}`}
      className={cn('relative inline-grid shrink-0 place-items-center', className)}
      style={{ width: size, height: size }}
    >
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        className="-rotate-90"
        aria-hidden
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={sw}
          className="stroke-surface-3"
        />
        {value != null && (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            strokeWidth={sw}
            strokeLinecap="round"
            stroke={tone.color}
            strokeDasharray={circ}
            strokeDashoffset={circ * (1 - pct(shown) / 100)}
          />
        )}
      </svg>
      <span
        className="absolute inset-0 flex flex-col items-center justify-center leading-none"
        aria-hidden
      >
        <span className="tabular font-mono font-semibold text-ink" style={{ fontSize }}>
          {value == null ? '—' : fmt(shown)}
        </span>
        {showLabel && size >= 72 && (
          <span className="mt-1 text-2xs uppercase tracking-wider text-ink-subtle">
            {value == null ? 'pending' : tone.band}
          </span>
        )}
      </span>
    </div>
  );
}

/** Ease-out tween towards `target`; returns `target` directly when duration is 0. */
export function useAnimatedNumber(target: number, duration: number): number {
  const [value, setValue] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    if (!duration) {
      from.current = target;
      return;
    }
    const start = performance.now();
    const v0 = from.current;
    let raf = 0;
    const step = (t: number) => {
      const p = Math.min(1, (t - start) / duration);
      const eased = 1 - (1 - p) ** 3;
      const v = v0 + (target - v0) * eased;
      from.current = v;
      setValue(v);
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, duration]);
  return duration ? value : target;
}
