import { describe, expect, it, vi } from 'vitest';

import { frameIndex } from '@/features/timeline/math';

import { PlaybackClock } from './clock';
import { PlayerController } from './controller';
import { SyntheticMedia } from './media';
import { formatFrameTimecode } from './timecode';

function setup(duration = 3600, fps = 24) {
  let now = 0;
  const media = new SyntheticMedia(duration, () => now);
  const p = new PlayerController({ fps, duration });
  p.attach(media);
  return { p, media, tick: (ms: number) => (now += ms) };
}

describe('PlayerController', () => {
  it('seeks frame-accurately (middle of the frame) and clamps', () => {
    const { p, media } = setup();
    p.seek(10.0);
    expect(media.currentTime).toBeCloseTo(240.5 / 24, 9);
    expect(frameIndex(media.currentTime, 24)).toBe(240);
    p.seek(-5);
    expect(media.currentTime).toBeCloseTo(0.5 / 24);
    p.seek(1e9);
    expect(media.currentTime).toBeLessThan(3600);
    p.seek(12.345, { exact: false });
    expect(media.currentTime).toBe(12.345);
  });

  it('steps single frames and pauses playback first', () => {
    const { p, media, tick } = setup();
    p.seek(1);
    p.play();
    tick(500);
    p.stepFrames(1);
    expect(media.paused).toBe(true);
    const f = frameIndex(media.currentTime, 24);
    p.stepFrames(-3);
    expect(frameIndex(media.currentTime, 24)).toBe(f - 3);
  });

  it('jumps by shot/scene boundaries, with time fallbacks when there are none', () => {
    const { p, media } = setup();
    p.seek(12);
    p.jump(1, 'shot'); // no shots: +5 s
    expect(media.currentTime).toBeCloseTo(17, 1);
    p.jump(-1, 'scene'); // no scenes: −30 s (clamped to 0)
    expect(media.currentTime).toBeLessThan(0.1);
    p.setBoundaries([0, 4, 9.5, 20], [0, 60]);
    p.seek(5);
    p.jump(1, 'shot');
    expect(frameIndex(media.currentTime, 24)).toBe(frameIndex(9.5, 24));
    p.jump(-1, 'shot'); // sitting on 9.5 → previous cut
    expect(frameIndex(media.currentTime, 24)).toBe(frameIndex(4, 24));
    p.jump(1, 'scene');
    expect(frameIndex(media.currentTime, 24)).toBe(frameIndex(60, 24));
  });

  it('J/K/L: forward speeds up, reverse is emulated, K stops', () => {
    const { p, media } = setup();
    p.seek(100);
    p.jkl('l');
    expect(media.paused).toBe(false);
    expect(p.state.shuttle).toBe(0); // 1× is plain playback
    p.jkl('l');
    expect(media.playbackRate).toBe(2);
    expect(p.state.shuttle).toBe(2);
    p.jkl('l');
    expect(media.playbackRate).toBe(4);
    p.jkl('k');
    expect(media.paused).toBe(true);
    expect(p.state.shuttle).toBe(0);
    expect(media.playbackRate).toBe(1); // the user's rate is restored
    p.jkl('j');
    expect(p.state.shuttle).toBe(-1);
    expect(p.state.playing).toBe(true);
    expect(media.paused).toBe(true); // the media itself is paused; the clock walks it back
    p.pause();
    expect(p.state.shuttle).toBe(0);
    expect(p.state.playing).toBe(false);
  });

  it('keeps the chosen rate across play and nudges through the ladder', () => {
    const { p, media } = setup();
    p.setRate(1.5);
    p.play();
    expect(media.playbackRate).toBe(1.5);
    p.nudgeRate(1);
    expect(p.state.rate).toBe(2);
    p.nudgeRate(1);
    expect(p.state.rate).toBe(2);
    p.nudgeRate(-1);
    p.nudgeRate(-1);
    expect(p.state.rate).toBe(1.25);
  });

  it('tracks volume and mute', () => {
    const { p, media } = setup();
    p.setVolume(0.4);
    expect(media.volume).toBe(0.4);
    p.toggleMute();
    expect(p.state.muted).toBe(true);
    p.setVolume(2);
    expect(media.volume).toBe(1);
    expect(media.muted).toBe(false); // raising the volume unmutes
  });
});

describe('PlaybackClock', () => {
  it('notifies subscribers on subscribe and on seeks, and stops when unsubscribed', () => {
    let now = 0;
    const media = new SyntheticMedia(100, () => now);
    const clock = new PlaybackClock();
    clock.attach(media);
    const seen: number[] = [];
    const off = clock.subscribe((t) => seen.push(t), 4);
    expect(seen).toEqual([0]);
    media.currentTime = 42;
    expect(seen.at(-1)).toBe(42);
    off();
    media.currentTime = 50;
    expect(seen.at(-1)).toBe(42);
    now = 1;
    clock.detach();
  });

  it('throttles per subscriber when not forced', () => {
    const clock = new PlaybackClock();
    let t = 0;
    Object.defineProperty(clock, 'now', { value: () => t });
    const fast = vi.fn();
    const slow = vi.fn();
    clock.subscribe(fast, 60);
    clock.subscribe(slow, 4);
    for (let i = 1; i <= 60; i++) {
      t = i / 60;
      clock.notify(false, i * (1000 / 60));
    }
    expect(fast.mock.calls.length).toBe(61);
    expect(slow.mock.calls.length).toBeGreaterThanOrEqual(4);
    expect(slow.mock.calls.length).toBeLessThanOrEqual(5);
  });
});

describe('timecode', () => {
  it('formats SMPTE-style with frames and plain without', () => {
    expect(formatFrameTimecode(888, 24)).toBe('0:14:48:00');
    expect(formatFrameTimecode((5 + 0.5) / 24, 24)).toBe('0:00:00:05');
    expect(formatFrameTimecode(3725.99, 24)).toBe('1:02:05:23');
    expect(formatFrameTimecode(65)).toBe('01:05');
    expect(formatFrameTimecode(NaN, 24)).toBe('--:--');
  });
});
