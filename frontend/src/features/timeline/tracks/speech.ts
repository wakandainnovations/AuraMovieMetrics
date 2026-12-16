import { Mic } from 'lucide-react';
import { useMemo } from 'react';

import { speakerColor, speakerNumber } from '@/design/speakers';
import { useSegments } from '@/lib/api';

import { registerTrack, type TrackDef } from '../registry';
import { segmentsData, type SegmentsData, type SegmentsOptions } from './types';

/* Speaker lanes (P07): one lane per diarized speaker (S1…SN by talk time; P10 names them),
   built from the utterance segments. Lyrics have no speaker and stay off the lanes. */

const nf = new Intl.NumberFormat('en');

/** Lane order: S1, S2, … then named characters (P10) alphabetically. */
export function speakerLanes(groups: Iterable<string>): string[] {
  return [...new Set(groups)].sort((a, b) => {
    const na = speakerNumber(a);
    const nb = speakerNumber(b);
    if (na != null && nb != null) return na - nb;
    if (na != null) return -1;
    if (nb != null) return 1;
    return a.localeCompare(b);
  });
}

export const speakerTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'speakers',
  label: 'Speakers',
  icon: Mic,
  type: 'lanes',
  height: 72,
  order: 14,
  description: 'Who speaks when: a lane per diarized speaker (P07; named in P10)',
  options: {
    colorOf: (s, p) => speakerColor(String(s.data.speaker_cluster ?? s.group ?? ''), p.theme),
    labelOf: (s) => s.label,
  },
  useData: (ctx) => {
    const q = useSegments(ctx.movieId, 'utterance');
    const data = useMemo(() => {
      if (!q.data) return null;
      const items = q.data.items.filter((s) => s.data.kind !== 'lyrics' && s.group);
      return segmentsData(items, speakerLanes(items.map((s) => s.group ?? '')));
    }, [q.data]);
    if (q.isError) return { status: 'error', data: null };
    if (!data) return { status: 'loading', data: null };
    if (!data.items.length) return { status: 'empty', data: null };
    return {
      status: 'ready',
      data,
      note: `${data.groups.length} speakers · ${nf.format(data.items.length)} lines`,
    };
  },
};

registerTrack(speakerTrack);
