import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { THEME_COLORS } from '@/design/audio';
import { speakingPulse } from '@/features/faces/face-overlay';
import { FaceBoxStore } from '@/features/faces/face-store';
import { lineAt, withSpeaking } from '@/features/faces/onscreen-panel';
import { laneColor } from '@/features/timeline/tracks/speech';
import {
  fetchFullTranscript,
  getJson,
  type Character,
  type Segment,
  type SpeakersResponse,
  type Utterance,
} from '@/lib/api';
import { DEMO_MOVIE_ID } from '@/mocks/timeline';
import { renderUi } from '@/test/render';

import { SpeakerChip, speakerTitle } from './panels/speaker-reassign';
import { lineSpeakerKey, runStarts } from './panels/transcript-panel';

const utt = (p: Partial<Utterance>): Utterance => ({
  id: 1, idx: 0, start_s: 0, end_s: 1, kind: 'dialogue', speaker: 'S1', person_id: null,
  character: null, language: 'te', text_original: '', text_roman: null, text_en: null, words: [],
  confidence: 0.9, overlap: false, source: 'asr', translation: {}, code_mix: {}, flags: [],
  match: null, ...p,
}); // prettier-ignore

describe('P10 named transcript', () => {
  it('groups lines into speaker runs (Zoom-style headers)', () => {
    const a = { speaker_key: 'person:1', speaker: 'S1' };
    const items = [
      utt({ id: 1, start_s: 0, end_s: 2, ...a }),
      utt({ id: 2, start_s: 2.5, end_s: 4, ...a }),
      utt({ id: 3, start_s: 4, end_s: 5, speaker_key: 'person:2', speaker: 'S2' }),
      utt({ id: 4, start_s: 30, end_s: 31, speaker_key: 'person:2', speaker: 'S2' }), // long pause
      utt({ id: 5, start_s: 31, end_s: 32, speaker_key: null, speaker: 'S2' }), // unnamed voice
      utt({ id: 6, start_s: 32, end_s: 33, kind: 'lyrics', speaker: null }),
    ];
    expect(runStarts(items)).toEqual([true, false, true, true, true, true]);
    expect(lineSpeakerKey(items[4]!)).toBe('voice:S2');
  });

  it('titles a speaker by character and actor, else as an unknown voice', () => {
    const c = { id: 3, name: 'Leela', label: 'Leela (Keerthy Suresh)', person: { name: 'Keerthy Suresh' } } as Character;
    expect(speakerTitle(utt({ character_id: 3 }), c)).toEqual({ name: 'Leela', sub: 'Keerthy Suresh' });
    expect(speakerTitle(utt({ speaker: 'S7' }), undefined)).toEqual({ name: 'S7', sub: 'unknown voice' });
  }); // prettier-ignore

  it('lanes take the character colour when named, the voice colour otherwise', () => {
    const s = (data: Record<string, unknown>, group: string): Segment => ({
      id: 'utterance:1', kind: 'utterance', start_s: 0, end_s: 1, label: null, group, data,
    }); // prettier-ignore
    expect(laneColor(s({ character_rank: 2 }, 'Leela'), 'dark')).toBe(THEME_COLORS.dark[1]);
    expect(laneColor(s({ speaker_cluster: 'S3' }, 'S3'), 'dark')).toBe(THEME_COLORS.dark[2]);
  });

  it('mock API: lines carry the named speaker, people have dialogue metrics', async () => {
    const t = await fetchFullTranscript(DEMO_MOVIE_ID);
    const named = t.items.filter((u) => u.speaker_key);
    expect(named.length).toBeGreaterThan(0);
    expect(named.every((u) => u.character_id != null || u.speaker_key?.startsWith('name:'))).toBe(true);
    expect(t.items.some((u) => u.kind === 'dialogue' && u.speaker === 'S3' && !u.speaker_key)).toBe(true);
    expect(t.people?.[0]?.lines).toBeGreaterThan(0);
    const sp = await getJson<SpeakersResponse>(`/api/movies/${DEMO_MOVIE_ID}/speakers`);
    expect(sp.clusters.find((c) => c.id === 'S3')?.unresolved).toBe(true);
  }); // prettier-ignore
});

describe('P10 speaking now', () => {
  it('the face store reports who is seen speaking', () => {
    const st = new FaceBoxStore();
    st.add(0, {
      from: 0, to: 60, fps: 4, t: [1, 1, 1.25, 1.25], track: [7, 8, 7, 8],
      box: [[0, 0, 0.1, 0.1], [0.5, 0, 0.6, 0.1], [0, 0, 0.1, 0.1], [0.5, 0, 0.6, 0.1]],
      speaking: [0.9, 0.1, 0.2, null],
      tracks: { '7': { character_id: 3, cluster_id: 0, start_s: 1, end_s: 1.5 },
                '8': { character_id: 4, cluster_id: 1, start_s: 1, end_s: 1.5 } },
    }); // prettier-ignore
    expect([...st.speakingAt(1.1)]).toEqual([3]);
    // the line is #4's and #4 is on screen: #3's 0.9 still counts (overlap), a 0.6 would not
    st.lineSpeaker = () => 4;
    expect([...st.speakingAt(1.1)]).toEqual([3]);
    st.lineSpeaker = () => null;
    expect([...st.speakingAt(1.3)]).toEqual([]);
    expect(st.at(1.3).find((b) => b.track === 8)?.speaking).toBeNull();
    const reacting = st.at(1.1).map((b) => (b.track === 7 ? { ...b, speaking: 0.6 } : b));
    st.lineSpeaker = () => 4;
    expect([...st.speakingAt(1.1, reacting)]).toEqual([]);
    st.lineSpeaker = () => 3; // their own line
    expect([...st.speakingAt(1.1, reacting)]).toEqual([3]);
  });

  it('adds speaking faces and an off-screen speaker to the on-screen state', () => {
    const now = { characters: [{ id: 1, since: 0 }, { id: 2, since: 0 }], faces: 2, others: 0,
                  speaking: [], offscreen: null }; // prettier-ignore
    const lines = [utt({ start_s: 0, end_s: 2, character_id: 2 }), utt({ id: 2, start_s: 3, end_s: 5, character_id: 9 })];
    expect(lineAt(lines, 1)?.character_id).toBe(2);
    expect(lineAt(lines, 2.5)).toBeNull();
    expect(withSpeaking(now, new Set([2]), lineAt(lines, 1))).toMatchObject({ speaking: [2], offscreen: null });
    // character 9 talks while not on screen: a voice-over
    expect(withSpeaking(now, new Set(), lineAt(lines, 4))).toMatchObject({ speaking: [], offscreen: 9 });
  }); // prettier-ignore

  it('the overlay pulse is steady under reduced motion', () => {
    expect(speakingPulse(300, true)).toBe(1);
    expect(speakingPulse(300, false)).toBeCloseTo(1, 5);
    expect(speakingPulse(900, false)).toBeCloseTo(0, 5);
  });
});

describe('P10 click-to-reassign', () => {
  it('reassigns every line of the voice cluster to a new name, with undo', async () => {
    const t = await fetchFullTranscript(DEMO_MOVIE_ID);
    const u = t.items.find((x) => x.kind === 'dialogue' && x.speaker === 'S3')!;
    renderUi(<SpeakerChip movieId={DEMO_MOVIE_ID} u={u} c={undefined} color="#888" clusterLines={5} />);
    await userEvent.click(screen.getByRole('button', { name: /^S3,\s*unknown voice: change who is speaking$/ }));
    const pop = await screen.findByRole('dialog', { name: 'Change who is speaking' });
    expect(within(pop).getByRole('radio', { name: 'All 5 lines of S3' })).toBeChecked();
    // the cast list loads, best-ranked first
    await waitFor(() => expect(within(pop).getAllByRole('button')[0]).toHaveTextContent(/^Hero/));
    await userEvent.type(within(pop).getByRole('searchbox', { name: 'Find a character' }), 'The Narrator');
    await userEvent.click(within(pop).getByRole('button', { name: /Name this voice “The Narrator”/ }));
    await waitFor(async () => {
      const after = await fetchFullTranscript(DEMO_MOVIE_ID);
      const lines = after.items.filter((x) => x.speaker === 'S3' && x.kind === 'dialogue');
      expect(lines.every((x) => x.character === 'The Narrator' && x.speaker_source === 'manual')).toBe(true);
    });
    const sp = await getJson<SpeakersResponse>(`/api/movies/${DEMO_MOVIE_ID}/speakers`);
    expect(sp.edits[0]?.summary).toBe('all lines of S3 → The Narrator');
  }); // prettier-ignore

  it('reassigns just one line', async () => {
    const t = await fetchFullTranscript(DEMO_MOVIE_ID);
    const lines = t.items.filter((x) => x.kind === 'dialogue' && x.speaker === 'S1');
    const u = lines[0]!;
    renderUi(<SpeakerChip movieId={DEMO_MOVIE_ID} u={u} c={undefined} color="#888" clusterLines={lines.length} />);
    await userEvent.click(screen.getByTestId('speaker-chip'));
    const pop = await screen.findByRole('dialog', { name: 'Change who is speaking' });
    await userEvent.click(within(pop).getByRole('radio', { name: 'Just this line' }));
    await userEvent.click(await within(pop).findByRole('button', { name: /Heroine/ }));
    await waitFor(async () => {
      const after = await fetchFullTranscript(DEMO_MOVIE_ID);
      expect(after.items.find((x) => x.id === u.id)?.character).toBe('Heroine');
      expect(after.items.find((x) => x.id === lines[1]!.id)?.character).toBe('Hero');
    });
  }); // prettier-ignore
});
