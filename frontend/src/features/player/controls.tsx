import {
  Captions,
  CaptionsOff,
  ChevronLeft,
  ChevronRight,
  Gauge,
  Maximize,
  Minimize,
  Pause,
  PictureInPicture2,
  Play,
  RectangleHorizontal,
  Volume1,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { useRef } from 'react';

import {
  IconButton,
  Menu,
  MenuContent,
  MenuLabel,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuTrigger,
  Tooltip,
} from '@/components/ui';
import { useScreeningPrefs, type ScreeningPrefs } from '@/features/screening-room/prefs';
import { cn } from '@/lib/cn';

import { useClockEffect, usePlayer, usePlayerState } from './context';
import { PLAYBACK_RATES } from './controller';
import { formatFrameTimecode } from './timecode';

/**
 * A subtitle menu entry. `value` is `en` / `original` (the transcript, P07) or `track:<n>` (an
 * embedded subtitle track, index into media.subtitles).
 */
export interface SubtitleChoice {
  value: string;
  label: string;
}

/** The menu value for the current prefs ('off' when subtitles are off). */
export function subtitleValue(p: {
  subtitles: boolean;
  subtitleSource: string;
  subtitleTrack: number | null;
}): string {
  if (!p.subtitles) return 'off';
  if (p.subtitleSource !== 'embedded') return p.subtitleSource;
  return p.subtitleTrack == null ? 'track:default' : `track:${p.subtitleTrack}`;
}

/** Prefs for a menu value. */
export function subtitlePrefs(v: string): Partial<ScreeningPrefs> {
  if (v === 'off') return { subtitles: false };
  if (v === 'en' || v === 'original') return { subtitles: true, subtitleSource: v };
  const n = v.slice('track:'.length);
  return {
    subtitles: true,
    subtitleSource: 'embedded',
    subtitleTrack: n === 'default' ? null : Number(n),
  };
}

const btn = 'text-white/85 hover:bg-white/15 hover:text-white';

/** Live timecode text, written straight to the DOM on every frame (no React re-render). */
export function LiveTimecode({
  className,
  frames = true,
}: {
  className?: string;
  frames?: boolean;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const fps = usePlayerState((s) => s.fps);
  useClockEffect((t) => {
    if (ref.current) ref.current.textContent = formatFrameTimecode(t, frames ? fps : undefined);
  });
  return (
    <span ref={ref} data-testid="current-timecode" className={cn('tabular font-mono', className)} />
  );
}

export function PlayerControls({
  subtitles,
  onFullscreen,
  className,
}: {
  subtitles: SubtitleChoice[];
  onFullscreen: () => void;
  className?: string;
}) {
  const player = usePlayer();
  const playing = usePlayerState((s) => s.playing);
  const shuttle = usePlayerState((s) => s.shuttle);
  const rate = usePlayerState((s) => s.rate);
  const duration = usePlayerState((s) => s.duration);
  const fps = usePlayerState((s) => s.fps);
  const volume = usePlayerState((s) => s.volume);
  const muted = usePlayerState((s) => s.muted);
  const fullscreen = usePlayerState((s) => s.fullscreen);
  const prefs = useScreeningPrefs();
  const VolIcon = muted || volume === 0 ? VolumeX : volume < 0.5 ? Volume1 : Volume2;
  const subsOn = prefs.subtitles && subtitles.length > 0;
  const current = subtitleValue(prefs);
  const transcriptChoices = subtitles.filter((s) => !s.value.startsWith('track:'));
  const embeddedChoices = subtitles.filter((s) => s.value.startsWith('track:'));

  return (
    <div
      role="toolbar"
      aria-label="Playback controls"
      className={cn(
        'flex items-center gap-1 bg-gradient-to-t from-black/85 via-black/60 to-transparent px-3 pb-2 pt-8 text-white',
        className,
      )}
    >
      <IconButton
        label={playing ? 'Pause' : 'Play'}
        shortcut="Space"
        size="sm"
        className={btn}
        onClick={() => player.toggle()}
      >
        {playing ? <Pause aria-hidden /> : <Play aria-hidden />}
      </IconButton>
      <IconButton
        label="Previous frame"
        shortcut=","
        size="sm"
        className={btn}
        onClick={() => player.stepFrames(-1)}
      >
        <ChevronLeft aria-hidden />
      </IconButton>
      <IconButton
        label="Next frame"
        shortcut="."
        size="sm"
        className={btn}
        onClick={() => player.stepFrames(1)}
      >
        <ChevronRight aria-hidden />
      </IconButton>
      <p className="ml-1 text-xs text-white/90">
        <LiveTimecode />
        <span className="text-white/60"> / </span>
        <span className="tabular font-mono text-white/70">
          {formatFrameTimecode(duration, fps)}
        </span>
      </p>
      {shuttle !== 0 && (
        <span
          role="status"
          className="ml-2 rounded-md bg-accent px-1.5 py-0.5 font-mono text-2xs font-semibold text-accent-ink"
        >
          {shuttle < 0 ? '◀◀' : '▶▶'} {Math.abs(shuttle)}×
        </span>
      )}
      <div className="flex-1" />

      <Menu>
        <Tooltip content="Playback speed" shortcut="< >">
          <MenuTrigger asChild>
            <button
              type="button"
              aria-label={`Playback speed ${rate}×`}
              className={cn('flex h-8 items-center gap-1 rounded-lg px-2 text-xs', btn)}
            >
              <Gauge aria-hidden className="size-4" />
              <span className="tabular font-mono">{rate}×</span>
            </button>
          </MenuTrigger>
        </Tooltip>
        <MenuContent>
          <MenuLabel>Speed</MenuLabel>
          <MenuRadioGroup value={String(rate)} onValueChange={(v) => player.setRate(Number(v))}>
            {PLAYBACK_RATES.map((r) => (
              <MenuRadioItem key={r} value={String(r)}>
                {r === 1 ? 'Normal' : `${r}×`}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
        </MenuContent>
      </Menu>

      <Menu>
        <Tooltip content="Subtitles" shortcut="C">
          <MenuTrigger asChild>
            <button
              type="button"
              aria-label={subsOn ? 'Subtitles: on' : 'Subtitles: off'}
              disabled={!subtitles.length}
              className={cn('grid size-8 place-items-center rounded-lg disabled:opacity-40', btn)}
            >
              {subsOn ? (
                <Captions aria-hidden className="size-4" />
              ) : (
                <CaptionsOff aria-hidden className="size-4" />
              )}
            </button>
          </MenuTrigger>
        </Tooltip>
        <MenuContent>
          <MenuLabel>Subtitles</MenuLabel>
          <MenuRadioGroup
            value={subsOn ? current : 'off'}
            onValueChange={(v) => prefs.set(subtitlePrefs(v))}
          >
            <MenuRadioItem value="off">Off</MenuRadioItem>
            {transcriptChoices.length > 0 && <MenuSeparator />}
            {transcriptChoices.map((s) => (
              <MenuRadioItem key={s.value} value={s.value}>
                {s.label}
              </MenuRadioItem>
            ))}
            {embeddedChoices.length > 0 && <MenuSeparator />}
            {embeddedChoices.length > 0 && (
              <MenuRadioItem value="track:default">Embedded: default track</MenuRadioItem>
            )}
            {embeddedChoices.map((s) => (
              <MenuRadioItem key={s.value} value={s.value}>
                {s.label}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
        </MenuContent>
      </Menu>

      <div className="group/vol flex items-center">
        <IconButton
          label={muted ? 'Unmute' : 'Mute'}
          shortcut="⇧M"
          size="sm"
          className={btn}
          onClick={() => player.toggleMute()}
        >
          <VolIcon aria-hidden />
        </IconButton>
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={muted ? 0 : volume}
          aria-label="Volume"
          aria-valuetext={`${Math.round((muted ? 0 : volume) * 100)}%`}
          onChange={(e) => player.setVolume(Number(e.target.value))}
          className="w-0 cursor-pointer accent-[rgb(var(--accent))] opacity-0 transition-[width,opacity] duration-base focus-visible:w-20 focus-visible:opacity-100 group-hover/vol:w-20 group-hover/vol:opacity-100"
        />
      </div>

      <IconButton
        label={prefs.metricsFollow ? 'Exit metrics follow' : 'Metrics follow (mini player)'}
        shortcut="P"
        size="sm"
        aria-pressed={prefs.metricsFollow}
        className={cn(btn, prefs.metricsFollow && 'text-accent')}
        onClick={() => prefs.toggle('metricsFollow')}
      >
        <PictureInPicture2 aria-hidden />
      </IconButton>
      <IconButton
        label={prefs.theater ? 'Exit theater mode' : 'Theater mode'}
        shortcut="W"
        size="sm"
        aria-pressed={prefs.theater}
        className={cn(btn, prefs.theater && 'text-accent')}
        onClick={() => prefs.toggle('theater')}
      >
        <RectangleHorizontal aria-hidden />
      </IconButton>
      <IconButton
        label={fullscreen ? 'Exit fullscreen' : 'Fullscreen'}
        shortcut="⇧F"
        size="sm"
        className={btn}
        onClick={onFullscreen}
      >
        {fullscreen ? <Minimize aria-hidden /> : <Maximize aria-hidden />}
      </IconButton>
    </div>
  );
}
