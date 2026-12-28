import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson, request } from './client';

/** First-run checklist, models and server configuration (docs/API.md, Set-up). */
export interface SetupItem {
  id: string;
  title: string;
  required: boolean;
  ok: boolean;
  detail: string;
  /** What to type or change; null when nothing needs doing. */
  fix: string | null;
}

export type ModelStatus = 'ready' | 'missing' | 'queued' | 'downloading' | 'failed';

export interface SetupModel {
  id: string;
  title: string;
  used_for: string;
  licence: string;
  commercial: boolean;
  size_mb: number;
  profiles: string[];
  status: ModelStatus;
  progress: number | null;
  error: string | null;
}

export interface Setup {
  /** Every required item is ok: a film can be analysed. */
  ready: boolean;
  /** Everything but the optional Hugging Face token is in place. */
  complete: boolean;
  items: SetupItem[];
  models: SetupModel[];
  downloading: boolean;
}

export interface ServerConfig {
  paths: { data: string; models: string };
  llm_provider: string;
  secrets_present: Record<string, boolean>;
  profiles: { id: string; description: string }[];
  pipeline: { parallel_stages: number; max_crashes: number };
}

export interface SourceInfo {
  title: string;
  duration_s: number;
  width: number | null;
  height: number | null;
  audio: {
    index: number;
    label: string;
    language: string | null;
    channels: number | null;
    commentary: boolean;
  }[];
  picked_audio: number | null;
  notes: string[];
  disk: { free_gb: number; need_gb: Record<string, number> };
}

const setupKey = ['setup'] as const;

export function useSetup() {
  return useQuery({
    queryKey: setupKey,
    queryFn: () => getJson<Setup>('/api/setup'),
    refetchInterval: (q) => (q.state.data?.downloading ? 1000 : false),
  });
}

export function useServerConfig() {
  return useQuery({
    queryKey: ['setup', 'config'],
    queryFn: () => getJson<ServerConfig>('/api/setup/config'),
  });
}

/** Download models: some by id, or every missing one of a profile. */
export function useModelDownloads() {
  const qc = useQueryClient();
  const onSuccess = () => qc.invalidateQueries({ queryKey: setupKey });
  return {
    start: useMutation({
      mutationFn: (body: { ids?: string[]; profile?: string }) =>
        postJson<{ queued: string[] }>('/api/setup/models', body),
      onSuccess,
    }),
    stop: useMutation({
      mutationFn: () => request<undefined>('/api/setup/models', { method: 'DELETE' }),
      onSuccess,
    }),
  };
}

export const inspectSource = (source_path: string, language_hint?: string) =>
  postJson<SourceInfo>('/api/movies/inspect', {
    source_path,
    ...(language_hint ? { language_hint } : {}),
  });

/** What a file holds, asked once its path looks complete. */
export function useInspectSource(path: string, language?: string) {
  return useQuery({
    queryKey: ['inspect', path, language ?? null],
    queryFn: () => inspectSource(path, language),
    enabled: /^\/.+\.\w{2,5}$/.test(path),
    retry: false,
    staleTime: 60_000,
  });
}
