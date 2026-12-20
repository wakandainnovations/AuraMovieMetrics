import {
  Eye,
  HeartPulse,
  MessageSquareText,
  Mic,
  Music,
  ScanFace,
  Sparkle,
  type LucideIcon,
} from 'lucide-react';
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';

import { EmotionChip } from '@/components/ui/chip';
import { EmotionIcon } from '@/components/ui/emotion-icon';
import { EMOTION_BY_ID, emotionColor, nuanceShade, type EmotionFamilyId } from '@/design/emotions';
import { usePlaybackDerived, usePlaybackTime, usePlayer } from '@/features/player/context';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import { fetchEmotionWindow, isExpressive, useSegments, type EmotionSource } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { useScreening } from '@/features/screening-room/context';
import { PanelEmpty } from '@/features/screening-room/rail';

import { EmotionStore, type EmotionMoment, type SourceMoment } from './emotion-store';
import { EmotionRadar, RADAR_FAMILIES, useTween } from './radar';

/* Emotion panel (P11): the expressed emotion now (or for the current scene): a radar of the
 * families (click one for its nuances), where the reading comes from (face / voice / text /
 * music / sound events) and a valence-arousal dot. */

export const emotionStore = new EmotionStore();

export const SOURCE_META: Record<EmotionSource, { label: string; icon: LucideIcon }> = {
  face: { label: 'Face', icon: ScanFace },
  voice: { label: 'Voice', icon: Mic },
  text: { label: 'Words', icon: MessageSquareText },
  music: { label: 'Music', icon: Music },
  events: { label: 'Sound events', icon: Sparkle },
  visual: { label: 'Visual', icon: Eye },
};
const SOURCE_ORDER: EmotionSource[] = ['face', 'voice', 'text', 'music', 'events', 'visual'];
const pretty = (s: string) => s.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
const pct = (v: number) => `${Math.round(v * 100)}%`;

let bound: { movieId: number; users: number } | null = null;

/** Binds the store to the movie on screen. Shared by the panel and the HUD (ref-counted, so a
 * second user does not drop the loaded chunks). */
export function useEmotionStore(movieId: number): EmotionStore {
  useEffect(() => {
    if (bound?.movieId !== movieId) {
      emotionStore.reset(movieId >= 0 ? (a, b) => fetchEmotionWindow(movieId, a, b) : null);
      bound = { movieId, users: 0 };
    }
    bound.users++;
    return () => {
      if (bound && bound.movieId === movieId && --bound.users <= 0) {
        emotionStore.reset(null);
        bound = null;
      }
    };
  }, [movieId]);
  return emotionStore;
}

function useMomentAt(store: EmotionStore, hz = 4): EmotionMoment | null {
  const t = usePlaybackTime(hz);
  const version = useSyncExternalStore(
    (l) => store.subscribe(l),
    () => store.status + (store.at(t)?.t ?? -1),
  );
  useEffect(() => store.ensure(t), [store, t]);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- version tracks loads
  return useMemo(() => store.at(t), [store, t, version]);
}

interface View {
  families: Partial<Record<EmotionFamilyId, number>>;
  neutral: number;
  family: EmotionFamilyId;
  nuance: string;
  nuances: Partial<Record<EmotionFamilyId, { id: string; share: number }[]>>;
  intensity: number;
  valence: number;
  arousal: number;
  sources: Partial<Record<EmotionSource, SourceMoment>>;
  rationale?: string | null;
  peak?: Peak | null;
}

type Peak = { t: number; intensity: number; family: EmotionFamilyId; nuance: string };

/** A scene's stored reading (segments `expressed_emotion`) as a panel view. */
function sceneView(e: Record<string, unknown> | null | undefined): View | null {
  if (!e || typeof e.family !== 'string') return null;
  const fams = (e.families ?? {}) as Record<string, number>;
  const { neutral = 0, ...rest } = fams;
  const nus = (e.nuances ?? {}) as Record<string, Record<string, number>>;
  const src = (e.sources ?? {}) as Record<
    string,
    { share?: number; family?: string; intensity?: number }
  >;
  return {
    families: rest as Partial<Record<EmotionFamilyId, number>>,
    neutral: typeof e.neutral === 'number' ? e.neutral : neutral,
    family: e.family as EmotionFamilyId,
    nuance: String(e.nuance ?? ''),
    nuances: Object.fromEntries(
      Object.entries(nus).map(([f, m]) => [f, Object.entries(m).map(([id, share]) => ({ id, share })).sort((a, b) => b.share - a.share)]),
    ),
    intensity: Number(e.intensity ?? 0),
    valence: Number(e.valence ?? 0),
    arousal: Number(e.arousal ?? 0),
    sources: Object.fromEntries(
      Object.entries(src).map(([k, v]) => [k, { share: v.share ?? 0, family: (v.family ?? null) as EmotionFamilyId | null, intensity: v.intensity ?? null, neutral: null }]),
    ),
    rationale: typeof e.rationale === 'string' ? e.rationale : null,
    peak: (e.peak ?? null) as Peak | null,
  }; // prettier-ignore
}

export function EmotionPanel() {
  const { movieId } = useScreening();
  const store = useEmotionStore(movieId);
  const moment = useMomentAt(store);
  const scenes = useSegments(movieId, 'scene').data?.items;
  const index = useMemo(() => buildIntervalIndex(scenes ?? []), [scenes]);
  const si = usePlaybackDerived((t) => itemAt(index, t), 4, [index]);
  const scene = scenes?.[si];
  const [mode, setMode] = useState<'now' | 'scene'>('now');
  const [picked, setPicked] = useState<EmotionFamilyId | null>(null);
  const sv = useMemo(
    () => sceneView(scene?.data.expressed_emotion as Record<string, unknown> | null),
    [scene],
  );
  const view: View | null = mode === 'scene' ? sv : moment;
  const hasAny = store.status === 'ok' || !!sv;

  if (!hasAny && store.status !== 'idle')
    return (
      <PanelEmpty icon={HeartPulse} prompt="P11 (emotion engine: run the emotion stages)">
        Expressed emotion from faces, voices, words and the score, with nuances and where each
        reading comes from.
      </PanelEmpty>
    );
  const selected = picked ?? view?.family ?? null;
  return (
    <div className="space-y-3" data-testid="emotion-panel">
      <div className="flex items-center justify-between gap-2">
        <div className="min-h-7" aria-live="polite">
          {view && isExpressive(view) ? (
            <EmotionChip family={view.family} nuance={view.nuance} intensity={view.intensity} />
          ) : (
            <span className="text-xs text-ink-subtle">{view ? 'Neutral' : 'No reading here'}</span>
          )}
        </div>
        <div role="radiogroup" aria-label="Emotion scope" className="flex rounded-lg bg-surface-2 p-0.5 text-2xs">
          {(['now', 'scene'] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              onClick={() => setMode(m)}
              className={cn(
                'rounded-md px-2 py-1 font-medium transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
                mode === m ? 'bg-surface-3 text-ink' : 'text-ink-subtle hover:text-ink-muted',
              )}
            >
              {m === 'now' ? 'Now' : 'Scene'}
            </button>
          ))}
        </div>
      </div>

      <EmotionRadar values={view?.families ?? {}} selected={selected} onSelect={setPicked} />

      {view && selected && <NuanceBars view={view} family={selected} />}
      {view && <SourceBreakdown sources={view.sources} />}
      {view && <AffectDot valence={view.valence} arousal={view.arousal} />}
      {mode === 'scene' && view?.peak && <PeakLink peak={view.peak} />}
      <p className="text-2xs text-ink-subtle" title={view?.rationale ?? undefined}>
        Expressed on screen: faces, voices, words, score and sound events
        {mode === 'scene' ? ', time-integrated over the scene' : ''}. What the audience feels
        comes with P14.
      </p>
    </div>
  ); // prettier-ignore
}

function NuanceBars({ view, family }: { view: View; family: EmotionFamilyId }) {
  const theme = useTheme();
  const list = view.nuances[family] ?? [];
  const famP = view.families[family] ?? 0;
  if (!list.length)
    return (
      <p className="text-2xs text-ink-subtle">
        No nuance detail for {EMOTION_BY_ID[family].label} here.
      </p>
    );
  return (
    <section aria-label={`${EMOTION_BY_ID[family].label} nuances`} className="space-y-1">
      <h4 className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wider text-ink-subtle">
        <EmotionIcon family={family} className="size-3.5" style={{ color: emotionColor(family, theme) }} />
        {EMOTION_BY_ID[family].label} · {pct(famP)} of the reading
      </h4>
      <ul className="space-y-0.5">
        {list.slice(0, 6).map((n) => (
          <NuanceRow key={n.id} id={n.id} share={n.share} color={nuanceShade(n.id, theme)} />
        ))}
      </ul>
    </section>
  ); // prettier-ignore
}

function NuanceRow({ id, share, color }: { id: string; share: number; color: string }) {
  const [w] = useTween([share]);
  return (
    <li className="grid grid-cols-[6.5rem_1fr_2.5rem] items-center gap-2 text-2xs">
      <span className="truncate text-ink-muted">{pretty(id)}</span>
      <span className="h-1.5 overflow-hidden rounded-full bg-surface-2" aria-hidden>
        <span className="block h-full rounded-full" style={{ width: `${Math.max(2, (w ?? 0) * 100)}%`, background: color }} />
      </span>
      <span className="tabular text-right text-ink-subtle">{pct(share)}</span>
    </li>
  ); // prettier-ignore
}

function SourceBreakdown({ sources }: { sources: View['sources'] }) {
  const theme = useTheme();
  const rows = SOURCE_ORDER.filter((s) => (sources[s]?.share ?? 0) > 0.005);
  if (!rows.length) return null;
  return (
    <section aria-label="Where the reading comes from" className="space-y-1">
      <h4 className="text-2xs font-medium uppercase tracking-wider text-ink-subtle">Sources</h4>
      <ul className="space-y-0.5">
        {rows.map((s) => {
          const m = sources[s]!;
          const Icon = SOURCE_META[s].icon;
          const expressive = isExpressive({ intensity: m.intensity ?? 0, neutral: m.neutral });
          return (
            <li key={s} className="grid grid-cols-[5.5rem_1fr_auto] items-center gap-2 text-2xs">
              <span className="flex items-center gap-1 text-ink-muted">
                <Icon aria-hidden className="size-3.5 text-ink-subtle" />
                {SOURCE_META[s].label}
              </span>
              <span className="h-1.5 overflow-hidden rounded-full bg-surface-2" aria-hidden>
                <span
                  className="block h-full rounded-full"
                  style={{ width: `${m.share * 100}%`, background: m.family && expressive ? emotionColor(m.family, theme) : 'rgb(var(--ink-subtle))' }}
                />
              </span>
              <span className="flex items-center gap-1 tabular text-ink-subtle">
                {pct(m.share)}
                {m.family && expressive ? (
                  <span className="flex items-center gap-0.5 text-ink-muted">
                    <EmotionIcon family={m.family} className="size-3" style={{ color: emotionColor(m.family, theme) }} />
                    {EMOTION_BY_ID[m.family].label.split(' / ')[0]}
                  </span>
                ) : (
                  <span>neutral</span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  ); // prettier-ignore
}

/** Valence (−1..1, x) × arousal (0..1, y): a dot in the circumplex. */
export function AffectDot({ valence, arousal }: { valence: number; arousal: number }) {
  const [v, a] = useTween([valence, arousal]);
  const x = (((v ?? 0) + 1) / 2) * 100;
  const y = (1 - (a ?? 0)) * 100;
  const label = `Valence ${valence >= 0 ? '+' : ''}${valence.toFixed(2)}, arousal ${arousal.toFixed(2)}`;
  return (
    <section aria-label="Valence and arousal" className="space-y-1">
      <h4 className="flex justify-between text-2xs font-medium uppercase tracking-wider text-ink-subtle">
        <span>Valence · arousal</span>
        <span className="tabular normal-case tracking-normal">{label.replace('Valence ', '').replace(', arousal ', ' · ')}</span>
      </h4>
      <div role="img" aria-label={label} className="relative h-24 rounded-lg bg-surface-2 text-[9px] text-ink-subtle">
        <span className="absolute inset-x-0 top-1/2 h-px bg-border" aria-hidden />
        <span className="absolute inset-y-0 left-1/2 w-px bg-border" aria-hidden />
        <span className="absolute left-1.5 top-1">tense · angry</span>
        <span className="absolute right-1.5 top-1">excited · elated</span>
        <span className="absolute bottom-1 left-1.5">sad · tired</span>
        <span className="absolute bottom-1 right-1.5">calm · content</span>
        <span
          className="absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent ring-2 ring-surface-1"
          style={{ left: `${x}%`, top: `${y}%` }}
        />
      </div>
    </section>
  ); // prettier-ignore
}

function PeakLink({ peak }: { peak: Peak }) {
  const player = usePlayer();
  return (
    <button
      type="button"
      onClick={() => player.seek(peak.t)}
      className="flex w-full items-center gap-2 rounded-lg bg-surface-2/60 px-2 py-1.5 text-left text-2xs text-ink-muted hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
    >
      <span className="text-ink-subtle">Peak</span>
      <EmotionChip family={peak.family} nuance={peak.nuance} intensity={peak.intensity} size="sm" />
      <span className="ml-auto tabular">{formatTimecode(peak.t)}</span>
    </button>
  );
}

export { RADAR_FAMILIES };
