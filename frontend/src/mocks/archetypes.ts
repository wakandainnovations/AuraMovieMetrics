import { HttpResponse, delay, http } from 'msw';

import type {
  ArchetypeOverrideIn,
  FreshnessTrait,
  ImageBreakTrait,
  MovieArchetype,
  MovieArchetypes,
} from '@/lib/api/archetypes';

/* Archetypes and freshness (P24) mocks, with invented films and heroes. Freshness is switched off
 * here (not credible), the state in which the UI must say its weight is 0. */

const OPTIONS = [
  { id: 'hero_mass_action', label: 'Hero-glorifying mass action' },
  { id: 'horror_comedy', label: 'Horror-comedy' },
  { id: 'period_epic', label: 'Period or kingdom epic' },
  { id: 'courtroom_drama', label: 'Courtroom drama' },
  { id: 'anthology', label: 'Anthology' },
];
const label = (id: string) => OPTIONS.find((o) => o.id === id)?.label ?? id;

export const FRESHNESS: FreshnessTrait = {
  status: 'ok',
  as_of: '2026-12-22',
  active: false,
  note: 'Freshness does not credibly predict Tamil ratings or hits, so its weight is 0. The board is shown for information only.',
  weight: { rating: 0, hit: 0 },
  rule: "Freshness rises with the months since the type's last hit, up to 36, and falls when the type is crowded.",
  history: { from: '2005-01-01', films: 1400, tagged: 1380, manual: 0 },
  board: [
    {
      key: 'archetype:period_epic',
      id: 'period_epic',
      label: 'Period or kingdom epic',
      status: 'overdue',
      index: 0.92,
      gap_months: 41,
      saturation: 0.16,
      releases_12m: 3,
      releases_36m: 9,
      share_12m: 0.02,
      usual_share: 0.03,
      films: 60,
      last_hit: { title: 'Kaveri Vendhan', release: '2023-07-14' },
      rationale: 'Period or kingdom epic: last hit Kaveri Vendhan (2023-07), 41 months ago.',
    },
    {
      key: 'archetype:horror_comedy',
      id: 'horror_comedy',
      label: 'Horror-comedy',
      status: 'saturated',
      index: 0.11,
      gap_months: 7,
      saturation: 0.86,
      releases_12m: 19,
      releases_36m: 41,
      share_12m: 0.13,
      usual_share: 0.06,
      films: 130,
      last_hit: { title: 'Pei Mazhai', release: '2026-05-08' },
      rationale: 'Horror-comedy: last hit Pei Mazhai (2026-05), 7 months ago.',
    },
    {
      key: 'archetype:anthology',
      id: 'anthology',
      label: 'Anthology',
      status: 'unproven',
      index: null,
      gap_months: null,
      saturation: 0,
      releases_12m: 1,
      releases_36m: 5,
      share_12m: 0.01,
      usual_share: 0.01,
      films: 14,
      last_hit: null,
      rationale: 'Anthology: no hit on record among 14 films, so it cannot be overdue.',
    },
  ],
  validation: {
    rating: {
      status: 'ok',
      n: 164,
      effect: 0.12,
      ci_low: -0.31,
      ci_high: 0.55,
      adjusted_effect: 0.05,
      credible: false,
      weight: 0,
      reason: 'the 95% CI includes 0',
    },
    hit: { status: 'not_enough_data', n: 31, credible: false, weight: 0, reason: 'n < 40' },
  },
  spot_checks: [
    {
      film: 'tt900',
      title: 'Pei Veedu',
      status: 'ok',
      release: '2011-07-22',
      index: 0.7,
      overdue: true,
      archetypes: [
        {
          id: 'horror_comedy',
          label: 'Horror-comedy',
          weight: 1,
          status: 'overdue',
          index: 0.7,
          gap_months: 46,
          saturation: 0.6,
          releases_12m: 3,
          releases_36m: 4,
          films: 9,
          last_hit: { title: 'Aavi', release: '2007-09-30' },
        },
      ],
    },
  ],
};

const NED = { status: 'not_enough_data', n_outside: 0, n_inside: 0 } as const;

export const IMAGE_BREAK: ImageBreakTrait = {
  status: 'ok',
  with_data: 1,
  leads: 420,
  leads_with_image: 96,
  rule: 'Usual = at least 25% of their earlier films; shrunk for small n.',
  rows: [
    {
      key: 'image_break:Karikalan Chola',
      name: 'Karikalan Chola',
      films: 14,
      usual: [{ id: 'hero_mass_action', label: 'Hero-glorifying mass action', share: 0.61 }],
      rating: { status: 'ok', n_outside: 3, n_inside: 8, raw_delta: 0.9, delta: 0.42 },
      hit: { status: 'ok', n_outside: 3, n_inside: 8, raw_delta: -0.4, delta: -0.19 },
      outside_films: [
        { title: 'Mouna Nadhi', release: '2024-03-01', archetypes: ['Slice of life'] },
      ],
      segments: {
        mass: { label: 'Mass', status: 'ok', n_outside: 25, n_inside: 60, delta: -0.35 },
        family: { label: 'Family', ...NED },
      },
      rationale: 'Karikalan Chola (usually Hero-glorifying mass action): rated +0.42 outside.',
    },
  ],
};

const AUTO: MovieArchetype[] = [
  {
    id: 'hero_mass_action',
    label: 'Hero-glorifying mass action',
    weight: 0.7,
    confidence: 0.86,
    reason: 'The hero is built up through elevation scenes and beats every opponent alone.',
    used: true,
  },
  {
    id: 'period_epic',
    label: 'Period or kingdom epic',
    weight: 0.3,
    confidence: 0.55,
    reason: 'The second half moves to an old kingdom and its war.',
    used: true,
  },
];

export function archetypeHandlers(exists: (id: number) => boolean) {
  const overrides = new Map<number, { tags: MovieArchetype[]; note: string | null }>();
  const view = (id: number): MovieArchetypes => {
    const o = overrides.get(id);
    const tags = o?.tags ?? AUTO;
    return {
      movie_id: id,
      taxonomy_version: '1.0.0',
      status: o ? 'override' : 'tagged',
      archetypes: tags,
      automatic: AUTO,
      note: o?.note ?? null,
      why: null,
      options: OPTIONS,
      max_archetypes: 3,
      freshness: [
        {
          persona: 'tamil',
          label: 'Tamil',
          version: '2026-12',
          active: false,
          archetypes: tags.map((t) => {
            const b = FRESHNESS.board.find((r) => r.id === t.id);
            return {
              id: t.id,
              label: t.label,
              status: b?.status ?? 'unproven',
              index: b?.index ?? null,
              rationale: b?.rationale ?? '',
            };
          }),
        },
      ],
    };
  };
  const notFound = () => HttpResponse.json({ detail: 'Movie not found' }, { status: 404 });
  return [
    http.get('/api/movies/:id/archetypes', async ({ params }) => {
      await delay(20);
      const id = Number(params.id);
      return exists(id) ? HttpResponse.json(view(id)) : notFound();
    }),
    http.put('/api/movies/:id/archetypes', async ({ params, request }) => {
      const id = Number(params.id);
      if (!exists(id)) return notFound();
      const b = (await request.json()) as ArchetypeOverrideIn;
      if (b.archetypes == null) overrides.delete(id);
      else {
        const total = b.archetypes.reduce((s, a) => s + a.weight, 0);
        overrides.set(id, {
          note: b.note ?? null,
          tags: b.archetypes.map((a) => ({
            id: a.id,
            label: label(a.id),
            weight: a.weight / total,
            confidence: 1,
            reason: b.note ?? 'Set by hand.',
            used: true,
          })),
        });
      }
      return HttpResponse.json(view(id));
    }),
    http.get('/api/personas/:id/freshness', ({ params }) =>
      HttpResponse.json({
        persona: { id: params.id, label: String(params.id) },
        version: '2026-12',
        available: true,
        why: null,
        freshness: FRESHNESS,
        image_break: IMAGE_BREAK,
      }),
    ),
  ];
}
