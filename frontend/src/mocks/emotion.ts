/* Mock expressed emotion (P11): a deterministic reading per 0.5 s step, led by each scene's
 * dominant emotion with slow drift, so the panel, the stream track, the transcript chips and the
 * face chips agree with each other. */
import { EMOTION_FAMILIES, type EmotionFamilyId } from '@/design/emotions';
import type { EmotionReading, EmotionSource, EmotionWindow, FaceEmotion } from '@/lib/api/emotion';
import type { Segment } from '@/lib/api/timeline';

export const MOCK_STEP_S = 0.5;
const FAMS = EMOTION_FAMILIES.map((f) => f.id);
export const MOCK_FAMILIES: (EmotionFamilyId | 'neutral')[] = [...FAMS, 'neutral'];
const NUANCES = EMOTION_FAMILIES.flatMap((f) => f.nuances);
const NUANCE_FAMILY = EMOTION_FAMILIES.flatMap((f, k) => f.nuances.map(() => k));
const SOURCES: EmotionSource[] = ['face', 'voice', 'text', 'music', 'events'];
const VA: Partial<Record<EmotionFamilyId, [number, number]>> = {
  joy: [0.7, 0.6], love: [0.6, 0.4], sadness: [-0.6, 0.25], fear: [-0.6, 0.75],
  anger: [-0.5, 0.8], surprise: [0.1, 0.8], disgust: [-0.6, 0.5], heroism: [0.5, 0.8],
  tension: [-0.3, 0.7], calm: [0.3, 0.15], devotion: [0.5, 0.35], boredom: [-0.2, 0.1],
}; // prettier-ignore

function sceneAt(scenes: Segment[], t: number): Segment | undefined {
  return scenes.find((s) => s.start_s <= t && s.end_s > t);
}

export interface MockStep {
  probs: number[]; // FAMS + neutral
  nuance: number[]; // NUANCES, shares within family
  family: number;
  nuanceIdx: number;
  intensity: number;
  valence: number;
  arousal: number;
}

/** The reading at t (pure function of the scenes and t). */
export function mockStep(scenes: Segment[], t: number): MockStep {
  const dom = (sceneAt(scenes, t)?.data.dominant_emotion as EmotionFamilyId | undefined) ?? 'calm';
  const d = FAMS.indexOf(dom);
  const strength = 0.45 + 0.3 * Math.sin(t / 23) ** 2;
  const raw = FAMS.map((f, k) =>
    f === 'boredom' ? 0 : k === d ? strength : 0.03 + 0.03 * Math.sin(t / (11 + k * 3) + k) ** 2,
  );
  const sum = raw.reduce((a, b) => a + b, 0);
  const neutral = Math.max(0.1, 1 - sum);
  const total = sum + neutral;
  const probs = [...raw.map((v) => v / total), neutral / total];
  let family = 0;
  for (let k = 1; k < FAMS.length; k++) if ((probs[k] ?? 0) > (probs[family] ?? 0)) family = k;
  const nuance = NUANCES.map(() => 0);
  EMOTION_FAMILIES.forEach((f, k) => {
    const w = f.nuances.map(
      (_, j) => 1 + (j === Math.floor(t / 17 + k) % f.nuances.length ? 3 : 0),
    );
    const s = w.reduce((a, b) => a + b, 0);
    const base = NUANCE_FAMILY.indexOf(k);
    w.forEach((x, j) => (nuance[base + j] = x / s));
  });
  const base = NUANCE_FAMILY.indexOf(family);
  const nf = EMOTION_FAMILIES[family]?.nuances ?? [];
  let nuanceIdx = base;
  for (let j = 0; j < nf.length; j++)
    if ((nuance[base + j] ?? 0) > (nuance[nuanceIdx] ?? 0)) nuanceIdx = base + j;
  const [v, a] = VA[FAMS[family] as EmotionFamilyId] ?? [0, 0.3];
  return {
    probs, nuance, family, nuanceIdx,
    intensity: Math.round(100 * (1 - (probs[FAMS.length] ?? 0)) * 0.9),
    valence: v * strength * 1.4, arousal: a,
  }; // prettier-ignore
}

const r3 = (x: number) => Math.round(x * 1000) / 1000;

export function mockEmotionWindow(
  scenes: Segment[],
  from: number,
  to: number,
  duration: number,
): EmotionWindow {
  const t: number[] = [];
  const out: Required<Pick<EmotionWindow, 'probs' | 'nuance_shares' | 'family' | 'nuance' | 'intensity' | 'valence' | 'arousal' | 'confidence'>> = {
    probs: [], nuance_shares: [], family: [], nuance: [], intensity: [], valence: [], arousal: [], confidence: [],
  }; // prettier-ignore
  const bySource: NonNullable<EmotionWindow['by_source']> = {};
  for (const s of SOURCES) bySource[s] = { share: [], intensity: [], family: [], neutral: [] };
  const start = Math.ceil(from / MOCK_STEP_S) * MOCK_STEP_S;
  for (let x = start; x < Math.min(to, duration); x += MOCK_STEP_S) {
    const m = mockStep(scenes, x);
    t.push(r3(x));
    out.probs.push(m.probs.map(r3));
    out.nuance_shares.push(m.nuance.map(r3));
    out.family.push(m.family);
    out.nuance.push(m.nuanceIdx);
    out.intensity.push(m.intensity);
    out.valence.push(r3(m.valence));
    out.arousal.push(r3(m.arousal));
    out.confidence.push(0.7);
    const shares = [0.4, 0.25, 0.15, 0.12, 0.08];
    SOURCES.forEach((s, k) => {
      const b = bySource[s];
      if (!b) return;
      b.share.push(shares[k] ?? 0);
      b.intensity.push(Math.max(0, m.intensity - k * 8));
      b.family.push(s === 'music' ? FAMS.indexOf('tension') : m.family);
      b.neutral.push(0.2 + 0.1 * k);
    });
  }
  return {
    from, to, status: 'ok', step_s: MOCK_STEP_S, mapping_version: '1.0.0',
    families: MOCK_FAMILIES, nuances: NUANCES, nuance_family: NUANCE_FAMILY, sources: SOURCES,
    t, ...out, by_source: bySource,
  }; // prettier-ignore
}

/** A compact reading over [a, b) (lines and scenes). */
export function mockReading(scenes: Segment[], a: number, b: number): EmotionReading {
  const m = mockStep(scenes, (a + b) / 2);
  const families = Object.fromEntries(MOCK_FAMILIES.map((f, k) => [f, r3(m.probs[k] ?? 0)]));
  const fam = FAMS[m.family] as EmotionFamilyId;
  return {
    family: fam, nuance: NUANCES[m.nuanceIdx] ?? '', intensity: m.intensity,
    neutral: r3(m.probs[FAMS.length] ?? 0), confidence: 0.7, valence: r3(m.valence), arousal: m.arousal,
    rationale: `face ${fam} 40% · voice ${fam} 35% · words ${fam} 25%`, families,
    sources: {
      face: { share: 0.4, family: fam, intensity: m.intensity },
      voice: { share: 0.35, family: fam, intensity: m.intensity - 5 },
      text: { share: 0.25, family: fam, intensity: m.intensity - 10 },
    },
  }; // prettier-ignore
}

export function mockFaceEmotion(scenes: Segment[], t: number, track: number): FaceEmotion | null {
  if (track % 5 === 4) return null; // a profile face: not read
  const m = mockStep(scenes, t);
  return {
    family: FAMS[m.family] as EmotionFamilyId, nuance: NUANCES[m.nuanceIdx] ?? '',
    intensity: m.intensity, neutral: r3(m.probs[FAMS.length] ?? 0),
  }; // prettier-ignore
}

/** 0.5 s columns for the two catalog series. */
export function mockEmotionSeries(scenes: Segment[], duration: number) {
  const w = mockEmotionWindow(scenes, 0, duration, duration);
  const n = w.t.length;
  const t = Float64Array.from(w.t);
  const columns: Record<string, Float64Array> = {};
  FAMS.forEach((f, k) => (columns[f] = Float64Array.from((w.probs ?? []).map((p) => p[k] ?? 0))));
  const affect = {
    valence: Float64Array.from((w.valence ?? []).map((v) => v ?? 0)),
    arousal: Float64Array.from((w.arousal ?? []).map((v) => v ?? 0)),
    intensity: Float64Array.from((w.intensity ?? []).map((v) => v ?? 0)),
  };
  return { n, t, families: columns, affect, fams: FAMS };
}
