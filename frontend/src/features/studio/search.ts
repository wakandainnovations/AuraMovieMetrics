/* /studio?project=3 and /studio/compare?clips=4,7 (two to four takes, in the order picked). */
import { parseIds } from '@/features/compare/search';

export interface StudioSearch {
  project?: number;
}
export function validateStudioSearch(raw: Record<string, unknown>): StudioSearch {
  const n = Number(raw.project);
  return Number.isInteger(n) && n > 0 ? { project: n } : {};
}

export interface TakesSearch {
  clips?: string;
}
export function validateTakesSearch(raw: Record<string, unknown>): TakesSearch {
  const ids = parseIds(
    typeof raw.clips === 'string' || typeof raw.clips === 'number' ? String(raw.clips) : undefined,
  );
  return ids.length ? { clips: ids.join(',') } : {};
}
