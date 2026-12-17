import { Mic } from 'lucide-react';
import { useMemo } from 'react';

import { characterColor } from '@/design/characters';
import { speakerColor, speakerNumber } from '@/design/speakers';
import { useCharacters, useSegments, type Segment } from '@/lib/api';

import { registerTrack, type TrackDef } from '../registry';
import { segmentsData, type SegmentsData, type SegmentsOptions } from './types';

/* Speaker lanes: one lane per person speaking (P10 names the voices: the lane is the character),
   then the voices nobody is named for yet (S1…SN, P07). Lyrics have no speaker. */

const nf = new Intl.NumberFormat('en');

/** Lane order: named people by lead rank (unranked after, by name), then S1, S2, …
 * `rank` maps a lane (character name) to its lead rank. */
export function speakerLanes(groups: Iterable<string>, rank: Map<string, number> = new Map()): string[] {
  return [...new Set(groups)].sort((a, b) => {
    const na = speakerNumber(a);
    const nb = speakerNumber(b);
    if (na != null && nb != null) return na - nb;
    if (na != null) return 1;
    if (nb != null) return -1;
    const ra = rank.get(a) ?? 1e9;
    const rb = rank.get(b) ?? 1e9;
    return ra !== rb ? ra - rb : a.localeCompare(b);
  });
}; // prettier-ignore

/** Segment colour: the character's rank colour when named, else the voice cluster's. */
export function laneColor(s: Segment, theme: 'dark' | 'light'): string {
  const rank = s.data.character_rank;
  if (typeof rank === 'number') return characterColor(rank, theme);
  return speakerColor(String(s.data.speaker_cluster ?? s.group ?? ''), theme);
}

export const speakerTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'speakers',
  label: 'Speakers',
  icon: Mic,
  type: 'lanes',
  height: 72,
  order: 14,
  description: 'Who speaks when: a lane per person (P10), unnamed voices last',
  options: {
    colorOf: (s, p) => laneColor(s, p.theme),
    labelOf: (s) => s.label,
  },
  useData: (ctx) => {
    const q = useSegments(ctx.movieId, 'utterance');
    const chars = useCharacters(ctx.movieId);
    const data = useMemo(() => {
      if (!q.data) return null;
      const byKey = new Map(
        (chars.data?.characters ?? []).filter((c) => c.key).map((c) => [c.key!, c]),
      );
      const rank = new Map<string, number>();
      const items = q.data.items
        .filter((s) => s.data.kind !== 'lyrics' && s.group)
        .map((s) => {
          const c = typeof s.data.speaker_key === 'string' ? byKey.get(s.data.speaker_key) : undefined;
          if (!c?.lead_rank) return s;
          rank.set(s.group ?? '', c.lead_rank);
          return { ...s, data: { ...s.data, character_rank: c.lead_rank } };
        }); // prettier-ignore
      return segmentsData(
        items,
        speakerLanes(
          items.map((s) => s.group ?? ''),
          rank,
        ),
      );
    }, [q.data, chars.data]);
    if (q.isError) return { status: 'error', data: null };
    if (!data) return { status: 'loading', data: null };
    if (!data.items.length) return { status: 'empty', data: null };
    const voices = data.groups.filter((g) => speakerNumber(g) != null).length;
    return {
      status: 'ready',
      data,
      note:
        `${data.groups.length - voices} people` +
        (voices ? ` + ${voices} unnamed voices` : '') +
        ` · ${nf.format(data.items.length)} lines`,
    };
  },
};

registerTrack(speakerTrack);
