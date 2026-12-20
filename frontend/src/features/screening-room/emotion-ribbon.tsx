import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';

import { EMOTION_BY_ID, emotionColor, type EmotionFamilyId } from '@/design/emotions';
import { useClockEffect, usePlayer, usePlayerState } from '@/features/player/context';
import { palette } from '@/features/timeline/registry';
import { EMOTION_SERIES } from '@/features/timeline/tracks/emotion';
import { fetchSeries, useMoments, useSegments, type Segment } from '@/lib/api';
import { formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

/* The slim emotion ribbon of the Watch preset (P16): the whole film in one bar, each column
 * coloured by the dominant expressed-emotion family there (opacity = how strongly it reads), with
 * the moments as ticks above. Click or drag to seek; ←/→ step 10 s while it has focus. Falls back
 * to the scenes' dominant emotion before the emotion stage has run. */

const COLUMNS = 720;

export interface RibbonCell {
  t0: number;
  t1: number;
  family: EmotionFamilyId | null;
  strength: number;
}

/** Bucket means → one dominant family per cell. */
export function ribbonCells(
  t: number[],
  bucket: number,
  values: Record<string, { mean: (number | null)[] }>,
): RibbonCell[] {
  const fams = Object.keys(values).filter((f) => f in EMOTION_BY_ID) as EmotionFamilyId[];
  return t.map((t0, i) => {
    let best: EmotionFamilyId | null = null;
    let bv = 0;
    let total = 0;
    for (const f of fams) {
      const v = values[f]?.mean[i] ?? 0;
      total += v;
      if (v > bv) {
        bv = v;
        best = f;
      }
    }
    return { t0, t1: t0 + bucket, family: best, strength: Math.min(1, total) };
  });
}

function sceneCells(scenes: Segment[]): RibbonCell[] {
  return scenes.map((s) => {
    const f = s.data.dominant_emotion as string | undefined;
    return {
      t0: s.start_s,
      t1: s.end_s,
      family: f && f in EMOTION_BY_ID ? (f as EmotionFamilyId) : null,
      strength: 0.75,
    };
  });
}

export function EmotionRibbon({ movieId, duration }: { movieId: number; duration: number }) {
  const player = usePlayer();
  const theme = useTheme();
  const canvas = useRef<HTMLCanvasElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ x: number; t: number } | null>(null);
  const ready = usePlayerState((s) => s.ready);

  const series = useQuery({
    queryKey: ['screening', movieId, 'ribbon', duration],
    queryFn: () =>
      fetchSeries(movieId, { keys: [EMOTION_SERIES], from: 0, to: duration, resolution: COLUMNS }),
    enabled: duration > 0,
    staleTime: 5 * 60_000,
  });
  const scenes = useSegments(movieId, 'scene').data?.items;
  const moments = useMoments(movieId).data?.items;

  const cells = useMemo<RibbonCell[]>(() => {
    const s = series.data?.series.find((x) => x.key === EMOTION_SERIES);
    if (s?.t.length) return ribbonCells(s.t, s.bucket_s, s.values);
    return sceneCells(scenes ?? []);
  }, [series.data, scenes]);

  // draw the bar + ticks
  useEffect(() => {
    const c = canvas.current;
    if (!c || duration <= 0) return;
    const draw = () => {
      const w = c.clientWidth;
      const h = c.clientHeight;
      const dpr = window.devicePixelRatio || 1;
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
      const ctx = c.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const barY = 8;
      const barH = h - barY;
      const pal = palette(theme);
      ctx.fillStyle = pal.s3;
      ctx.beginPath();
      ctx.roundRect(0, barY, w, barH, 3);
      ctx.fill();
      ctx.save();
      ctx.beginPath();
      ctx.roundRect(0, barY, w, barH, 3);
      ctx.clip();
      for (const cell of cells) {
        if (!cell.family) continue;
        const x0 = (cell.t0 / duration) * w;
        const x1 = Math.max(x0 + 1, (cell.t1 / duration) * w);
        ctx.globalAlpha = 0.35 + 0.65 * cell.strength;
        ctx.fillStyle = emotionColor(cell.family, theme);
        ctx.fillRect(x0, barY, x1 - x0 + 0.5, barH);
      }
      ctx.restore();
      ctx.globalAlpha = 1;
      for (const m of moments ?? []) {
        const x = Math.round((m.t / duration) * w) + 0.5;
        ctx.fillStyle = m.category === 'reaction' && m.kind === 'drop' ? pal.subtle : pal.accentFg;
        ctx.fillRect(x - 0.75, 1, 1.5, 5);
      }
    };
    draw();
    const ro = new ResizeObserver(draw);
    ro.observe(c);
    return () => ro.disconnect();
  }, [cells, moments, duration, theme]);

  useClockEffect((t) => {
    const el = head.current;
    const b = box.current;
    if (!el || !b || duration <= 0) return;
    el.style.transform = `translateX(${(Math.min(t, duration) / duration) * b.clientWidth}px)`;
    b.setAttribute('aria-valuenow', String(Math.round(t)));
    b.setAttribute('aria-valuetext', formatTimecode(t));
  }, 30);

  const timeAt = (clientX: number) => {
    const r = box.current?.getBoundingClientRect();
    if (!r?.width) return 0;
    return Math.max(0, Math.min(duration, ((clientX - r.left) / r.width) * duration));
  };
  const onDown = (e: PointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    player.seek(timeAt(e.clientX), { scrub: true });
  };
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const t = timeAt(e.clientX);
    setHover({ x: e.clientX - (box.current?.getBoundingClientRect().left ?? 0), t });
    if (e.buttons & 1) player.seek(t, { scrub: true });
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const d = e.key === 'ArrowLeft' ? -10 : e.key === 'ArrowRight' ? 10 : 0;
    if (!d) return;
    e.preventDefault();
    player.seek(Math.max(0, Math.min(duration, player.now() + d)));
  };

  const hoverCell = hover ? cells.find((c) => c.t0 <= hover.t && hover.t < c.t1) : null;
  const fam = hoverCell?.family ? EMOTION_BY_ID[hoverCell.family] : null;
  const legend = useMemo(() => dominantShares(cells), [cells]);

  return (
    <div
      className="flex h-full min-w-0 flex-1 items-center gap-3 px-1"
      data-testid="emotion-ribbon"
    >
      <div
        ref={box}
        role="slider"
        tabIndex={0}
        aria-label="Emotion ribbon: seek through the film"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration)}
        aria-disabled={!ready || undefined}
        aria-describedby="ribbon-summary"
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerLeave={() => setHover(null)}
        onKeyDown={onKey}
        className="relative h-6 min-w-0 flex-1 cursor-pointer rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg focus-visible:ring-offset-2 focus-visible:ring-offset-base"
      >
        <canvas ref={canvas} aria-hidden className="block size-full" />
        <div
          ref={head}
          aria-hidden
          className="pointer-events-none absolute inset-y-0 left-0 w-0.5 -translate-x-1/2 rounded-full bg-ink shadow-1"
        />
        {hover && (
          <div
            aria-hidden
            className="pointer-events-none absolute bottom-full mb-1.5 -translate-x-1/2 whitespace-nowrap rounded-md bg-surface-3 px-2 py-1 text-2xs text-ink shadow-2 ring-1 ring-border"
            style={{ left: hover.x }}
          >
            <span className="tabular font-mono">{formatTimecode(hover.t)}</span>
            {fam && <span className="ml-1.5 text-ink-muted">{fam.label}</span>}
          </div>
        )}
      </div>
      <p id="ribbon-summary" className="sr-only">
        {legend.length
          ? `Mostly ${legend.map((l) => `${EMOTION_BY_ID[l.family].label} ${Math.round(l.share * 100)}%`).join(', ')}.`
          : 'No emotion readings yet.'}
        {moments?.length ? ` ${moments.length} moments marked above the bar.` : ''}
      </p>
    </div>
  );
}

function dominantShares(cells: RibbonCell[]): { family: EmotionFamilyId; share: number }[] {
  const tot: Partial<Record<EmotionFamilyId, number>> = {};
  let all = 0;
  for (const c of cells) {
    if (!c.family) continue;
    const d = c.t1 - c.t0;
    tot[c.family] = (tot[c.family] ?? 0) + d;
    all += d;
  }
  return Object.entries(tot)
    .map(([family, v]) => ({ family: family as EmotionFamilyId, share: (v ?? 0) / (all || 1) }))
    .sort((a, b) => b.share - a.share)
    .slice(0, 3);
}
