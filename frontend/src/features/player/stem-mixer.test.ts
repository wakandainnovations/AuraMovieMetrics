import { describe, expect, it } from 'vitest';

import { PlayerController } from './controller';
import { SyntheticMedia } from './media';
import {
  correction,
  DEFAULT_SYNC,
  effectiveGains,
  presetChannels,
  StemMixer,
  type StemElement,
} from './stem-mixer';

const STEMS = ['dialogue', 'music', 'vocals', 'drums', 'bass', 'other'].map((name) => ({
  name,
  url: `/media/${name}.flac`,
}));

/** An <audio> stand-in on a fake clock; `skew` makes its clock run fast/slow (real drift). */
class FakeStem extends EventTarget implements StemElement {
  src = '';
  preload = '';
  readyState = 4;
  seeking = false;
  ended = false;
  volume = 1;
  muted = false;
  duration = 1e6;
  paused = true;
  private base = 0;
  private wall = 0;
  private rate = 1;
  constructor(
    url: string,
    private readonly now: () => number,
    public skew = 1,
  ) {
    super();
    this.src = url;
  }
  get currentTime() {
    return this.paused
      ? this.base
      : this.base + ((this.now() - this.wall) / 1000) * this.rate * this.skew;
  }
  set currentTime(v: number) {
    this.base = v;
    this.wall = this.now();
  }
  get playbackRate() {
    return this.rate;
  }
  set playbackRate(r: number) {
    this.base = this.currentTime;
    this.wall = this.now();
    this.rate = r;
  }
  play() {
    if (this.paused) {
      this.wall = this.now();
      this.paused = false;
    }
  }
  pause() {
    if (!this.paused) {
      this.base = this.currentTime;
      this.paused = true;
    }
  }
  load() {}
  removeAttribute() {
    this.src = '';
  }
}

function setup(skew = 1) {
  let ms = 0;
  const now = () => ms;
  const player = new PlayerController({ fps: 24, duration: 600 });
  const video = new SyntheticMedia(600, now);
  player.attach(video);
  const made = new Map<string, FakeStem>();
  const mixer = new StemMixer(player, STEMS, {
    audioContext: () => null,
    createElement: (url) => {
      const el = new FakeStem(url, now, skew);
      made.set(url.split('/').pop()!.replace('.flac', ''), el);
      return el;
    },
    sync: { tickMs: 1e9 }, // ticks are driven by the test
    now,
  });
  const advance = (s: number, tick = true) => {
    for (let k = 0; k < Math.round(s / 0.2); k++) {
      ms += 200;
      if (tick) mixer.tick();
    }
  };
  return { player, video, mixer, made, advance, now };
}

describe('stem mixer: pure parts', () => {
  it('solo wins over unmuted channels; mute always wins', () => {
    const ch = presetChannels(STEMS, 'custom');
    expect(effectiveGains(ch)).toEqual({
      dialogue: 0,
      music: 0,
      vocals: 1,
      drums: 1,
      bass: 1,
      other: 1,
    });
    const solo = ch.map((c) => (c.name === 'drums' ? { ...c, solo: true } : c));
    expect(effectiveGains(solo)).toMatchObject({ drums: 1, vocals: 0, bass: 0 });
    const both = solo.map((c) => (c.name === 'drums' ? { ...c, muted: true } : c));
    expect(effectiveGains(both).drums).toBe(0);
  });

  it('presets: dialogue only / music only', () => {
    expect(effectiveGains(presetChannels(STEMS, 'dialogue'))).toMatchObject({
      dialogue: 1,
      music: 0,
      vocals: 0,
    });
    expect(effectiveGains(presetChannels(STEMS, 'music'))).toMatchObject({ dialogue: 0, music: 1 });
  });

  it('drift correction: dead band, proportional nudge (capped), hard seek', () => {
    expect(correction(0.005, 1)).toEqual({ kind: 'ok', rate: 1 });
    const ahead = correction(0.05, 1);
    expect(ahead.kind).toBe('nudge');
    expect(ahead.rate).toBeCloseTo(1 - 0.05 * DEFAULT_SYNC.gainPerS);
    expect(correction(-0.2, 2).rate).toBeCloseTo(2 * (1 + DEFAULT_SYNC.maxNudge));
    expect(correction(0.3, 1).kind).toBe('seek');
  });
});

describe('stem mixer: following the video', () => {
  it('dialogue only: one stem loads, the video is muted, play/pause/seek are mirrored', async () => {
    const { video, mixer, made, advance } = setup();
    await Promise.resolve();
    video.currentTime = 42;
    mixer.setPreset('dialogue');
    expect(mixer.state.engaged).toBe(true);
    expect([...made.keys()]).toEqual(['dialogue']); // silent stems never load
    expect(video.muted).toBe(true);
    const d = made.get('dialogue')!;
    expect(d.currentTime).toBeCloseTo(42);

    video.play();
    expect(d.paused).toBe(false);
    advance(2);
    expect(Math.abs(d.currentTime - video.currentTime)).toBeLessThan(0.005);

    video.pause();
    expect(d.paused).toBe(true);
    video.currentTime = 120;
    await Promise.resolve();
    expect(d.currentTime).toBeCloseTo(120);
    video.playbackRate = 1.5;
    expect(d.playbackRate).toBeCloseTo(1.5);
  });

  it('keeps a 1 %-fast stem within 30 ms for a minute, without hard seeks', () => {
    const { video, mixer, made, advance } = setup(1.01);
    mixer.setPreset('music');
    video.play();
    const m = made.get('music')!;
    let worst = 0;
    for (let s = 0; s < 60; s++) {
      advance(1);
      if (s > 2) worst = Math.max(worst, Math.abs(m.currentTime - video.currentTime));
    }
    expect(worst).toBeLessThan(0.03); // uncorrected it would be 600 ms
    expect(mixer.state.sync.hardSeeks).toBe(0);
    expect(mixer.state.sync.nudges).toBeGreaterThan(0);
    expect(mixer.state.sync.samples).toBeGreaterThan(200);
    expect(mixer.state.sync.maxDriftMs).toBeLessThan(30);
  });

  it('hard-seeks a stem that falls far behind (e.g. after buffering)', () => {
    const { video, mixer, made, advance } = setup();
    mixer.setPreset('dialogue');
    video.play();
    advance(1);
    const d = made.get('dialogue')!;
    d.currentTime = d.currentTime - 1;
    mixer.tick();
    expect(mixer.state.sync.hardSeeks).toBe(1);
    expect(Math.abs(d.currentTime - video.currentTime)).toBeLessThan(0.01);
  });

  it('does not count drift while a stem buffers', () => {
    const { video, mixer, made, advance } = setup();
    mixer.setPreset('dialogue');
    video.play();
    made.get('dialogue')!.readyState = 2;
    advance(1);
    expect(mixer.state.sync.buffering).toEqual(['dialogue']);
    expect(mixer.state.sync.samples).toBe(0);
  });

  it('custom mix: solo creates the stem on demand; original restores the video audio', () => {
    const { video, mixer, made } = setup();
    mixer.setPreset('dialogue');
    mixer.toggleSolo('drums');
    expect(mixer.state.preset).toBe('custom');
    expect(made.has('drums')).toBe(true);
    expect(effectiveGains(mixer.state.channels)).toMatchObject({ drums: 1, dialogue: 0 });
    video.play();
    expect(made.get('drums')!.paused).toBe(false);
    expect(made.get('dialogue')!.paused).toBe(true);
    mixer.setPreset('original');
    expect(mixer.state.engaged).toBe(false);
    expect(video.muted).toBe(false);
    expect([...made.values()].every((e) => e.paused)).toBe(true);
  });

  it('restores a mute the user had set before engaging, and keeps the video silent meanwhile', () => {
    const { player, video, mixer } = setup();
    player.toggleMute();
    mixer.setPreset('music');
    player.toggleMute(); // unmute while stems play: the stems come back, the video stays silent
    expect(video.muted).toBe(true);
    expect(player.state.muted).toBe(false);
    player.toggleMute();
    mixer.setPreset('original');
    expect(video.muted).toBe(true);
    expect(player.state.muted).toBe(true);
  });

  it('player volume is the master level of the stems', () => {
    const { player, mixer, made } = setup();
    mixer.setPreset('music');
    player.setVolume(0.4);
    expect(made.get('music')!.volume).toBeCloseTo(0.4);
    mixer.setGain('music', 0.5);
    expect(made.get('music')!.volume).toBeCloseTo(0.2);
    player.toggleMute();
    expect(made.get('music')!.muted).toBe(true);
  });
});
