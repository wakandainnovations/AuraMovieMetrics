import { useMemo } from 'react';

import { buildIntervalIndex, itemAt } from '@/features/timeline/math';

import { usePlaybackDerived } from './context';

/** A timed line for the overlay (an embedded cue or a transcript utterance). */
export interface OverlayCue {
  start_s: number;
  end_s: number;
  text: string | null;
  /** Lyrics are set in italics with a note, as on a lyric sheet. */
  lyrics?: boolean;
  lang?: string | null;
}

/**
 * The subtitle overlay: the active cue at the playback time (sampled at 15 Hz, so a line appears
 * within ~70 ms of its start). Re-renders only when the cue changes.
 */
export function SubtitleOverlay({ cues, raised }: { cues: OverlayCue[]; raised?: boolean }) {
  const index = useMemo(() => buildIntervalIndex(cues), [cues]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 15, [index]);
  const cue = i >= 0 ? cues[i] : undefined;
  return (
    <div
      className={`pointer-events-none absolute inset-x-0 flex justify-center px-[8%] transition-[bottom] duration-base ease-out ${raised ? 'bottom-20' : 'bottom-6'}`}
      aria-live="off"
    >
      {cue?.text && (
        <p
          data-testid="subtitle-cue"
          lang={cue.lang ?? undefined}
          className={`whitespace-pre-line rounded-md bg-black/70 px-3 py-1 text-center text-[clamp(14px,2.1vw,26px)] font-medium leading-snug text-white [text-shadow:0_1px_2px_rgb(0_0_0/0.8)] ${cue.lyrics ? 'italic' : ''}`}
        >
          {cue.lyrics && <span aria-hidden>♪ </span>}
          {cue.text}
          {cue.lyrics && <span aria-hidden> ♪</span>}
        </p>
      )}
    </div>
  );
}
