import { beforeEach, describe, expect, it } from 'vitest';

import type { Moment } from '@/lib/api';

import { resolveStart, screeningLink, validateScreeningSearch } from './deep-links';
import { ribbonCells } from './emotion-ribbon';
import { jumpTarget, lastMomentAt, neighbourMoment } from './moments-panel';
import { PRESETS, PRESET_BY_ID, applyPreset, timelineNs } from './presets';
import { useScreeningPrefs } from './prefs';
import { dockOf, usePanelLayout, type PanelDef } from './rail';

const panel = (id: string, defaultDock?: PanelDef['defaultDock']): PanelDef => ({
  id,
  title: id,
  icon: (() => null) as unknown as PanelDef['icon'],
  component: () => null,
  ...(defaultDock ? { defaultDock } : {}),
});

describe('P16 presets', () => {
  beforeEach(() => {
    localStorage.clear();
    useScreeningPrefs.setState({ preset: 'analyze', presetPrefs: {}, railOpen: true, timelineHeight: 300, hud: false, overlays: {} }); // prettier-ignore
    usePanelLayout.setState({ preset: 'analyze', presetPanels: null, saved: {}, dock: {}, order: [], collapsed: {} }); // prettier-ignore
  });

  it('has five presets with distinct digit keys', () => {
    expect(PRESETS.map((p) => p.key)).toEqual(['1', '2', '3', '4', '5']);
    expect(PRESET_BY_ID.watch.timeline).toBe('ribbon');
    expect(timelineNs('analyze')).toBe('screening'); // the pre-P16 layout is kept
    expect(timelineNs('audio')).toBe('screening-audio');
  });

  it('switching loads the preset defaults and remembers the one you leave', () => {
    applyPreset('watch');
    let s = useScreeningPrefs.getState();
    expect(s).toMatchObject({ preset: 'watch', railOpen: false, hud: true });
    // tweak Watch, go to Faces, come back
    s.set({ hud: false });
    applyPreset('faces');
    s = useScreeningPrefs.getState();
    expect(s).toMatchObject({
      preset: 'faces',
      railOpen: true,
      hud: true,
      overlays: { faces: true },
    });
    applyPreset('watch');
    expect(useScreeningPrefs.getState()).toMatchObject({ hud: false, railOpen: false, overlays: { faces: false } }); // prettier-ignore
    // and Analyze still has its own view
    applyPreset('analyze');
    expect(useScreeningPrefs.getState()).toMatchObject({ railOpen: true, timelineHeight: 300 });
  });

  it('each preset keeps its own rail layout; preset panels decide the default dock', () => {
    const audio = panel('audio');
    const scene = panel('scene');
    const song = panel('song', 'hidden');
    applyPreset('audio');
    let l = usePanelLayout.getState();
    expect(dockOf(audio, l)).toBe('rail');
    expect(dockOf(scene, l)).toBe('hidden');
    l.setDock('audio', 'bottom');
    applyPreset('songs');
    l = usePanelLayout.getState();
    expect(dockOf(song, l)).toBe('rail'); // listed in the preset, despite its own default
    expect(dockOf(audio, l)).toBe('rail');
    applyPreset('audio');
    expect(dockOf(audio, usePanelLayout.getState())).toBe('bottom');
    applyPreset('analyze');
    l = usePanelLayout.getState();
    expect(dockOf(scene, l)).toBe('rail');
    expect(dockOf(song, l)).toBe('hidden'); // no preset list: the panel's own default
  });
});

describe('P16 deep links', () => {
  it('validates t, scene, song and preset', () => {
    expect(validateScreeningSearch({ t: '754.25', scene: '12', song: '2', preset: 'songs' })).toEqual({ t: 754.25, scene: 12, song: 2, preset: 'songs' }); // prettier-ignore
    expect(validateScreeningSearch({ t: '-1', scene: '0', song: '1.5', preset: 'nope' })).toEqual({}); // prettier-ignore
    expect(validateScreeningSearch({ t: '' })).toEqual({});
  });

  it('builds links (times rounded to 0.1 s)', () => {
    expect(screeningLink(3, { t: 12.345 }, 'http://x')).toBe('http://x/movies/3/screening?t=12.3');
    expect(screeningLink(3, { song: 2, preset: 'songs' }, 'http://x')).toBe('http://x/movies/3/screening?song=2&preset=songs'); // prettier-ignore
    expect(screeningLink(3, {}, 'http://x')).toBe('http://x/movies/3/screening');
  });

  it('resolves where a link lands: t > scene > song, numbered from 1', () => {
    const scenes = [
      { start_s: 0, data: { idx: 0 } },
      { start_s: 40.02, data: { idx: 1 } },
    ];
    const songs = [{ start_s: 100, data: { idx: 0 } }];
    expect(resolveStart({ t: 5, scene: 2 }, scenes, songs)).toBe(5);
    expect(resolveStart({ scene: 2 }, scenes, songs)).toBe(40.02);
    expect(resolveStart({ song: 1 }, scenes, songs)).toBe(100);
    expect(resolveStart({ scene: 9 }, scenes, songs)).toBeNull();
    expect(resolveStart({ scene: 2 }, undefined, songs)).toBeNull(); // not loaded yet
  });
});

const m = (t: number, category: Moment['category'] = 'reaction'): Moment => ({
  t, end_s: category === 'scene' ? t + 60 : t, category, kind: 'x', label: 'x', strength: 0.5,
  why: '', scene_idx: null, ref: null, data: {},
}); // prettier-ignore

describe('P16 moments navigation', () => {
  const items = [m(10), m(50, 'scene'), m(80), m(200, 'song')];

  it('finds the last moment at or before t', () => {
    expect(lastMomentAt(items, 5)).toBe(-1);
    expect(lastMomentAt(items, 10)).toBe(0);
    expect(lastMomentAt(items, 79.9)).toBe(1);
    expect(lastMomentAt(items, 1e4)).toBe(3);
  });

  it('point moments get the pre-roll, scenes and songs start exactly', () => {
    expect(jumpTarget(items[0]!, 2)).toBe(8);
    expect(jumpTarget(items[1]!, 2)).toBe(50);
    expect(jumpTarget(m(1), 2)).toBe(0);
  });

  it('next/previous move on from where the last jump landed', () => {
    expect(neighbourMoment(items, 0, 1, 2)?.t).toBe(10);
    expect(neighbourMoment(items, 8, 1, 2)?.t).toBe(50); // at 8 s we are on moment 10's pre-roll
    expect(neighbourMoment(items, 78, -1, 2)?.t).toBe(50);
    expect(neighbourMoment(items, 50, -1, 2)?.t).toBe(10);
    expect(neighbourMoment(items, 300, 1, 2)).toBeNull();
    expect(neighbourMoment(items, 5, -1, 2)).toBeNull();
  });
});

describe('P16 emotion ribbon', () => {
  it('colours each bucket by its dominant family, opacity by total strength', () => {
    const cells = ribbonCells([0, 10, 20], 10, {
      joy: { mean: [0.6, 0.1, null] },
      fear: { mean: [0.2, 0.3, null] },
      neutral: { mean: [0.2, 0.6, 1] },
    });
    expect(cells.map((c) => c.family)).toEqual(['joy', 'fear', null]);
    expect(cells[0]!.strength).toBeCloseTo(0.8);
    expect(cells[1]).toMatchObject({ t0: 10, t1: 20 });
  });
});
