/**
 * Synthetic timeline data for the mock API and the Timeline lab: deterministic (seeded) shots,
 * scenes, chapters, subtitles, audio events, face presence and two series (an emotion stream and
 * an engagement curve). Fictional, like the rest of the mock library.
 */
import { EMOTION_STACK_ORDER, type EmotionFamilyId } from '@/design/emotions';
import type { Segment, SegmentKindName, SeriesCatalogItem } from '@/lib/api/timeline';

/** Mock movie with demo media (`npm run demo-media` writes it to e2e/media/). */
export const DEMO_MOVIE_ID = 1;
export const DEMO_MEDIA_BASE = '/e2e/media';

function rng(seed: number) {
  let s = seed >>> 0 || 1;
  return () => {
    s ^= s << 13;
    s ^= s >>> 17;
    s ^= s << 5;
    return (s >>> 0) / 4294967296;
  };
}

export interface SyntheticTimeline {
  duration: number;
  segments: Record<SegmentKindName, Segment[]>;
  series: Record<string, { t: Float64Array; columns: Record<string, Float64Array>; dt: number }>;
  catalog: SeriesCatalogItem[];
}

const SCENE_TYPES = [
  'hero_intro',
  'action',
  'romance',
  'comedy',
  'emotional',
  'interval_block',
  'song',
  'confrontation',
  'climax',
];
const CHARACTERS = ['Hero', 'Heroine', 'Villain', 'Mentor', 'Friend', 'Mother'];
const EVENTS = ['Explosion', 'Applause', 'Whistle', 'Gunshot', 'Crowd cheer', 'Laughter'];

const cache = new Map<string, SyntheticTimeline>();

const pick = <T>(xs: readonly T[], u: number): T =>
  xs[Math.min(xs.length - 1, Math.floor(u * xs.length))] as T;

export function syntheticTimeline(duration: number, seed = 7): SyntheticTimeline {
  const key = `${duration}|${seed}`;
  const hit = cache.get(key);
  if (hit) return hit;
  const r = rng(seed);
  const seg = (kind: SegmentKindName, i: number, start: number, end: number, label: string | null, group: string | null = null, data: Record<string, unknown> = {}): Segment => ({
    id: `${kind}:${i}`, kind, start_s: start, end_s: Math.min(end, duration), label, group, data,
  }); // prettier-ignore

  const shot: Segment[] = [];
  for (let t = 0, i = 0; t < duration; i++) {
    const len = 1.5 + r() * 7;
    const u = r();
    const transition_in = i === 0 ? 'start' : u < 0.05 ? 'fade' : u < 0.12 ? 'dissolve' : 'cut';
    shot.push(
      seg('shot', i, t, t + len, `Shot ${i + 1}`, null, { idx: i, transition_in, keyframes: [] }),
    );
    t += len;
  }
  const scene: Segment[] = [];
  for (let k = 0, i = 0; k < shot.length; i++) {
    const n = 8 + Math.floor(r() * 30);
    const a = shot[k];
    const b = shot[Math.min(shot.length - 1, k + n - 1)];
    if (!a || !b) break;
    const type = pick(SCENE_TYPES, r());
    const dom = pick(EMOTION_STACK_ORDER.slice(0, 11), r());
    scene.push(seg('scene', i, a.start_s, b.end_s, type.replace(/_/g, ' '), null, {
      idx: i, scene_types: [{ type, confidence: 0.6 + r() * 0.4 }], dominant_emotion: dom,
      source: 'auto', shot_count: n, confidence: i ? 0.5 + r() * 0.5 : 1,
      boundary_source: i ? 'score' : 'start',
      rationale: i ? 'visual change 0.71 · transition cut' : 'start of the film',
    })); // prettier-ignore
    k += n;
  }
  const chapter: Segment[] = [];
  const nCh = 8;
  for (let i = 0; i < nCh; i++)
    chapter.push(
      seg(
        'chapter',
        i,
        (i * duration) / nCh,
        ((i + 1) * duration) / nCh,
        i === 4 ? 'Interval' : `Reel ${i + 1}`,
      ),
    );
  const subtitle: Segment[] = [];
  for (let t = 5, i = 0; t < duration - 5; i++) {
    const len = 1.2 + r() * 3.5;
    subtitle.push(
      seg(
        'subtitle',
        i,
        t,
        t + len,
        `Line ${i + 1}: ${CHARACTERS[i % CHARACTERS.length]} speaks`,
        null,
        { track: 0, language: 'eng' },
      ),
    );
    t += len + 0.5 + r() * 10;
  }
  const audio_event: Segment[] = [];
  for (let i = 0; i < Math.round(duration / 40); i++) {
    const t = r() * duration;
    audio_event.push(
      seg('audio_event', i, t, t + 0.5 + r() * 3, pick(EVENTS, r()), null, {
        confidence: 0.5 + r() / 2,
      }),
    );
  }
  audio_event.sort((a, b) => a.start_s - b.start_s);
  const face_track: Segment[] = [];
  let ft = 0;
  for (const s of shot) {
    for (const c of CHARACTERS) {
      if (r() < (c === 'Hero' ? 0.55 : 0.18))
        face_track.push(seg('face_track', ft++, s.start_s, s.end_s, c, c, { track_id: ft }));
    }
  }

  // 1 Hz series
  const n = Math.floor(duration);
  const t = new Float64Array(n);
  for (let i = 0; i < n; i++) t[i] = i;
  const columns: Record<string, Float64Array> = {};
  const fams = EMOTION_STACK_ORDER.filter((f) => f !== 'boredom') as EmotionFamilyId[];
  fams.forEach((f, k) => {
    const col = new Float64Array(n);
    const p1 = 300 + k * 97;
    const p2 = 41 + k * 13;
    for (let i = 0; i < n; i++)
      col[i] = Math.max(
        0,
        0.08 + 0.07 * Math.sin(i / p1 + k) + 0.04 * Math.sin(i / p2) + (r() - 0.5) * 0.03,
      );
    columns[f] = col;
  });
  const engagement = new Float64Array(n);
  for (let i = 0; i < n; i++)
    engagement[i] =
      60 +
      20 * Math.sin(i / 700) +
      10 * Math.sin(i / 97) +
      (r() - 0.5) * 8 +
      (i > n * 0.85 ? 12 : 0);

  const series = {
    'emotion.audience': { t, columns, dt: 1 },
    'engagement.predicted': { t, columns: { value: engagement }, dt: 1 },
  };
  const catalog: SeriesCatalogItem[] = [
    { key: 'emotion.audience', resolution_hz: 1, columns: fams, stage_version: 'mock', summary: { n, columns: fams } },
    { key: 'engagement.predicted', resolution_hz: 1, columns: ['value'], stage_version: 'mock',
      summary: { n, columns: ['value'], stats: { value: { min: 0, max: 100 } } } },
  ]; // prettier-ignore

  const out: SyntheticTimeline = {
    duration,
    segments: {
      shot,
      scene,
      chapter,
      subtitle,
      audio_event,
      face_track,
      song: [],
      utterance: [],
      bgm_cue: [],
      region: [
        seg('region', 0, 0, Math.min(90, duration * 0.03), 'Opening credits', 'opening_credits', { kind: 'opening_credits', confidence: 0.8 }),
        seg('region', 1, duration - Math.min(300, duration * 0.05), duration, 'End credits', 'end_credits', { kind: 'end_credits', confidence: 0.9 }),
      ], // prettier-ignore
    },
    series,
    catalog,
  };
  cache.set(key, out);
  return out;
}
