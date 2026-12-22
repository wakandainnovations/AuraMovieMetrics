/* /personas/$personaId search params: the sub-audience switch, the version and the section. */

export const SEGMENT_IDS = ['all', 'mass', 'young_urban', 'family', 'diaspora'] as const;
export type SegmentId = (typeof SEGMENT_IDS)[number];

export interface PersonaSearch {
  segment?: SegmentId;
  version?: string;
}

const VERSION = /^\d{4}-\d{2}(\.\d{1,3})?$/;

export function validatePersonaSearch(raw: Record<string, unknown>): PersonaSearch {
  const out: PersonaSearch = {};
  const seg = typeof raw.segment === 'string' ? raw.segment : undefined;
  if (seg && seg !== 'all' && (SEGMENT_IDS as readonly string[]).includes(seg)) {
    out.segment = seg as SegmentId;
  }
  const v = typeof raw.version === 'string' ? raw.version : undefined;
  if (v && VERSION.test(v)) out.version = v;
  return out;
}
