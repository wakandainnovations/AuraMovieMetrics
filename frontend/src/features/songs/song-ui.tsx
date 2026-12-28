import { Check, Wrench } from 'lucide-react';

import { ScoreRing } from '@/components/ui';
import { SUBSCORES, type RadarAxis, type SongBrief, type SongPoint } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { radarPoints, sectionInfo } from './song-math';

/* Shared song visuals (P15): the structure bar (sections, hook occurrences), the music-feature
 * radar and the four sub-score rings. Color always comes with a label or a letter. */

/** Sections as a proportional bar; hook occurrences are amber ticks over it. Each section is a
 * button that seeks the player to its start. */
export function StructureBar({
  song,
  onSeek,
}: {
  song: Pick<SongBrief, 'start_s' | 'end_s' | 'structure' | 'hook'>;
  onSeek?: (t: number) => void;
}) {
  const theme = useTheme();
  const dur = Math.max(1e-6, song.end_s - song.start_s);
  const pct = (t: number) => `${(100 * Math.max(0, Math.min(dur, t - song.start_s))) / dur}%`;
  const hooks = song.hook?.occurrences_s ?? [];
  if (!song.structure.length)
    return <p className="text-xs text-ink-subtle">No structure (song audio not analysed yet).</p>;
  const seen = [...new Set(song.structure.map((s) => s.label))];
  return (
    <figure className="space-y-1.5">
      <div className="relative h-8" role="group" aria-label="Song structure">
        {song.structure.map((s, i) => {
          const info = sectionInfo(s.label);
          const fill = info.color(theme);
          const w = (100 * (s.end_s - s.start_s)) / dur;
          return (
            <button
              key={i}
              type="button"
              onClick={() => onSeek?.(s.start_s)}
              title={`${info.label} ${formatTimecode(s.start_s)}–${formatTimecode(s.end_s)}${s.cluster ? ` (part ${s.cluster})` : ''}`}
              aria-label={`${info.label} at ${formatTimecode(s.start_s)}`}
              className={cn(
                'absolute top-0 h-full rounded-sm border border-base text-2xs font-semibold',
                'focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent',
                s.label === 'interruption' &&
                  'bg-[repeating-linear-gradient(135deg,transparent_0_4px,rgb(var(--border-strong))_4px_5px)]',
              )}
              style={{
                left: pct(s.start_s),
                width: `${w}%`,
                ...(s.label === 'interruption' ? {} : { background: fill }),
                color: s.label === 'chorus' ? '#1A1408' : theme === 'dark' ? '#0B0B0F' : '#FFFFFF',
              }}
            >
              {w > 4 ? info.short : null}
            </button>
          );
        })}
        {hooks.map((t, i) => (
          <span
            key={i}
            aria-hidden
            className="pointer-events-none absolute -top-1 h-10 w-0.5 rounded bg-ink"
            style={{ left: pct(t) }}
          />
        ))}
      </div>
      <figcaption className="flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-ink-muted">
        {seen.map((l) => {
          const info = sectionInfo(l);
          return (
            <span key={l} className="inline-flex items-center gap-1">
              <span
                aria-hidden
                className="inline-block size-2.5 rounded-sm border border-border-strong"
                style={{ background: l === 'interruption' ? undefined : info.color(theme) }}
              />
              {info.label}
            </span>
          );
        })}
        {hooks.length > 0 && (
          <span className="inline-flex items-center gap-1">
            <span aria-hidden className="inline-block h-3 w-0.5 rounded bg-ink" />
            Hook ×{hooks.length}
            {song.hook?.time_to_hook_s != null && ` (first at +${Math.round(song.hook.time_to_hook_s)} s)`}
          </span>
        )}
      </figcaption>
    </figure>
  ); // prettier-ignore
}

/** Music features radar (energy, danceability, positivity, tempo, hook, memorability, clarity).
 * Unmeasured axes are drawn at the centre and labelled "n/a". */
export function MusicRadar({ axes, size = 200 }: { axes: RadarAxis[]; size?: number }) {
  const c = size / 2;
  const R = c - 34;
  const pts = radarPoints(
    axes.map((a) => a.value),
    c,
    R,
  );
  const ring = (k: number) =>
    radarPoints(
      axes.map(() => k),
      c,
      R,
    )
      .map((p) => p.join(','))
      .join(' ');
  const desc = axes
    .map((a) => `${a.label} ${a.value == null ? 'not measured' : `${Math.round(a.value * 100)}%`}`)
    .join(', ');
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      role="img"
      aria-label={`Music features: ${desc}`}
      className="shrink-0 overflow-visible"
    >
      {[0.25, 0.5, 0.75, 1].map((k) => (
        <polygon key={k} points={ring(k)} fill="none" stroke="rgb(var(--border))" />
      ))}
      {radarPoints(axes.map(() => 1), c, R).map(([x, y], i) => (
        <line key={i} x1={c} y1={c} x2={x} y2={y} stroke="rgb(var(--border))" />
      ))}
      <polygon
        points={pts.map((p) => p.join(',')).join(' ')}
        fill="rgb(var(--accent) / 0.3)"
        stroke="rgb(var(--accent-fg))"
        strokeWidth={2}
      />
      {radarPoints(axes.map(() => 1.22), c, R).map(([x, y], i) => {
        const a = axes[i];
        if (!a) return null;
        return (
          <text
            key={a.axis}
            x={x}
            y={y}
            textAnchor={Math.abs(x - c) < 4 ? 'middle' : x > c ? 'start' : 'end'}
            dominantBaseline="middle"
            className="fill-ink-muted text-[10px]"
          >
            {a.label}
            <tspan className="fill-ink-subtle"> {a.value == null ? 'n/a' : Math.round(a.value * 100)}</tspan>
          </text>
        );
      })}
    </svg>
  ); // prettier-ignore
}

/** The four sub-score rings with the overall and virality numbers. */
export function SubScoreRings({ song }: { song: Pick<SongBrief, 'scores'> }) {
  return (
    <div className="flex flex-wrap items-start gap-3">
      <RingWithCaption caption="Overall">
        <ScoreRing value={song.scores.overall} size={72} label="Overall" showLabel />
      </RingWithCaption>
      {SUBSCORES.map((s) => (
        <RingWithCaption key={s.key} caption={s.label}>
          <ScoreRing value={song.scores[s.key]} size={52} label={s.label} showLabel />
        </RingWithCaption>
      ))}
      <div className="ml-1 text-2xs text-ink-muted" title="Predicted virality (heuristic until fit to streaming data)">
        <div className="tabular font-mono text-lg text-ink">
          {song.scores.virality == null ? '—' : Math.round(song.scores.virality)}
        </div>
        Virality
      </div>
    </div>
  ); // prettier-ignore
}

/** A ring with its name under it (the ring itself shows the number and the band). */
function RingWithCaption({ caption, children }: { caption: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-0.5">
      {children}
      <span aria-hidden className="text-2xs font-medium text-ink-muted">
        {caption}
      </span>
    </div>
  );
}

/** "Why it works" / "What to fix" lists. */
export function SongPoints({ works, fix }: { works: SongPoint[]; fix: SongPoint[] }) {
  if (!works.length && !fix.length) return null;
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <PointList title="Why it works" icon={<Check aria-hidden className="size-3.5 text-ok" />} items={works} />
      <PointList title="What to fix" icon={<Wrench aria-hidden className="size-3.5 text-warn" />} items={fix} />
    </div>
  ); // prettier-ignore
}

function PointList({
  title,
  icon,
  items,
}: {
  title: string;
  icon: React.ReactNode;
  items: SongPoint[];
}) {
  return (
    <section aria-label={title}>
      <h4 className="mb-1 flex items-center gap-1 text-xs font-semibold text-ink">
        {icon}
        {title}
      </h4>
      {items.length ? (
        <ul className="space-y-1 text-xs text-ink-muted">
          {items.map((p) => (
            <li key={`${p.subscore}:${p.criterion}`}>
              <span className="text-ink">{p.label}</span>{' '}
              <span className="tabular font-mono text-ink-subtle">{Math.round(p.score)}</span>
              {' · '}
              {p.text.replace(new RegExp(`^${p.label}: `), '')}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-ink-subtle">Nothing stands out.</p>
      )}
    </section>
  ); // prettier-ignore
}
