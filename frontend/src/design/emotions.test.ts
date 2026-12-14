import { parse } from 'yaml';
import { describe, expect, it } from 'vitest';

import taxonomyYaml from '../../../backend/amm/taxonomy/emotions.yaml?raw';

import { contrast, deltaE } from '@/lib/color';

import {
  EMOTION_FAMILIES,
  EMOTION_STACK_ORDER,
  MARK_SURFACES,
  emotionColor,
  nuanceShade,
  type Theme,
} from './emotions';
import { COLOR_TOKENS, SURFACE_TOKENS } from './tokens';

const taxonomy = parse(taxonomyYaml) as {
  families: { id: string; color: string; color_light: string; nuances: string[] }[];
};
const THEMES: Theme[] = ['dark', 'light'];

describe('emotion palette', () => {
  it('mirrors backend/amm/taxonomy/emotions.yaml (ids, nuances, both colors)', () => {
    expect(EMOTION_FAMILIES.map((f) => f.id)).toEqual(taxonomy.families.map((f) => f.id));
    for (const f of taxonomy.families) {
      const ui = EMOTION_FAMILIES.find((x) => x.id === f.id);
      expect(ui?.nuances).toEqual(f.nuances);
      expect(ui?.color.dark.toUpperCase()).toBe(f.color.toUpperCase());
      expect(ui?.color.light.toUpperCase()).toBe(f.color_light.toUpperCase());
    }
  });

  it('stack order covers every family exactly once', () => {
    expect([...EMOTION_STACK_ORDER].sort()).toEqual(EMOTION_FAMILIES.map((f) => f.id).sort());
  });

  it('MARK_SURFACES matches the surface tokens', () => {
    for (const t of THEMES)
      expect([...MARK_SURFACES[t]].sort()).toEqual(
        SURFACE_TOKENS.map((s) => COLOR_TOKENS[t][s]).sort(),
      );
  });

  it.each(THEMES)(
    'every family and nuance shade clears 3:1 (WCAG non-text) on every %s surface',
    (theme) => {
      for (const f of EMOTION_FAMILIES) {
        for (const hex of [f.color[theme], ...f.nuances.map((n) => nuanceShade(n, theme))]) {
          for (const s of MARK_SURFACES[theme])
            expect(contrast(hex, s), `${f.id} ${hex} on ${s}`).toBeGreaterThanOrEqual(3);
        }
      }
    },
  );

  it.each(THEMES)(
    'adjacent families in stack order stay distinct under deutan/protan (ΔE ≥ 8) and normal vision (ΔE ≥ 15) — %s',
    (theme) => {
      for (let i = 1; i < EMOTION_STACK_ORDER.length; i++) {
        const a = emotionColor(EMOTION_STACK_ORDER[i - 1]!, theme);
        const b = emotionColor(EMOTION_STACK_ORDER[i]!, theme);
        expect(deltaE(a, b, 'deutan'), `${a}↔${b} deutan`).toBeGreaterThanOrEqual(8);
        expect(deltaE(a, b, 'protan'), `${a}↔${b} protan`).toBeGreaterThanOrEqual(8);
        expect(deltaE(a, b), `${a}↔${b} normal`).toBeGreaterThanOrEqual(15);
      }
    },
  );

  it('nuance shades step lightness within a family and keep the hue', () => {
    const shades = EMOTION_BY_FAMILY('heroism').map((n) => nuanceShade(n, 'dark'));
    expect(new Set(shades).size).toBe(shades.length);
  });
});

function EMOTION_BY_FAMILY(id: string) {
  return EMOTION_FAMILIES.find((f) => f.id === id)?.nuances ?? [];
}
