import { AudioLines, Headphones } from 'lucide-react';
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useStore } from 'zustand';

import { Badge, Meter } from '@/components/ui';
import { AUDIO_CLASS_BY_ID, isAudioClass, themeColor } from '@/design/audio';
import { useTheme } from '@/lib/theme';
import { usePlaybackDerived, usePlaybackTime, usePlayer } from '@/features/player/context';
import { effectiveGains, type MixPreset, type StemMixer } from '@/features/player/stem-mixer';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import type { SeriesCache } from '@/features/timeline/series-cache';
import { eventIcon, isRecurring, themeIdOf } from '@/features/timeline/tracks/audio';
import { useSegments, useSeriesCatalog, type Segment } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';

import { useScreening } from '../context';
import { PanelEmpty } from '../rail';

/* Audio panel (P06): what is heard now (class, loudness, music energy, dialogue clarity), the
 * stem mixer (original / dialogue only / music only / custom), the current BGM cue and the
 * audio events around the playhead. */

const STEM_LABEL: Record<string, string> = {
  dialogue: 'Dialogue',
  music: 'Music',
  vocals: 'Vocals',
  drums: 'Drums',
  bass: 'Bass',
  other: 'Other',
};
const STEM_HINT: Record<string, string> = {
  dialogue: 'vocals outside songs',
  music: 'drums + bass + other',
};

function useAt(items: Segment[] | undefined, hz = 4): Segment | null {
  const index = useMemo(() => buildIntervalIndex(items ?? []), [items]);
  const i = usePlaybackDerived((t) => itemAt(index, t), hz, [index]);
  return (items ?? [])[i] ?? null;
}

/** A series value at the playhead (native resolution); re-renders as tiles arrive. */
function useSeriesValue(cache: SeriesCache, key: string, column: string, t: number) {
  const { movieId } = useScreening();
  const item = useSeriesCatalog(movieId).data?.items.find((x) => x.key === key);
  const [, bump] = useState(0);
  useEffect(() => cache.onUpdate(() => bump((n) => n + 1)), [cache]);
  if (!item) return null;
  const dt = item.resolution_hz > 0 ? 1 / item.resolution_hz : 1;
  const win = cache.window({ key, columns: item.columns, nativeDt: dt, cache }, 0, t, t + dt);
  const v = win.values[column]?.mean[0];
  return v == null || !Number.isFinite(v) ? null : v;
}

export function AudioPanel() {
  const { movieId, movie, seriesCache, mixer } = useScreening();
  const classes = useSegments(movieId, 'audio_class').data;
  if (!classes?.items.length && !mixer)
    return (
      <PanelEmpty icon={AudioLines} prompt="P06 (audio analysis)">
        Audio classes, loudness, stems and events appear after the audio stages run.
      </PanelEmpty>
    );
  return (
    <div className="space-y-4">
      <NowSection cache={seriesCache} classes={classes?.items} />
      {mixer && (
        <MixerSection mixer={mixer} approximate={movie?.media.stems?.approximate ?? false} />
      )}
      <CueSection />
      <EventsSection />
    </div>
  );
}

// ---------------------------------------------------------------- now
function NowSection({ cache, classes }: { cache: SeriesCache; classes: Segment[] | undefined }) {
  const theme = useTheme();
  const t = usePlaybackTime(4);
  const cls = useAt(classes);
  const lufs = useSeriesValue(cache, 'audio.loudness', 'short_term', t);
  const energy = useSeriesValue(cache, 'audio.music_energy', 'value', t);
  const snr = useSeriesValue(cache, 'audio.intelligibility', 'snr_db', t);
  const id = cls && isAudioClass(cls.group) ? cls.group : null;
  const conf = typeof cls?.data.confidence === 'number' ? cls.data.confidence : null;
  return (
    <section aria-labelledby="audio-now" className="space-y-2">
      <h3 id="audio-now" className="text-2xs font-medium uppercase tracking-wide text-ink-subtle">
        Now
      </h3>
      <div className="flex items-center gap-2 text-sm" aria-live="off">
        {id ? (
          <>
            <span
              aria-hidden
              className="size-3 shrink-0 rounded-sm"
              style={{ background: AUDIO_CLASS_BY_ID[id].color[theme] }}
            />
            <span className="font-medium text-ink">{AUDIO_CLASS_BY_ID[id].label}</span>
            {conf !== null && (
              <span className="tabular font-mono text-2xs text-ink-subtle">
                {Math.round(conf * 100)}%
              </span>
            )}
          </>
        ) : (
          <span className="text-ink-subtle">No audio class here</span>
        )}
      </div>
      {typeof cls?.data.rationale === 'string' && (
        <p className="text-2xs text-ink-subtle">{cls.data.rationale}</p>
      )}
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        <dt className="text-ink-muted">Loudness</dt>
        <dd className="tabular text-right font-mono text-ink">
          {lufs === null || lufs < -69 ? '—' : `${lufs.toFixed(1)} LUFS`}
        </dd>
        {snr !== null && (
          <>
            <dt className="text-ink-muted">Dialogue vs music</dt>
            <dd className="tabular text-right font-mono text-ink">
              {snr >= 0 ? '+' : ''}
              {snr.toFixed(1)} dB{snr < 5 ? ' · masked' : ''}
            </dd>
          </>
        )}
      </dl>
      <Meter
        label="Music energy"
        showLabel
        size="sm"
        value={energy ?? 0}
        max={1}
        color={AUDIO_CLASS_BY_ID.music.color[theme]}
        format={(v) => (energy === null ? '—' : `${Math.round(v * 100)}%`)}
      />
    </section>
  );
}

// ---------------------------------------------------------------- mixer
const PRESET_LABEL: Record<MixPreset, string> = {
  original: 'Original',
  dialogue: 'Dialogue only',
  music: 'Music only',
  custom: 'Custom',
};

const PRESETS = Object.keys(PRESET_LABEL) as MixPreset[];

function MixerSection({ mixer, approximate }: { mixer: StemMixer; approximate: boolean }) {
  const state = useStore(mixer.store);
  const player = usePlayer();
  const gains = effectiveGains(state.channels);
  const hasVideo = useSyncExternalStore(
    (cb) => player.store.subscribe(cb),
    () => player.element != null,
  );
  const sync = state.sync;
  return (
    <section aria-labelledby="audio-stems" className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3
          id="audio-stems"
          className="text-2xs font-medium uppercase tracking-wide text-ink-subtle"
        >
          <Headphones aria-hidden className="mr-1 inline size-3.5 align-[-2px]" />
          Stems
        </h3>
        {approximate && (
          <Badge tone="warn" size="sm" title="Weight-free HPSS stems, not Demucs">
            approximate
          </Badge>
        )}
      </div>
      <div
        role="radiogroup"
        aria-label="Listen to"
        className="grid grid-cols-2 gap-1"
        onKeyDown={(e) => {
          // WAI-ARIA radio group: arrows move the selection (and focus), wrapping around
          const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
          if (step === undefined || !hasVideo) return;
          e.preventDefault();
          const i = PRESETS.indexOf(state.preset);
          const next = PRESETS[(i + step + PRESETS.length) % PRESETS.length];
          if (next === undefined) return;
          mixer.setPreset(next);
          e.currentTarget.querySelector<HTMLElement>(`[data-preset="${next}"]`)?.focus();
        }}
      >
        {PRESETS.map((p) => (
          <button
            key={p}
            type="button"
            role="radio"
            data-preset={p}
            aria-checked={state.preset === p}
            tabIndex={state.preset === p ? 0 : -1}
            disabled={!hasVideo}
            onClick={() => mixer.setPreset(p)}
            className={cn(
              'h-8 rounded-lg px-2 text-xs font-medium transition-colors duration-fast',
              state.preset === p
                ? 'bg-accent text-accent-ink'
                : 'bg-surface-2 text-ink hover:bg-surface-3',
            )}
          >
            {PRESET_LABEL[p]}
          </button>
        ))}
      </div>
      <ul className="space-y-1" aria-label="Stem channels">
        {state.channels.map((c) => {
          const label = STEM_LABEL[c.name] ?? c.name;
          const heard = state.engaged && (gains[c.name] ?? 0) > 0;
          return (
            <li
              key={c.name}
              className={cn(
                'grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-1 rounded-md px-1.5 py-1',
                heard ? 'bg-surface-2' : '',
              )}
            >
              <label className="min-w-0 text-xs">
                <span className={cn('block truncate', heard ? 'text-ink' : 'text-ink-muted')}>
                  {label}
                  {STEM_HINT[c.name] && (
                    <span className="ml-1 text-2xs text-ink-subtle">{STEM_HINT[c.name]}</span>
                  )}
                </span>
                <input
                  type="range"
                  min={0}
                  max={1.5}
                  step={0.05}
                  value={c.gain}
                  aria-label={`${label} level`}
                  aria-valuetext={`${Math.round(c.gain * 100)}%`}
                  disabled={!hasVideo}
                  onChange={(e) => mixer.setGain(c.name, Number(e.target.value))}
                  className="mt-0.5 w-full accent-[rgb(var(--accent))]"
                />
              </label>
              <ToggleChip
                pressed={c.muted}
                label={`Mute ${label}`}
                onClick={() => mixer.toggleMute(c.name)}
                disabled={!hasVideo}
              >
                M
              </ToggleChip>
              <ToggleChip
                pressed={c.solo}
                label={`Solo ${label}`}
                onClick={() => mixer.toggleSolo(c.name)}
                disabled={!hasVideo}
              >
                S
              </ToggleChip>
            </li>
          );
        })}
      </ul>
      <p className="text-2xs text-ink-subtle" data-testid="stem-sync">
        {!state.engaged
          ? 'Playing the original soundtrack.'
          : sync.buffering.length
            ? `Buffering ${sync.buffering.map((n) => STEM_LABEL[n] ?? n).join(', ')}…`
            : sync.driftMs === null
              ? 'Stems follow the video.'
              : `In sync: drift ${sync.driftMs} ms (mean ${sync.meanDriftMs}, max ${sync.maxDriftMs} ms)`}
      </p>
    </section>
  );
}

function ToggleChip({
  pressed,
  label,
  onClick,
  disabled,
  children,
}: {
  pressed: boolean;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'size-7 rounded-md font-mono text-2xs font-semibold transition-colors duration-fast disabled:opacity-50',
        pressed ? 'bg-accent text-accent-ink' : 'bg-surface-3 text-ink-muted hover:text-ink',
      )}
    >
      {children}
    </button>
  );
}

// ---------------------------------------------------------------- BGM
function CueSection() {
  const { movieId } = useScreening();
  const theme = useTheme();
  const cues = useSegments(movieId, 'bgm_cue').data?.items;
  const cue = useAt(cues);
  if (!cues?.length) return null;
  const mood = (cue?.data.mood ?? {}) as Record<string, number>;
  const top = Object.entries(mood).slice(0, 3);
  return (
    <section aria-labelledby="audio-bgm" className="space-y-1.5">
      <h3 id="audio-bgm" className="text-2xs font-medium uppercase tracking-wide text-ink-subtle">
        Score
      </h3>
      {cue ? (
        <>
          <div className="flex items-center gap-2 text-sm">
            <span
              aria-hidden
              className="size-3 shrink-0 rounded-sm"
              style={{ background: themeColor(themeIdOf(cue), isRecurring(cue), theme) }}
            />
            <span className="font-medium text-ink">{cue.label ?? 'BGM'}</span>
            <span className="text-2xs text-ink-subtle">
              {isRecurring(cue)
                ? `recurring · ${String(cue.data.theme_size ?? '')} cues`
                : 'heard once'}
            </span>
          </div>
          {top.length > 0 && (
            <p className="text-xs text-ink-muted">
              Mood: {top.map(([m, v]) => `${m} ${Math.round(v * 100)}%`).join(', ')}
            </p>
          )}
          {typeof cue.data.rationale === 'string' && (
            <p className="text-2xs text-ink-subtle">{cue.data.rationale}</p>
          )}
        </>
      ) : (
        <p className="text-xs text-ink-subtle">No score cue here.</p>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- events
function EventsSection() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const events = useSegments(movieId, 'audio_event').data?.items;
  const t = usePlaybackTime(2);
  if (!events?.length) return null;
  const near = events.filter((e) => e.end_s >= t - 20 && e.start_s <= t + 20).slice(0, 8);
  return (
    <section aria-labelledby="audio-events" className="space-y-1.5">
      <h3
        id="audio-events"
        className="text-2xs font-medium uppercase tracking-wide text-ink-subtle"
      >
        Events within 20 s
      </h3>
      {near.length ? (
        <ul className="space-y-0.5">
          {near.map((e) => {
            const Icon = eventIcon(e) ?? AudioLines;
            const conf = typeof e.data.confidence === 'number' ? e.data.confidence : null;
            return (
              <li key={e.id}>
                <button
                  type="button"
                  onClick={() => player.seek(e.start_s)}
                  className="flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs hover:bg-surface-2"
                  title={typeof e.data.rationale === 'string' ? e.data.rationale : undefined}
                >
                  <Icon aria-hidden className="size-3.5 shrink-0 text-ink-muted" />
                  <span className="tabular font-mono text-2xs text-ink-subtle">
                    {formatTimecode(e.start_s)}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-ink">{e.label}</span>
                  {conf !== null && (
                    <span className="tabular font-mono text-2xs text-ink-subtle">
                      {conf.toFixed(2)}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="text-xs text-ink-subtle">None nearby ({events.length} in the film).</p>
      )}
    </section>
  );
}
