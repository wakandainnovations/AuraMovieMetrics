import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError, getJson, postJson } from './client';
import { timelineKeys } from './timeline';

/* Human scene corrections (P05): GET/POST /api/movies/{id}/scenes/edits, DELETE …/{edit_id}. */

export type SceneEditOp = 'split' | 'merge';

export interface SceneEdit {
  id: number;
  op: SceneEditOp;
  at_s: number;
  note: string | null;
  created_at: string | null;
  /** Where the edit took effect: a split snaps to the nearest shot cut; null = had no effect. */
  applied_s: number | null;
  snapped: boolean;
}

export interface SceneEditResult {
  edit: SceneEdit;
  scenes: number;
  scene: {
    idx: number;
    start_s: number;
    end_s: number;
    source: string;
    confidence: number | null;
  } | null;
}

/** Serve a path relative to the movie's data dir (keyframes, sprites…). */
export const movieMediaUrl = (movieId: number, path: string) =>
  `/api/movies/${movieId}/media/${path.split('/').map(encodeURIComponent).join('/')}`;

export const sceneEditKeys = { list: (movieId: number) => ['scenes', movieId, 'edits'] as const };

export function useSceneEdits(movieId: number | undefined) {
  return useQuery({
    queryKey: sceneEditKeys.list(movieId ?? -1),
    queryFn: () =>
      getJson<{ movie_id: number; items: SceneEdit[] }>(`/api/movies/${movieId}/scenes/edits`),
    enabled: movieId != null,
  });
}

async function deleteEdit(movieId: number, editId: number) {
  const res = await fetch(`/api/movies/${movieId}/scenes/edits/${editId}`, {
    method: 'DELETE',
    headers: { Accept: 'application/json' },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok)
    throw new ApiError(
      res.status,
      typeof body.detail === 'string' ? body.detail : `${res.status}`,
      body.detail,
      body,
    );
  return body as { movie_id: number; items: SceneEdit[] };
}

/** Split or merge at a time, and undo: each re-derives the scenes, so refetch them after. */
export function useSceneEditing(movieId: number) {
  const qc = useQueryClient();
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: timelineKeys.segments(movieId, 'scene').slice(0, 4) }),
      qc.invalidateQueries({ queryKey: sceneEditKeys.list(movieId) }),
    ]);
  const create = useMutation({
    mutationFn: (b: { op: SceneEditOp; at_s: number; note?: string }) =>
      postJson<SceneEditResult>(`/api/movies/${movieId}/scenes/edits`, b),
    onSuccess: refresh,
  });
  const undo = useMutation({
    mutationFn: (editId: number) => deleteEdit(movieId, editId),
    onSuccess: refresh,
  });
  return { create, undo };
}
