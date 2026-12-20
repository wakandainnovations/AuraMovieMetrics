import { createStore, type StoreApi } from 'zustand/vanilla';

import {
  frameIndex,
  frameTime,
  nextBoundary,
  prevBoundary,
  shuttle,
  snapToFrame,
} from '@/features/timeline/math';

import { PlaybackClock } from './clock';
import type { MediaLike } from './media';

export const PLAYBACK_RATES = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2] as const;

/** Discrete player state (changes a few times per second at most; time itself is in the clock). */
export interface PlayerState {
  ready: boolean;
  playing: boolean;
  waiting: boolean;
  /** Normal playback rate (menu / < >). */
  rate: number;
  /** J/K/L shuttle rate: 0 = off, negative = reverse. */
  shuttle: number;
  duration: number;
  fps: number;
  volume: number;
  muted: boolean;
  error: string | null;
  fullscreen: boolean;
}

const INITIAL: PlayerState = {
  ready: false,
  playing: false,
  waiting: false,
  rate: 1,
  shuttle: 0,
  duration: 0,
  fps: 24,
  volume: 1,
  muted: false,
  error: null,
  fullscreen: false,
};

/**
 * Transport for one Screening Room: play/pause, frame-accurate seeks, J/K/L shuttle (reverse is
 * emulated with seeks, since browsers do not play backwards), rates, volume, fullscreen and
 * boundary navigation (←/→ by shot, ⇧←/→ by scene). Works on a real <video> or SyntheticMedia.
 */
export class PlayerController {
  readonly clock = new PlaybackClock();
  readonly store: StoreApi<PlayerState> = createStore<PlayerState>(() => ({ ...INITIAL }));
  /** Cut lists for ←/→ (shots) and ⇧←/→ (scenes); fallbacks apply while they are empty. */
  boundaries: { shot: Float64Array | number[]; scene: Float64Array | number[] } = {
    shot: [],
    scene: [],
  };
  private media: MediaLike | null = null;
  private off: (() => void)[] = [];
  private stopReverse: (() => void) | null = null;
  private pendingSeek: number | null = null;
  private fallbackDuration = 0;
  /** Another source (the P06 stem mixer) plays the audio: volume/mute live in state only. */
  private externalAudio = false;

  constructor(opts: { fps?: number | null; duration?: number | null } = {}) {
    this.store.setState({ fps: opts.fps && opts.fps > 0 ? opts.fps : 24 });
    this.fallbackDuration = opts.duration ?? 0;
    this.store.setState({ duration: this.fallbackDuration });
  }

  get state() {
    return this.store.getState();
  }
  get element(): MediaLike | null {
    return this.media;
  }

  setBoundaries(shot: number[], scene: number[]): void {
    this.boundaries = { shot, scene };
  }

  setFps(fps: number | null | undefined) {
    if (fps && fps > 0) this.store.setState({ fps });
  }

  attach(media: MediaLike | null): void {
    for (const f of this.off.splice(0)) f();
    this.stopShuttle();
    this.media = media;
    this.clock.attach(media);
    if (!media) {
      this.store.setState({ ready: false, playing: false });
      return;
    }
    const on = (ev: string, fn: () => void) => {
      media.addEventListener(ev, fn);
      this.off.push(() => media.removeEventListener(ev, fn));
    };
    const sync = () => {
      const d = Number.isFinite(media.duration) && media.duration > 0 ? media.duration : 0;
      this.store.setState({
        duration: d || this.fallbackDuration,
        ...(this.externalAudio ? {} : { volume: media.volume, muted: media.muted }),
      });
    };
    on('loadedmetadata', () => {
      sync();
      this.store.setState({ ready: true, error: null });
    });
    on('durationchange', sync);
    on('volumechange', sync);
    on('play', () => this.store.setState({ playing: true }));
    on('playing', () => this.store.setState({ playing: true, waiting: false }));
    on('pause', () => {
      if (!this.stopReverse) this.store.setState({ playing: false, shuttle: 0 });
    });
    on('ended', () => this.store.setState({ playing: false, shuttle: 0 }));
    on('waiting', () => this.store.setState({ waiting: true }));
    on('canplay', () => this.store.setState({ waiting: false, ready: true }));
    on('seeked', () => {
      // coalesced scrubbing: apply the latest target once the previous seek landed
      if (this.pendingSeek !== null) {
        const t = this.pendingSeek;
        this.pendingSeek = null;
        media.currentTime = t;
      }
    });
    on('ratechange', () => {
      if (!this.stopReverse && this.state.shuttle === 0)
        this.store.setState({ rate: media.playbackRate });
    });
    on('error', () => this.store.setState({ error: 'The video could not be played.' }));
    if (Number.isFinite(media.duration) && media.duration > 0) {
      sync();
      this.store.setState({ ready: true });
    }
    this.store.setState({ playing: !media.paused });
  }

  destroy(): void {
    this.attach(null);
    this.clock.detach();
  }

  // ---------------------------------------------------------------- transport
  play(): void {
    const m = this.media;
    if (!m) return;
    this.stopShuttle();
    m.playbackRate = this.state.rate;
    const p = m.play();
    if (p && typeof p.catch === 'function') p.catch(() => this.store.setState({ playing: false }));
  }

  pause(): void {
    this.stopShuttle();
    this.media?.pause();
    this.store.setState({ playing: false, shuttle: 0 });
  }

  toggle(): void {
    if (this.state.playing || this.state.shuttle !== 0) this.pause();
    else this.play();
  }

  now(): number {
    return this.clock.now();
  }

  /**
   * Seek to `t` seconds. `exact` (default) snaps to the middle of the containing frame, so the
   * frame shown is the frame the timecode names. `scrub` coalesces rapid seeks (drag) so the
   * decoder is never more than one seek behind.
   */
  seek(t: number, opts: { exact?: boolean; scrub?: boolean } = {}): void {
    const m = this.media;
    if (!m) return;
    const d = this.state.duration || m.duration || 0;
    let target = Math.min(Math.max(0, t), d > 0 ? d - 1e-3 : Math.max(0, t));
    if (opts.exact !== false) target = Math.min(snapToFrame(target, this.state.fps), d || target);
    if (opts.scrub && m.seeking) {
      this.pendingSeek = target;
      return;
    }
    this.pendingSeek = null;
    m.currentTime = target;
    this.clock.notify(true);
  }

  seekBy(dt: number): void {
    this.seek(this.now() + dt);
  }

  stepFrames(n: number): void {
    if (this.state.playing) this.pause();
    const fps = this.state.fps;
    this.seek(frameTime(frameIndex(this.now(), fps) + n, fps), { exact: false });
  }

  /** ←/→: previous/next shot boundary; without shots, ±5 s. ⇧: scene; without scenes, ±30 s. */
  jump(dir: -1 | 1, unit: 'shot' | 'scene'): void {
    const starts = this.boundaries[unit];
    const t = this.now();
    if (!starts.length) {
      this.seek(t + dir * (unit === 'shot' ? 5 : 30));
      return;
    }
    const b = dir > 0 ? nextBoundary(starts, t) : prevBoundary(starts, t);
    // land on the first frame that starts at or after the boundary, so the frame shown (and
    // the shot/scene the panels read) is the new one even when b is not frame-aligned
    if (b !== null) this.seekStart(b);
    else if (dir < 0) this.seek(0);
  }

  /** Seek to the first frame that starts at or after `b` (a scene, shot or song start), so the
   * frame shown, and what the panels read, is inside it even when `b` is not frame-aligned. */
  seekStart(b: number): void {
    const fps = this.state.fps;
    this.seek(fps > 0 ? Math.ceil(b * fps - 1e-6) / fps : b);
  }

  setRate(rate: number): void {
    this.store.setState({ rate });
    if (this.media && this.state.shuttle === 0) this.media.playbackRate = rate;
  }

  /** `<` / `>`: step through PLAYBACK_RATES. */
  nudgeRate(dir: -1 | 1): void {
    const i = PLAYBACK_RATES.findIndex((r) => r >= this.state.rate - 1e-9);
    const next = PLAYBACK_RATES[Math.min(PLAYBACK_RATES.length - 1, Math.max(0, i + dir))]!;
    this.setRate(next);
  }

  // ---------------------------------------------------------------- J/K/L
  jkl(key: 'j' | 'k' | 'l'): void {
    const m = this.media;
    if (!m) return;
    const current = this.state.shuttle !== 0 ? this.state.shuttle : this.state.playing ? 1 : 0;
    const next = shuttle(current, key);
    this.stopShuttle();
    if (next === 0) {
      m.pause();
      this.store.setState({ playing: false, shuttle: 0 });
      return;
    }
    if (next > 0) {
      // state first: SyntheticMedia fires ratechange synchronously
      this.store.setState({ shuttle: next === 1 ? 0 : next, playing: true });
      m.playbackRate = next === 1 ? this.state.rate : next;
      void m.play();
      return;
    }
    // reverse: pause and walk currentTime backwards from the clock loop
    m.pause();
    let anchorT = m.currentTime;
    let anchorTs = performance.now();
    const rate = -next;
    this.store.setState({ shuttle: next, playing: true });
    this.stopReverse = this.clock.addDriver((ts) => {
      if (m.seeking) return; // never queue seeks faster than the decoder lands them
      const t = anchorT - ((ts - anchorTs) / 1000) * rate;
      if (t <= 0) {
        m.currentTime = 0;
        this.stopShuttle();
        this.store.setState({ playing: false, shuttle: 0 });
        return;
      }
      m.currentTime = t;
      anchorT = t;
      anchorTs = ts;
    });
  }

  private stopShuttle(): void {
    if (this.stopReverse) {
      this.stopReverse();
      this.stopReverse = null;
    }
    if (this.media && this.state.shuttle !== 0) this.media.playbackRate = this.state.rate;
    if (this.state.shuttle !== 0) this.store.setState({ shuttle: 0 });
  }

  // ---------------------------------------------------------------- audio
  setVolume(v: number): void {
    if (!this.media) return;
    const volume = Math.min(1, Math.max(0, v));
    if (this.externalAudio) {
      this.store.setState({ volume, muted: volume > 0 ? false : this.state.muted });
      return;
    }
    this.media.volume = volume;
    if (this.media.volume > 0 && this.media.muted) this.media.muted = false;
    this.store.setState({ volume: this.media.volume, muted: this.media.muted });
  }

  toggleMute(): void {
    if (!this.media) return;
    if (this.externalAudio) {
      this.store.setState({ muted: !this.state.muted });
      return;
    }
    this.media.muted = !this.media.muted;
    this.store.setState({ muted: this.media.muted });
  }

  /**
   * While on, the element stays muted and volume/mute only change state: the stem mixer (P06)
   * reads them as its master level. Off restores the element to the state's volume/mute.
   */
  setExternalAudio(on: boolean): void {
    this.externalAudio = on;
    if (!this.media) return;
    if (on) this.media.muted = true;
    else {
      this.media.volume = this.state.volume;
      this.media.muted = this.state.muted;
    }
  }

  // ---------------------------------------------------------------- fullscreen
  async toggleFullscreen(el: HTMLElement | null): Promise<void> {
    if (!el) return;
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await el.requestFullscreen();
    } catch {
      /* fullscreen refused (iframe, permissions): ignore */
    }
  }
}
