import { useMemo } from 'react';

import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import type { Segment } from '@/lib/api';

import { usePlaybackDerived } from './context';

/**
 * The subtitle overlay slot: renders the active cue from timed segments (embedded subtitles now;
 * the ASR/translated transcript can feed the same slot later). Re-renders only when the cue changes.
 */
export function SubtitleOverlay({ cues, raised }: { cues: Segment[]; raised?: boolean }) {
  const index = useMemo(() => buildIntervalIndex(cues), [cues]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 15, [index]);
  const cue = i >= 0 ? cues[i] : undefined;
  return (
    <div
      className={`pointer-events-none absolute inset-x-0 flex justify-center px-[8%] transition-[bottom] duration-base ease-out ${raised ? 'bottom-20' : 'bottom-6'}`}
      aria-live="off"
    >
      {cue?.label && (
        <p
          data-testid="subtitle-cue"
          className="whitespace-pre-line rounded-md bg-black/70 px-3 py-1 text-center text-[clamp(14px,2.1vw,26px)] font-medium leading-snug text-white [text-shadow:0_1px_2px_rgb(0_0_0/0.8)]"
        >
          {cue.label}
        </p>
      )}
    </div>
  );
}
