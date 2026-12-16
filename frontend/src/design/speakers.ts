/**
 * Speaker colors (P07): S1…SN take the BGM theme cycle (`THEME_COLORS`, docs/DESIGN.md §3b), whose
 * neighbours are held apart under CVD. Speakers are numbered by talk time, so the main voices of a
 * scene are usually neighbours in the cycle. Color always comes with the speaker's label (lane
 * name, "S2:" prefix), never alone. Named characters (P10) keep their cluster's color.
 *
 * Keep this file free of React/DOM imports.
 */
import { THEME_COLORS, THEME_MUTED } from './audio';
import type { Theme } from './emotions';

/** 1-based number of an `S<n>` speaker id, else null. */
export function speakerNumber(id: string | null | undefined): number | null {
  const m = id ? /^S(\d+)$/.exec(id) : null;
  return m ? Number(m[1]) : null;
}

export function speakerColor(id: string | null | undefined, theme: Theme): string {
  const n = speakerNumber(id);
  if (n == null || n < 1) return THEME_MUTED[theme];
  const c = THEME_COLORS[theme];
  return c[(n - 1) % c.length] ?? THEME_MUTED[theme];
}
