import {
  Activity,
  AudioWaveform,
  Bell,
  Bomb,
  Car,
  CloudLightning,
  CloudRain,
  Crosshair,
  Dog,
  Drum,
  Flame,
  Footprints,
  Frown,
  GlassWater,
  Hand,
  HandFist,
  HeartPulse,
  Laugh,
  Megaphone,
  MicVocal,
  Music2,
  PartyPopper,
  Plane,
  Siren,
  Sparkle,
  Swords,
  TrainFront,
  Users,
  Volume2,
  Waves,
  Wind,
  type LucideIcon,
} from 'lucide-react';
import { useMemo } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';

import { AUDIO_CLASS_BY_ID, eventGroupColor, isAudioClass, themeColor } from '@/design/audio';
import { useSegments, useSeriesCatalog, type Segment, type SegmentKindName } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { visibleRange, timeToX } from '../math';
import {
  registerTrack,
  registerTrackType,
  type Palette,
  type TrackData,
  type TrackDataCtx,
  type TrackDef,
} from '../registry';
import type { SeriesHandle } from '../series-cache';
import {
  drawBlocks,
  fitText,
  MONO,
  rangeText,
  segmentsData,
  type LineOptions,
  type SegmentsData,
  type SegmentsOptions,
} from './types';

/* Audio tracks (P06): class strip, loudness, music energy, event markers with icons, the BGM cue
 * lane (theme colors, drops) and a few hidden-by-default feature series. */

// ---------------------------------------------------------------- icons
/** lucide names used by backend/amm/taxonomy/audio.yaml (`audio.test.ts` keeps them in sync). */
export const EVENT_ICONS: Record<string, LucideIcon> = {
  bomb: Bomb,
  crosshair: Crosshair,
  'hand-fist': HandFist,
  'glass-water': GlassWater,
  swords: Swords,
  users: Users,
  'party-popper': PartyPopper,
  megaphone: Megaphone,
  hand: Hand,
  laugh: Laugh,
  frown: Frown,
  'volume-2': Volume2,
  'heart-pulse': HeartPulse,
  footprints: Footprints,
  siren: Siren,
  car: Car,
  plane: Plane,
  'train-front': TrainFront,
  'cloud-rain': CloudRain,
  'cloud-lightning': CloudLightning,
  wind: Wind,
  waves: Waves,
  flame: Flame,
  dog: Dog,
  bell: Bell,
  drum: Drum,
  'mic-vocal': MicVocal,
};

export const eventIcon = (s: Segment): LucideIcon | null => {
  const name = s.data.icon;
  return typeof name === 'string' ? (EVENT_ICONS[name] ?? null) : null;
};

const iconCache = new Map<string, HTMLImageElement | 'pending'>();

/**
 * A lucide icon as an image for canvas drawing, rendered once per icon/color/size to an SVG
 * data URL. Returns null until it is ready (then `invalidate` asks for a redraw).
 */
export function iconImage(
  Icon: LucideIcon,
  color: string,
  size: number,
  invalidate: () => void,
): HTMLImageElement | null {
  const key = `${Icon.displayName ?? ''}|${color}|${size}`;
  const hit = iconCache.get(key);
  if (hit instanceof HTMLImageElement) return hit;
  if (hit === 'pending' || typeof document === 'undefined') return null;
  iconCache.set(key, 'pending');
  // outside any React render/commit: drawing can happen inside one
  setTimeout(() => {
    const host = document.createElement('div');
    const root = createRoot(host);
    flushSync(() => root.render(<Icon color={color} size={size} strokeWidth={2.25} />));
    const svg = host.innerHTML;
    root.unmount();
    const img = new Image(size, size);
    img.onload = () => {
      iconCache.set(key, img);
      invalidate();
    };
    img.onerror = () => iconCache.delete(key);
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  }, 0);
  return null;
}

// ---------------------------------------------------------------- track types
export interface IconMarkerOptions {
  iconOf?: (s: Segment) => LucideIcon | null;
  colorOf?: (s: Segment, p: Palette) => string | null;
}

const ICON = 14;

/** Event markers: an icon on a small disc at the event's start (a diamond while the icon loads or
 * when icons would overlap), a translucent bar for its duration, labels where they fit. */
registerTrackType<SegmentsData, IconMarkerOptions>({
  type: 'icon-markers',
  draw: (rc, d, o) => {
    const { ctx, view, width, height, colors } = rc;
    const [i0, i1] = visibleRange(d.index, view.start, view.end);
    ctx.font = MONO;
    ctx.textBaseline = 'middle';
    const mid = height / 2;
    let lastIcon = -Infinity;
    let lastLabelEnd = -Infinity;
    for (let i = i0; i < i1; i++) {
      const s = d.items[i]!;
      const x0 = timeToX(s.start_s, view, width);
      const x1 = timeToX(s.end_s, view, width);
      const color = o?.colorOf?.(s, colors) ?? colors.accent;
      ctx.fillStyle = color;
      if (x1 - x0 > 3) {
        ctx.globalAlpha = 0.3;
        ctx.fillRect(x0, mid - 4, x1 - x0, 8);
        ctx.globalAlpha = 1;
      }
      const Icon = o?.iconOf?.(s) ?? null;
      const img =
        Icon && x0 - lastIcon >= ICON + 4 ? iconImage(Icon, color, ICON, rc.invalidate) : null;
      if (img) {
        ctx.fillStyle = colors.s1;
        ctx.beginPath();
        ctx.arc(x0, mid, ICON / 2 + 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.drawImage(img, x0 - ICON / 2, mid - ICON / 2, ICON, ICON);
        lastIcon = x0;
      } else {
        ctx.beginPath();
        ctx.moveTo(x0, mid - 5);
        ctx.lineTo(x0 + 4, mid);
        ctx.lineTo(x0, mid + 5);
        ctx.lineTo(x0 - 4, mid);
        ctx.closePath();
        ctx.fill();
      }
      const lx = x0 + (img ? ICON / 2 + 6 : 7);
      if (s.label && lx > lastLabelEnd && height >= 18) {
        const text = fitText(s.label, 96);
        if (text) {
          ctx.fillStyle = colors.muted;
          ctx.fillText(text, lx, mid);
          lastLabelEnd = lx + 6 + text.length * 6.1;
        }
      }
    }
  },
  hit: (d, _o, t) => {
    const near = d.items.filter(
      (s) => Math.abs(s.start_s - t) < 1 || (s.start_s <= t && s.end_s > t),
    );
    return near.length ? near.map(eventText).join(' · ') : null;
  },
});

export function eventText(s: Segment): string {
  const conf =
    typeof s.data.confidence === 'number' ? ` · peak ${s.data.confidence.toFixed(2)}` : '';
  const src = typeof s.data.source === 'string' ? ` · ${s.data.source}` : '';
  return `${s.label ?? s.kind} @ ${formatTimecode(s.start_s)}${conf}${src}`;
}

interface Drop {
  t: number;
  rise?: number;
}

const dropsOf = (s: Segment): Drop[] =>
  Array.isArray(s.data.drops)
    ? (s.data.drops as Drop[]).filter((x) => typeof x?.t === 'number')
    : [];

export const isRecurring = (s: Segment) => s.data.recurring === true;
export const themeIdOf = (s: Segment) =>
  typeof s.data.theme_id === 'number' ? s.data.theme_id : null;

export function cueLabel(s: Segment): string {
  const mood = typeof s.data.top_mood === 'string' ? ` · ${s.data.top_mood}` : '';
  return `${s.label ?? 'BGM'}${mood}`;
}

/** BGM cues as blocks in their theme color (non-recurring muted), drops as upward ticks on top. */
registerTrackType<SegmentsData, SegmentsOptions>({
  type: 'cues',
  draw: (rc, d, o) => {
    const { ctx, view, width, height, colors } = rc;
    const top = 8;
    drawBlocks(rc, d, o ?? {}, top, height - top - 3);
    const [i0, i1] = visibleRange(d.index, view.start, view.end);
    ctx.fillStyle = colors.accent;
    for (let i = i0; i < i1; i++) {
      for (const drop of dropsOf(d.items[i]!)) {
        if (drop.t < view.start || drop.t > view.end) continue;
        const x = timeToX(drop.t, view, width);
        ctx.beginPath();
        ctx.moveTo(x - 4, top - 1);
        ctx.lineTo(x + 4, top - 1);
        ctx.lineTo(x, 1);
        ctx.closePath();
        ctx.fill();
        ctx.fillRect(x - 0.5, top - 1, 1, height - top - 2);
      }
    }
  },
  hit: (d, _o, t) => {
    const s = d.items.find((x) => x.start_s <= t && x.end_s > t);
    if (!s) return null;
    const size = typeof s.data.theme_size === 'number' ? s.data.theme_size : 1;
    const rec = isRecurring(s) ? `recurring, ${size} cues` : 'heard once';
    const drop = dropsOf(s).find((x) => Math.abs(x.t - t) < 1.5);
    return `${cueLabel(s)} (${rec}) · ${rangeText(s)}${drop ? ` · BGM drop @ ${formatTimecode(drop.t)}` : ''}`;
  },
});

// ---------------------------------------------------------------- data hooks
function useKind(
  ctx: TrackDataCtx,
  kind: SegmentKindName,
  noun: string,
  emptyNote?: string,
): TrackData<SegmentsData> {
  const q = useSegments(ctx.movieId, kind, { enabled: ctx.movieId >= 0 });
  const data = useMemo(() => (q.data ? segmentsData(q.data.items) : null), [q.data]);
  if (ctx.movieId < 0) return { status: 'empty', data: null };
  if (q.isError) return { status: 'error', data: null };
  if (!q.data || !data) return { status: 'loading', data: null };
  if (!q.data.items.length)
    return { status: 'empty', data: null, ...(emptyNote ? { note: emptyNote } : {}) };
  return { status: 'ready', data, note: `${q.data.count.toLocaleString('en')} ${noun}` };
}

/** `domain` null = the catalog's min..max for the drawn column. */
export function useSeriesTrack(
  ctx: TrackDataCtx,
  key: string,
  domain: [number, number] | null,
  note: (summary: Record<string, unknown>) => string | undefined,
  column?: string,
): TrackData<SeriesHandle> {
  const live = ctx.movieId >= 0 && ctx.seriesCache != null;
  const cat = useSeriesCatalog(live ? ctx.movieId : undefined);
  const item = cat.data?.items.find((x) => x.key === key);
  const cache = ctx.seriesCache;
  const handle = useMemo<SeriesHandle | null>(
    () =>
      item && cache
        ? {
            key,
            columns: item.columns,
            nativeDt: item.resolution_hz > 0 ? 1 / item.resolution_hz : 1,
            domain: domain ?? statsDomain(item.summary, column ?? item.columns[0] ?? ''),
            cache,
          }
        : null,
    // eslint-disable-next-line react-hooks/exhaustive-deps -- domain is a per-track constant
    [item, cache, key],
  );
  if (!live) return { status: 'empty', data: null };
  if (cat.isError) return { status: 'error', data: null };
  if (!cat.data) return { status: 'loading', data: null };
  if (!handle || !item) return { status: 'empty', data: null };
  const n = note(item.summary);
  return { status: 'ready', data: handle, ...(n ? { note: n } : {}) };
}

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

function statsDomain(summary: Record<string, unknown>, column: string): [number, number] {
  const st = (summary.stats ?? {}) as Record<string, { min?: unknown; max?: unknown }>;
  const lo = Math.min(0, num(st[column]?.min) ?? 0);
  return [lo, Math.max(lo + 1e-9, num(st[column]?.max) ?? 1)];
}

// ---------------------------------------------------------------- tracks
export const audioClassTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'audio-classes',
  label: 'Audio classes',
  icon: AudioWaveform,
  type: 'segments',
  height: 24,
  order: 21,
  description: 'Speech, speech over music, singing, music, effects, silence (P06)',
  claims: ['series:audio.class'],
  options: {
    colorOf: (s, p) => (isAudioClass(s.group) ? AUDIO_CLASS_BY_ID[s.group].color[p.theme] : null),
  },
  useData: (ctx) => useKind(ctx, 'audio_class', 'segments'),
};

export const loudnessTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'audio-loudness',
  label: 'Loudness',
  icon: Volume2,
  type: 'line',
  height: 40,
  order: 22,
  description: 'Short-term loudness, LUFS (EBU R128, 3 s window); axis −60 to 0 LUFS (P06)',
  claims: ['series:audio.loudness'],
  options: { column: 'short_term', unit: ' LUFS', color: (p) => p.ink },
  useData: (ctx) =>
    useSeriesTrack(ctx, 'audio.loudness', [-60, 0], (s) => {
      const i = num(s.integrated_lufs);
      return i === null ? 'LUFS' : `integrated ${i.toFixed(1)} LUFS`;
    }),
};

export const musicEnergyTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'audio-music-energy',
  label: 'Music energy',
  icon: Music2,
  type: 'area',
  height: 36,
  order: 23,
  description: 'Level of the music stem, 0 to 1 (P06)',
  claims: ['series:audio.music_energy'],
  options: { column: 'value', color: (p) => AUDIO_CLASS_BY_ID.music.color[p.theme] },
  useData: (ctx) => useSeriesTrack(ctx, 'audio.music_energy', [0, 1], () => '0–1'),
};

export const audioEventTrack: TrackDef<SegmentsData, IconMarkerOptions> = {
  id: 'audio-events',
  label: 'Audio events',
  icon: Sparkle,
  type: 'icon-markers',
  height: 30,
  order: 25,
  description:
    'Explosions, gunfire, crowds, bells… from AudioSet tags on the mix and music stem (P06)',
  claims: ['series:audio.events'],
  options: {
    iconOf: eventIcon,
    colorOf: (s, p) =>
      eventGroupColor(typeof s.data.group === 'string' ? s.data.group : null, p.theme),
  },
  useData: (ctx) => useKind(ctx, 'audio_event', 'events', 'No events above threshold'),
};

export const bgmTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'bgm-cues',
  label: 'BGM cues',
  icon: Music2,
  type: 'cues',
  height: 30,
  order: 26,
  description: 'Score cues colored by recurring theme (grey: heard once); ▲ = BGM drop (P06)',
  options: {
    colorOf: (s, p) => themeColor(themeIdOf(s), isRecurring(s), p.theme),
    labelOf: cueLabel,
  },
  useData: (ctx) => useKind(ctx, 'bgm_cue', 'cues'),
};

/** Secondary feature series: in the track picker, hidden until turned on. */
const extra = (
  id: string,
  key: string,
  label: string,
  column: string,
  domain: [number, number] | null,
  unit: string,
  order: number,
  description: string,
): TrackDef<SeriesHandle, LineOptions> => ({
  id,
  label,
  icon: Activity,
  type: 'line',
  height: 36,
  order,
  description,
  defaultHidden: true,
  claims: [`series:${key}`],
  options: { column, unit },
  useData: (ctx) => useSeriesTrack(ctx, key, domain, () => unit.trim() || undefined, column),
});

export const extraAudioTracks = [
  extra('audio-intelligibility', 'audio.intelligibility', 'Dialogue clarity', 'snr_db', [-10, 30], ' dB',
    41, 'Dialogue-to-music level in speech regions (SNR dB; below ~5 dB the score masks the lines)'),
  extra('audio-tempo', 'audio.rhythm', 'Tempo', 'tempo', [60, 200], ' BPM', 42,
    'Tempo of the music stem (autocorrelation of onset strength; blank when there is no beat)'),
  extra('audio-flux', 'audio.flux', 'Spectral flux', 'value', null, '', 43,
    'Onset strength of the mix (spectral flux)'),
  extra('audio-dynamics', 'audio.dynamics', 'Dynamic range', 'dynamic_range', [0, 30], ' LU', 44,
    'Local loudness range (10th to 95th percentile of short-term loudness over 30 s)'),
  extra('audio-silence', 'audio.silence', 'Silence', 'value', [0, 1], '', 45,
    'Share of each second below the silence threshold'),
]; // prettier-ignore

/** Ids the tests check against the backend's series. */
export const AUDIO_SERIES_KEYS = [
  'audio.class',
  'audio.events',
  'audio.loudness',
  'audio.music_energy',
  'audio.intelligibility',
  'audio.rhythm',
  'audio.flux',
  'audio.dynamics',
  'audio.silence',
];

registerTrack(audioClassTrack);
registerTrack(loudnessTrack);
registerTrack(musicEnergyTrack);
registerTrack(audioEventTrack);
registerTrack(bgmTrack);
extraAudioTracks.forEach((t) => registerTrack(t));
