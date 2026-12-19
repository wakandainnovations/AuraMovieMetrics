import { useMemo } from 'react';

import { Badge } from '@/components/ui';
import { usePlaybackDerived } from '@/features/player/context';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import {
  CAMERA_LABELS,
  LIGHTING_LABELS,
  SCALE_LABELS,
  tagLabels,
  useSegments,
  useShotDetail,
  useVisualSummary,
  type ShotVisual,
} from '@/lib/api';

/* Debug panel section (P12): the current shot's visual tags and cinematography labels, with the
 * hero / slow-mo / camera rationale from the full shot record. Text first: colour swatches are
 * always paired with their hex value. */

const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);
const num = (v: number | null | undefined, d = 2) => (v == null ? '—' : v.toFixed(d));

function warmthText(w: number | null | undefined) {
  if (w == null) return '—';
  const word = w > 0.25 ? 'warm' : w < -0.15 ? 'cool' : 'neutral';
  return `${word} (${w >= 0 ? '+' : ''}${w.toFixed(2)})`;
}

export function ShotVisualDebug({ movieId }: { movieId: number }) {
  const shots = useSegments(movieId, 'shot').data?.items;
  const index = useMemo(() => buildIntervalIndex(shots ?? []), [shots]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 4, [index]);
  const shot = i >= 0 ? shots?.[i] : undefined;
  const v = (shot?.data.visual ?? null) as ShotVisual | null;
  const summary = useVisualSummary(movieId);
  const labels = useMemo(() => tagLabels(summary.data?.catalog), [summary.data]);
  const detail = useShotDetail(movieId, v ? (shot?.data.idx as number) : null);
  const lab = (id: string | null | undefined) => (id ? (labels.get(id) ?? id) : '—');

  if (!shot) return null;
  if (!v)
    return (
      <p className="text-2xs text-ink-subtle" data-testid="shot-visual-empty">
        Shot {(shot.data.idx as number) + 1}: no visual analysis yet (P12 stages).
      </p>
    );
  const c = detail.data?.cinematography;
  const rows: [string, string][] = [
    ['Shot', `${(shot.data.idx as number) + 1}`],
    ['Scale', v.scale ? (SCALE_LABELS[v.scale] ?? v.scale) : '—'],
    ['Angle', lab(v.angle)],
    ['Camera', v.camera ? (CAMERA_LABELS[v.camera] ?? v.camera) : '—'],
    ['Lighting', v.lighting ? (LIGHTING_LABELS[v.lighting] ?? v.lighting) : '—'],
    ['Motion', pct(v.energy)],
    ['Aesthetic', `${num(v.aesthetic)} / 10`],
    ['Slow-mo', pct(v.slow_motion)],
    ['Hero shot', `${pct(v.hero)}${v.hero_on ? ' ★' : ''}`],
    ['Colour', warmthText(v.warmth)],
    ['Location', lab(v.tags.location)],
    ['Time', lab(v.tags.time_of_day)],
    ['People', lab(v.tags.crowd)],
    ['Mood', lab(v.tags.mood)],
  ];
  return (
    <section aria-label="Current shot: visual" data-testid="shot-visual" className="space-y-2">
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-2xs">
        {rows.map(([k, val]) => (
          <div key={k} className="contents">
            <dt className="text-ink-subtle">{k}</dt>
            <dd className="tabular truncate font-mono text-ink" data-key={`visual-${k}`}>
              {val}
            </dd>
          </div>
        ))}
      </dl>
      {v.on.length > 0 && (
        <ul className="flex flex-wrap gap-1" aria-label="Tags in this shot">
          {v.on.map((t) => (
            <li key={t}>
              <Badge size="sm" tone="outline">
                {lab(t)}
              </Badge>
            </li>
          ))}
        </ul>
      )}
      {v.palette.length > 0 && (
        <ul className="flex gap-1" aria-label="Palette">
          {v.palette.map((hex) => (
            <li key={hex} className="flex items-center gap-1 text-2xs text-ink-muted">
              <span
                aria-hidden
                className="inline-block size-3 rounded-sm ring-1 ring-border"
                style={{ background: hex }}
              />
              <span className="font-mono">{hex}</span>
            </li>
          ))}
        </ul>
      )}
      {c && (
        <ul className="space-y-0.5 text-2xs text-ink-muted" aria-label="Why">
          {(['scale', 'camera', 'hero', 'slow_motion', 'lighting'] as const).map((k) =>
            c[k]?.rationale ? (
              <li key={k}>
                <span className="text-ink-subtle">{k.replace('_', '-')}:</span> {c[k]?.rationale}
              </li>
            ) : null,
          )}
        </ul>
      )}
    </section>
  );
}
