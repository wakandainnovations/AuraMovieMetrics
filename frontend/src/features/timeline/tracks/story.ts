import { Flag, Tags } from 'lucide-react';
import { useMemo } from 'react';

import { typeGroupColor, words } from '@/features/story/story-vocab';
import { useSegments, useStory, type Segment, type SceneTypeCall } from '@/lib/api';

import { registerTrack, type TrackData, type TrackDef } from '../registry';
import { segmentsData, type SegmentsData, type SegmentsOptions } from './types';

/* Story tracks (P13): the scene-type strip (each scene by its strongest LLM scene type,
 * coloured by the type's group) and the key segments the roles stage marked (hero intro,
 * interval block, climax…). */

const KEY_SEGMENT_LABEL: Record<string, string> = {
  hero_intro: 'Hero intro',
  hero_buildup: 'Hero build-up',
  heroine_intro: 'Heroine intro',
  villain_intro: 'Villain intro',
  interval_block: 'Interval block',
  pre_climax: 'Pre-climax',
  climax: 'Climax',
  song: 'Song',
};

const topType = (s: Segment) => ((s.data.scene_types as SceneTypeCall[] | undefined) ?? [])[0];

export const sceneTypeTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'scene-types',
  label: 'Scene types',
  icon: Tags,
  type: 'segments',
  height: 26,
  order: 4,
  description: 'Each scene by its strongest LLM scene type, coloured by group (P13). Hover for all',
  options: {
    colorOf: (s, p) => {
      const t = topType(s);
      return t ? typeGroupColor(t.group, p.theme) : null;
    },
    labelOf: (s) => {
      const t = topType(s);
      return t ? (t.label ?? words(t.type)) : null;
    },
  },
  useData: (ctx): TrackData<SegmentsData> => {
    const q = useSegments(ctx.movieId, 'scene');
    const typed = useMemo(
      () => (q.data?.items ?? []).filter((s) => topType(s) && s.data.llm),
      [q.data],
    );
    const data = useMemo(() => segmentsData(typed), [typed]);
    if (q.isError) return { status: 'error', data: null };
    if (!q.data) return { status: 'loading', data: null };
    if (!typed.length)
      return { status: 'empty', data: null, note: 'Run LLM scene understanding (P13)' };
    return { status: 'ready', data, note: `${typed.length} of ${q.data.count} scenes typed` };
  },
};

export const keySegmentTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'key-segments',
  label: 'Key segments',
  icon: Flag,
  type: 'lanes',
  height: 44,
  order: 4.5,
  description: 'Hero intro, interval block, climax, songs… as marked by the roles stage (P13)',
  options: {
    colorOf: (s, p) => (s.group === 'song' ? p.muted : p.accent),
    labelOf: (s) => s.label,
    groupLabel: (g) => (g === 'song' ? 'Songs' : 'Story beats'),
  },
  useData: (ctx): TrackData<SegmentsData> => {
    const q = useStory(ctx.movieId);
    const items = useMemo<Segment[]>(
      () =>
        (q.data?.key_segments ?? []).map((k, i) => ({
          id: `key:${i}`,
          kind: 'scene', // drawn like scene spans; not an API segment kind
          start_s: k.start_s,
          end_s: k.end_s,
          label: KEY_SEGMENT_LABEL[k.kind] ?? words(k.kind),
          group: k.kind === 'song' ? 'song' : 'beat',
          data: { ...k, rationale: k.why, confidence: k.confidence },
        })),
      [q.data],
    );
    const data = useMemo(() => segmentsData(items, ['beat', 'song']), [items]);
    if (q.isError) return { status: 'error', data: null };
    if (!q.data) return { status: 'loading', data: null };
    if (!items.length) return { status: 'empty', data: null, note: 'Run the roles stage (P13)' };
    return { status: 'ready', data, note: `${items.length} segments` };
  },
};

registerTrack(sceneTypeTrack);
registerTrack(keySegmentTrack);
