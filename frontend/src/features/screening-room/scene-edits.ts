import { useCallback, useMemo } from 'react';

import { toast } from '@/components/ui';
import { formatFrameTimecode } from '@/features/player/timecode';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import { ApiError, useSceneEditing, useSegments, type Segment } from '@/lib/api';

/**
 * Where "merge at the playhead" lands: the nearer edge of the scene on screen (its start merges
 * it with the previous scene, its end with the next). The film's own start/end are not edges.
 */
export function mergeTarget(
  scene: Segment,
  prev: Segment | undefined,
  next: Segment | undefined,
  t: number,
) {
  const canPrev = !!prev;
  const canNext = !!next;
  if (!canPrev && !canNext) return null;
  const towardPrev = canPrev && (!canNext || t - scene.start_s <= scene.end_s - t);
  return towardPrev
    ? { at_s: scene.start_s, with: 'previous' as const }
    : { at_s: scene.end_s, with: 'next' as const };
}

/**
 * Split / merge the scene at the playhead and undo it (P05 human correction). Each edit is stored
 * as an annotation and the scenes are re-derived on the server; the scene list then refetches.
 */
export function useSceneEditActions(movieId: number, fps: number | null) {
  const scenes = useSegments(movieId, 'scene').data?.items;
  const { create, undo } = useSceneEditing(movieId);
  const index = useMemo(() => buildIntervalIndex(scenes ?? []), [scenes]);
  const tc = useCallback((t: number) => formatFrameTimecode(t, fps ?? 24), [fps]);

  const run = useCallback(
    (op: 'split' | 'merge', t: number, opts: { with?: 'previous' | 'next' } = {}) => {
      if (!scenes?.length || create.isPending) return;
      const i = itemAt(index, t);
      const cur = scenes[i];
      if (!cur) return;
      let at = t;
      if (op === 'merge') {
        const prev = scenes[i - 1];
        const next = scenes[i + 1];
        const m =
          opts.with === 'previous'
            ? prev && { at_s: cur.start_s, with: 'previous' as const }
            : opts.with === 'next'
              ? next && { at_s: cur.end_s, with: 'next' as const }
              : mergeTarget(cur, prev, next, t);
        if (!m) {
          toast.warning('Nothing to merge', { description: 'This is the only scene.' });
          return;
        }
        at = m.at_s;
      }
      create.mutate(
        { op, at_s: at },
        {
          onSuccess: (r) => {
            const where = r.edit.applied_s ?? at;
            toast.success(
              op === 'split' ? `Scene split at ${tc(where)}` : `Scenes merged at ${tc(where)}`,
              {
                description: `${r.scenes} scenes${r.edit.snapped ? ' · snapped to the nearest cut' : ''}`,
                action: { label: 'Undo', onClick: () => undo.mutate(r.edit.id) },
              },
            );
          },
          onError: (e) =>
            toast.error(op === 'split' ? 'Could not split' : 'Could not merge', {
              description:
                e instanceof ApiError && e.status === 409
                  ? 'Scenes have not been detected for this film yet.'
                  : e.message,
            }),
        },
      );
    },
    [scenes, index, create, undo, tc],
  );

  return { run, undo, pending: create.isPending || undo.isPending, scenes };
}
