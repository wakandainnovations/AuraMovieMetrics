import type { CostDashboard, LineImpact, LlmEstimate, SceneLLM, Story } from '@/lib/api/story';
import type { Segment } from '@/lib/api/timeline';

/* Mock P13 data, deterministic from the synthetic scenes and lines: an LLM analysis per scene
 * (types with group + why, genre mix, summary, narrative function, expressed vs induced
 * emotion, a setup/payoff link), dialogue impact on every 7th line, the story (roles + key
 * segments), the dry-run estimate and the cost dashboard. */

const GROUP: Record<string, string> = {
  hero_intro: 'lead',
  interval_block: 'structure',
  climax: 'structure',
  action: 'action',
  confrontation: 'action',
  song: 'music',
  romance: 'tone',
  comedy: 'tone',
  emotional: 'tone',
};
const GENRES = ['action', 'drama', 'comedy', 'romance', 'thriller', 'family'] as const;
const FUNCTIONS = ['setup', 'escalation', 'character_moment', 'confrontation', 'payoff', 'relief'];
const TONES = ['tense', 'light', 'serious', 'celebratory', 'romantic', 'dark'];
const FAMILIES = ['joy', 'tension', 'sadness', 'anger', 'surprise', 'love'];
const IMPACTS = ['punch', 'humor', 'quotable', 'threat', 'emotional_weight'] as const;

const at = <T>(xs: readonly T[], i: number): T =>
  xs[((i % xs.length) + xs.length) % xs.length] as T;
const words = (s: string) => s.replace(/_/g, ' ');

/** Extra scene-segment data for scene `i` (merged into `data`). */
export function mockSceneStory(sc: Segment, i: number): Record<string, unknown> {
  const types = ((sc.data.scene_types as { type: string; confidence: number }[]) ?? []).map(
    (t) => ({
      ...t,
      label: words(t.type).replace(/^./, (c) => c.toUpperCase()),
      group: GROUP[t.type] ?? 'narrative',
      why: `The ${words(t.type)} beats dominate this scene (mock).`,
      source: 'llm',
    }),
  );
  const g1 = at(GENRES, i);
  const g2 = at(GENRES, i + 2);
  const llm: SceneLLM = {
    summary: `Scene ${i + 1}: the ${words(types[0]?.type ?? 'scene')} moment moves the story on (mock summary).`,
    narrative_function: at(FUNCTIONS, i),
    narrative_secondary: [at(FUNCTIONS, i + 3)],
    narrative_why: 'It raises the stakes set up earlier.',
    expressed: { family: at(FAMILIES, i), nuance: 'rising', intensity: 40 + ((i * 17) % 55), why: 'Faces and voices.' },
    induced: { family: at(FAMILIES, i + 1), nuance: 'anticipation', intensity: 35 + ((i * 23) % 60), why: 'What the audience feels.' },
    tonality: [at(TONES, i), at(TONES, i + 2)],
    key_characters: ['Hero', 'Villain'],
    links: i > 2 && i % 3 === 0 ? [{ scene: i - 2, kind: 'payoff', why: 'Pays off the earlier threat.' }] : [],
    open_threads: [],
    model: 'claude-sonnet-5-5',
    prompt: 'scene_understanding-v1',
  }; // prettier-ignore
  return { scene_types: types, genre_mix: { [g1]: 0.6, [g2]: 0.3, drama: 0.1 }, llm };
}

export function mockImpact(idx: number): LineImpact | null {
  if (idx % 7 !== 3) return null;
  const k = at(IMPACTS, Math.floor(idx / 7));
  return {
    kinds: { [k]: 0.85, ...(idx % 2 ? { quotable: 0.6 } : {}) },
    top: k,
    why: `A ${words(k)} line (mock).`,
    source: 'llm',
    prompt: 'scene_understanding-v1',
  };
}

export function mockStory(movieId: number, scenes: Segment[]): Story {
  const pick = (type: string) =>
    scenes.findIndex((s) => (s.data.scene_types as { type: string }[])?.[0]?.type === type);
  const seg = (kind: string, i: number, j = i) => {
    const a = scenes[Math.max(0, i)];
    const b = scenes[Math.max(0, Math.min(scenes.length - 1, j))];
    return a && b
      ? [
          {
            kind,
            start_scene: i,
            end_scene: j,
            start_s: a.start_s,
            end_s: b.end_s,
            confidence: 0.7,
            why: `Mock ${words(kind)}.`,
          },
        ]
      : [];
  };
  const n = scenes.length;
  const intro = Math.max(0, pick('hero_intro'));
  const mid = Math.floor(n / 2);
  return {
    movie_id: movieId,
    stages: Object.fromEntries(['refine_scenes', 'scene_understanding', 'roles', 'movie_synthesis'].map((k) => [k, { done: true, metrics: null }])),
    characters: [
      { id: 1, name: 'Hero', story_role: 'hero', story: { confidence: 0.9, why: 'Most screen time; the hero theme follows him.' }, lead_rank: 1, screen_time_s: 3200, actor: 'Actor A' },
      { id: 2, name: 'Heroine', story_role: 'heroine', story: { confidence: 0.85, why: 'Romantic lead.' }, lead_rank: 2, screen_time_s: 1800, actor: 'Actor B' },
      { id: 3, name: 'Villain', story_role: 'villain', story: { confidence: 0.9, why: 'Threatens the hero throughout.' }, lead_rank: 3, screen_time_s: 1500, actor: 'Actor C' },
    ],
    roles: [],
    themes: [{ theme: 1, role: 'hero_theme', character: 'Hero', confidence: 0.8, why: 'Plays under every hero entry.' }],
    key_segments: [
      ...seg('hero_intro', intro),
      ...seg('interval_block', mid - 1, mid),
      ...seg('pre_climax', n - 4, n - 3),
      ...seg('climax', n - 2, n - 1),
      ...scenes.flatMap((s, i) => ((s.data.scene_types as { type: string }[])?.[0]?.type === 'song' ? seg('song', i) : [])),
    ],
    synthesis: {
      logline: 'A son returns to his village and stands up to the man who rules it (mock).',
      plot_summary: 'Mock plot summary.',
      acts: [{ act: 'act_1', start_scene: 1, end_scene: Math.max(1, Math.floor(n / 4)), summary: 'Setup.' }],
      themes: [{ point: 'Dignity', why: 'Mock.', scenes: [1] }],
      genre: { primary: 'action', secondary: ['drama'], why: 'Mock.' },
      tone: { tonalities: ['tense', 'inspirational'], why: 'Mock.' },
      target_audience: { segments: ['Mass audience'], certification_guess: 'U/A', why: 'Mock.' },
      what_worked: [{ point: 'The interval block', why: 'Mock.', scenes: [mid] }],
      what_didnt: [{ point: 'A slow second half', why: 'Mock.', scenes: [mid + 2] }],
    },
  }; // prettier-ignore
}

export function mockEstimate(
  movieId: number,
  scenes: number,
  spent: number,
  budget: number,
  budgetDefault = 10,
): LlmEstimate {
  const su = Number((0.026 * scenes).toFixed(4));
  const stages = [
    { stage: 'refine_scenes', model: 'claude-sonnet-5-5', calls: 7, images: 80, input_tokens: 29_000, output_tokens: 3_000, cost_usd: 0.09 },
    { stage: 'scene_understanding', model: 'claude-sonnet-5-5', calls: scenes, images: scenes * 5, input_tokens: scenes * 6_400, output_tokens: scenes * 1_100, cost_usd: su },
    { stage: 'roles', model: 'claude-opus-5-5', calls: 1, images: 0, input_tokens: 14_000, output_tokens: 3_200, cost_usd: 0.12 },
    { stage: 'movie_synthesis', model: 'claude-opus-5-5', calls: 1, images: 0, input_tokens: 15_000, output_tokens: 4_800, cost_usd: 0.16 },
  ].map((s) => ({ ...s, provider: 'claude', cached_calls: 0, note: null })); // prettier-ignore
  const total = Number(stages.reduce((a, s) => a + s.cost_usd, 0).toFixed(4));
  return {
    movie_id: movieId,
    scenes,
    exact: true,
    stages,
    total_usd: total,
    spent_usd: spent,
    budget_usd: budget,
    budget_default_usd: budgetDefault,
    within_budget: spent + total <= budget,
    note: 'Offline estimate (mock).',
    llm_key_set: true,
  };
}

export function mockCosts(days: number): CostDashboard {
  const row = (calls: number, cost: number) => ({
    calls,
    cost_usd: cost,
    input_tokens: calls * 6_000,
    output_tokens: calls * 1_000,
    cache_read_tokens: calls * 5_000,
    cache_write_tokens: 6_000,
    images: calls * 5,
  });
  const today = new Date('2026-12-19T12:00:00Z');
  return {
    days,
    totals: { ...row(66, 1.73), cached_calls: 12, errors: 0, cache_hit_rate: 0.154, latency_p50_ms: 8200, latency_p90_ms: 12400 },
    by_movie: [
      { movie_id: 1, title: 'Maamannan', budget_usd: 10, ...row(66, 1.73) },
      { movie_id: 2, title: 'NOTA', budget_usd: 10, ...row(4, 0.21) },
    ],
    by_purpose: [
      { purpose: 'scene_understanding-v1', ...row(56, 1.36) },
      { purpose: 'movie_synthesis-v1', ...row(1, 0.16) },
      { purpose: 'roles-v2', ...row(1, 0.12) },
      { purpose: 'refine_scenes-v1', ...row(7, 0.09) },
    ],
    by_model: [
      { provider: 'claude', model: 'claude-sonnet-5-5', ...row(63, 1.45) },
      { provider: 'claude', model: 'claude-opus-5-5', ...row(2, 0.28) },
    ],
    by_day: [3, 2, 1, 0].map((k) => ({
      day: new Date(today.getTime() - k * 86_400_000).toISOString().slice(0, 10),
      ...row(10 + k, 0.2 + 0.4 * (3 - k)),
    })),
    budget_default_usd: 10,
    recent: Array.from({ length: 12 }, (_, i) => ({
      id: 500 - i,
      at: new Date(today.getTime() - i * 60_000).toISOString(),
      movie_id: 1,
      title: 'Maamannan',
      provider: 'claude',
      model: i < 2 ? 'claude-opus-5-5' : 'claude-sonnet-5-5',
      purpose: i === 0 ? 'movie_synthesis-v1' : i === 1 ? 'roles-v2' : 'scene_understanding-v1',
      stage: i === 0 ? 'movie_synthesis' : i === 1 ? 'roles' : 'scene_understanding',
      input_tokens: 6_400,
      output_tokens: 1_100,
      cache_read_tokens: 5_700,
      images: i < 2 ? 0 : 5,
      cost_usd: i < 2 ? 0.14 : 0.024,
      latency_ms: 8_000 + i * 300,
      cached: i % 5 === 4,
      error: null,
    })),
  }; // prettier-ignore
}
