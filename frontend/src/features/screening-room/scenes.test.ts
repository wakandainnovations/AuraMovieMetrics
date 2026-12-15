import { describe, expect, it } from 'vitest';

import '@/features/timeline/tracks/types';
import { getTrackType } from '@/features/timeline/registry';
import { segmentsData } from '@/features/timeline/tracks/types';
import type { Segment } from '@/lib/api';
import { movieMediaUrl } from '@/lib/api';
import { formatSpan } from '@/lib/format';

import { sceneKeyframes } from './panels/panels';
import { mergeTarget } from './scene-edits';

const seg = (kind: Segment['kind'], i: number, a: number, b: number, data: Record<string, unknown> = {}): Segment =>
  ({ id: `${kind}:${i}`, kind, start_s: a, end_s: b, label: `${kind} ${i + 1}`, group: null, data }); // prettier-ignore

const kf = (t: number) => [
  { kind: 'start', t, webp: `keyframes/${t}_s.webp`, jpg: null },
  { kind: 'mid', t: t + 1, webp: `keyframes/${t}_m.webp`, jpg: null },
];

describe('P05 scenes UI helpers', () => {
  it('picks one mid keyframe per shot inside the scene, thinned to a max', () => {
    const shots = Array.from({ length: 20 }, (_, i) =>
      seg('shot', i, i * 4, i * 4 + 4, { keyframes: kf(i * 4) }),
    );
    const scene = seg('scene', 0, 8, 24);
    expect(sceneKeyframes(shots, scene).map((k) => k.webp)).toEqual([
      'keyframes/8_m.webp', 'keyframes/12_m.webp', 'keyframes/16_m.webp', 'keyframes/20_m.webp',
    ]); // prettier-ignore
    const whole = seg('scene', 0, 0, 80);
    const thin = sceneKeyframes(shots, whole, 5);
    expect(thin).toHaveLength(5);
    expect(thin[0]!.t).toBe(1);
    expect(thin[4]!.t).toBe(77);
    // shots without keyframes are skipped
    expect(sceneKeyframes([seg('shot', 0, 0, 4, { keyframes: [] })], whole)).toEqual([]);
  });

  it('merges toward the nearer neighbour, never past the film edges', () => {
    const [a, b, c] = [seg('scene', 0, 0, 10), seg('scene', 1, 10, 30), seg('scene', 2, 30, 40)];
    expect(mergeTarget(b!, a, c, 12)).toEqual({ at_s: 10, with: 'previous' });
    expect(mergeTarget(b!, a, c, 25)).toEqual({ at_s: 30, with: 'next' });
    expect(mergeTarget(a!, undefined, b, 1)).toEqual({ at_s: 10, with: 'next' });
    expect(mergeTarget(c!, b, undefined, 39)).toEqual({ at_s: 30, with: 'previous' });
    expect(mergeTarget(a!, undefined, undefined, 1)).toBeNull();
  });

  it('formats scene spans to the second and media URLs per path segment', () => {
    expect(formatSpan(4.25)).toBe('4.3 s');
    expect(formatSpan(42.4)).toBe('42 s');
    expect(formatSpan(185)).toBe('3m 05s');
    expect(formatSpan(3725)).toBe('1h 02m');
    expect(movieMediaUrl(3, 'keyframes/00001_000004000.webp')).toBe(
      '/api/movies/3/media/keyframes/00001_000004000.webp',
    );
  });

  it('shot ticks: hover names the shot and how it began', () => {
    const ticks = getTrackType('ticks');
    expect(ticks).toBeDefined();
    const d = segmentsData([
      seg('shot', 0, 0, 5, { transition_in: 'start' }),
      seg('shot', 1, 5, 9, { transition_in: 'dissolve' }),
    ]);
    expect(ticks!.hit?.(d, undefined, 6, 5, 18)).toMatch(/^shot 2 · in by dissolve · /);
    expect(ticks!.hit?.(d, undefined, 1, 5, 18)).toMatch(/^shot 1 · /);
    expect(ticks!.hit?.(d, undefined, 1, 5, 18)).not.toMatch(/start/);
  });
});
