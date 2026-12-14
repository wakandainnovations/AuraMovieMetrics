export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { Accept: 'application/json' } });
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText}`);
  return (await res.json()) as T;
}

export interface Health {
  status: 'ok' | 'degraded';
  checks: Record<'db' | 'migrations' | 'ffmpeg' | 'disk', boolean>;
  versions: Record<string, string>;
  db: {
    ok: boolean;
    error?: string;
    server_version?: string;
    schema?: string;
    migration_revision?: string | null;
    pgvector?: { available: boolean; installed: boolean; embedding_column: string | null };
  };
  ffmpeg: {
    ok: boolean;
    install_hint: string | null;
    ffmpeg: { path: string | null; version: string | null };
  };
  device: { device: 'mps' | 'cpu'; torch: string | null; mps_capable: boolean };
  disk: { path: string; free_gb: number; ok: boolean; exists: boolean };
  llm_provider: string;
  secrets_present: Record<string, boolean>;
}

export const fetchHealth = () => getJson<Health>('/api/health');
