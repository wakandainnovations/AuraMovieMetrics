import type { LyricLine, SongBrief, SongDetail, SongSection } from '@/lib/api/songs';
import type { Segment } from '@/lib/api/timeline';
import type { Utterance } from '@/lib/api/transcript';

/* Mock P15 songs, deterministic from the synthetic timeline: one song per "song" scene, its
 * lyric lines from the synthetic transcript, a verse / chorus structure, scores that differ
 * from song to song, and the song segments (`data.overall`, `data.structure`…). */

const TITLES = ['Nee Navve', 'Velugu Paata', 'Raatri Raaga', 'Pandaga'];
const TYPES = ['duet', 'celebration', 'sad', 'item'];
const r1 = (v: number) => Math.round(v * 10) / 10;

function structure(a: number, b: number): SongSection[] {
  const len = b - a;
  const plan: SongSection['label'][] = ['intro', 'verse', 'chorus', 'verse', 'chorus', 'bridge', 'chorus', 'outro'];
  const w = [0.06, 0.16, 0.14, 0.16, 0.14, 0.1, 0.16, 0.08];
  let t = a;
  return plan.map((label, i) => {
    const s = t;
    t = i === plan.length - 1 ? b : t + (w[i] ?? 0.1) * len;
    return { label, cluster: label === 'chorus' ? 'C' : label === 'verse' ? 'V' : String.fromCharCode(65 + i), start_s: r1(s), end_s: r1(t) };
  });
} // prettier-ignore

/** One song per song scene; `k` varies the numbers so the cards differ. */
export function mockSongs(scenes: Segment[], transcript: Utterance[]): SongDetail[] {
  return scenes.map((sc, k) => {
    const a = sc.start_s;
    const b = sc.end_s;
    const secs = structure(a, b);
    const choruses = secs.filter((s) => s.label === 'chorus').map((s) => s.start_s);
    const strong = k % 2 === 0;
    const sub = strong
      ? { audio: 82, lyrics: 74, video: 68, placement: 71 }
      : { audio: 48, lyrics: 39, video: 55, placement: 33 };
    const overall = r1(
      0.35 * sub.audio + 0.2 * sub.lyrics + 0.25 * sub.video + 0.2 * sub.placement,
    );
    const lines: LyricLine[] = transcript
      .filter((u) => u.kind === 'lyrics' && u.start_s >= a && u.start_s < b)
      .map((u, i) => ({
        n: i + 1,
        start_s: u.start_s,
        end_s: u.end_s,
        text: u.text_original ?? '',
        roman: u.text_roman,
        en: u.text_en,
        words: u.words.map(([s, e, w]) => [s, e, w] as [number, number, string]),
      }));
    const title = TITLES[k % TITLES.length] ?? null;
    const point = (subscore: SongBrief['what_to_fix'][number]['subscore'], criterion: string, label: string, score: number, text: string) =>
      ({ subscore, criterion, label, score, weight: 1, text }); // prettier-ignore
    const brief: SongBrief = {
      id: k + 1, idx: k, start_s: a, end_s: b, title,
      singers: strong ? ['Mock Singer A', 'Mock Singer B'] : ['Mock Singer C'],
      lyricist: 'Mock Lyricist', composer: 'Mock Composer',
      song_type: TYPES[k % TYPES.length] ?? 'other',
      presentation: strong ? 'performance' : 'background',
      kind: b - a >= 60 ? 'song' : 'bit', confidence: 0.8,
      sources: { title: 'llm', composer: 'credits', presentation: 'llm' },
      scores: { overall, ...sub, virality: strong ? 72 : 31 },
      rationale: `overall ${Math.round(overall)}; strongest audio ${sub.audio}`,
      why_it_works: strong
        ? [point('audio', 'hook', 'Hook strength', 92, 'Hook strength: A hook heard four times sticks.'),
           point('lyrics', 'chantability', 'Chant-ability', 85, 'Chant-ability: A phrase a crowd can shout spreads.')]
        : [],
      what_to_fix: strong
        ? []
        : [point('placement', 'speed_breaker', 'Speed-breaker risk', 18, 'Engagement falls during the song: shorten it or move it.'),
           point('audio', 'time_to_hook', 'Seconds to the hook', 25, 'The hook arrives late; bring it forward.')],
      radar: [
        { axis: 'energy', label: 'Energy', value: strong ? 0.82 : 0.35 },
        { axis: 'danceability', label: 'Danceability', value: strong ? 0.9 : 0.3 },
        { axis: 'valence', label: 'Positivity', value: strong ? 0.7 : 0.25 },
        { axis: 'tempo', label: 'Tempo', value: strong ? 0.6 : 0.2, raw: strong ? 132 : 84 },
        { axis: 'hook', label: 'Hook', value: strong ? 0.85 : 0.2 },
        { axis: 'memorability', label: 'Memorability', value: strong ? 0.7 : 0.4 },
        { axis: 'clarity', label: 'Vocal clarity', value: null },
      ],
      music: {
        backend: 'mock', tempo_bpm: strong ? 132 : 84, key: strong ? 'E' : 'D', mode: 'minor',
        genres: [['Folk, World, & Country---Indian', 0.4]], instruments: [['drums', 0.5], ['synthesizer', 0.4]],
        vocal: { gender: strong ? { male: 0.7, female: 0.3 } : { female: 0.8, male: 0.2 } },
      },
      structure: secs,
      hook: { source: 'audio', strength: strong ? 0.85 : 0.2, repetitions: choruses.length,
        time_to_hook_s: r1((choruses[0] ?? a) - a), start_s: choruses[0] ?? a, occurrences_s: choruses },
      theme: strong ? 'A celebration of first love under festival lights.' : 'A quiet lament for a lost home.',
      lyrics_language: 'te', lyric_lines: lines.length, video: {},
      placement: { engagement_before: strong ? 60 : 72, engagement_during: strong ? 74 : 41,
        speed_breaker_risk: strong ? 0.05 : 0.68,
        rationale: strong ? 'engagement 60 before → 74 during; speed-breaker risk 0.05' : 'engagement 72 before → 41 during; speed-breaker risk 0.68' },
    }; // prettier-ignore
    return {
      ...brief,
      lines,
      audio_features: {},
      video_features: {},
      lyrics: { language: 'te' },
      score_detail: {
        audio: { value: sub.audio, coverage: 1, rationale: `Audio ${sub.audio} (mock)`, criteria: [
          { id: 'hook', label: 'Hook strength', value: strong ? 0.85 : 0.2, score: strong ? 92 : 20, weight: 2, target: [0.3, 0.8], mode: 'up', why: 'A hook that comes back sticks.', signal: 'hook strength' },
        ] },
        overall: { value: overall, rationale: brief.rationale ?? '', weights: { audio: 0.35, lyrics: 0.2, video: 0.25, placement: 0.2 } },
        virality: { value: brief.scores.virality, rationale: 'heuristic weights (mock)' },
      },
      detection: {},
    }; // prettier-ignore
  });
}

/** `song` segments for the timeline (what the backend's segment mapper puts in `data`). */
export function songSegments(songs: SongDetail[]): Segment[] {
  return songs.map((s) => ({
    id: `song:${s.id}`,
    kind: 'song',
    start_s: s.start_s,
    end_s: s.end_s,
    label: s.title ?? `Song ${s.idx + 1}`,
    group: s.presentation,
    data: {
      idx: s.idx, singers: s.singers, song_type: s.song_type, composer: s.composer, kind: s.kind,
      overall: s.scores.overall, hook: s.hook?.occurrences_s ?? null,
      structure: s.structure.map(({ label, start_s, end_s }) => ({ label, start_s, end_s })),
    },
  })); // prettier-ignore
}
