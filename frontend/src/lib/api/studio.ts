import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { EmotionFamilyId } from '@/design/emotions';

import type { RubricCriterion } from './audience';
import { ApiError, getJson, patchJson, postJson, withQuery } from './client';
import { jobKeys } from './movies';
import type { Job, MovieSummary } from './types';

/* Director Studio (P27). Endpoints in docs/API.md "Director Studio": projects with a cast list,
 * clips (takes, songs, score cues) with their review against the reference scenes, tagged faces,
 * and takes side by side. */

export type ClipContent = 'scene' | 'song' | 'bgm';
export type ClipMediaKind = 'video' | 'audio';

export interface StudioMeta {
  scene_types: { id: string; label: string; rubric: boolean }[];
  song_types: string[];
  emotions: { id: EmotionFamilyId; label: string }[];
  roles: { id: string; label: string }[];
  limits: {
    min_s: number;
    max_s: number;
    upload_max_bytes: number;
    video_ext: string[];
    audio_ext: string[];
  };
}

export interface CastMember {
  person_id: number;
  name: string;
  character: string | null;
  role: string | null;
  tagged_faces: number;
}
export type CastInput = Partial<Pick<CastMember, 'person_id'>> &
  Pick<CastMember, 'name' | 'character' | 'role'>;

export interface StudioProject {
  id: number;
  title: string;
  language: string | null;
  notes: string | null;
  cast: CastMember[];
  clips: number;
  updated_at: string;
}

export interface ClipCard {
  id: number;
  project_id: number;
  movie_id: number;
  media: ClipMediaKind;
  content: ClipContent;
  scene_name: string;
  take: number;
  scene_type: string;
  intended_emotion: EmotionFamilyId | null;
  notes: string | null;
  status: MovieSummary['status'];
  duration_s: number | null;
  score: number | null;
  percentile: number | null;
  fixes: number;
  top_fix: string | null;
  poster_url: string | null;
  job: Job | null;
  created_at: string;
}

export interface ReviewCriterion extends RubricCriterion {
  /** Songs: audio | lyrics | video. */
  part?: string;
  n_refs: number;
  ref_median: number | null;
  percentile: number | null;
}

export interface ClosestRef {
  movie_id: number;
  title: string;
  label: string | null;
  kind: ClipContent;
  idx: number;
  start_s: number;
  end_s: number;
  summary: string | null;
  score: number | null;
  similarity: number;
  alike: string[];
  differs: string[];
  play_url: string | null;
}

export interface RefBasis {
  basis: 'hits' | 'benchmarks' | 'library' | 'none';
  label: string;
  n: number;
  films: number;
  thin: boolean;
}

export interface ReviewGroup {
  kind: ClipContent;
  score: number | null;
  coverage: number;
  percentile: number | null;
  ref_median: number | null;
  refs: RefBasis;
  criteria: ReviewCriterion[];
  closest: ClosestRef[];
}

export interface FeedbackItem {
  kind: 'fix' | 'strength' | 'note';
  finding: string;
  title: string;
  text: string;
  fix: string | null;
  t: number;
  end_s: number;
  source: 'llm' | 'rules';
}

export interface ClipFeedback {
  source: 'llm' | 'rules';
  summary: string;
  items: FeedbackItem[];
  model?: string;
}

export interface KeyMoment {
  t: number;
  what: string;
}

export interface ClipReview {
  scene_type: string;
  duration_s: number;
  overall: { score: number | null; percentile: number | null; rationale: string };
  groups: ReviewGroup[];
  key_moment: KeyMoment;
  /** Engagement (0–100) per second; empty for audio. */
  curve: number[];
  drops: { t: number; rise: number }[];
  audience: { family: string | null; nuance: string | null; intensity: number | null };
  reads_as: { type: string; confidence: number; why: string | null }[];
  assumptions: string[];
  feedback: ClipFeedback;
}

export interface ClipDetail extends ClipCard {
  project: { id: number; title: string };
  file_name: string;
  play_url: string | null;
  review: ClipReview | null;
  cast_stale: boolean;
  takes: { id: number; take: number; score: number | null }[];
}

export interface NewClip {
  source_path: string;
  content: ClipContent;
  scene_type: string;
  scene_name: string;
  intended_emotion: string | null;
  notes: string | null;
}

export interface ClipFace {
  id: number;
  label: string;
  person: { id: number; name: string } | null;
  screen_s: number;
  samples: { track_id: number; thumb_url: string | null }[];
}

export interface CompareCell {
  value: number | null;
  score: number | null;
  percentile: number | null;
  detail: string;
}
export interface CompareCriterion {
  group: ClipContent;
  part: string | null;
  id: string;
  label: string;
  why: string;
  weight: number;
  values: Record<string, CompareCell>;
  best: number | null;
  spread: number | null;
}
export interface CompareReason {
  id: string;
  label: string;
  gap: number;
  detail: string;
  other: string;
}
export interface TakeComparison {
  clips: (ClipCard & {
    play_url: string | null;
    key_moment: KeyMoment;
    curve: number[];
    feedback: ClipFeedback;
    basis: (RefBasis & { kind: ClipContent })[];
  })[];
  marks: Record<string, number | null>;
  shared: number;
  criteria: CompareCriterion[];
  recommendation: {
    clip_id: number | null;
    margin: number | null;
    text: string;
    reasons: CompareReason[];
    cautions: CompareReason[];
  };
}

const BASE = '/api/studio';
export const studioKeys = {
  all: ['studio'] as const,
  meta: ['studio', 'meta'] as const,
  projects: ['studio', 'projects'] as const,
  project: (id: number) => ['studio', 'project', id] as const,
  clip: (id: number) => ['studio', 'clip', id] as const,
  faces: (id: number) => ['studio', 'faces', id] as const,
  compare: (ids: number[]) => ['studio', 'compare', ids] as const,
};

export const isBusy = (c: { status: string }) => c.status === 'queued' || c.status === 'analyzing';

export const useStudioMeta = () =>
  useQuery({
    queryKey: studioKeys.meta,
    queryFn: () => getJson<StudioMeta>(`${BASE}/meta`),
    staleTime: Infinity,
  });

export const useStudioProjects = () =>
  useQuery({
    queryKey: studioKeys.projects,
    queryFn: () => getJson<{ items: StudioProject[] }>(`${BASE}/projects`),
  });

export const useStudioProject = (id: number | undefined) =>
  useQuery({
    queryKey: studioKeys.project(id ?? -1),
    queryFn: () => getJson<StudioProject & { items: ClipCard[] }>(`${BASE}/projects/${id}`),
    enabled: id != null,
    refetchInterval: (q) => (q.state.data?.items.some(isBusy) ? 2000 : false),
  });

export const useClip = (id: number) =>
  useQuery({
    queryKey: studioKeys.clip(id),
    queryFn: () => getJson<ClipDetail>(`${BASE}/clips/${id}`),
    refetchInterval: (q) => (q.state.data && isBusy(q.state.data) ? 2000 : false),
  });

export const useClipFaces = (id: number, enabled: boolean) =>
  useQuery({
    queryKey: studioKeys.faces(id),
    queryFn: () =>
      getJson<{ clusters: ClipFace[]; cast: CastMember[] }>(`${BASE}/clips/${id}/faces`),
    enabled,
  });

export const useTakeComparison = (ids: number[]) =>
  useQuery({
    queryKey: studioKeys.compare(ids),
    queryFn: () => getJson<TakeComparison>(`${BASE}/compare`, { clips: ids.join(',') }),
    enabled: ids.length >= 2,
  });

async function remove(path: string): Promise<void> {
  const res = await fetch(path, { method: 'DELETE', headers: { Accept: 'application/json' } });
  if (res.ok) return;
  const body = (await res.json().catch(() => undefined)) as Record<string, unknown> | undefined;
  const msg = typeof body?.detail === 'string' ? body.detail : `${res.status} ${res.statusText}`;
  throw new ApiError(res.status, msg, body?.detail, body);
}

/** Send a dropped file to the server's own copy; reports 0..1 as it goes. */
export function uploadClip(
  file: File,
  onProgress: (share: number) => void,
  signal?: AbortSignal,
): Promise<{ path: string; name: string; bytes: number }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest(); // fetch cannot report upload progress
    xhr.open('POST', withQuery(`${BASE}/uploads`, { name: file.name }));
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      let body: Record<string, unknown> = {};
      try {
        body = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        /* non-JSON error body */
      }
      if (xhr.status < 300) return resolve(body as { path: string; name: string; bytes: number });
      const d = body.detail;
      const msg = Array.isArray(d) ? String((d[0] as { msg?: string })?.msg) : d;
      reject(new ApiError(xhr.status, typeof msg === 'string' ? msg : 'Upload failed', d, body));
    };
    xhr.onerror = () => reject(new ApiError(0, 'The upload was interrupted'));
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
    signal?.addEventListener('abort', () => xhr.abort());
    xhr.send(file);
  });
}

export function useStudioActions() {
  const qc = useQueryClient();
  const onSuccess = () => {
    void qc.invalidateQueries({ queryKey: studioKeys.all });
    void qc.invalidateQueries({ queryKey: jobKeys.active });
  };
  return {
    createProject: useMutation({
      mutationFn: (b: { title: string; language: string | null }) =>
        postJson<StudioProject>(`${BASE}/projects`, b),
      onSuccess,
    }),
    updateProject: useMutation({
      mutationFn: ({
        id,
        ...b
      }: {
        id: number;
        title?: string;
        language?: string | null;
        cast?: CastInput[];
      }) => patchJson<StudioProject>(`${BASE}/projects/${id}`, b),
      onSuccess,
    }),
    deleteProject: useMutation({
      mutationFn: (id: number) => remove(`${BASE}/projects/${id}`),
      onSuccess,
    }),
    createClip: useMutation({
      mutationFn: ({ projectId, ...b }: NewClip & { projectId: number }) =>
        postJson<ClipCard>(`${BASE}/projects/${projectId}/clips`, b),
      onSuccess,
    }),
    updateClip: useMutation({
      mutationFn: ({ id, ...b }: { id: number } & Partial<Omit<NewClip, 'source_path'>>) =>
        patchJson<ClipDetail>(`${BASE}/clips/${id}`, b),
      onSuccess,
    }),
    rerunClip: useMutation({
      mutationFn: ({ id, what }: { id: number; what: 'review' | 'cast' | 'all' }) =>
        postJson<ClipDetail>(`${BASE}/clips/${id}/rerun`, { what }),
      onSuccess,
    }),
    deleteClip: useMutation({
      mutationFn: (id: number) => remove(`${BASE}/clips/${id}`),
      onSuccess: () => {
        void qc.invalidateQueries({ queryKey: studioKeys.projects });
        void qc.invalidateQueries({ queryKey: ['studio', 'project'] });
      },
    }),
    tagFace: useMutation({
      mutationFn: ({ id, ...b }: { id: number; cluster: number; person_id: number | null }) =>
        postJson<ClipDetail>(`${BASE}/clips/${id}/faces`, b),
      onSuccess,
    }),
  };
}

/** The message for a form, and the field it belongs to when the server named one. */
export function studioError(err: unknown): { field: string | null; message: string } {
  if (!(err instanceof ApiError)) return { field: null, message: 'Could not reach the backend.' };
  const first = Array.isArray(err.detail)
    ? (err.detail[0] as { loc?: (string | number)[]; msg?: string } | undefined)
    : undefined;
  return {
    field: first?.loc ? String(first.loc[first.loc.length - 1]) : null,
    message: first?.msg ?? err.message,
  };
}
