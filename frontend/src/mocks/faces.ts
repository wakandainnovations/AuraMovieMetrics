import { http, HttpResponse } from 'msw';

import { mockFaceEmotion } from './emotion';

import type {
  Character,
  CharactersResponse,
  FaceBoxes,
  FaceCluster,
  FaceEdit,
  FaceEditBody,
} from '@/lib/api/faces';
import type { SpeakerEdit, SpeakerEditBody } from '@/lib/api/speakers';
import type { Segment } from '@/lib/api/timeline';
import type { Utterance } from '@/lib/api/transcript';

import { CHARACTERS, type SyntheticTimeline } from './timeline';

/* Mock faces (P09): characters and face clusters from the synthetic face-track segments, face
   boxes that drift across the frame at 4 samples/s, and cluster corrections that update the
   labels (the real server re-derives identities; this keeps just enough state for the UI). */

const FPS = 4;
const ROLES: (Character['lead_role'] | null)[] = ['hero', 'heroine', 'lead'];
const ACTORS = [
  'Arjun Rao',
  'Meera Nair',
  'Vikram Das',
  'Suresh Iyer',
  'Kiran Bose',
  'Lakshmi Devi',
];

interface FaceState {
  characters: Character[];
  clusters: FaceCluster[];
  edits: FaceEdit[];
  tracks: Segment[];
  /** P10 mock: voice cluster → character id (S1 → #1, S2 → #2; S3 unresolved), edits. */
  voices: Map<string, number | string | null>;
  lineVoices: Map<number, number | string | null>;
  speakerEdits: SpeakerEdit[];
  transcript: Utterance[];
  scenes: Segment[];
}

/* Mock speakers (P10): S1 is the #1 character, S2 the #2, S3 an unresolved voice. A face is
   "speaking" while a line of its character is on. Edits rename a cluster or a line. */

function thumb(k: number): string {
  const hue = (k * 67) % 360;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="hsl(${hue} 30% 22%)"/><circle cx="32" cy="26" r="12" fill="hsl(${hue} 45% 62%)"/><rect x="14" y="42" width="36" height="22" rx="11" fill="hsl(${hue} 45% 62%)"/></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

export function mockFaces(tl: SyntheticTimeline): FaceState {
  const tracks = tl.segments.face_track;
  const screen = new Map<number, { s: number; first: number; n: number; ids: Segment[] }>();
  for (const s of tracks) {
    const id = s.data.character_id as number;
    const e = screen.get(id) ?? { s: 0, first: s.start_s, n: 0, ids: [] };
    e.s += s.end_s - s.start_s;
    e.first = Math.min(e.first, s.start_s);
    e.n++;
    e.ids.push(s);
    screen.set(id, e);
  }
  const ranked = [...screen.entries()].sort((a, b) => b[1].s - a[1].s);
  const characters: Character[] = ranked.map(([id, e], i) => {
    const name = CHARACTERS[id - 1] ?? `Character ${id}`;
    const actor = ACTORS[id - 1] ?? 'Unknown';
    return {
      id, label: `${name} (${actor})`, name,
      person: { id: 100 + id, name: actor, tmdb_id: null, photo_url: thumb(id), gender: null },
      thumb_url: thumb(id), screen_time_s: e.s, screen_share: e.s / tl.duration, shot_time_s: e.s * 1.3,
      first_appearance_s: e.first, scenes: [], dialogue_s: e.s * 0.3, lead_rank: i + 1,
      is_lead: i < 3, lead_role: i < 3 ? (ROLES[i] ?? 'lead') : null, billing_order: id - 1,
      confidence: 0.82, source: 'auto', clusters: [id - 1], score: 1 / (i + 1),
      score_parts: { screen: 1, billing: 1, dialogue: 1 }, speakers: [], key: `person:${100 + id}`,
      rationale: `rank ${i + 1}: ${Math.round(e.s)} s on screen`,
    };
  }); // prettier-ignore
  const clusters: FaceCluster[] = ranked.map(([id, e], i) => {
    const c = characters[i] as Character; // same order as ranked
    return {
      id: id - 1, label: c.label, person: c.person, character: c.name, source: 'auto',
      name_source: 'credits', confidence: 0.82, score: 0.61,
      rationale: `Best match ${c.person?.name} (0.61), next 0.22`,
      candidates: [{ person_id: 100 + id, name: c.person?.name ?? null, score: 0.61, photo_url: null }],
      mentions: {}, screen_s: e.s, first_s: e.first, n_tracks: e.n, discarded: false, extra: false,
      samples: e.ids.slice(0, 8).map((s) => ({
        track_id: s.data.track_id as number, t: s.start_s, start_s: s.start_s, end_s: s.end_s,
        quality: 0.8, thumb_url: thumb(id),
      })),
    };
  }); // prettier-ignore
  const voices = new Map<string, number | string | null>([
    ['S1', characters[0]?.id ?? null], ['S2', characters[1]?.id ?? null], ['S3', null],
  ]); // prettier-ignore
  const st: FaceState = { characters, clusters, edits: [], tracks, voices, lineVoices: new Map(),
                          speakerEdits: [], transcript: tl.transcript, scenes: tl.segments.scene }; // prettier-ignore
  dialogueStats(st);
  return st;
}

function who(st: FaceState, u: Utterance): number | string | null {
  if (u.kind !== 'dialogue') return null;
  if (st.lineVoices.has(u.id)) return st.lineVoices.get(u.id) ?? null;
  return u.speaker ? (st.voices.get(u.speaker) ?? null) : null;
}

/** The transcript with P10's speaker fields filled from the mock assignment. */
export function namedTranscript(st: FaceState, items: Utterance[]): Utterance[] {
  return items.map((u) => {
    const w = who(st, u);
    const c = typeof w === 'number' ? st.characters.find((x) => x.id === w) : undefined;
    const manual = st.lineVoices.has(u.id) || st.speakerEdits.some((e) => e.summary?.includes(`${u.speaker} `));
    if (u.kind !== 'dialogue') return u;
    return {
      ...u,
      character: c ? c.name : typeof w === 'string' ? w : null,
      person_id: c?.person?.id ?? null,
      speaker_key: c ? (c.key ?? null) : typeof w === 'string' ? `name:${w.toLowerCase()}` : null,
      character_id: c?.id ?? null,
      speaker_label: c ? c.label : typeof w === 'string' ? w : null,
      speaker_confidence: w == null ? null : manual ? 1 : 0.86,
      speaker_source: w == null ? 'none' : manual ? 'manual' : 'visual',
      speaker_rationale: w == null ? 'No face is clearly seen speaking its lines'
        : `${c?.name ?? w} is seen speaking during 72% of ${u.speaker}'s talk`,
    };
  }); // prettier-ignore
}

function dialogueStats(st: FaceState): void {
  for (const c of st.characters) {
    const mine = namedTranscript(st, st.transcript).filter((u) => u.character_id === c.id);
    const secs = mine.reduce((a, u) => a + u.end_s - u.start_s, 0);
    const words = mine.reduce((a, u) => a + u.words.length, 0);
    c.dialogue_s = secs;
    c.dialogue = mine.length
      ? { lines: mine.length, words, wpm: secs ? (words / secs) * 60 : 0, longest_monologue: null }
      : {}; // prettier-ignore
  }
}

export function speakingPeople(st: FaceState) {
  return st.characters
    .filter((c) => c.dialogue?.lines)
    .map((c) => ({
      key: c.key ?? `person:${c.id}`, label: c.label, character_id: c.id, name: c.name,
      actor: c.person?.name ?? null, thumb_url: c.thumb_url, photo_url: c.person?.photo_url ?? null,
      rank: c.lead_rank, is_lead: c.is_lead, dialogue_s: c.dialogue_s ?? 0,
      lines: c.dialogue?.lines ?? 0, words: c.dialogue?.words ?? 0, wpm: c.dialogue?.wpm ?? 0,
      longest_monologue: null, clusters: [],
    })); // prettier-ignore
}

/** A box per track sample: one face per character, placed by its lane and drifting slowly. */
export function mockBoxes(st: FaceState, from: number, to: number): FaceBoxes {
  const speaking: (number | null)[] = [];
  const emotion: FaceBoxes['emotion'] = [];
  const out: FaceBoxes = {
    from,
    to,
    fps: FPS,
    t: [],
    track: [],
    box: [],
    speaking,
    emotion,
    tracks: {},
  };
  const lines = namedTranscript(st, st.transcript).filter(
    (u) => u.kind === 'dialogue' && u.end_s > from && u.start_s < to,
  );
  for (const s of st.tracks) {
    if (s.end_s <= from || s.start_s >= to) continue;
    const id = s.data.track_id as number;
    const cid = s.data.character_id as number;
    out.tracks[String(id)] = {
      character_id: cid, cluster_id: cid - 1, start_s: s.start_s, end_s: s.end_s,
    }; // prettier-ignore
    const t0 = Math.ceil(Math.max(from, s.start_s) * FPS) / FPS;
    for (let t = t0; t < Math.min(to, s.end_s); t += 1 / FPS) {
      const x = 0.08 + ((cid - 1) % 4) * 0.22 + 0.03 * Math.sin(t);
      const y = 0.2 + 0.04 * Math.cos(t * 0.7);
      out.t.push(Math.round(t * 1000) / 1000);
      out.track.push(id);
      out.box.push([x, y, x + 0.12, y + 0.22]);
      const line = lines.find((u) => u.start_s <= t && u.end_s > t);
      speaking.push(line ? (line.character_id === cid ? 0.92 : 0.08) : null);
      emotion.push(mockFaceEmotion(st.scenes, t, id));
    }
  }
  return out;
}

function apply(st: FaceState, b: FaceEditBody): string {
  const c = st.clusters.find((x) => x.id === b.cluster);
  const ch = c && st.characters.find((x) => x.clusters.includes(c.id));
  switch (b.op) {
    case 'rename':
      if (c) c.character = b.name || null;
      if (c) c.label = `${b.name} (${c.person?.name ?? 'Unknown'})`;
      if (ch) ch.name = b.name || null;
      return `Renamed to ${b.name}`;
    case 'discard':
      if (c) c.discarded = true;
      if (ch) st.characters = st.characters.filter((x) => x !== ch);
      return `${c?.label ?? 'Cluster'}: not a person`;
    case 'merge':
      st.clusters = st.clusters.filter((x) => !b.clusters?.includes(x.id));
      return `Merged ${b.clusters?.length ?? 0} into ${c?.label ?? b.cluster}`;
    case 'assign':
      if (c) c.source = 'manual';
      return b.person_id == null && !b.person_name ? 'Not in the cast' : 'Assigned a person';
    case 'split':
      return `Split ${b.tracks?.length ?? 0} shots`;
  }
}

const store = new Map<number, FaceState>();

/** The mock face + speaker state of a movie (shared by the faces, transcript, speakers mocks). */
export function faceStateFor(
  id: number,
  timelineFor: (id: number) => SyntheticTimeline | null,
): FaceState | null {
  let st = store.get(id);
  if (!st) {
    const tl = timelineFor(id);
    if (!tl) return null;
    store.set(id, (st = mockFaces(tl)));
  }
  return st;
}

export function resetFaceMocks(): void {
  store.clear();
}

function applySpeaker(
  st: FaceState,
  b: SpeakerEditBody,
): { summary: string; lines: number } | null {
  const u = st.transcript.find((x) => x.id === b.utterance_id);
  if (!u) return null;
  const target: number | string | null =
    b.character_id ?? (b.name ? b.name : b.unresolved ? null : (b.person_id ?? null));
  const label = typeof target === 'number'
    ? (st.characters.find((c) => c.id === target)?.name ?? `#${target}`)
    : (target ?? 'nobody (unresolved)'); // prettier-ignore
  if (b.scope === 'cluster' && u.speaker) {
    st.voices.set(u.speaker, target);
    for (const x of st.transcript) if (x.speaker === u.speaker) st.lineVoices.delete(x.id);
    dialogueStats(st);
    const n = st.transcript.filter((x) => x.speaker === u.speaker).length;
    return { summary: `all lines of ${u.speaker} → ${label}`, lines: n };
  }
  st.lineVoices.set(u.id, target);
  dialogueStats(st);
  return { summary: `this line → ${label}`, lines: 1 };
}

export function faceHandlers(timelineFor: (id: number) => SyntheticTimeline | null) {
  const get = (id: number) => faceStateFor(id, timelineFor);
  const notReady = () => HttpResponse.json({ detail: 'faces not analysed yet' }, { status: 409 });
  return [
    http.get('/api/movies/:id/characters', ({ params }) => {
      const st = get(Number(params.id));
      const body: CharactersResponse = {
        movie_id: Number(params.id), ready: !!st, characters: st?.characters ?? [],
        scenes: [], speaker_map: {},
      }; // prettier-ignore
      return HttpResponse.json(body);
    }),
    http.get('/api/movies/:id/faces/boxes', ({ params, request }) => {
      const st = get(Number(params.id));
      if (!st) return notReady();
      const u = new URL(request.url);
      const from = Number(u.searchParams.get('from') ?? 0);
      const to = Number(u.searchParams.get('to') ?? from + 60);
      return HttpResponse.json(mockBoxes(st, from, to));
    }),
    http.get('/api/movies/:id/faces/clusters/:cid', ({ params }) => {
      const st = get(Number(params.id));
      const c = st?.clusters.find((x) => x.id === Number(params.cid));
      if (!st || !c) return HttpResponse.json({ detail: 'cluster not found' }, { status: 404 });
      return HttpResponse.json({
        ...c,
        tracks: c.samples.map((s) => ({ ...s, n: 8, quality: 0.8 })),
      });
    }),
    http.get('/api/movies/:id/faces/clusters', ({ params }) => {
      const st = get(Number(params.id));
      if (!st) return notReady();
      const live = st.clusters.filter((c) => !c.discarded);
      return HttpResponse.json({
        movie_id: Number(params.id), clusters: live,
        counts: { clusters: live.length, shown: live.length, extras: 0,
          matched: live.filter((c) => c.person).length, edits: st.edits.length, stale_edits: 0 },
      }); // prettier-ignore
    }),
    http.get('/api/movies/:id/faces/edits', ({ params }) =>
      HttpResponse.json({ edits: get(Number(params.id))?.edits ?? [] }),
    ),
    http.post('/api/movies/:id/faces/edits', async ({ params, request }) => {
      const st = get(Number(params.id));
      if (!st) return notReady();
      const b = (await request.json()) as FaceEditBody;
      const e: FaceEdit = {
        id: st.edits.length + 1, op: b.op, cluster: b.cluster ?? null, summary: apply(st, b),
        note: b.note ?? null, created_at: new Date().toISOString(), applied: true, reason: null,
      }; // prettier-ignore
      st.edits.push(e);
      return HttpResponse.json({ edit: e, cluster: b.cluster ?? null }, { status: 201 });
    }),
    http.get('/api/movies/:id/speakers', ({ params }) => {
      const st = get(Number(params.id));
      if (!st)
        return HttpResponse.json({
          movie_id: Number(params.id),
          ready: false,
          clusters: [],
          people: [],
          edits: [],
        });
      const clusters = [...st.voices.entries()].map(([sid, w]) => {
        const c = typeof w === 'number' ? st.characters.find((x) => x.id === w) : undefined;
        const mine = st.transcript.filter((u) => u.speaker === sid);
        return {
          id: sid, talk_s: mine.reduce((a, u) => a + u.end_s - u.start_s, 0), lines: mine.length,
          assigned: c ? { key: c.key ?? '', label: c.label, character_id: c.id } : w ? { key: `name:${w}`, label: String(w) } : null,
          source: w == null ? 'none' : 'visual', confidence: w == null ? null : 0.86,
          rationale: w == null ? 'Voice-over / off screen' : `${c?.name ?? w} is seen speaking`,
          candidates: [], voice: {}, coverage: 0.7, offscreen: w == null, unresolved: w == null,
        };
      }); // prettier-ignore
      return HttpResponse.json({
        movie_id: Number(params.id), ready: true, method: 'light_asd', voice_backend: 'wespeaker',
        resolved_share: 0.8, talk_by_source: {}, lines_overridden: 0, clusters,
        people: speakingPeople(st), edits: st.speakerEdits,
      }); // prettier-ignore
    }),
    http.post('/api/movies/:id/speakers/edits', async ({ params, request }) => {
      const st = get(Number(params.id));
      if (!st) return notReady();
      const b = (await request.json()) as SpeakerEditBody;
      const r = applySpeaker(st, b);
      if (!r) return HttpResponse.json({ detail: 'utterance not found' }, { status: 404 });
      const e: SpeakerEdit = {
        id: st.speakerEdits.length + 1, utterance_id: b.utterance_id, at_s: null, scope: b.scope,
        summary: r.summary, note: null, created_at: new Date().toISOString(), applied: true,
        lines: r.lines, reason: null,
      }; // prettier-ignore
      st.speakerEdits.push(e);
      return HttpResponse.json({ edit: e }, { status: 201 });
    }),
    http.delete('/api/movies/:id/speakers/edits/:eid', ({ params }) => {
      const st = get(Number(params.id));
      if (st) st.speakerEdits = st.speakerEdits.filter((e) => e.id !== Number(params.eid));
      return HttpResponse.json({ deleted: Number(params.eid) });
    }),
    http.delete('/api/movies/:id/faces/edits/:eid', ({ params }) => {
      const st = get(Number(params.id));
      if (st) st.edits = st.edits.filter((e) => e.id !== Number(params.eid));
      return HttpResponse.json({ ok: true });
    }),
  ];
}
