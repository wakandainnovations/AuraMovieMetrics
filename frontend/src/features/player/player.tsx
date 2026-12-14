import { AlertTriangle, Loader2, Play } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { useScreeningPrefs } from '@/features/screening-room/prefs';
import { cn } from '@/lib/cn';

import { usePlayer, usePlayerState } from './context';
import { PlayerControls, type SubtitleChoice } from './controls';
import { OverlayCanvas } from './overlays';

export interface PlayerProps {
  src: string;
  title: string;
  /** Subtitle overlay slot (rendered above the canvas overlays). */
  subtitleSlot?: ReactNode;
  subtitles: SubtitleChoice[];
  /** Extra overlay slot (badges, hints) above the picture. */
  children?: ReactNode;
  className?: string;
  /** Compact chrome (mini player): no control bar, click toggles playback. */
  compact?: boolean;
}

/**
 * The proxy <video> with custom controls, a canvas overlay slot and a subtitle overlay slot. The
 * element is attached to the PlayerController; everything else reads time from its clock.
 */
export function Player({
  src,
  title,
  subtitleSlot,
  subtitles,
  children,
  className,
  compact,
}: PlayerProps) {
  const player = usePlayer();
  const boxRef = useRef<HTMLDivElement>(null);
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  const playing = usePlayerState((s) => s.playing);
  const waiting = usePlayerState((s) => s.waiting);
  const ready = usePlayerState((s) => s.ready);
  const error = usePlayerState((s) => s.error);

  // attach in an effect (not the ref callback) so StrictMode's remount re-attaches the element
  useEffect(() => {
    if (!video) return;
    const { volume, muted } = useScreeningPrefs.getState();
    player.attach(video);
    player.setVolume(volume);
    if (video.muted !== muted) player.toggleMute();
    return () => player.attach(null);
  }, [player, video]);

  // keep volume/mute in the user's prefs
  useEffect(
    () =>
      player.store.subscribe((s, prev) => {
        if (s.volume !== prev.volume || s.muted !== prev.muted)
          useScreeningPrefs.getState().set({ volume: s.volume, muted: s.muted });
      }),
    [player],
  );

  useEffect(() => {
    const onFs = () =>
      player.store.setState({ fullscreen: document.fullscreenElement === boxRef.current });
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, [player]);

  return (
    <div
      ref={boxRef}
      data-player-root
      data-playing={playing || undefined}
      className={cn('group/player relative isolate overflow-hidden bg-black', className)}
    >
      <video
        ref={setVideo}
        src={src}
        preload="auto"
        playsInline
        crossOrigin="anonymous"
        aria-label={`${title}: video`}
        data-testid="screening-video"
        className="absolute inset-0 size-full object-contain"
        onClick={() => player.toggle()}
        onDoubleClick={() => void player.toggleFullscreen(boxRef.current)}
      />
      <OverlayCanvas video={video} />
      {subtitleSlot}
      {children}

      {(waiting || (!ready && !error)) && (
        <div className="pointer-events-none absolute inset-0 grid place-items-center">
          <Loader2 aria-label="Loading video" className="size-8 animate-spin text-white/80" />
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="absolute inset-0 grid place-items-center bg-black/70 p-6 text-center text-sm text-white"
        >
          <div className="space-y-2">
            <AlertTriangle aria-hidden className="mx-auto size-6 text-warn" />
            <p>{error}</p>
            <p className="text-white/70">Try re-running the proxy stage from the Analysis page.</p>
          </div>
        </div>
      )}
      {ready && !playing && !compact && (
        <button
          type="button"
          tabIndex={-1}
          aria-hidden
          onClick={() => player.play()}
          className="absolute left-1/2 top-1/2 grid size-16 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-black/55 text-white opacity-0 shadow-3 ring-1 ring-white/20 backdrop-blur transition-opacity duration-base group-hover/player:opacity-100"
        >
          <Play className="ml-1 size-7" />
        </button>
      )}

      {!compact && (
        <PlayerControls
          subtitles={subtitles}
          onFullscreen={() => void player.toggleFullscreen(boxRef.current)}
          className={cn(
            'absolute inset-x-0 bottom-0 transition-opacity duration-base',
            'opacity-100 group-data-[playing]/player:opacity-0 group-data-[playing]/player:focus-within:opacity-100 group-data-[playing]/player:group-hover/player:opacity-100',
          )}
        />
      )}
    </div>
  );
}
