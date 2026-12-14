import { useId, useMemo } from 'react';

import { cn } from '@/lib/cn';

export interface SparklineProps {
  data: readonly number[];
  width?: number;
  height?: number;
  /** CSS color; defaults to the accent. */
  color?: string;
  /** Accessible summary, e.g. "Engagement over runtime, peak 92 at 2:01:00". */
  label: string;
  fill?: boolean;
  /** Mark the max point. */
  showPeak?: boolean;
  className?: string;
}

/** Tiny trend line: 2px stroke, optional soft area, peak marker. Decorative unless labelled. */
export function Sparkline({
  data,
  width = 120,
  height = 32,
  color = 'rgb(var(--accent-fg))',
  label,
  fill = true,
  showPeak = true,
  className,
}: SparklineProps) {
  const gid = useId();
  const { line, area, peak } = useMemo(() => {
    if (data.length < 2) return { line: '', area: '', peak: null };
    const min = Math.min(...data);
    const max = Math.max(...data);
    const span = max - min || 1;
    const pad = 3;
    const pts = data.map(
      (d, i) =>
        [
          (i / (data.length - 1)) * width,
          pad + (1 - (d - min) / span) * (height - pad * 2),
        ] as const,
    );
    const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join('');
    const area = `${line}L${width},${height}L0,${height}Z`;
    const pi = data.indexOf(max);
    return { line, area, peak: pts[pi] ?? null };
  }, [data, width, height]);

  return (
    <svg
      role="img"
      aria-label={label}
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={cn('overflow-visible', className)}
    >
      <defs>
        <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity={0.28} />
          <stop offset="100%" stopColor={color} stopOpacity={0} />
        </linearGradient>
      </defs>
      {fill && <path d={area} fill={`url(#${gid})`} />}
      <path
        d={line}
        fill="none"
        stroke={color}
        strokeWidth={2}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      {showPeak && peak && (
        <circle
          cx={peak[0]}
          cy={peak[1]}
          r={3}
          fill={color}
          stroke="rgb(var(--surface-1))"
          strokeWidth={2}
        />
      )}
    </svg>
  );
}
