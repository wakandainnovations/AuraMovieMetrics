import { useEffect, useRef, useState } from 'react';

import { EMOTION_ICONS } from '@/components/ui/emotion-icon';
import {
  EMOTION_BY_ID,
  EMOTION_FAMILIES,
  emotionColor,
  type EmotionFamilyId,
} from '@/design/emotions';
import { cn } from '@/lib/cn';
import { useReducedMotion } from '@/lib/store';
import { useTheme } from '@/lib/theme';

/** The expressed families (boredom is audience-only), in taxonomy order around the radar. */
export const RADAR_FAMILIES: readonly EmotionFamilyId[] = EMOTION_FAMILIES.filter(
  (f) => !f.audienceOnly,
).map((f) => f.id);

const TWEEN_MS = 400;

/** Values glide to their new targets (ease-out); reduced motion (or no rAF) shows the target. */
export function useTween(target: number[], ms = TWEEN_MS): number[] {
  const reduced = useReducedMotion() || typeof requestAnimationFrame !== 'function';
  const [vals, setVals] = useState(target);
  const from = useRef(target);
  const cur = useRef(target);
  const key = target.map((v) => v.toFixed(3)).join(',');
  useEffect(() => {
    if (reduced) {
      cur.current = target;
      return;
    }
    from.current = cur.current;
    const t0 = performance.now();
    let raf = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / ms);
      const e = 1 - (1 - k) ** 3;
      const next = target.map((v, i) => (from.current[i] ?? 0) + (v - (from.current[i] ?? 0)) * e);
      cur.current = next;
      setVals(next);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the rounded values
  }, [key, reduced, ms]);
  return reduced || vals.length !== target.length ? target : vals;
}

export interface RadarProps {
  values: Partial<Record<EmotionFamilyId, number>>;
  /** The family whose nuances are shown (highlighted axis). */
  selected: EmotionFamilyId | null;
  onSelect: (f: EmotionFamilyId) => void;
  /** Outer ring value; values are drawn relative to it (default: max(0.5, max value)). */
  scale?: number;
  size?: number;
}

const pct = (v: number) => `${Math.round(v * 100)}%`;

/**
 * An animated radar of the expressed families. Each axis label is a button (icon + label, the
 * secondary encoding) that selects the family; arrow keys move between axes.
 */
export function EmotionRadar({ values, selected, onSelect, scale, size = 232 }: RadarProps) {
  const theme = useTheme();
  const raw = RADAR_FAMILIES.map((f) => Math.max(0, values[f] ?? 0));
  const vals = useTween(raw);
  const max = scale ?? Math.max(0.5, ...raw);
  const c = size / 2;
  const R = c - 46;
  const n = RADAR_FAMILIES.length;
  const ang = (i: number) => -Math.PI / 2 + (i * 2 * Math.PI) / n;
  const pt = (i: number, r: number) =>
    [c + r * Math.cos(ang(i)), c + r * Math.sin(ang(i))] as const;
  const poly = vals.map((v, i) => pt(i, (Math.min(v, max) / max) * R).join(',')).join(' ');
  const top = RADAR_FAMILIES[raw.indexOf(Math.max(...raw))] ?? 'joy';
  const fill = emotionColor(selected ?? top, theme);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  const onKey = (e: React.KeyboardEvent, i: number) => {
    const d =
      e.key === 'ArrowRight' || e.key === 'ArrowDown'
        ? 1
        : e.key === 'ArrowLeft' || e.key === 'ArrowUp'
          ? -1
          : 0;
    if (!d) return;
    e.preventDefault();
    e.stopPropagation(); // the Screening Room uses arrows for frame steps
    buttons.current[(i + d + n) % n]?.focus();
  };

  return (
    <div className="relative mx-auto" style={{ width: size, height: size }}>
      <svg
        viewBox={`0 0 ${size} ${size}`}
        width={size}
        height={size}
        role="img"
        aria-label={`Emotion radar: ${RADAR_FAMILIES.map((f, i) => `${EMOTION_BY_ID[f].label} ${pct(raw[i] ?? 0)}`).join(', ')}`}
      >
        {[0.25, 0.5, 0.75, 1].map((k) => (
          <polygon
            key={k}
            points={RADAR_FAMILIES.map((_, i) => pt(i, k * R).join(',')).join(' ')}
            className="fill-none stroke-border"
            strokeWidth={k === 1 ? 1 : 0.75}
          />
        ))}
        {RADAR_FAMILIES.map((f, i) => {
          const [x, y] = pt(i, R);
          return (
            <line
              key={f}
              x1={c}
              y1={c}
              x2={x}
              y2={y}
              className={f === selected ? 'stroke-ink-muted' : 'stroke-border'}
              strokeWidth={f === selected ? 1.25 : 0.75}
            />
          );
        })}
        <polygon points={poly} fill={fill} fillOpacity={0.22} stroke={fill} strokeWidth={1.75} strokeLinejoin="round" />
        {vals.map((v, i) => {
          const f = RADAR_FAMILIES[i]!;
          const [x, y] = pt(i, (Math.min(v, max) / max) * R);
          return <circle key={f} cx={x} cy={y} r={f === selected ? 4 : 2.75} fill={emotionColor(f, theme)} />;
        })}
      </svg>
      {RADAR_FAMILIES.map((f, i) => {
        const [x, y] = pt(i, R + 24);
        const Icon = EMOTION_ICONS[f];
        const label = EMOTION_BY_ID[f].label.split(' / ')[0]!;
        return (
          <button
            key={f}
            ref={(el) => {
              buttons.current[i] = el;
            }}
            type="button"
            onClick={() => onSelect(f)}
            onKeyDown={(e) => onKey(e, i)}
            aria-pressed={f === selected}
            aria-label={`${EMOTION_BY_ID[f].label} ${pct(raw[i] ?? 0)}: show nuances`}
            title={`${EMOTION_BY_ID[f].label} ${pct(raw[i] ?? 0)}`}
            className={cn(
              'absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center rounded-md px-1 py-0.5 text-[10px] leading-tight transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
              f === selected ? 'bg-surface-3 text-ink' : 'text-ink-subtle hover:bg-surface-2 hover:text-ink-muted',
            )}
            style={{ left: x, top: y }}
          >
            <Icon aria-hidden className="size-3.5" style={{ color: emotionColor(f, theme) }} />
            <span>{label}</span>
          </button>
        );
      })}
    </div>
  ); // prettier-ignore
}
