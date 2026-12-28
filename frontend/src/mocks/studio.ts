import { http, HttpResponse } from 'msw';

import type { ClipCard, ClipDetail, ClipReview, ReviewCriterion, StudioProject } from '@/lib/api';

/* Director Studio mocks (P27): one project, two reviewed takes of a hero intro and a score cue. */

type Mutable<T> = { -readonly [K in keyof T]: T[K] };
interface StudioDb {
  projects: StudioProject[];
  clips: Mutable<ClipDetail>[];
  faces: Record<number, number | null>;
}

/** A value the mock data always has. */
function must<T>(x: T | null | undefined): T {
  if (x == null) throw new Error('missing mock data');
  return x;
}

const NOW = '2026-07-01T10:00:00Z';
const crit = (
  id: string,
  label: string,
  value: number,
  score: number,
  ref: number,
  percentile: number,
  detail: string,
  why: string,
): ReviewCriterion => ({
  id,
  label,
  signal: id,
  params: {},
  value,
  score,
  weight: 1,
  mode: 'up',
  target: [0, 100],
  detail,
  why,
  n_refs: 14,
  ref_median: ref,
  percentile,
});

function review(late: number, score: number): ClipReview {
  const good = late <= 0.5;
  return {
    scene_type: 'hero_intro',
    duration_s: 90,
    overall: { score, percentile: good ? 72 : 31, rationale: `scene ${score} (100% measurable)` },
    groups: [
      {
        kind: 'scene',
        score,
        coverage: 1,
        percentile: good ? 72 : 31,
        ref_median: 61,
        refs: {
          basis: 'hits',
          label: 'films marked as hits',
          n: 14,
          films: 6,
          thin: false,
        },
        criteria: [
          crit(
            'drop_sync',
            'BGM drop on the reveal',
            late,
            good ? 100 : 60,
            0.3,
            good ? 64 : 12,
            `the drop lands ${late} s after the reveal`,
            'The music should hit when the face does.',
          ),
          crit(
            'low_angle',
            'Low-angle share',
            0.08,
            22,
            0.31,
            9,
            '7 of 90 s of shots',
            'Low angles give stature.',
          ),
        ],
        closest: [
          {
            movie_id: 2,
            title: 'Kaala Samudram',
            label: 'hit',
            kind: 'scene',
            idx: 4,
            start_s: 610,
            end_s: 702,
            summary: 'The hero steps out of the smoke.',
            score: 81,
            similarity: 84.2,
            alike: ['Peak engagement'],
            differs: ['Low-angle share'],
            play_url: '/api/movies/2/media/proxy.mp4',
          },
        ],
      },
    ],
    key_moment: { t: 21, what: 'hero reveal' },
    curve: Array.from({ length: 90 }, (_, i) => 45 + 30 * Math.sin(i / 14)),
    drops: [{ t: 21 + late, rise: 0.6 }],
    audience: { family: 'heroism', nuance: 'awe', intensity: 61 },
    reads_as: [{ type: 'hero_intro', confidence: 0.8, why: null }],
    assumptions: good
      ? []
      : ['No hero is tagged in this clip, so Unknown #1 is taken as the hero.'],
    feedback: {
      source: 'llm',
      summary: good ? 'The entry lands on the music.' : 'Strong entry, but the music arrives late.',
      items: [
        ...(good
          ? []
          : [
              {
                kind: 'fix' as const,
                finding: 'drop_sync',
                title: 'The drop misses the reveal',
                text: `The BGM drop lands ${late} s after the reveal; reference scenes land within 0.3 s.`,
                fix: 'Slide the cue earlier so the hit falls on the face.',
                t: 21,
                end_s: 23,
                source: 'llm' as const,
              },
            ]),
        {
          kind: 'strength',
          finding: 'whistle',
          title: 'The pose earns a whistle',
          text: 'The held pose peaks here.',
          fix: null,
          t: 24,
          end_s: 27,
          source: 'llm',
        },
      ],
    },
  };
}

function clip(id: number, over: Partial<ClipDetail>): ClipDetail {
  const scored = over.review !== null;
  const rv = scored ? review(id === 1 ? 1.2 : 0.2, id === 1 ? 54 : 71) : null;
  return {
    id,
    project_id: 1,
    movie_id: 900 + id,
    media: 'video',
    content: 'scene',
    scene_name: 'Temple entry',
    take: id,
    scene_type: 'hero_intro',
    intended_emotion: 'heroism',
    notes: null,
    status: scored ? 'analyzed' : 'queued',
    duration_s: 90,
    score: rv?.overall.score ?? null,
    percentile: rv?.overall.percentile ?? null,
    fixes: rv?.feedback.items.filter((i) => i.kind === 'fix').length ?? 0,
    top_fix: rv?.feedback.items.find((i) => i.kind === 'fix')?.title ?? null,
    poster_url: null,
    job: null,
    created_at: NOW,
    project: { id: 1, title: 'Untitled Village Film' },
    file_name: `entry_take${id}.mov`,
    play_url: scored ? `/api/movies/${900 + id}/media/proxy.mp4` : null,
    review: rv,
    cast_stale: false,
    takes: [],
    ...over,
  };
}

function createStudio(): StudioDb {
  return {
    projects: [
      {
        id: 1,
        title: 'Untitled Village Film',
        language: 'ta',
        notes: null,
        cast: [
          {
            person_id: 11,
            name: 'Arjun Dev',
            character: 'Kathir',
            role: 'hero',
            tagged_faces: 1,
          },
        ],
        clips: 2,
        updated_at: NOW,
      },
    ],
    clips: [clip(1, {}), clip(2, {})],
    faces: { 0: 11, 1: null },
  };
}

const invalid = (field: string, msg: string) =>
  HttpResponse.json({ detail: [{ loc: ['body', field], msg }] }, { status: 422 });

export function studioHandlers() {
  const db = createStudio();
  const base = '/api/studio';
  const find = (id: unknown) => db.clips.find((c) => c.id === Number(id));
  const card = (c: ClipDetail): ClipCard => {
    const { review: _r, project: _p, file_name: _f, play_url: _u, takes: _t, ...rest } = c;
    return rest;
  };
  const full = (c: ClipDetail): ClipDetail => ({
    ...c,
    takes: db.clips
      .filter((x) => x.scene_name === c.scene_name)
      .map((x) => ({ id: x.id, take: x.take, score: x.score })),
  });
  const rv = (c: ClipDetail) => must(c.review);
  const rows = (c: ClipDetail) => must(rv(c).groups[0]).criteria;
  const project = (id: number) => {
    const p = db.projects.find((x) => x.id === id);
    return p && { ...p, clips: db.clips.filter((c) => c.project_id === id).length };
  };
  return [
    http.get(`${base}/meta`, () =>
      HttpResponse.json({
        scene_types: [
          { id: 'hero_intro', label: 'Hero introduction', rubric: true },
          { id: 'comedy_track', label: 'Comedy track', rubric: true },
          { id: 'song', label: 'Song', rubric: true },
        ],
        song_types: ['song'],
        emotions: [
          { id: 'joy', label: 'Joy' },
          { id: 'heroism', label: 'Heroism' },
        ],
        roles: [
          { id: 'hero', label: 'Hero' },
          { id: 'villain', label: 'Villain' },
        ],
        limits: {
          min_s: 3,
          max_s: 1200,
          upload_max_bytes: 8589934592,
          video_ext: ['mp4', 'mov'],
          audio_ext: ['wav', 'mp3'],
        },
      }),
    ),
    http.get(`${base}/projects`, () =>
      HttpResponse.json({ items: db.projects.map((p) => project(p.id)) }),
    ),
    http.post(`${base}/projects`, async ({ request }) => {
      const b = (await request.json()) as { title: string; language: string | null };
      const p: StudioProject = {
        id: db.projects.length + 1,
        title: b.title,
        language: b.language,
        notes: null,
        cast: [],
        clips: 0,
        updated_at: NOW,
      };
      db.projects.push(p);
      return HttpResponse.json(p, { status: 201 });
    }),
    http.get(`${base}/projects/:id`, ({ params }) => {
      const p = project(Number(params.id));
      if (!p) return HttpResponse.json({ detail: 'Project not found' }, { status: 404 });
      return HttpResponse.json({
        ...p,
        items: db.clips.filter((c) => c.project_id === p.id).map(card),
      });
    }),
    http.patch(`${base}/projects/:id`, async ({ params, request }) => {
      const p = must(db.projects.find((x) => x.id === Number(params.id)));
      const b = (await request.json()) as Partial<StudioProject>;
      if (b.cast)
        p.cast = b.cast.map((c, i) => ({
          ...c,
          person_id: c.person_id ?? 20 + i,
          tagged_faces: 0,
        }));
      return HttpResponse.json(project(p.id));
    }),
    http.delete(`${base}/projects/:id`, ({ params }) => {
      db.projects = db.projects.filter((p) => p.id !== Number(params.id));
      return HttpResponse.json({ deleted: Number(params.id) });
    }),
    http.post(`${base}/uploads`, ({ request }) => {
      const name = must(new URL(request.url).searchParams.get('name'));
      return HttpResponse.json({ path: `/data/_studio/uploads/x/${name}`, name, bytes: 4 });
    }),
    http.post(`${base}/projects/:id/clips`, async ({ params, request }) => {
      const b = (await request.json()) as Record<string, string>;
      if (!b.source_path?.startsWith('/'))
        return invalid('source_path', 'Enter an absolute path on this machine');
      const audio = /\.(wav|mp3)$/.test(b.source_path);
      const c = clip(db.clips.length + 1, {
        project_id: Number(params.id),
        media: audio ? 'audio' : 'video',
        content: b.content as ClipDetail['content'],
        scene_name: must(b.scene_name),
        scene_type: must(b.scene_type),
        take: db.clips.filter((x) => x.scene_name === b.scene_name).length + 1,
        review: null,
      });
      db.clips.push(c);
      return HttpResponse.json(card(c), { status: 201 });
    }),
    http.get(`${base}/clips/:id`, ({ params }) => {
      const c = find(params.id);
      return c
        ? HttpResponse.json(full(c))
        : HttpResponse.json({ detail: 'Clip not found' }, { status: 404 });
    }),
    http.patch(`${base}/clips/:id`, async ({ params, request }) => {
      const c = must(find(params.id));
      Object.assign(c, await request.json());
      return HttpResponse.json(full(c));
    }),
    http.post(`${base}/clips/:id/rerun`, ({ params }) =>
      HttpResponse.json(full(must(find(params.id)))),
    ),
    http.delete(`${base}/clips/:id`, ({ params }) => {
      db.clips = db.clips.filter((c) => c.id !== Number(params.id));
      return HttpResponse.json({ deleted: Number(params.id) });
    }),
    http.get(`${base}/clips/:id/faces`, () =>
      HttpResponse.json({
        cast: must(db.projects[0]).cast,
        clusters: Object.entries(db.faces).map(([id, person]) => ({
          id: Number(id),
          label: person ? 'Kathir' : `Unknown #${Number(id) + 1}`,
          person: person ? { id: person, name: 'Arjun Dev' } : null,
          screen_s: 30,
          samples: [],
        })),
      }),
    ),
    http.post(`${base}/clips/:id/faces`, async ({ params, request }) => {
      const b = (await request.json()) as { cluster: number; person_id: number | null };
      db.faces[b.cluster] = b.person_id;
      return HttpResponse.json(full(must(find(params.id))));
    }),
    http.get(`${base}/compare`, ({ request }) => {
      const ids = must(new URL(request.url).searchParams.get('clips')).split(',');
      const clips = ids.map(find).filter((c): c is ClipDetail => !!c?.review);
      if (clips.length < 2)
        return HttpResponse.json({ detail: 'Not every clip is reviewed yet' }, { status: 409 });
      const best = must([...clips].sort((a, b) => (b.score ?? 0) - (a.score ?? 0))[0]);
      const other = must(clips.find((c) => c !== best));
      return HttpResponse.json({
        clips: clips.map((c) => ({
          ...card(c),
          play_url: c.play_url,
          key_moment: rv(c).key_moment,
          curve: rv(c).curve,
          feedback: rv(c).feedback,
          basis: rv(c).groups.map((g) => ({ kind: g.kind, ...g.refs })),
        })),
        marks: Object.fromEntries(clips.map((c) => [c.id, c.score])),
        shared: 2,
        criteria: rows(must(clips[0])).map((c, i) => ({
          group: 'scene',
          part: null,
          id: c.id,
          label: c.label,
          why: c.why,
          weight: 1,
          values: Object.fromEntries(
            clips.map((x) => {
              const { value, score, percentile, detail } = must(rows(x)[i]);
              return [x.id, { value, score, percentile, detail }];
            }),
          ),
          best: best.id,
          spread: i === 0 ? 40 : 0,
        })),
        recommendation: {
          clip_id: best.id,
          margin: 17,
          text: `Use take ${best.take}: it scores 71 against 54.`,
          reasons: [
            {
              id: 'drop_sync',
              label: 'BGM drop on the reveal',
              gap: 40,
              detail: must(rows(best)[0]).detail,
              other: must(rows(other)[0]).detail,
            },
          ],
          cautions: [],
        },
      });
    }),
  ];
}
