/**
 * Synthetic timeline data for the mock API and the Timeline lab: deterministic (seeded) shots,
 * scenes, chapters, subtitles, audio events, face presence and two series (an emotion stream and
 * an engagement curve). Fictional, like the rest of the mock library.
 */
import { EMOTION_STACK_ORDER, type EmotionFamilyId } from '@/design/emotions';
import { mockSongs, songSegments } from './songs';
import type { Segment, SegmentKindName, SeriesCatalogItem } from '@/lib/api/timeline';
import type { Utterance } from '@/lib/api/transcript';

import { mockEmotionSeries, mockReading } from './emotion';
import { attachShotVisual, mockVisualSeries } from './visual';
import { mockReactions, mockSceneAudience } from './audience';
import { mockImpact, mockSceneStory } from './story';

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
  /** P07: the speech transcript (utterances with words, translation and speakers). */
  transcript: Utterance[];
}

/** Fictional Telugu lines with romanization and English, plus English and code-mixed lines. */
const LINES: [string, string | null, string, string][] = [
  ['te', 'ఎక్కడికి వెళ్తున్నావు?', 'ekkaḍiki veḷtunnāvu?', 'Where are you going?'],
  ['te', 'నాకు తెలీదు, కానీ వెళ్ళాలి.', 'nāku telīdu, kānī veḷḷāli.', "I don't know, but I have to go."],
  ['en', null, 'Trust me, this time it works.', 'Trust me, this time it works.'],
  ['te', 'ఇది okay కాదు అన్నా.', 'idi okay kādu annā.', 'This is not okay, brother.'],
  ['te', 'అమ్మ ఎదురు చూస్తోంది.', 'amma eduru cūstōndi.', 'Mother is waiting.'],
  ['en', null, 'We leave at dawn.', 'We leave at dawn.'],
  ['te', 'ఈ ఊరు మనది.', 'ī ūru manadi.', 'This village is ours.'],
]; // prettier-ignore
const LYRICS: [string, string, string][] = [
  ['ఓ చెలీ ఓ చెలీ', 'ō celī ō celī', 'Oh beloved, oh beloved'],
  ['నీ నవ్వే నా వెలుగు', 'nī navvē nā velugu', 'Your smile is my light'],
]; // prettier-ignore

function syntheticTranscript(
  subtitle: Segment[],
  songScenes: Segment[],
  r: () => number,
): Utterance[] {
  const out: Utterance[] = [];
  const words = (text: string, a: number, b: number): Utterance['words'] => {
    const ws = text.split(/\s+/).filter(Boolean);
    const step = (b - a) / Math.max(1, ws.length);
    return ws.map((w, k) => [a + k * step, a + (k + 1) * step, w, 0.7 + r() * 0.3]);
  };
  subtitle.forEach((c, k) => {
    const inSong = songScenes.some((sc) => sc.start_s <= c.start_s && sc.end_s > c.start_s);
    if (inSong) {
      const [orig, roman, en] = LYRICS[k % LYRICS.length] ?? ['', '', ''];
      out.push({
        id: out.length + 1, idx: out.length, start_s: c.start_s, end_s: c.end_s, kind: 'lyrics',
        speaker: null, person_id: null, character: null, language: 'te', text_original: orig,
        text_roman: roman, text_en: en, words: words(orig, c.start_s, c.end_s), confidence: 0.6,
        overlap: false, source: 'asr', translation: { source: 'whisper' }, code_mix: {}, flags: [],
        match: null,
      }); // prettier-ignore
      return;
    }
    const [lang, orig, roman, en] = LINES[k % LINES.length] ?? ['en', null, '', ''];
    const text = orig ?? roman;
    out.push({
      id: out.length + 1, idx: out.length, start_s: c.start_s, end_s: c.end_s, kind: 'dialogue',
      speaker: `S${1 + (k % 4 === 3 ? 2 : k % 3)}`, person_id: null, character: null,
      language: lang, text_original: text, text_roman: orig ? roman : null, text_en: en,
      words: words(text, c.start_s, c.end_s), confidence: 0.55 + r() * 0.4, overlap: k % 23 === 7,
      source: 'asr', translation: lang === 'en' ? { source: 'original' } : { source: 'whisper' },
      code_mix: {}, flags: [], match: null,
    }); // prettier-ignore
  });
  return out;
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
export const CHARACTERS = ['Hero', 'Heroine', 'Villain', 'Mentor', 'Friend', 'Mother'];
/** [category, display, group, icon] as in backend/amm/taxonomy/audio.yaml. */
const EVENTS = [
  ['explosion', 'Explosion', 'action', 'bomb'],
  ['applause', 'Applause', 'crowd', 'hand'],
  ['whistle', 'Whistle', 'crowd', 'megaphone'],
  ['gunshot', 'Gunshot', 'action', 'crosshair'],
  ['cheering', 'Cheering', 'crowd', 'party-popper'],
  ['laughter', 'Laughter', 'human', 'laugh'],
  ['temple_bells', 'Temple / church bells', 'music', 'bell'],
  ['rain', 'Rain', 'nature', 'cloud-rain'],
] as const;
const AUDIO_CLASS_IDS = ['speech', 'speech_over_music', 'singing', 'music', 'effects', 'silence'];
const AUDIO_CLASS_LABEL: Record<string, string> = {
  speech: 'Speech', speech_over_music: 'Speech over music', singing: 'Singing', music: 'Music',
  effects: 'Effects', silence: 'Silence',
}; // prettier-ignore
const MOODS = ['heroic', 'tense', 'sad', 'romantic', 'action', 'calm'];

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
  scene.forEach((sc, i) => Object.assign(sc.data, mockSceneStory(sc, i)));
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
    const [category, display, group, icon] = pick(EVENTS, r());
    const peak = 0.15 + r() * 0.5;
    audio_event.push(
      seg('audio_event', i, t, t + 0.5 + r() * 3, display, category, {
        category, group, icon, confidence: peak, source: r() < 0.5 ? 'mix' : 'both',
        rationale: `${display}: peak ${peak.toFixed(2)} (mock)`,
      }), // prettier-ignore
    );
  }
  audio_event.sort((a, b) => a.start_s - b.start_s);

  // audio classes: contiguous runs; songs inside "song" scenes
  const audio_class: Segment[] = [];
  for (let t = 0, i = 0; t < duration; i++) {
    const inSong = scene.some(
      (sc) =>
        (sc.data.scene_types as { type: string }[] | undefined)?.[0]?.type === 'song' &&
        sc.start_s <= t &&
        sc.end_s > t,
    );
    const id = inSong
      ? r() < 0.7
        ? 'singing'
        : 'music'
      : pick(AUDIO_CLASS_IDS.slice(0, 6), r() * 0.999);
    const len = id === 'silence' ? 1 + r() * 3 : 4 + r() * 25;
    const conf = 0.55 + r() * 0.4;
    audio_class.push(
      seg('audio_class', i, t, t + len, AUDIO_CLASS_LABEL[id] ?? id, id, {
        class: id, confidence: conf, scores: { [id]: conf }, rationale: `${AUDIO_CLASS_LABEL[id]} (mock)`,
      }), // prettier-ignore
    );
    t += len;
  }

  // BGM cues: 5 themes, theme 1-3 recurring; a drop in some cues
  const bgm_cue: Segment[] = [];
  const bgm_drop: Segment[] = [];
  const themeCount: Record<number, number> = {};
  const themeOf: number[] = [];
  for (let t = 30, i = 0; t < duration - 60; i++) {
    const theme = 1 + Math.floor(r() * 5);
    themeCount[theme] = (themeCount[theme] ?? 0) + 1;
    themeOf.push(theme);
    const len = 20 + r() * 120;
    const drops =
      r() < 0.35
        ? [{ t: Math.round((t + len * (0.2 + r() * 0.6)) * 10) / 10, low: 0.1, rise: 0.55 }]
        : [];
    const mood = pick(MOODS, r());
    bgm_cue.push(
      seg('bgm_cue', i, t, t + len, `Theme ${theme}`, String(theme), {
        theme_id: theme, recurring: theme <= 3, theme_size: 0, energy: 0.3 + r() * 0.6,
        mood: { [mood]: 0.6, calm: 0.2 }, top_mood: mood, drops, rationale: `Theme ${theme} (mock)`,
      }), // prettier-ignore
    );
    drops.forEach((d, k) =>
      bgm_drop.push(
        seg('bgm_drop', i * 10 + k, d.t, d.t, 'BGM drop', String(theme), { ...d, theme_id: theme }),
      ),
    );
    t += len + 10 + r() * 200;
  }
  bgm_cue.forEach((c, k) => {
    const th = themeOf[k] ?? 1;
    c.data.theme_size = themeCount[th] ?? 1;
    c.data.recurring = (themeCount[th] ?? 1) > 1 && th <= 3;
  });
  const face_track: Segment[] = [];
  let ft = 0;
  for (const s of shot) {
    CHARACTERS.forEach((c, k) => {
      if (r() < (c === 'Hero' ? 0.55 : 0.18))
        face_track.push(
          seg('face_track', ft, s.start_s, s.end_s, c, `character:${k + 1}`, {
            track_id: ft++, character_id: k + 1, cluster_id: k, quality: 0.8,
          }),
        ); // prettier-ignore
    });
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
  for (let i = 0; i < n; i++) engagement[i] = Math.max(0, Math.min(100, engagement[i] ?? 0));
  scene.forEach((sc, i) => Object.assign(sc.data, mockSceneAudience(sc, i, engagement)));
  const reaction = mockReactions(scene, engagement);

  // 10 Hz audio series: short-term loudness (LUFS) and music energy (0-1)
  const n10 = Math.floor(duration * 10);
  const t10 = new Float64Array(n10);
  const lufs = new Float64Array(n10);
  const energy = new Float64Array(n10);
  for (let i = 0; i < n10; i++) {
    const x = i / 10;
    t10[i] = x;
    energy[i] = Math.max(0, Math.min(1, 0.45 + 0.3 * Math.sin(x / 61) + 0.2 * Math.sin(x / 7.3)));
    lufs[i] = -24 + 8 * Math.sin(x / 43) + 4 * Math.sin(x / 3.1);
  }

  // P11 expressed emotion (0.5 s), led by each scene's dominant emotion
  const emo = mockEmotionSeries(scene, duration);
  // P12 visual: a brief per shot and the visual series
  attachShotVisual(shot, scene);
  const vis = mockVisualSeries(shot, scene, duration);
  const expressed = emo.fams.filter((f) => f !== 'boredom');
  for (const sc of scene) sc.data.expressed_emotion = mockReading(scene, sc.start_s, sc.end_s);

  const series = {
    'emotion.audience': { t, columns, dt: 1 },
    'emotion.expressed': {
      t: emo.t,
      columns: Object.fromEntries(
        expressed.map((f) => [f, emo.families[f] ?? new Float64Array(emo.n)]),
      ),
      dt: 0.5,
    },
    'emotion.affect': { t: emo.t, columns: emo.affect, dt: 0.5 },
    'engagement.predicted': { t, columns: { value: engagement }, dt: 1 },
    'audience.engagement': { t, columns: { engagement }, dt: 1 },
    'audio.loudness': { t: t10, columns: { short_term: lufs }, dt: 0.1 },
    'audio.music_energy': { t: t10, columns: { value: energy }, dt: 0.1 },
    ...vis.series,
  };
  const catalog: SeriesCatalogItem[] = [
    { key: 'emotion.audience', resolution_hz: 1, columns: fams, stage_version: 'mock', summary: { n, columns: fams } },
    { key: 'emotion.expressed', resolution_hz: 2, columns: expressed, stage_version: 'mock',
      summary: { n: emo.n, columns: expressed, mapping_version: '1.0.0' } },
    { key: 'emotion.affect', resolution_hz: 2, columns: ['valence', 'arousal', 'intensity'], stage_version: 'mock',
      summary: { n: emo.n, columns: ['valence', 'arousal', 'intensity'],
        stats: { valence: { min: -1, max: 1 }, arousal: { min: 0, max: 1 }, intensity: { min: 0, max: 100 } } } },
    { key: 'engagement.predicted', resolution_hz: 1, columns: ['value'], stage_version: 'mock',
      summary: { n, columns: ['value'], stats: { value: { min: 0, max: 100 } } } },
    { key: 'audience.engagement', resolution_hz: 1, columns: ['engagement'], stage_version: 'mock',
      summary: { n, columns: ['engagement'], stats: { engagement: { min: 0, max: 100 } } } },
    { key: 'audio.loudness', resolution_hz: 10, columns: ['short_term'], stage_version: 'mock',
      summary: { n: n10, label: 'Loudness', unit: 'LUFS', integrated_lufs: -23.4 } },
    { key: 'audio.music_energy', resolution_hz: 10, columns: ['value'], stage_version: 'mock',
      summary: { n: n10, label: 'Music energy', unit: '0-1' } },
    ...vis.catalog,
  ]; // prettier-ignore

  const songScenes = scene.filter(
    (sc) => (sc.data.scene_types as { type: string }[] | undefined)?.[0]?.type === 'song',
  );
  const transcript = syntheticTranscript(subtitle, songScenes, r).map((u) =>
    u.kind === 'dialogue'
      ? { ...u, emotion: mockReading(scene, u.start_s, u.end_s), impact: mockImpact(u.idx) }
      : u,
  );
  const utterance = transcript.map((u) =>
    seg('utterance', u.id, u.start_s, u.end_s, u.text_en ?? u.text_original, u.speaker, {
      idx: u.idx, kind: u.kind, speaker_cluster: u.speaker, language: u.language,
      text_original: u.text_original, text_roman: u.text_roman, text_en: u.text_en,
      confidence: u.confidence, overlap: u.overlap, source: u.source,
      impact: u.kind === 'dialogue' ? mockImpact(u.idx) : null,
    }),
  ); // prettier-ignore

  const out: SyntheticTimeline = {
    duration,
    segments: {
      shot,
      scene,
      chapter,
      subtitle,
      audio_class,
      audio_event,
      face_track,
      song: songSegments(mockSongs(songScenes, transcript)),
      utterance,
      bgm_cue,
      bgm_drop,
      reaction,
      region: [
        seg('region', 0, 0, Math.min(90, duration * 0.03), 'Opening credits', 'opening_credits', { kind: 'opening_credits', confidence: 0.8 }),
        seg('region', 1, duration - Math.min(300, duration * 0.05), duration, 'End credits', 'end_credits', { kind: 'end_credits', confidence: 0.9 }),
      ], // prettier-ignore
    },
    series,
    catalog,
    transcript,
  };
  cache.set(key, out);
  return out;
}
