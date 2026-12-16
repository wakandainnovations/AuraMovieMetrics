import { useMemo } from 'react';

import { shortLabelOf } from '@/design/characters';
import { useCharacters, useSegments, type Character, type Segment } from '@/lib/api';

import type { TrackData } from '../registry';
import { segmentsData, type SegmentsData } from './types';

/* Presence lanes (P09): one lane per character, best lead rank first, from the face-track
   segments (grouped by character on the server). Extras and unclustered faces have no lane. The
   lane key carries the rank and name ("1. Veera"), which is what the lane tooltip shows. */

export const PRESENCE_LANES = 10;

const nf = new Intl.NumberFormat('en');

export function presenceData(items: Segment[], characters: Character[]): SegmentsData {
  const top = [...characters]
    .sort((a, b) => (a.lead_rank ?? 1e9) - (b.lead_rank ?? 1e9))
    .slice(0, PRESENCE_LANES);
  const lane = new Map(
    top.map((c, i) => [c.id, { key: `${c.lead_rank ?? i + 1}. ${shortLabelOf(c)}`, c }]),
  );
  const out: Segment[] = [];
  for (const s of items) {
    const cid = typeof s.data.character_id === 'number' ? s.data.character_id : null;
    const l = cid != null ? lane.get(cid) : undefined;
    if (!l) continue;
    out.push({
      ...s,
      group: l.key,
      label: shortLabelOf(l.c),
      data: { ...s.data, rank: l.c.lead_rank, lead: l.c.is_lead },
    });
  }
  return segmentsData(
    out,
    [...lane.values()].map((l) => l.key),
  );
}

export function usePresenceData(movieId: number): TrackData<SegmentsData> {
  const seg = useSegments(movieId, 'face_track');
  const chars = useCharacters(movieId);
  const data = useMemo(
    () => (seg.data && chars.data ? presenceData(seg.data.items, chars.data.characters) : null),
    [seg.data, chars.data],
  );
  if (seg.isError || chars.isError) return { status: 'error', data: null };
  if (!data) return { status: 'loading', data: null };
  if (!data.items.length) return { status: 'empty', data: null, note: 'No characters yet' };
  const n = chars.data?.characters.length ?? 0;
  return {
    status: 'ready',
    data,
    note: `${data.groups.length} of ${nf.format(n)} characters · ${nf.format(seg.data?.count ?? 0)} face tracks`,
  };
}
