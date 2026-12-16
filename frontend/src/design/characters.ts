/**
 * Character colors (P09): characters take the BGM theme cycle (`THEME_COLORS`, docs/DESIGN.md §3b)
 * in lead-rank order, so the leads get the first, best-separated hues and keep them on the
 * overlay, the presence lanes and the On Screen panel. Unranked faces (extras, unclustered) are
 * muted grey. Color is never the only cue: boxes and lanes carry the name.
 *
 * Keep this file free of React/DOM imports.
 */
import { THEME_COLORS, THEME_MUTED } from './audio';
import type { Theme } from './emotions';

export function characterColor(rank: number | null | undefined, theme: Theme): string {
  if (rank == null || rank < 1) return THEME_MUTED[theme];
  const c = THEME_COLORS[theme];
  return c[(rank - 1) % c.length] ?? THEME_MUTED[theme];
}

export const LEAD_ROLE_LABEL: Record<string, string> = {
  hero: 'Hero',
  heroine: 'Heroine',
  lead: 'Lead',
};

/** Short on-screen name: the character name, else the actor, else the label ("Unknown #2"). */
export function shortLabelOf(c: {
  name: string | null;
  label: string;
  person: { name: string } | null;
}): string {
  return c.name ?? c.person?.name ?? c.label;
}
