import { describe, expect, it } from 'vitest';

import { THEME_COLORS, THEME_MUTED } from '@/design/audio';
import { speakerColor, speakerNumber } from '@/design/speakers';
import { subtitlePrefs, subtitleValue } from '@/features/player/controls';
import { speakerLanes } from '@/features/timeline/tracks/speech';
import { fetchFullTranscript, fetchTranscript, utteranceText, type Utterance } from '@/lib/api';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';

import { foldText, searchTranscript, wordAt } from './panels/transcript-panel';

const utt = (p: Partial<Utterance>): Utterance => ({
  id: 1, idx: 0, start_s: 0, end_s: 1, kind: 'dialogue', speaker: 'S1', person_id: null,
  character: null, language: 'te', text_original: '', text_roman: null, text_en: null, words: [],
  confidence: 0.9, overlap: false, source: 'asr', translation: {}, code_mix: {}, flags: [],
  match: null, ...p,
}); // prettier-ignore

describe('P07 transcript helpers', () => {
  it('folds Latin diacritics for search but keeps Indic text intact', () => {
    expect(foldText('Vaṇakkam ĒMIṬI')).toBe('vanakkam emiti');
    expect(foldText('ఏమిటి')).toBe('ఏమిటి'.normalize('NFKD'));
  });

  it('searches the original, romanized and English text', () => {
    const items = [
      utt({ id: 1, text_original: 'ఎక్కడికి?', text_roman: 'ekkaḍiki?', text_en: 'Where to?' }),
      utt({ id: 2, text_original: 'We leave at dawn.', language: 'en' }),
    ];
    expect(searchTranscript(items, 'ekkadiki').map((u) => u.id)).toEqual([1]);
    expect(searchTranscript(items, 'WHERE').map((u) => u.id)).toEqual([1]);
    expect(searchTranscript(items, 'ఎక్కడ').map((u) => u.id)).toEqual([1]);
    expect(searchTranscript(items, 'dawn').map((u) => u.id)).toEqual([2]);
    expect(searchTranscript(items, '  ')).toBe(items);
  });

  it('finds the word being spoken (karaoke)', () => {
    const words: Utterance['words'] = [[1, 1.4, 'a', 0.9], [1.4, 2, 'b', 0.9], [2.5, 3, 'c', 0.9]]; // prettier-ignore
    expect(wordAt(words, 0.5)).toBe(-1);
    expect(wordAt(words, 1)).toBe(0);
    expect(wordAt(words, 2.2)).toBe(1); // in the gap the last word stays lit
    expect(wordAt(words, 9)).toBe(2);
    expect(wordAt([], 1)).toBe(-1);
  });

  it('shows English with the original as fallback', () => {
    expect(utteranceText(utt({ text_original: 'అమ్మ', text_en: 'Mother' }), 'en')).toBe('Mother');
    expect(utteranceText(utt({ text_original: 'అమ్మ', text_en: null }), 'en')).toBe('అమ్మ');
    expect(utteranceText(utt({ text_original: 'అమ్మ', text_en: 'Mother' }), 'original')).toBe('అమ్మ');
  });

  it('maps the subtitle menu to prefs and back', () => {
    for (const v of ['off', 'en', 'original', 'track:default', 'track:2']) {
      const p = { subtitles: true, subtitleSource: 'en', subtitleTrack: null, ...subtitlePrefs(v) };
      expect(subtitleValue(p)).toBe(v);
    }
    expect(subtitlePrefs('track:2')).toEqual({
      subtitles: true,
      subtitleSource: 'embedded',
      subtitleTrack: 2,
    });
  });

  it('colors speakers by number from the CVD-checked cycle, with labels as the key', () => {
    expect(speakerNumber('S3')).toBe(3);
    expect(speakerNumber('Hero')).toBeNull();
    expect(speakerColor('S1', 'dark')).toBe(THEME_COLORS.dark[0]);
    expect(speakerColor('S9', 'light')).toBe(THEME_COLORS.light[0]);
    expect(speakerColor(null, 'dark')).toBe(THEME_MUTED.dark);
    // P10: named people first (by lead rank, then name), the unnamed voices after
    expect(speakerLanes(['S10', 'S2', 'Hero', 'S1', 'S2', 'Amma'])).toEqual([
      'Amma', 'Hero', 'S1', 'S2', 'S10',
    ]); // prettier-ignore
    expect(speakerLanes(['S1', 'Amma', 'Hero'], new Map([['Hero', 1], ['Amma', 4]]))).toEqual([
      'Hero', 'Amma', 'S1',
    ]); // prettier-ignore
  });
});

describe('P07 transcript API (mock)', () => {
  it('pages by cursor and collects the whole film', async () => {
    const first = await fetchTranscript(DEMO_MOVIE_ID, { limit: 5 });
    expect(first.items).toHaveLength(5);
    expect(first.next_cursor).toBe(5);
    const full = await fetchFullTranscript(DEMO_MOVIE_ID);
    expect(full.items.length).toBeGreaterThan(5);
    expect(full.next_cursor).toBeNull();
    expect(full.items.map((u) => u.idx)).toEqual(full.items.map((_, k) => k));
    expect(full.items.some((u) => u.kind === 'lyrics')).toBe(true);
    const win = await fetchTranscript(DEMO_MOVIE_ID, { from: 100, to: 200 });
    expect(win.items.every((u) => u.end_s > 100 && u.start_s < 200)).toBe(true);
  });
});
