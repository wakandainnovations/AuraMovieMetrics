import { THEME_COLORS, THEME_MUTED } from '@/design/audio';
import type { Theme } from '@/design/emotions';
import type { LineImpact } from '@/lib/api';

/* Labels and colours for the P13 story vocabularies. Ids come from
 * backend/amm/taxonomy/{scene_types,story}.yaml; keep this file free of React. */

export const GENRE_ORDER = [
  'action', 'drama', 'comedy', 'romance', 'thriller', 'horror', 'family', 'mythological',
  'social_message',
] as const; // prettier-ignore

export const IMPACT_LABEL: Record<string, string> = {
  punch: 'Punch',
  humor: 'Humor',
  quotable: 'Quotable',
  threat: 'Threat',
  emotional_weight: 'Emotional',
  exposition: 'Exposition',
};

export const NARRATIVE_LABEL: Record<string, string> = {
  setup: 'Setup',
  inciting_incident: 'Inciting incident',
  escalation: 'Escalation',
  complication: 'Complication',
  payoff: 'Payoff',
  reveal: 'Reveal',
  character_moment: 'Character moment',
  relief: 'Relief',
  confrontation: 'Confrontation',
  resolution: 'Resolution',
  transition: 'Transition',
  spectacle: 'Spectacle',
};

export const TYPE_GROUP_LABEL: Record<string, string> = {
  lead: 'Lead characters',
  structure: 'Structure',
  action: 'Action',
  music: 'Music',
  tone: 'Tone & emotion',
  narrative: 'Narrative device',
};
const TYPE_GROUPS = Object.keys(TYPE_GROUP_LABEL);

export const words = (id: string) => id.replace(/_/g, ' ');

const money = new Map<number, Intl.NumberFormat>();
/** "$1.73" (or more digits for per-call costs). */
export function usd(v: number, digits = 2): string {
  let f = money.get(digits);
  if (!f) {
    f = new Intl.NumberFormat('en', {
      style: 'currency',
      currency: 'USD',
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    money.set(digits, f);
  }
  return f.format(v);
}

export function genreColor(genre: string, theme: Theme): string {
  const i = (GENRE_ORDER as readonly string[]).indexOf(genre);
  const c = THEME_COLORS[theme];
  return i < 0 ? THEME_MUTED[theme] : (c[i % c.length] ?? THEME_MUTED[theme]);
}

/** A stable colour per scene-type group (the scene-type track and the badges' dot). */
export function typeGroupColor(group: string | null | undefined, theme: Theme): string {
  const i = group ? TYPE_GROUPS.indexOf(group) : -1;
  const c = THEME_COLORS[theme];
  return i < 0 ? THEME_MUTED[theme] : (c[i % c.length] ?? THEME_MUTED[theme]);
}

/** The kinds of a line's impact at or above `min`, strongest first. */
export function impactKinds(impact: LineImpact | null | undefined, min = 0.5): [string, number][] {
  if (!impact?.kinds) return [];
  return Object.entries(impact.kinds)
    .filter(([, v]) => v >= min)
    .sort((a, b) => b[1] - a[1]);
}
