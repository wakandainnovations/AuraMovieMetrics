import type { SceneScores, ScoreItem } from '@/lib/api/audience';
import type { Segment } from '@/lib/api/timeline';

/* Mock P14 data, deterministic from the synthetic scenes and the engagement curve: the scene
 * briefs (`data.scores` / `data.engagement` / `data.audience`), the full per-scene breakdown
 * with a rubric, the reaction markers + attention drops, and an in-memory feedback store. */

const FAMILIES = ['joy', 'tension', 'sadness', 'anger', 'surprise', 'love'];
const KINDS = ['whistle', 'laugh', 'tears', 'gasp', 'applause', 'cringe', 'boredom'] as const;
const clamp = (v: number) => Math.max(0, Math.min(100, v));
const r1 = (v: number) => Math.round(v * 10) / 10;

function sceneStats(sc: Segment, eng: Float64Array) {
  const a = Math.max(0, Math.floor(sc.start_s));
  const b = Math.max(a + 1, Math.min(eng.length, Math.ceil(sc.end_s)));
  let sum = 0;
  let mn = Infinity;
  let mx = -Infinity;
  let peak = a;
  for (let i = a; i < b; i++) {
    const v = eng[i] ?? 0;
    sum += v;
    if (v < mn) mn = v;
    if (v > mx) {
      mx = v;
      peak = i;
    }
  }
  return { mean: sum / (b - a), min: mn, max: mx, peak };
}

const typeOf = (sc: Segment) =>
  ((sc.data.scene_types as { type: string }[] | undefined) ?? [])[0]?.type ?? 'transition';

/** Scene-segment extras (merged into `data`). */
export function mockSceneAudience(sc: Segment, i: number, eng: Float64Array) {
  const st = sceneStats(sc, eng);
  const fam = FAMILIES[(i + 1) % FAMILIES.length] ?? 'joy';
  const emotion = clamp(st.mean * 0.8 + ((i * 13) % 20));
  const drag = st.mean < 50 && sc.end_s - sc.start_s > 150;
  return {
    engagement: {
      mean: r1(st.mean), min: r1(st.min), max: r1(st.max), p90: r1(st.max - 2),
      slope_per_min: 0, drop_risk_share: drag ? 0.4 : 0, peak: st.peak, dip: null,
    },
    audience: {
      family: fam, nuance: 'anticipation', intensity: Math.round(emotion),
      families: { [fam]: 0.6, neutral: 0.4 }, rationale: `audience feels ${fam} (mock)`,
    },
    scores: {
      emotion: r1(emotion), craft: r1(clamp(55 + ((i * 7) % 30))),
      rubric: { id: typeOf(sc), label: typeOf(sc).replace(/_/g, ' '), value: r1(clamp(50 + ((i * 11) % 45))) },
      memorability: r1(clamp(st.max - 10)), skippable: r1(drag ? 46 : 8), novelty: r1(clamp(40 + ((i * 17) % 50))),
      drag,
    },
  }; // prettier-ignore
}

const item = (value: number | null, rationale: string, inputs: Record<string, unknown> = {}, extra: Partial<ScoreItem> = {}): ScoreItem =>
  ({ value, inputs, rationale, ...extra }); // prettier-ignore

/** The full breakdown for `GET /movies/{id}/scenes/{idx}/scores`. */
export function mockSceneScores(sc: Segment): SceneScores {
  const b = sc.data.scores as ReturnType<typeof mockSceneAudience>['scores'];
  const e = sc.data.engagement as ReturnType<typeof mockSceneAudience>['engagement'];
  const t = typeOf(sc);
  return {
    version: '1.0.0',
    emotion: item(b.emotion, `audience feels it at intensity ${Math.round(b.emotion)}; engagement ${Math.round(e.mean)} avg`, { engagement_mean: e.mean, peak: e.max }),
    craft: {
      pacing: item(62, `${Math.round(sc.end_s - sc.start_s)} s against a 60–240 s norm for ${t.replace(/_/g, ' ')}`, { duration_s: r1(sc.end_s - sc.start_s) }),
      cinematography: item(70, 'aesthetic 0.62, grading 0.7, 3 hero shots', { aesthetic: 0.62 }),
      bgm_fit: item(null, 'no score under this scene', { music_share: 0 }),
      sound: item(58, 'dynamic range 9 dB, dialogue clear', { snr_db: 14 }),
      performance: item(66, 'expressed intensity 0.58', {}),
      dialogue: item(54, 'one punch line, 120 wpm', { punch: 1 }),
    },
    craft_overall: item(b.craft, 'weighted mean of the craft scores', { weights: { pacing: 0.25 } }),
    rubrics: [
      {
        id: t, label: t.replace(/_/g, ' '), version: '1.0.0', type: t, type_confidence: 0.8,
        value: b.rubric.value, coverage: 0.75, benchmark: { source: 'heuristic', n_films: 0 },
        rationale: 'strong: Peak engagement; weak: Reveal delay',
        criteria: [
          { id: 'peak', label: 'Peak engagement', signal: 'engagement', params: { stat: 'max' }, value: e.max, target: [70, 95], mode: 'range', score: 88, weight: 2, detail: '', why: 'The scene should land.' },
          { id: 'reveal', label: 'Reveal delay', signal: 'reveal_delay_s', params: { role: 'hero' }, value: 4, target: [20, 90], mode: 'range', score: 30, weight: 1, detail: '', why: 'Build anticipation before the reveal.' },
          { id: 'bgm', label: 'Theme BGM drop', signal: 'bgm_drop', params: {}, value: null, target: [1, 1], mode: 'up', score: null, weight: 1, detail: 'no BGM cues', why: 'The theme should hit.' },
        ],
      },
    ],
    rubric: { id: t, label: t.replace(/_/g, ' '), value: b.rubric.value, type: t, coverage: 0.75, rationale: 'strong: Peak engagement' },
    memorability: item(b.memorability, 'peak engagement, a quotable line and a whistle marker', {}),
    drag: item(b.drag ? 70 : 20, b.drag ? 'long for its type and below the film median' : 'paced within its norm', {}, { flag: b.drag }),
    skippable: item(b.skippable, 'logistic over drag, function and engagement', {}),
    novelty: item(b.novelty, 'nearest of 40 scenes elsewhere in this film', {}, { basis: 'film', nearest: [] }),
  }; // prettier-ignore
}

/** Reaction markers (points) at engagement peaks and drop windows (spans) at the dips. */
export function mockReactions(scenes: Segment[], eng: Float64Array): Segment[] {
  const out: Segment[] = [];
  scenes.forEach((sc, i) => {
    const st = sceneStats(sc, eng);
    if (st.max >= 72) {
      const kind = KINDS[i % KINDS.length] ?? 'whistle';
      out.push({
        id: `reaction:${out.length}`, kind: 'reaction', start_s: st.peak, end_s: st.peak, label: kind, group: kind,
        data: { p: Math.round(Math.min(0.95, st.max / 100) * 100) / 100, scene: i, why: 'engagement peak (mock)' },
      }); // prettier-ignore
    }
    if (sc.data.scores && (sc.data.scores as { drag: boolean }).drag)
      out.push({
        id: `reaction:${out.length}`, kind: 'reaction', start_s: sc.start_s + 20, end_s: Math.min(sc.end_s, sc.start_s + 80), label: 'attention drop', group: 'drop',
        data: { risk: 0.6, scene: i, why: 'fatigue + low stimulus (mock)' },
      }); // prettier-ignore
  });
  return out.sort((a, b) => a.start_s - b.start_s);
}

// ------------------------------------------------------------------ feedback store
export interface MockFeedback {
  id: number;
  scene_idx: number;
  score: string;
  verdict: 'confirm' | 'correct';
  model_value: number | null;
  value: number | null;
  note: string | null;
  created_at: string;
}
const feedback = new Map<number, MockFeedback[]>();
let nextId = 1;
export const SCORE_KEY =
  /^(emotion|craft_overall|memorability|drag|skippable|novelty|engagement|audience_emotion|craft\.[a-z_]+|rubric:[a-z_]+)$/;

export const feedbackFor = (movieId: number) => feedback.get(movieId) ?? [];
export function addFeedback(movieId: number, f: Omit<MockFeedback, 'id' | 'created_at'>) {
  const row = { ...f, id: nextId++, created_at: new Date().toISOString() };
  feedback.set(movieId, [...feedbackFor(movieId), row]);
  return row;
}
export function removeFeedback(movieId: number, id: number) {
  const before = feedbackFor(movieId);
  feedback.set(
    movieId,
    before.filter((f) => f.id !== id),
  );
  return before.length !== feedbackFor(movieId).length;
}
