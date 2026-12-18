import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError, getJson, postJson } from './client';
import { timelineKeys } from './timeline';

/* Faces, characters and the cluster review (P09). See docs/API.md. */

export interface FacePerson {
  id: number;
  name: string;
  tmdb_id: number | null;
  photo_url: string | null;
  gender: number | null;
}

export type LeadRole = 'hero' | 'heroine' | 'lead';
export type IdentitySource = 'auto' | 'manual' | 'mention' | 'none';

export interface CharacterDialogue {
  lines?: number;
  words?: number;
  wpm?: number;
  longest_monologue?: import('./transcript').LongestMonologue | null;
  clusters?: string[];
  first_s?: number;
}

export interface Character {
  id: number;
  /** Stable character key: `person:<id>` or `cluster:<id>` (P10 speakers use it). */
  key?: string | null;
  label: string;
  name: string | null;
  person: FacePerson | null;
  thumb_url: string | null;
  /** Face visible (detected). */
  screen_time_s: number;
  screen_share: number;
  /** In the shot: every shot the face is seen in, whole (null before P09 v2 data). */
  shot_time_s: number | null;
  first_appearance_s: number | null;
  scenes: number[];
  dialogue_s: number | null;
  lead_rank: number | null;
  is_lead: boolean;
  lead_role: LeadRole | null;
  billing_order: number | null;
  confidence: number | null;
  source: IdentitySource | null;
  clusters: number[];
  score: number | null;
  score_parts: { screen?: number; billing?: number; dialogue?: number };
  speakers: {
    speaker: string;
    share?: number;
    talk_s: number;
    source?: string;
    confidence?: number | null;
  }[];
  /** P10: lines, words per minute, longest monologue (empty before speaker identity). */
  dialogue?: CharacterDialogue;
  rationale: string | null;
}

export interface ScenePresence {
  idx: number;
  start_s: number;
  end_s: number;
  characters: { id: number; key: string; screen_s: number }[];
  n_characters: number;
  max_faces: number;
  mean_faces: number;
}

export interface CharactersResponse {
  movie_id: number;
  ready: boolean;
  characters: Character[];
  scenes: ScenePresence[];
  speaker_map: Record<string, { character: string; share?: number; talk_s: number }>;
  /** Where dialogue time comes from: P10's named lines, or the P09 on-screen overlap map. */
  dialogue_source?: 'speaker_identity' | 'provisional';
}

/** Face boxes per sample in a window, columnar; boxes are fractions of the video frame. */
export interface FaceBoxes {
  from: number;
  to: number;
  fps: number | null;
  t: number[];
  track: number[];
  box: [number, number, number, number][];
  /** P10: P(speaking) of each sample (active speaker), null where not scored. */
  speaking?: (number | null)[];
  /** P11: the face's expressed emotion at each sample (null: not read, e.g. a profile face). */
  emotion?: (import('./emotion').FaceEmotion | null)[];
  tracks: Record<
    string,
    { character_id: number | null; cluster_id: number | null; start_s: number; end_s: number }
  >;
}

export interface FaceSample {
  track_id: number;
  t: number;
  start_s: number;
  end_s: number;
  quality: number | null;
  thumb_url: string | null;
}

export interface FaceCluster {
  id: number;
  label: string;
  person: FacePerson | null;
  character: string | null;
  source: IdentitySource;
  name_source: 'credits' | 'mention' | 'manual' | null;
  confidence: number | null;
  score: number | null;
  rationale: string;
  candidates: { person_id: number; name: string | null; score: number; photo_url: string | null }[];
  mentions: { name?: string; mentions?: number; with_cluster?: number; lift?: number };
  screen_s: number;
  first_s: number;
  n_tracks: number;
  discarded: boolean;
  extra: boolean;
  samples: FaceSample[];
}

export interface FaceClusterDetail extends FaceCluster {
  tracks: {
    track_id: number;
    start_s: number;
    end_s: number;
    quality: number | null;
    n: number;
    thumb_url: string | null;
  }[];
}

export interface FaceClustersResponse {
  movie_id: number;
  clusters: FaceCluster[];
  counts: {
    clusters: number;
    shown: number;
    extras: number;
    matched: number;
    edits: number;
    stale_edits: number;
  };
}

export type FaceEditOp = 'merge' | 'split' | 'discard' | 'assign' | 'rename';

export interface FaceEditBody {
  op: FaceEditOp;
  cluster?: number;
  clusters?: number[];
  tracks?: number[];
  into?: number | null;
  person_id?: number | null;
  person_name?: string;
  name?: string;
  note?: string;
}

export interface FaceEdit {
  id: number;
  op: FaceEditOp;
  cluster: number | null;
  summary: string | null;
  note: string | null;
  created_at: string | null;
  applied: boolean | null;
  reason: string | null;
}

export const faceKeys = {
  characters: (movieId: number) => ['faces', movieId, 'characters'] as const,
  clusters: (movieId: number, extras: boolean) => ['faces', movieId, 'clusters', extras] as const,
  cluster: (movieId: number, id: number) => ['faces', movieId, 'cluster', id] as const,
  edits: (movieId: number) => ['faces', movieId, 'edits'] as const,
  boxes: (movieId: number) => ['faces', movieId, 'boxes'] as const,
};

export function useCharacters(movieId: number | undefined) {
  return useQuery({
    queryKey: faceKeys.characters(movieId ?? -1),
    queryFn: () => getJson<CharactersResponse>(`/api/movies/${movieId}/characters`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useFaceClusters(movieId: number, extras = false) {
  return useQuery({
    queryKey: faceKeys.clusters(movieId, extras),
    queryFn: () =>
      getJson<FaceClustersResponse>(`/api/movies/${movieId}/faces/clusters`, { extras }),
    retry: (n, e) => !(e instanceof ApiError && e.status === 409) && n < 2,
  });
}

export function useFaceCluster(movieId: number, id: number | null) {
  return useQuery({
    queryKey: faceKeys.cluster(movieId, id ?? -1),
    queryFn: () => getJson<FaceClusterDetail>(`/api/movies/${movieId}/faces/clusters/${id}`),
    enabled: id != null,
  });
}

export function useFaceEdits(movieId: number) {
  return useQuery({
    queryKey: faceKeys.edits(movieId),
    queryFn: () => getJson<{ edits: FaceEdit[] }>(`/api/movies/${movieId}/faces/edits`),
  });
}

export function fetchFaceBoxes(movieId: number, from: number, to: number): Promise<FaceBoxes> {
  return getJson<FaceBoxes>(`/api/movies/${movieId}/faces/boxes`, { from, to });
}

async function deleteFaceEdit(movieId: number, editId: number) {
  const res = await fetch(`/api/movies/${movieId}/faces/edits/${editId}`, {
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
  return body;
}

/** Cluster corrections: each re-derives identity + characters on the server, so everything
 * that shows faces (clusters, characters, presence lanes, the overlay) is refetched after. */
export function useFaceEditing(movieId: number) {
  const qc = useQueryClient();
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ['faces', movieId] }),
      qc.invalidateQueries({ queryKey: timelineKeys.segments(movieId, 'face_track').slice(0, 4) }),
      qc.invalidateQueries({ queryKey: ['credits', movieId] }),
    ]);
  const create = useMutation({
    mutationFn: (b: FaceEditBody) =>
      postJson<{ edit: FaceEdit; cluster: number | null }>(`/api/movies/${movieId}/faces/edits`, b),
    onSuccess: refresh,
  });
  const undo = useMutation({
    mutationFn: (editId: number) => deleteFaceEdit(movieId, editId),
    onSuccess: refresh,
  });
  return { create, undo };
}
