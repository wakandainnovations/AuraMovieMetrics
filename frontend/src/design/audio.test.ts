import { parse } from 'yaml';
import { describe, expect, it } from 'vitest';

import audioYaml from '../../../backend/amm/taxonomy/audio.yaml?raw';

import { EVENT_ICONS } from '@/features/timeline/tracks/audio';
import { palette } from '@/features/timeline/registry';
import { textOn } from '@/features/timeline/tracks/types';
import { contrast, deltaE } from '@/lib/color';

import {
  AUDIO_CLASSES,
  EVENT_GROUP_COLOR_INDEX,
  THEME_COLORS,
  THEME_MUTED,
  eventGroupColor,
  themeColor,
} from './audio';
import { MARK_SURFACES, type Theme } from './emotions';

const tax = parse(audioYaml) as {
  classes: { id: string; label: string }[];
  event_groups: { id: string }[];
  events: { id: string; icon: string; group: string }[];
};
const THEMES: Theme[] = ['dark', 'light'];

function distinct(a: string, b: string) {
  return {
    normal: deltaE(a, b),
    deutan: deltaE(a, b, 'deutan'),
    protan: deltaE(a, b, 'protan'),
  };
}

describe('audio palette', () => {
  it('mirrors backend/amm/taxonomy/audio.yaml (class ids, labels, order)', () => {
    expect(AUDIO_CLASSES.map((c) => [c.id, c.label])).toEqual(
      tax.classes.map((c) => [c.id, c.label]),
    );
  });

  it('has an icon for every event and a color for every event group', () => {
    for (const e of tax.events) expect(EVENT_ICONS[e.icon], `${e.id}: ${e.icon}`).toBeDefined();
    expect(Object.keys(EVENT_GROUP_COLOR_INDEX).sort()).toEqual(
      tax.event_groups.map((g) => g.id).sort(),
    );
  });

  it.each(THEMES)('every class, theme and muted color clears 3:1 on every %s surface', (t) => {
    const all = [...AUDIO_CLASSES.map((c) => c.color[t]), ...THEME_COLORS[t], THEME_MUTED[t]];
    for (const hex of all)
      for (const s of MARK_SURFACES[t])
        expect(contrast(hex, s), `${hex} on ${s}`).toBeGreaterThanOrEqual(3);
  });

  it.each(THEMES)(
    'every pair of audio classes is distinct (ΔE ≥ 15 normal, ≥ 8 deutan/protan) — %s',
    (t) => {
      for (let i = 0; i < AUDIO_CLASSES.length; i++)
        for (let j = i + 1; j < AUDIO_CLASSES.length; j++) {
          const a = AUDIO_CLASSES[i]!;
          const b = AUDIO_CLASSES[j]!;
          const d = distinct(a.color[t], b.color[t]);
          const name = `${a.id}/${b.id}`;
          expect(d.normal, name).toBeGreaterThanOrEqual(15);
          expect(d.deutan, name).toBeGreaterThanOrEqual(8);
          expect(d.protan, name).toBeGreaterThanOrEqual(8);
        }
    },
  );

  it.each(THEMES)('neighbouring theme colors (and muted vs any) stay apart — %s', (t) => {
    const c = THEME_COLORS[t];
    for (let i = 0; i < c.length; i++) {
      const d = distinct(c[i]!, c[(i + 1) % c.length]!);
      expect(d.normal, `${i}`).toBeGreaterThanOrEqual(15);
      expect(Math.min(d.deutan, d.protan), `${i}`).toBeGreaterThanOrEqual(8);
      expect(deltaE(c[i]!, THEME_MUTED[t]), `muted vs ${i}`).toBeGreaterThanOrEqual(12);
    }
  });

  it.each(THEMES)('labels drawn on class and theme blocks reach 4.5:1 — %s', (t) => {
    const p = palette(t);
    for (const hex of [...AUDIO_CLASSES.map((c) => c.color[t]), ...THEME_COLORS[t]])
      expect(contrast(hex, textOn(hex, p)), hex).toBeGreaterThanOrEqual(4.5);
  });

  it('maps themes and groups to colors', () => {
    expect(themeColor(null, true, 'dark')).toBe(THEME_MUTED.dark);
    expect(themeColor(3, false, 'dark')).toBe(THEME_MUTED.dark);
    expect(themeColor(1, true, 'light')).toBe(THEME_COLORS.light[0]);
    expect(themeColor(9, true, 'dark')).toBe(THEME_COLORS.dark[0]);
    expect(eventGroupColor('nature', 'dark')).toBe(THEME_COLORS.dark[5]);
    expect(eventGroupColor('unknown', 'dark')).toBe(THEME_MUTED.dark);
  });
});
