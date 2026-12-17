import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError, getJson, postJson } from './client';
import { timelineKeys } from './timeline';
import { transcriptKeys, type LongestMonologue, type SpeakerSource } from './transcript';

/* Who said what (P10): voice clusters → people, and reassigning a speaker. See docs/API.md. */

export interface SpeakerWho {
  key: string;
  label: string;
  character_id?: number;
  name?: string | null;
  actor?: string | null;
  thumb_url?: string | null;
  photo_url?: string | null;
  rank?: number | null;
  is_lead?: boolean;
}

export interface SpeakerCandidate {
  key: string;
  label: string;
  character_id?: number;
  speak_s: number;
  silent_s: number;
  rate: number;
  share: number;
  score: number;
}

export interface VoiceCluster {
  id: string;
  talk_s: number;
  lines: number;
  assigned: SpeakerWho | null;
  source: SpeakerSource;
  confidence: number | null;
  rationale: string;
  candidates: SpeakerCandidate[];
  voice: { key?: string; sim?: number; second?: number; rejected?: string };
  coverage: number | null;
  offscreen: boolean;
  unresolved: boolean;
}

export interface SpeakerPersonMetrics extends SpeakerWho {
  dialogue_s: number;
  lines: number;
  words: number;
  wpm: number;
  longest_monologue: LongestMonologue | null;
  clusters: string[];
}

export interface SpeakerEdit {
  id: number;
  utterance_id: number | null;
  at_s: number | null;
  scope: 'cluster' | 'line';
  summary: string | null;
  note: string | null;
  created_at: string | null;
  applied: boolean | null;
  lines: number | null;
  reason: string | null;
}

export interface SpeakersResponse {
  movie_id: number;
  ready: boolean;
  method?: string | null;
  voice_backend?: string | null;
  resolved_share?: number | null;
  talk_by_source?: Record<string, number>;
  lines_overridden?: number | null;
  clusters: VoiceCluster[];
  people: SpeakerPersonMetrics[];
  edits: SpeakerEdit[];
}

/** Reassign a line, or every line of its voice cluster, to exactly one target. */
export interface SpeakerEditBody {
  utterance_id: number;
  scope: 'cluster' | 'line';
  character_id?: number;
  person_id?: number;
  name?: string;
  unresolved?: boolean;
  note?: string;
}

export const speakerKeys = {
  all: (movieId: number) => ['speakers', movieId] as const,
};

export function useSpeakers(movieId: number | undefined) {
  return useQuery({
    queryKey: speakerKeys.all(movieId ?? -1),
    queryFn: () => getJson<SpeakersResponse>(`/api/movies/${movieId}/speakers`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

async function deleteSpeakerEdit(movieId: number, editId: number) {
  const res = await fetch(`/api/movies/${movieId}/speakers/edits/${editId}`, {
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

/** A reassignment re-derives the speakers and the characters (dialogue time feeds the lead
 * ranking) on the server, so the transcript, lanes, characters and overlay are refetched. */
export function useSpeakerEditing(movieId: number) {
  const qc = useQueryClient();
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: speakerKeys.all(movieId) }),
      qc.invalidateQueries({ queryKey: transcriptKeys.full(movieId) }),
      qc.invalidateQueries({ queryKey: ['faces', movieId] }),
      qc.invalidateQueries({ queryKey: timelineKeys.segments(movieId, 'utterance').slice(0, 4) }),
      qc.invalidateQueries({ queryKey: timelineKeys.segments(movieId, 'face_track').slice(0, 4) }),
    ]);
  const create = useMutation({
    mutationFn: (b: SpeakerEditBody) =>
      postJson<{ edit: SpeakerEdit }>(`/api/movies/${movieId}/speakers/edits`, b),
    onSuccess: refresh,
  });
  const undo = useMutation({
    mutationFn: (editId: number) => deleteSpeakerEdit(movieId, editId),
    onSuccess: refresh,
  });
  return { create, undo };
}
