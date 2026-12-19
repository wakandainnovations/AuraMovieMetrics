import type { Segment, SeriesCatalogItem } from '@/lib/api/timeline';
import type { ShotDetail, ShotVisual, VisualSummary } from '@/lib/api/visual';

/* Mock P12 data: a shot brief per shot, the visual series (barcode colour per scene, cut rate,
 * motion, aesthetics, pose energy in "song" scenes) and the summary / shot-detail payloads.
 * Deterministic from the shot and scene lists. */

const SCALES = ['cu', 'mcu', 'ms', 'fs', 'ws', 'ews'] as const;
const CAMERA = ['static', 'static', 'pan', 'handheld', 'tilt', 'zoom_in'] as const;
const LOCATIONS = [
  'temple',
  'village',
  'city_street',
  'house_interior',
  'police_station',
  'market',
];
const SCENE_HUES = [
  [0.78, 0.55, 0.32],
  [0.25, 0.38, 0.55],
  [0.62, 0.58, 0.5],
  [0.2, 0.22, 0.25],
  [0.85, 0.7, 0.4],
  [0.35, 0.5, 0.35],
] as const;

const frac = (x: number) => x - Math.floor(x);
/** Cyclic pick (the lists are non-empty constants). */
const at = <T>(xs: readonly T[], i: number): T =>
  xs[((i % xs.length) + xs.length) % xs.length] as T;
const endOf = (xs: Segment[], i: number) => xs[i]?.end_s ?? Infinity;
const hash = (i: number, k: number) => frac(Math.sin(i * 12.9898 + k * 78.233) * 43758.5453);

export function mockShotVisual(i: number, sceneIdx: number): ShotVisual {
  const u = (k: number) => hash(i, k);
  const hero = sceneIdx % 9 === 0 && i % 3 === 0;
  const [r, g, b] = at(SCENE_HUES, sceneIdx);
  const hex = (x: number) =>
    Math.round(Math.max(0, Math.min(1, x)) * 255)
      .toString(16)
      .padStart(2, '0');
  return {
    tags: {
      location: at(LOCATIONS, sceneIdx),
      time_of_day: sceneIdx % 4 === 3 ? 'night' : 'day',
      crowd: u(3) < 0.5 ? 'one' : 'two',
      mood: hero ? 'heroic' : 'ordinary',
      camera_angle: hero ? 'low' : 'eye',
    },
    on: hero ? ['slow_motion', 'hero_pose'] : u(4) < 0.1 ? ['fight'] : [],
    scale: at(SCALES, Math.floor(u(1) * SCALES.length)),
    angle: hero ? 'low' : 'eye',
    camera: at(CAMERA, Math.floor(u(2) * CAMERA.length)),
    lighting: sceneIdx % 4 === 3 ? 'low_key' : 'mid_key',
    energy: Math.round(u(5) * 100) / 100,
    aesthetic: Math.round((4.2 + u(6) * 1.8) * 100) / 100,
    slow_motion: hero ? 0.72 : Math.round(u(7) * 30) / 100,
    hero: hero ? 0.68 : Math.round(u(8) * 20) / 100,
    hero_on: hero,
    warmth: Math.round((r - b) * 100) / 100,
    palette: [`#${hex(r)}${hex(g)}${hex(b)}`, `#${hex(r * 0.5)}${hex(g * 0.5)}${hex(b * 0.5)}`],
  };
}

export function attachShotVisual(shots: Segment[], scenes: Segment[]): void {
  let k = 0;
  for (const s of shots) {
    while (k < scenes.length - 1 && endOf(scenes, k) <= s.start_s) k++;
    s.data.visual = mockShotVisual(s.data.idx as number, k);
  }
}

export function mockVisualSeries(shots: Segment[], scenes: Segment[], duration: number) {
  const n2 = Math.floor(duration * 2);
  const t2 = new Float64Array(n2);
  const r = new Float64Array(n2);
  const g = new Float64Array(n2);
  const b = new Float64Array(n2);
  const warmth = new Float64Array(n2);
  const energy = new Float64Array(n2);
  let k = 0;
  for (let i = 0; i < n2; i++) {
    const x = i / 2;
    t2[i] = x;
    while (k < scenes.length - 1 && endOf(scenes, k) <= x) k++;
    const [hr, hg, hb] = at(SCENE_HUES, k);
    const flick = 0.06 * Math.sin(x / 3.7);
    r[i] = hr + flick;
    g[i] = hg + flick;
    b[i] = hb + flick;
    warmth[i] = hr - hb;
    energy[i] = Math.max(0, Math.min(1, 0.3 + 0.25 * Math.sin(x / 23) + 0.2 * Math.sin(x / 4.1)));
  }
  const n = Math.floor(duration);
  const t1 = new Float64Array(n);
  const cuts = new Float64Array(n);
  const aest = new Float64Array(n);
  const pose = new Float64Array(n).fill(Number.NaN);
  const starts = shots.map((s) => s.start_s);
  let j = 0;
  for (let i = 0; i < n; i++) {
    t1[i] = i;
    let c = 0;
    for (const s of starts) if (s > 0 && Math.abs(s - i) <= 15) c++;
    cuts[i] = c * 2; // per 30 s window → per minute
    while (j < shots.length - 1 && endOf(shots, j) <= i) j++;
    aest[i] = ((shots[j]?.data.visual as ShotVisual | undefined)?.aesthetic ?? 5) as number;
  }
  for (const sc of scenes) {
    const type = (sc.data.scene_types as { type: string }[] | undefined)?.[0]?.type;
    if (type !== 'song') continue;
    for (let i = Math.ceil(sc.start_s); i < Math.min(n, sc.end_s); i++)
      pose[i] = 0.5 + 0.35 * Math.sin(i / 2.3);
  }
  const series = {
    'visual.color': { t: t2, columns: { r, g, b, warmth }, dt: 0.5 },
    'visual.motion': { t: t2, columns: { energy }, dt: 0.5 },
    'visual.cut_rate': { t: t1, columns: { cuts_per_min: cuts }, dt: 1 },
    'visual.aesthetic': { t: t1, columns: { aesthetic: aest }, dt: 1 },
    'visual.pose': { t: t1, columns: { energy: pose }, dt: 1 },
  };
  const catalog: SeriesCatalogItem[] = [
    { key: 'visual.color', resolution_hz: 2, columns: ['r', 'g', 'b', 'warmth'], stage_version: 'mock', summary: { n: n2, kind: 'barcode' } },
    { key: 'visual.motion', resolution_hz: 2, columns: ['energy'], stage_version: 'mock', summary: { n: n2 } },
    { key: 'visual.cut_rate', resolution_hz: 1, columns: ['cuts_per_min'], stage_version: 'mock',
      summary: { n, stats: { cuts_per_min: { min: 0, max: 40, mean: 12 } } } },
    { key: 'visual.aesthetic', resolution_hz: 1, columns: ['aesthetic'], stage_version: 'mock',
      summary: { n, model: 'laion-aesthetic-v2/ViT-L-14-openai', stats: { aesthetic: { min: 4, max: 6.2 } } } },
    { key: 'visual.pose', resolution_hz: 1, columns: ['energy'], stage_version: 'mock', summary: { n } },
  ]; // prettier-ignore
  return { series, catalog };
}

export function mockVisualSummary(shots: Segment[]): VisualSummary {
  const hero = shots.filter((s) => (s.data.visual as ShotVisual | undefined)?.hero_on);
  return {
    status: 'ok',
    tags: { available: true, reason: null, model: 'ViT-B-16-SigLIP2-256/webli', metrics: null },
    cinematography: { letterbox: [0, 1], aesthetic_model: 'laion-aesthetic-v2', metrics: null },
    pose: { available: true, reason: null, spans: [] },
    hero_shots: hero.map((s) => ({ idx: s.data.idx as number, start_s: s.start_s, end_s: s.end_s,
      score: 0.68, slow_motion: 0.72, rationale: 'low angle 1.00 x max(slow-mo 0.72, …)',
      on_screen: ['Arjun'], lead_on_screen: true })),
    catalog: {
      version: '1.0.0',
      groups: [
        { id: 'location', label: 'Location', mode: 'single', tags: [
          { id: 'temple', label: 'Temple' }, { id: 'village', label: 'Village' },
          { id: 'city_street', label: 'City street' }, { id: 'house_interior', label: 'House interior' },
          { id: 'police_station', label: 'Police station' }, { id: 'market', label: 'Market' }] },
        { id: 'time_of_day', label: 'Time of day', mode: 'single', tags: [{ id: 'day', label: 'Day' }, { id: 'night', label: 'Night' }] },
        { id: 'crowd', label: 'People', mode: 'single', tags: [{ id: 'one', label: 'One person' }, { id: 'two', label: 'Two people' }] },
        { id: 'camera_angle', label: 'Camera angle', mode: 'single', tags: [{ id: 'low', label: 'Low angle' }, { id: 'eye', label: 'Eye level' }] },
        { id: 'mood', label: 'Visual mood', mode: 'single', tags: [{ id: 'heroic', label: 'Heroic' }, { id: 'ordinary', label: 'Ordinary' }] },
        { id: 'style', label: 'Visual style', mode: 'multi', tags: [{ id: 'slow_motion', label: 'Slow-motion feel' }, { id: 'hero_pose', label: 'Hero pose' }] },
        { id: 'action', label: 'Action', mode: 'multi', tags: [{ id: 'fight', label: 'Fight' }] },
      ],
    },
  }; // prettier-ignore
}

export function mockShotDetail(s: Segment): ShotDetail {
  const v = s.data.visual as ShotVisual;
  return {
    idx: s.data.idx as number,
    start_s: s.start_s,
    end_s: s.end_s,
    tags: { v: '1.0.0', on: Object.fromEntries(v.on.map((t) => [t, 0.02])) },
    cinematography: {
      scale: { label: v.scale, rationale: `main face in the ${v.scale} range` },
      camera: { label: v.camera, rationale: `camera speed for a ${v.camera} shot` },
      hero: { score: v.hero, on: v.hero_on, rationale: v.hero_on ? 'low angle 1.00 x max(slow-mo 0.72, hero pose 0.60, single subject 0.50)' : 'eye level' },
      slow_motion: { score: v.slow_motion, rationale: 'slow-mo tag + steady slow subject motion' },
      lighting: { label: v.lighting, rationale: 'mean luma and shadow share' },
      aesthetic: v.aesthetic,
    },
  }; // prettier-ignore
}
