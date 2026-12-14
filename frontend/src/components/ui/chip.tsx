import {
  EMOTION_BY_ID,
  familyOfNuance,
  nuanceShade,
  type EmotionFamilyId,
} from '@/design/emotions';
import { cn } from '@/lib/cn';
import { useTheme } from '@/lib/theme';

import { EmotionIcon } from './emotion-icon';

export interface EmotionChipProps {
  family: EmotionFamilyId;
  /** A nuance id within the family (e.g. "goosebumps"); colors the chip with its shade. */
  nuance?: string;
  /** 0–100. Renders the intensity bar and value. */
  intensity?: number;
  size?: 'sm' | 'md';
  className?: string;
  /** Hide the numeric value (the bar stays). */
  hideValue?: boolean;
}

const pretty = (s: string) => s.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

/**
 * Emotion chip: icon + label (+ nuance) + intensity bar. Color never carries meaning alone: the
 * icon and text name the emotion; the bar has a text value and an accessible label.
 */
export function EmotionChip({
  family,
  nuance,
  intensity,
  size = 'md',
  hideValue,
  className,
}: EmotionChipProps) {
  const theme = useTheme();
  const fam = EMOTION_BY_ID[family];
  const validNuance = nuance && familyOfNuance(nuance)?.id === family ? nuance : undefined;
  const color = validNuance ? nuanceShade(validNuance, theme) : fam.color[theme];
  const label = validNuance ? pretty(validNuance) : fam.label.split(' / ')[0];
  const value = intensity == null ? null : Math.round(Math.max(0, Math.min(100, intensity)));
  const a11y = `${fam.label}${validNuance ? `, ${pretty(validNuance)}` : ''}${value != null ? `, intensity ${value} of 100` : ''}`;

  return (
    <span
      role="img"
      aria-label={a11y}
      title={a11y}
      className={cn(
        'inline-flex items-center gap-1.5 overflow-hidden rounded-full bg-surface-2 font-medium text-ink ring-1 ring-inset ring-border',
        size === 'sm' ? 'h-6 pl-1.5 pr-2 text-2xs' : 'h-7 pl-2 pr-2.5 text-xs',
        className,
      )}
    >
      <EmotionIcon
        family={family}
        className={size === 'sm' ? 'size-3.5' : 'size-4'}
        style={{ color }}
      />
      <span className="truncate">{label}</span>
      {value != null && (
        <>
          <span
            aria-hidden
            className={cn(
              'relative h-1.5 overflow-hidden rounded-full bg-surface-3',
              size === 'sm' ? 'w-8' : 'w-10',
            )}
          >
            <span
              className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-slow ease-out"
              style={{ width: `${value}%`, backgroundColor: color }}
            />
          </span>
          {!hideValue && <span className="tabular font-mono text-ink-muted">{value}</span>}
        </>
      )}
    </span>
  );
}
