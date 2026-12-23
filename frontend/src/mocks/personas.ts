import { HttpResponse, delay, http } from 'msw';

import type {
  PersonaCard,
  PersonaTraits,
  PersonaVersionSummary,
  PersonaSegmentInfo,
} from '@/lib/api/personas';

import { FRESHNESS, IMAGE_BREAK } from './archetypes';
// A Tamil persona build from the backend's own synthetic test fixture
// (tests/test_persona_pipeline.py: invented films, heroes and posts), so the mock is real
// output shape without any real data.
import sample from './persona-traits.json';
import { TRACK } from './track-record';

/* Personas (P23) mocks: five enabled personas and two disabled ones; Tamil has two versions
 * (the newer with a diff), the others one or none. Rebuild queues a job and 409s while it is
 * active, as the API does. */

const TRAITS: PersonaTraits = {
  ...(sample as unknown as PersonaTraits),
  freshness: FRESHNESS,
  image_break: IMAGE_BREAK,
};

export const SEGMENTS: PersonaSegmentInfo[] = [
  {
    id: 'mass',
    label: 'Mass',
    description: 'Fan-leaning YouTube / X viewers, whistle and hero talk',
  },
  {
    id: 'young_urban',
    label: 'Young urban / critical',
    description: 'Reddit and long-form X reviewers',
  },
  { id: 'family', label: 'Family', description: 'Posts about watching with family (LLM-tagged)' },
  { id: 'diaspora', label: 'Diaspora', description: 'Posts from outside India' },
];

const PERSONAS: Omit<PersonaCard, 'latest' | 'rebuild_due' | 'rebuild_reason' | 'alerts'>[] = [
  {
    id: 'south_indian',
    label: 'South Indian',
    enabled: true,
    languages: ['tamil', 'telugu', 'kannada', 'malayalam'],
    regions: [],
    composite: ['tamil', 'telugu', 'kannada', 'malayalam'],
  },
  {
    id: 'tamil',
    label: 'Tamil',
    enabled: true,
    languages: ['tamil'],
    regions: ['tamil_nadu', 'diaspora_international'],
    composite: [],
  },
  {
    id: 'telugu',
    label: 'Telugu',
    enabled: true,
    languages: ['telugu'],
    regions: ['andhra_telangana', 'diaspora_international'],
    composite: [],
  },
  {
    id: 'kannada',
    label: 'Kannada',
    enabled: true,
    languages: ['kannada'],
    regions: ['karnataka', 'diaspora_international'],
    composite: [],
  },
  {
    id: 'malayalam',
    label: 'Malayalam',
    enabled: true,
    languages: ['malayalam'],
    regions: ['kerala', 'diaspora_international'],
    composite: [],
  },
  {
    id: 'bollywood',
    label: 'Bollywood',
    enabled: false,
    languages: ['hindi'],
    regions: [],
    composite: [],
  },
  {
    id: 'north_indian',
    label: 'North Indian',
    enabled: false,
    languages: ['hindi', 'punjabi'],
    regions: [],
    composite: [],
  },
];

function summary(
  id: string,
  version: string,
  n: number,
  diff: PersonaVersionSummary['diff'],
): PersonaVersionSummary {
  return {
    id: n,
    persona_id: id,
    version,
    status: 'ready',
    as_of: '2026-12-22',
    window_start: '2023-12-22',
    window_end: '2026-12-22',
    built_at: `2026-12-${version.endsWith('.2') ? '22T10:30' : '01T06:00'}:00`,
    taxonomy_version: '1.0.0',
    input_hashes: { personas_yaml: '2cb58f448f11f416', data: { films: 29, posts: 335 } },
    diff,
    error: null,
    job_id: n + 100,
    headline: {
      rated_films: TRAITS.coverage.rated_films,
      genuine_opinion_posts: TRAITS.coverage.genuine_opinion_posts,
      rating_base: TRAITS.base.rating.weighted ?? null,
      hit_rate: TRAITS.base.hit.weighted ?? null,
      top_like: TRAITS.likes.rating[0] ?? null,
      top_hero: TRAITS.people.heroes.top[0]?.name ?? null,
      summary: TRAITS.profile.summary,
    },
  };
}

export function personaHandlers() {
  const versions = new Map<string, PersonaVersionSummary[]>([
    [
      'tamil',
      [
        summary('tamil', '2026-12', 2, {
          from_version: '2026-11',
          summary:
            '3 changes: Horror +0.40; hero Karikalan Chola support down 12%; new top rating like: Horror',
          items: [
            {
              key: 'genre:Horror',
              label: 'Horror',
              target: 'rating',
              from: 0.32,
              to: 0.72,
              change: 0.4,
              text: 'Horror +0.40',
            },
            {
              key: 'lead:Karikalan Chola',
              label: 'Karikalan Chola',
              target: 'support',
              from: -0.2,
              to: -0.32,
              change: -0.12,
              text: 'hero Karikalan Chola support down 12%',
            },
            {
              key: 'genre:Horror',
              label: 'Horror',
              target: 'new_like_rating',
              change: null,
              text: 'new top rating like: Horror',
            },
          ],
        }),
        summary('tamil', '2026-11', 1, {
          from_version: null,
          summary: 'First version.',
          items: [],
        }),
      ],
    ],
    [
      'telugu',
      [
        summary('telugu', '2026-12', 3, {
          from_version: null,
          summary: 'First version.',
          items: [],
        }),
      ],
    ],
  ]);
  let job: { id: number; status: string; personas: string[] } | null = null;
  const card = (p: (typeof PERSONAS)[number]): PersonaCard => {
    const latest = versions.get(p.id)?.[0] ?? null;
    return {
      ...p,
      latest,
      alerts: p.id === 'tamil' ? TRACK.alerts : [],
      rebuild_due: p.enabled && latest == null,
      rebuild_reason: !p.enabled ? 'disabled' : latest ? 'current (2026-12)' : 'never built',
    };
  };
  const find = (id: string) => PERSONAS.find((p) => p.id === id);
  return [
    http.get('/api/personas', async () => {
      await delay(20);
      return HttpResponse.json({
        items: PERSONAS.map(card),
        segments: SEGMENTS,
        taxonomy_version: '1.0.0',
        cadence: 'monthly',
        window_years: 3,
        active_job: job,
      });
    }),
    http.get('/api/personas/:id', async ({ params, request }) => {
      await delay(20);
      const p = find(String(params.id));
      if (!p) return HttpResponse.json({ detail: 'Persona not found' }, { status: 404 });
      const vs = versions.get(p.id) ?? [];
      const url = new URL(request.url);
      const want = url.searchParams.get('version');
      const v = want ? vs.find((x) => x.version === want) : vs[0];
      if (!v)
        return HttpResponse.json({ detail: `${p.label} has not been built yet` }, { status: 404 });
      const traits: PersonaTraits = {
        ...TRAITS,
        persona: {
          id: p.id,
          label: p.label,
          languages: p.languages,
          regions: p.regions,
          composite: p.composite,
        },
        version: v.version,
        // the older version predates freshness
        ...(v.version === '2026-11' ? { freshness: undefined, image_break: undefined } : {}),
      };
      const segment = url.searchParams.get('segment') ?? 'all';
      return HttpResponse.json({
        persona: card(p),
        version: v,
        traits,
        segment,
        ...(segment !== 'all' ? { segment_traits: TRAITS.segments[segment] } : {}),
      });
    }),
    http.get('/api/personas/:id/versions', ({ params }) =>
      HttpResponse.json({ items: versions.get(String(params.id)) ?? [] }),
    ),
    http.post('/api/personas/:id/rebuild', async ({ params }) => {
      const p = find(String(params.id));
      if (!p) return HttpResponse.json({ detail: 'Persona not found' }, { status: 404 });
      if (!p.enabled)
        return HttpResponse.json(
          { detail: `${p.label} is disabled in personas.yaml` },
          { status: 422 },
        );
      if (job)
        return HttpResponse.json(
          { detail: `A persona rebuild is already queued (job #${job.id})`, job_id: job.id },
          { status: 409 },
        );
      job = { id: 900, status: 'queued', personas: [p.id] };
      return HttpResponse.json({ job_id: 900, personas: [p.id] }, { status: 202 });
    }),
  ];
}
