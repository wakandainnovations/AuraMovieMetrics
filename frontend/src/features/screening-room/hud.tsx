import { Mic } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { Avatar } from '@/components/ui';
import { EmotionIcon } from '@/components/ui/emotion-icon';
import { EMOTION_BY_ID, emotionColor, type EmotionFamilyId } from '@/design/emotions';
import { emotionStore } from '@/features/emotion/emotion-panel';
import { lineAt } from '@/features/faces/onscreen-panel';
import { usePlaybackTime, usePlayerState } from '@/features/player/context';
import { speakerName, useTranscript } from '@/lib/api';
import { cn } from '@/lib/cn';
import { useTheme } from '@/lib/theme';

import { useScreening } from './context';

/* Live HUD over the picture (P16): a small emotion ring (intensity in the family's colour, the
 * family icon inside), the top nuance, and who is speaking. It shows when any of those change or
 * the pointer moves over the picture, and fades out after a few quiet seconds while playing. */

const HIDE_AFTER_MS = 3500;
const pretty = (s: string) => s.replace(/_/g, ' ');

export interface HudReading {
  family: EmotionFamilyId | null;
  nuance: string | null;
  intensity: number | null;
  speaker: string | null;
  speakerThumb: string | null;
}

/** The HUD's reading at the playback time (4 Hz). */
export function useHudReading(movieId: number): HudReading {
  const t = usePlaybackTime(4);
  const version = useSyncExternalStore(
    (l) => emotionStore.subscribe(l),
    () => emotionStore.status + (emotionStore.at(t)?.t ?? -1),
  );
  useEffect(() => emotionStore.ensure(t), [t]);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- version tracks loads
  const m = useMemo(() => emotionStore.at(t), [t, version]);
  const transcript = useTranscript(movieId).data;
  const lines = useMemo(
    () => (transcript?.items ?? []).filter((u) => u.kind === 'dialogue'),
    [transcript],
  );
  const u = lineAt(lines, t);
  const person = u?.speaker_key ? transcript?.people?.find((p) => p.key === u.speaker_key) : null;
  const neutral = !m || m.family === ('neutral' as EmotionFamilyId);
  return {
    family: neutral ? null : m.family,
    nuance: neutral ? null : m.nuance,
    intensity: m ? Math.round(m.intensity) : null,
    speaker: u ? speakerName(u) : null,
    speakerThumb: person?.thumb_url ?? person?.photo_url ?? null,
  };
}

function Ring({ value, family }: { value: number; family: EmotionFamilyId | null }) {
  const theme = useTheme();
  const size = 40;
  const sw = 3.5;
  const r = (size - sw) / 2;
  const c = 2 * Math.PI * r;
  const color = family ? emotionColor(family, theme) : 'rgb(255 255 255 / 0.5)';
  const v = Math.max(0, Math.min(100, value));
  return (
    <span className="relative grid size-10 shrink-0 place-items-center" aria-hidden>
      <svg width={size} height={size} className="absolute inset-0 -rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(255 255 255 / 0.18)" strokeWidth={sw} />
        <circle
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={sw}
          strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - v / 100)}
          className="transition-[stroke-dashoffset,stroke] duration-slow ease-out"
        />
      </svg>
      {family ? (
        <EmotionIcon family={family} className="size-4" style={{ color }} />
      ) : (
        <span className="text-2xs text-white/70">—</span>
      )}
    </span>
  ); // prettier-ignore
}

export function LiveHud() {
  const { movieId } = useScreening();
  const playing = usePlayerState((s) => s.playing);
  const r = useHudReading(movieId);
  // shown until the reading (or a pointer wake) has been quiet for a while during playback
  const [wake, setWake] = useState(0);
  const [quiet, setQuiet] = useState<string | null>(null);
  const token = `${r.family}|${r.nuance}|${r.speaker}|${wake}`;
  const shown = !playing || quiet !== token;
  useEffect(() => {
    if (!playing) return;
    const id = window.setTimeout(() => setQuiet(token), HIDE_AFTER_MS);
    return () => window.clearTimeout(id);
  }, [token, playing]);

  // pointer activity over the picture wakes the HUD (throttled)
  const lastWake = useRef(0);
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      if (!(e.target instanceof Element) || !e.target.closest('[data-player-root]')) return;
      const now = performance.now();
      if (now - lastWake.current < 500) return;
      lastWake.current = now;
      setWake((w) => w + 1);
    };
    window.addEventListener('pointermove', onMove);
    return () => window.removeEventListener('pointermove', onMove);
  }, []);

  const fam = r.family ? EMOTION_BY_ID[r.family] : null;
  const summary = fam
    ? `${fam.label}${r.nuance ? `, ${pretty(r.nuance)}` : ''}, intensity ${r.intensity ?? 0} of 100`
    : 'Neutral';
  return (
    <div
      data-testid="live-hud"
      data-shown={shown || undefined}
      role="group"
      aria-label={`Live HUD: ${summary}${r.speaker ? `; ${r.speaker} speaking` : ''}`}
      className={cn(
        'pointer-events-none absolute left-3 top-3 z-raised flex items-center gap-2.5 rounded-2xl bg-black/45 py-1.5 pl-1.5 pr-3.5 text-white shadow-2 ring-1 ring-white/10 backdrop-blur-md',
        'transition-[opacity,transform] duration-slow ease-out',
        shown ? 'translate-y-0 opacity-100' : '-translate-y-1 opacity-0',
      )}
    >
      <Ring value={r.intensity ?? 0} family={r.family} />
      <div className="min-w-0 leading-tight">
        <p className="flex items-baseline gap-1.5 text-sm font-semibold">
          <span className="truncate">{fam?.label ?? 'Neutral'}</span>
          {r.intensity != null && fam && (
            <span className="tabular font-mono text-2xs font-normal text-white/70">
              {r.intensity}
            </span>
          )}
        </p>
        <p className="truncate text-2xs capitalize text-white/75">
          {r.nuance ? pretty(r.nuance) : 'no strong emotion'}
        </p>
      </div>
      {r.speaker && (
        <div className="ml-1 flex min-w-0 max-w-[12rem] items-center gap-1.5 border-l border-white/15 pl-2.5">
          <Avatar name={r.speaker} src={r.speakerThumb} size={22} speaking />
          <span className="truncate text-xs">{r.speaker}</span>
          <Mic aria-hidden className="size-3 shrink-0 text-white/60" />
        </div>
      )}
    </div>
  );
}
