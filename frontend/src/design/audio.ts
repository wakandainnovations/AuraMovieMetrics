/**
 * Audio palettes (P06): the six audio classes, BGM theme colors and event-group colors, tuned
 * separately per theme. Mirrors `backend/amm/taxonomy/audio.yaml` (class ids, labels and order;
 * event groups); `audio.test.ts` keeps the two in sync and checks contrast and CVD distance.
 * Results and rules: docs/DESIGN.md §3b.
 *
 * Keep this file free of React/DOM imports.
 */
import type { Theme } from './emotions';

export type AudioClassId =
  'speech' | 'speech_over_music' | 'singing' | 'music' | 'effects' | 'silence';

export interface AudioClass {
  id: AudioClassId;
  label: string;
  color: Record<Theme, string>;
}

/**
 * Every pair (not just neighbours: any class can follow any other) is ≥ 15 ΔE in normal vision
 * and ≥ 8 ΔE under deutan/protan simulation; each color clears 3:1 on every surface.
 * Silence is a low-chroma grey on purpose.
 */
export const AUDIO_CLASSES: readonly AudioClass[] = [
  { id: 'speech', label: 'Speech', color: { dark: '#86D5E4', light: '#0189CF' } },
  {
    id: 'speech_over_music',
    label: 'Speech over music',
    color: { dark: '#14CE89', light: '#059464' },
  },
  { id: 'singing', label: 'Singing', color: { dark: '#E160D3', light: '#8B006A' } },
  { id: 'music', label: 'Music', color: { dark: '#8193FE', light: '#754BCA' } },
  { id: 'effects', label: 'Effects', color: { dark: '#E8A713', light: '#9A320A' } },
  { id: 'silence', label: 'Silence', color: { dark: '#919298', light: '#68686F' } },
];

export const AUDIO_CLASS_BY_ID = Object.fromEntries(AUDIO_CLASSES.map((c) => [c.id, c])) as Record<
  AudioClassId,
  AudioClass
>;

export const isAudioClass = (x: unknown): x is AudioClassId =>
  typeof x === 'string' && x in AUDIO_CLASS_BY_ID;

/**
 * BGM theme colors, by theme_id (1-based, cycling). With 8 hues no palette keeps *every* pair
 * apart under CVD, so the cue lane always pairs color with its "Theme n" label (hover + panel),
 * and neighbours in the cycle are what the test holds to ΔE ≥ 15 / 8 (and ≥ 12 from the muted grey).
 * Themes heard once (non-recurring) use the muted grey: recurrence is the signal.
 */
export const THEME_COLORS: Record<Theme, readonly string[]> = {
  dark: ['#DE7405', '#BAC378', '#2DA00C', '#37D1E8', '#3394FD', '#BAB6FD', '#E043A8', '#FEB4C0'],
  light: ['#763300', '#9C8108', '#416D05', '#099787', '#004E6F', '#5D58DE', '#7A1D83', '#B20F4A'],
};
export const THEME_MUTED: Record<Theme, string> = { dark: '#919298', light: '#68686F' };

export function themeColor(themeId: number | null, recurring: boolean, theme: Theme): string {
  if (themeId == null || !recurring) return THEME_MUTED[theme];
  const c = THEME_COLORS[theme];
  return c[(((themeId - 1) % c.length) + c.length) % c.length] ?? THEME_MUTED[theme];
}

/** Event marker colors by taxonomy group (icons + labels carry the category itself). */
export const EVENT_GROUP_COLOR_INDEX: Record<string, number> = {
  action: 0,
  crowd: 2,
  human: 7,
  alarm: 1,
  nature: 5,
  music: 6,
};

export function eventGroupColor(group: string | null | undefined, theme: Theme): string {
  const i = group != null ? EVENT_GROUP_COLOR_INDEX[group] : undefined;
  return (i == null ? undefined : THEME_COLORS[theme][i]) ?? THEME_MUTED[theme];
}
