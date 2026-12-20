import type { EmotionFamilyId } from '@/design/emotions';
import type { AnnotationRow, Moment, MomentsResponse, Rating, RatingBody, RatingsResponse } from '@/lib/api/screening'; // prettier-ignore
import type { Segment } from '@/lib/api/timeline';

import type { SyntheticTimeline } from './timeline';

/* Mock P16 data: the moments feed built from the synthetic segments with the same thresholds as
 * taxonomy/screening.yaml, and an in-memory ratings store (one rating per scene). */

const NOTABLE = new Set(['hero_intro', 'hero_buildup', 'villain_intro', 'villain_buildup', 'heroine_intro', 'pre_interval_bang', 'interval_block', 'pre_climax', 'climax', 'fight', 'chase', 'item_number', 'comedy_track', 'romance', 'emotional_breakdown', 'flashback', 'twist_reveal']); // prettier-ignore
const LINE_KINDS: Record<string, { label: string; min: number }> = {
  punch: { label: 'Punch line', min: 0.6 },
  humor: { label: 'Funny line', min: 0.7 },
  quotable: { label: 'Quotable line', min: 0.7 },
  threat: { label: 'Threat', min: 0.75 },
};
const BANDS = [0, 20, 40, 60, 80];
const LABELS = ['Flat', 'Mild', 'Moderate', 'Strong', 'Overwhelming'];
const band = (v: number | null) =>
  v == null ? null : Math.max(...BANDS.map((e, k) => (v >= e || k === 0 ? k + 1 : 0)));

const sceneAt = (scenes: Segment[], t: number) => scenes.find((s) => s.start_s <= t && t < s.end_s);

export function mockMoments(movieId: number, tl: SyntheticTimeline): MomentsResponse {
  const scenes = tl.segments.scene;
  const out: Moment[] = [];
  const add = (m: Omit<Moment, 'scene_idx' | 'data'> & Partial<Pick<Moment, 'data'>>) =>
    out.push({ data: {}, ...m, scene_idx: (sceneAt(scenes, m.t)?.data.idx as number) ?? null });
  for (const r of tl.segments.reaction) {
    const p = Number(r.data.p ?? 0);
    if (p < 0.5) continue;
    if (r.group === 'drop')
      add({ t: r.start_s, end_s: r.end_s, category: 'reaction', kind: 'drop', label: 'Attention drop', strength: p, why: String(r.data.why ?? 'attention-drop risk'), ref: r.id }); // prettier-ignore
    else
      add({ t: r.start_s, end_s: r.end_s, category: 'reaction', kind: r.group ?? 'reaction', label: r.label ?? 'Reaction', strength: p, why: String(r.data.why ?? `p = ${p.toFixed(2)}`), ref: r.id }); // prettier-ignore
  }
  for (const u of tl.segments.utterance) {
    const imp = u.data.impact as { kinds: Record<string, number>; top: string | null; why: string | null } | null; // prettier-ignore
    const top = imp?.top;
    const spec = top ? LINE_KINDS[top] : undefined;
    const v = top ? (imp?.kinds[top] ?? 0) : 0;
    if (!spec || v < spec.min) continue;
    if (!top) continue;
    add({ t: u.start_s, end_s: u.end_s, category: 'line', kind: top, label: spec.label, strength: v, why: imp?.why ?? top, ref: u.id, data: { text: String(u.data.text_en ?? u.label ?? ''), speaker: (u.group as string) ?? null } }); // prettier-ignore
  }
  // same rule as screening.yaml: rise >= 0.3, then the strongest 8 per hour
  const drops = tl.segments.bgm_drop
    .filter((d) => Number(d.data.rise ?? 0.3) >= 0.3)
    .sort((a, b) => Number(b.data.rise ?? 0.3) - Number(a.data.rise ?? 0.3))
    .slice(0, Math.max(1, Math.ceil((8 * tl.duration) / 3600)));
  for (const d of drops) {
    const rise = Number(d.data.rise ?? 0.3);
    add({ t: d.start_s, end_s: d.end_s, category: 'bgm_drop', kind: 'bgm_drop', label: 'BGM drop', strength: Math.min(1, rise), why: `score energy rises ${rise.toFixed(2)}`, ref: d.id }); // prettier-ignore
  }
  for (const s of scenes) {
    const top = (s.data.scene_types as { type: string; confidence: number; label?: string }[] | undefined)?.[0]; // prettier-ignore
    if (!top || !NOTABLE.has(top.type) || top.confidence < 0.5) continue;
    add({ t: s.start_s, end_s: s.end_s, category: 'scene', kind: top.type, label: (top.label ?? top.type).replace(/_/g, ' '), strength: top.confidence, why: `scene type ${top.type} (${top.confidence.toFixed(2)})`, ref: s.id }); // prettier-ignore
  }
  for (const g of tl.segments.song)
    add({ t: g.start_s, end_s: g.end_s, category: 'song', kind: 'song', label: g.label ?? 'Song', strength: 0.7, why: 'song start', ref: g.id, data: { idx: (g.data.idx as number) ?? null } }); // prettier-ignore
  out.sort((a, b) => a.t - b.t);
  const counts = { reaction: 0, line: 0, bgm_drop: 0, scene: 0, song: 0 };
  for (const m of out) counts[m.category]++;
  return { movie_id: movieId, version: '1.0.0', preroll_s: 2, counts, items: out };
}

// ------------------------------------------------------------------ ratings (in memory)
const ratings = new Map<number, Rating[]>();
let nextId = 1;

export function mockRatings(movieId: number): RatingsResponse {
  const items = [...(ratings.get(movieId) ?? [])].sort((a, b) => (a.at_s ?? 0) - (b.at_s ?? 0));
  const deltas = items.flatMap((x) => (x.agree.delta == null ? [] : [x.agree.delta]));
  const fam = items.flatMap((x) => (x.agree.family == null ? [] : [x.agree.family]));
  const inten = items.flatMap((x) => (x.agree.intensity == null ? [] : [x.agree.intensity]));
  const mean = (xs: number[]) => (xs.length ? Math.round((xs.reduce((a, b) => a + b, 0) / xs.length) * 100) / 100 : null); // prettier-ignore
  return {
    movie_id: movieId, version: '1.0.0', bands: BANDS, labels: LABELS,
    summary: {
      n: items.length,
      intensity_mae: mean(deltas.map(Math.abs)),
      intensity_bias: mean(deltas),
      intensity_agreement: mean(inten.map(Number)),
      family_agreement: mean(fam.map(Number)),
    },
    items,
  }; // prettier-ignore
}

export function addMockRating(movieId: number, scene: Segment, b: RatingBody): Rating {
  const list = ratings.get(movieId) ?? [];
  const scores = scene.data.scores as { emotion: number | null } | undefined;
  const ex = scene.data.expressed_emotion as { family?: string; nuance?: string; intensity?: number } | undefined; // prettier-ignore
  const au = scene.data.audience as { family?: string; nuance?: string; intensity?: number } | undefined; // prettier-ignore
  const score = scores?.emotion ?? null;
  const bd = band(score);
  const fams = [ex?.family, au?.family].filter(Boolean);
  const delta = bd == null ? null : b.intensity - bd;
  const prev = list.findIndex((r) => r.scene_idx === b.scene_idx);
  const row: Rating = {
    id: list[prev]?.id ?? nextId++,
    scene_idx: b.scene_idx, at_s: (scene.start_s + scene.end_s) / 2, start_s: scene.start_s, end_s: scene.end_s,
    intensity: b.intensity, family: b.family as EmotionFamilyId, nuance: b.nuance ?? null, note: b.note ?? null,
    model: {
      score, band: bd,
      expressed: { family: ex?.family ?? null, nuance: ex?.nuance ?? null, intensity: ex?.intensity ?? null },
      audience: { family: au?.family ?? null, nuance: au?.nuance ?? null, intensity: au?.intensity ?? null },
    },
    agree: { intensity: delta == null ? null : Math.abs(delta) <= 1, delta, family: fams.length ? fams.includes(b.family) : null },
    created_at: new Date().toISOString(),
  }; // prettier-ignore
  if (prev >= 0) list[prev] = row;
  else list.push(row);
  ratings.set(movieId, list);
  return row;
}

export function removeMockRating(movieId: number, id: number): boolean {
  const list = ratings.get(movieId) ?? [];
  const i = list.findIndex((r) => r.id === id);
  if (i < 0) return false;
  list.splice(i, 1);
  return true;
}

export function mockAnnotationRows(movieId: number): AnnotationRow[] {
  return (ratings.get(movieId) ?? []).map((r) => ({
    id: r.id, target_type: 'scene_emotion', target_id: null, scene_idx: r.scene_idx, at_s: r.at_s,
    field: 'rating', verdict: 'correct', old_value: r.model as unknown as Record<string, unknown>,
    new_value: { intensity: r.intensity, family: r.family, nuance: r.nuance }, note: r.note,
    author: 'local', created_at: r.created_at,
  })); // prettier-ignore
}

/** Reset between tests. */
export function resetMockRatings(): void {
  ratings.clear();
  nextId = 1;
}
