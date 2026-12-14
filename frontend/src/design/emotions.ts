/**
 * Emotion palette: one hue per family (PLAN.md §4.1 / §9), tuned separately for the dark and light
 * themes. Mirrors `backend/amm/taxonomy/emotions.yaml` (`color` / `color_light`), and
 * `emotions.test.ts` keeps the two in sync. Validation results are in docs/DESIGN.md §3.
 *
 * Keep this file free of React/DOM imports: tailwind.config.ts imports it.
 */
import { contrast, hexToOklch, oklchToHex } from '../lib/color';

export type Theme = 'dark' | 'light';

export type EmotionFamilyId =
  | 'joy'
  | 'love'
  | 'sadness'
  | 'fear'
  | 'anger'
  | 'surprise'
  | 'disgust'
  | 'heroism'
  | 'tension'
  | 'calm'
  | 'devotion'
  | 'boredom';

export interface EmotionFamily {
  id: EmotionFamilyId;
  label: string;
  nuances: readonly string[];
  color: Record<Theme, string>;
  /** Induced (audience) only, e.g. boredom. */
  audienceOnly?: boolean;
}

export const EMOTION_FAMILIES: readonly EmotionFamily[] = [
  {
    id: 'joy',
    label: 'Joy',
    color: { dark: '#E8CA17', light: '#9A860D' },
    nuances: [
      'amusement',
      'delight',
      'excitement',
      'elation',
      'bliss',
      'contentment',
      'pride',
      'triumph',
      'relief',
      'playfulness',
    ],
  },
  {
    id: 'love',
    label: 'Love',
    color: { dark: '#F462A4', light: '#CB3C81' },
    nuances: ['romance', 'affection', 'tenderness', 'longing', 'devotion', 'compassion'],
  },
  {
    id: 'sadness',
    label: 'Sadness',
    color: { dark: '#3789FD', light: '#0B66D6' },
    nuances: [
      'melancholy',
      'grief',
      'heartbreak',
      'loneliness',
      'disappointment',
      'despair',
      'nostalgia',
    ],
  },
  {
    id: 'fear',
    label: 'Fear',
    color: { dark: '#9167EA', light: '#7244C5' },
    nuances: ['anxiety', 'nervousness', 'dread', 'terror', 'suspense', 'panic'],
  },
  {
    id: 'anger',
    label: 'Anger',
    color: { dark: '#EB514F', light: '#C2272D' },
    nuances: ['irritation', 'frustration', 'indignation', 'rage', 'vengeance', 'contempt'],
  },
  {
    id: 'surprise',
    label: 'Surprise',
    color: { dark: '#1DD3F9', light: '#0B8DB6' },
    nuances: ['astonishment', 'shock', 'awe', 'amazement', 'realization'],
  },
  {
    id: 'disgust',
    label: 'Disgust',
    color: { dark: '#8EA104', light: '#718109' },
    nuances: ['aversion', 'revulsion', 'moral_disgust'],
  },
  {
    id: 'heroism',
    label: 'Heroism / Elevation',
    color: { dark: '#DD9314', light: '#AD720D' },
    nuances: ['goosebumps', 'adulation', 'swagger', 'defiance', 'inspiration', 'patriotism'],
  },
  {
    id: 'tension',
    label: 'Tension',
    color: { dark: '#F86927', light: '#CA4F10' },
    nuances: ['anticipation', 'urgency', 'unease', 'conflict'],
  },
  {
    id: 'calm',
    label: 'Calm',
    color: { dark: '#0DC79D', light: '#0D8963' },
    nuances: ['serenity', 'peace', 'reflection'],
  },
  {
    id: 'devotion',
    label: 'Devotion / Spiritual',
    color: { dark: '#ED8EF3', light: '#A03FA7' },
    nuances: ['reverence', 'bhakti', 'transcendence'],
  },
  {
    id: 'boredom',
    label: 'Boredom',
    color: { dark: '#8B8F99', light: '#6E717B' },
    nuances: ['disengagement', 'restlessness', 'confusion'],
    audienceOnly: true,
  },
];

/**
 * Fixed order for stacked/adjacent use (stream graph, stacked bars, legends). Chosen by search to
 * maximise the worst adjacent-pair separation under protan/deutan simulation in both themes.
 * Never re-order per chart and never cycle: color follows the family, not its rank.
 */
export const EMOTION_STACK_ORDER: readonly EmotionFamilyId[] = [
  'heroism',
  'fear',
  'disgust',
  'devotion',
  'joy',
  'love',
  'sadness',
  'calm',
  'tension',
  'surprise',
  'anger',
  'boredom',
];

export const EMOTION_BY_ID = Object.fromEntries(EMOTION_FAMILIES.map((f) => [f.id, f])) as Record<
  EmotionFamilyId,
  EmotionFamily
>;

const NUANCE_TO_FAMILY = new Map<string, EmotionFamily>(
  EMOTION_FAMILIES.flatMap((f) => f.nuances.map((n) => [n, f] as const)),
);

export function familyOfNuance(nuance: string): EmotionFamily | undefined {
  return NUANCE_TO_FAMILY.get(nuance);
}

export function emotionColor(family: EmotionFamilyId, theme: Theme): string {
  return EMOTION_BY_ID[family].color[theme];
}

/** The surfaces every emotion mark must clear 3:1 against (see tokens.css). */
export const MARK_SURFACES: Record<Theme, readonly string[]> = {
  dark: ['#0B0B0F', '#13131A', '#1B1B24', '#242430'],
  light: ['#FFFFFF', '#F7F5F0', '#F3F0EA', '#EEEBE4'],
};

const SHADE_SPREAD = 0.1; // OKLCH L span around the base, split across a family's nuances

/**
 * A shade of the family hue for one nuance: same hue, lightness stepped across the family's
 * nuances (ordinal within the family), then pushed back until it clears 3:1 on every surface.
 */
export function nuanceShade(nuance: string, theme: Theme): string {
  const fam = familyOfNuance(nuance);
  if (!fam) return emotionColor('boredom', theme);
  const base = fam.color[theme];
  const n = fam.nuances.length;
  const i = fam.nuances.indexOf(nuance);
  const t = n === 1 ? 0 : i / (n - 1) - 0.5; // -0.5 … 0.5
  const { l, c, h } = hexToOklch(base);
  // Dark theme: later nuances lighter; light theme: later nuances darker (more intense = more ink).
  let L = theme === 'dark' ? l + t * SHADE_SPREAD : l - t * SHADE_SPREAD;
  const step = theme === 'dark' ? 0.01 : -0.01;
  let hex = oklchToHex(L, c, h);
  for (let k = 0; k < 40 && !clearsSurfaces(hex, theme); k++) {
    L += step;
    hex = oklchToHex(L, c, h);
  }
  return hex;
}

export function clearsSurfaces(hex: string, theme: Theme, min = 3): boolean {
  return MARK_SURFACES[theme].every((s) => contrast(hex, s) >= min);
}
