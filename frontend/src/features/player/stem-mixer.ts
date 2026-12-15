import { createStore, type StoreApi } from 'zustand/vanilla';

import type { PlayerController } from './controller';
import type { MediaLike } from './media';

/* ---------------------------------------------------------------------------------------------
 * Stem mixer (P06): listen to dialogue only, music only, or any mix of the Demucs stems, in sync
 * with the video.
 *
 * - The video is the master clock. Each *audible* stem gets its own <audio> element (created on
 *   demand: a feature film's FLAC stems are hundreds of MB each, so silent stems never load).
 * - Play / pause / seek / rate changes on the video are mirrored to the stems at once; a drift
 *   controller (every `tickMs`) then nudges each stem's playbackRate (proportional, ±`maxNudge`)
 *   and hard-seeks only past `hardSeekS`. Stats are kept for the panel and the sync test.
 * - Web Audio: every element (the video too) feeds a GainNode, so switching between the original
 *   soundtrack and the stems is a short ramp, not a click. Without an AudioContext (tests, old
 *   browsers) element volume and the video's mute flag are used instead.
 * - The player's volume / mute stay the master level of whatever is heard.
 * ------------------------------------------------------------------------------------------- */

export interface StemSource {
  name: string;
  url: string;
}

export type MixPreset = 'original' | 'dialogue' | 'music' | 'custom';

export interface Channel {
  name: string;
  gain: number;
  muted: boolean;
  solo: boolean;
}

export interface SyncStats {
  /** Latest worst |drift| over the audible stems, ms (null when nothing is measured). */
  driftMs: number | null;
  /** Worst |drift| seen while playing steadily (after the settle window), ms. */
  maxDriftMs: number;
  /** Mean |drift| while playing steadily, ms. */
  meanDriftMs: number;
  samples: number;
  nudges: number;
  hardSeeks: number;
  /** Stems still buffering. */
  buffering: string[];
}

export interface MixerState {
  /** Stems are playing instead of the original soundtrack. */
  engaged: boolean;
  preset: MixPreset;
  channels: Channel[];
  sync: SyncStats;
}

export interface SyncConfig {
  tickMs: number;
  /** Below this, leave the rate alone. */
  deadbandS: number;
  /** Rate correction per second of drift (0.5 → 20 ms drift = 1 % slower/faster). */
  gainPerS: number;
  maxNudge: number;
  hardSeekS: number;
  /** After a play/seek, drift is not counted in the stats for this long (decoders settle). */
  settleMs: number;
  rampS: number;
}

export const DEFAULT_SYNC: SyncConfig = {
  tickMs: 200,
  deadbandS: 0.012,
  gainPerS: 0.6,
  maxNudge: 0.05,
  hardSeekS: 0.25,
  settleMs: 1200,
  rampS: 0.04,
};

/** Preset channel states. Dialogue/music are derived stems; the four Demucs sources sum to the mix. */
export const PRESETS: Record<Exclude<MixPreset, 'custom' | 'original'>, Record<string, number>> = {
  dialogue: { dialogue: 1 },
  music: { music: 1 },
};
const SOURCES = ['vocals', 'drums', 'bass', 'other'];

/** Gain each channel is heard at (solo wins over mute-less channels; mute always wins). */
export function effectiveGains(channels: readonly Channel[]): Record<string, number> {
  const anySolo = channels.some((c) => c.solo);
  return Object.fromEntries(
    channels.map((c) => [c.name, c.muted || (anySolo && !c.solo) ? 0 : c.gain]),
  );
}

/**
 * Drift correction for one stem: `drift` = stem time - video time (s); positive = stem ahead.
 * Returns the playbackRate to set, or a hard seek.
 */
export function correction(
  drift: number,
  rate: number,
  cfg: SyncConfig = DEFAULT_SYNC,
): { kind: 'ok' | 'nudge' | 'seek'; rate: number } {
  const a = Math.abs(drift);
  if (a >= cfg.hardSeekS) return { kind: 'seek', rate };
  if (a <= cfg.deadbandS) return { kind: 'ok', rate };
  const k = Math.max(-cfg.maxNudge, Math.min(cfg.maxNudge, drift * cfg.gainPerS));
  return { kind: 'nudge', rate: rate * (1 - k) };
}

export function presetChannels(stems: readonly StemSource[], preset: MixPreset): Channel[] {
  const names = stems.map((s) => s.name);
  const on: Record<string, number> =
    preset === 'dialogue' || preset === 'music'
      ? PRESETS[preset]
      : Object.fromEntries(SOURCES.filter((n) => names.includes(n)).map((n) => [n, 1]));
  return names.map((name) => ({ name, gain: on[name] ?? 1, muted: !(name in on), solo: false }));
}

/** What the mixer needs from an <audio> element (a fake in tests). */
export interface StemElement extends MediaLike {
  src: string;
  preload: string;
  readyState: number;
  load(): void;
  removeAttribute(name: string): void;
}

interface Voice {
  el: StemElement;
  gain: GainNode | null;
}

const EMPTY_STATS: SyncStats = {
  driftMs: null,
  maxDriftMs: 0,
  meanDriftMs: 0,
  samples: 0,
  nudges: 0,
  hardSeeks: 0,
  buffering: [],
};

export class StemMixer {
  readonly store: StoreApi<MixerState>;
  private voices = new Map<string, Voice>();
  private ac: AudioContext | null = null;
  private videoGain: GainNode | null = null;
  private videoNode: MediaElementAudioSourceNode | null = null;
  private videoEl: MediaLike | null = null;
  private offMedia: (() => void)[] = [];
  private offPlayer: (() => void) | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private settledAt = 0;
  private driftSum = 0;

  constructor(
    private readonly player: PlayerController,
    readonly stems: readonly StemSource[],
    private readonly opts: {
      createElement?: (url: string) => StemElement;
      audioContext?: () => AudioContext | null;
      sync?: Partial<SyncConfig>;
      now?: () => number;
    } = {},
  ) {
    this.store = createStore<MixerState>(() => ({
      engaged: false,
      preset: 'original',
      channels: presetChannels(stems, 'custom'),
      sync: { ...EMPTY_STATS },
    }));
  }

  get state(): MixerState {
    return this.store.getState();
  }
  private get cfg(): SyncConfig {
    return { ...DEFAULT_SYNC, ...this.opts.sync };
  }
  private now(): number {
    return this.opts.now?.() ?? performance.now();
  }

  // ---------------------------------------------------------------- public API
  /** Original soundtrack, dialogue only, music only, or the current custom mix. */
  setPreset(preset: MixPreset): void {
    if (preset === 'original') {
      this.store.setState({ preset });
      this.disengage();
      return;
    }
    const channels = preset === 'custom' ? this.state.channels : presetChannels(this.stems, preset);
    this.store.setState({ preset, channels });
    this.engage();
  }

  setGain(name: string, gain: number): void {
    this.updateChannel(name, (c) => ({ ...c, gain: Math.max(0, Math.min(1.5, gain)) }));
  }
  toggleMute(name: string): void {
    this.updateChannel(name, (c) => ({ ...c, muted: !c.muted }));
  }
  /** Soloing a channel also unmutes it (presets mute the stems they leave out). */
  toggleSolo(name: string): void {
    this.updateChannel(name, (c) => ({ ...c, solo: !c.solo, muted: c.solo ? c.muted : false }));
  }

  destroy(): void {
    this.disengage();
    for (const v of this.voices.values()) this.release(v);
    this.voices.clear();
    this.offPlayer?.();
    void this.ac?.close();
    this.ac = null;
  }

  // ---------------------------------------------------------------- engage / disengage
  private engage(): void {
    const video = this.player.element;
    if (!video) return;
    this.ensureGraph(video);
    if (!this.state.engaged) {
      this.store.setState({ engaged: true, sync: { ...EMPTY_STATS } });
      this.driftSum = 0;
      this.listen(video);
      this.offPlayer = this.player.store.subscribe((s, prev) => {
        if (s.volume !== prev.volume || s.muted !== prev.muted) this.applyGains();
      });
      this.timer = setInterval(() => this.tick(), this.cfg.tickMs);
    }
    this.applyGains();
    this.syncAll(true);
  }

  private disengage(): void {
    if (!this.state.engaged) return;
    this.store.setState({ engaged: false });
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    this.offMedia.forEach((f) => f());
    this.offMedia = [];
    this.offPlayer?.();
    this.offPlayer = null;
    for (const v of this.voices.values()) {
      this.ramp(v.gain, 0);
      v.el.pause();
    }
    this.setVideoAudible(true);
  }

  private updateChannel(name: string, f: (c: Channel) => Channel): void {
    const channels = this.state.channels.map((c) => (c.name === name ? f(c) : c));
    this.store.setState({ channels, preset: 'custom' });
    if (!this.state.engaged) this.engage();
    else {
      this.applyGains();
      this.syncAll(false);
    }
  }

  // ---------------------------------------------------------------- audio graph
  private ensureGraph(video: MediaLike): void {
    if (!this.ac) {
      const make =
        this.opts.audioContext ??
        (() =>
          typeof AudioContext === 'function'
            ? new AudioContext({ latencyHint: 'playback' })
            : null);
      this.ac = make();
    }
    if (this.ac && this.videoEl !== video && video instanceof HTMLMediaElement) {
      try {
        this.videoNode = this.ac.createMediaElementSource(video);
        this.videoGain = this.ac.createGain();
        this.videoNode.connect(this.videoGain).connect(this.ac.destination);
      } catch {
        this.videoNode = null;
        this.videoGain = null;
      }
    }
    this.videoEl = video;
    void this.ac?.resume();
  }

  private ramp(g: GainNode | null, value: number): void {
    if (!g || !this.ac) return;
    const t = this.ac.currentTime;
    g.gain.cancelScheduledValues(t);
    g.gain.setValueAtTime(g.gain.value, t);
    g.gain.linearRampToValueAtTime(value, t + this.cfg.rampS);
  }

  private master(): number {
    const s = this.player.state;
    return s.muted ? 0 : s.volume;
  }

  private setVideoAudible(on: boolean): void {
    const video = this.player.element;
    if (!video) return;
    if (this.videoGain) {
      this.ramp(this.videoGain, on ? 1 : 0);
      return;
    }
    // no Web Audio: the controller keeps the element muted and volume/mute in state only
    this.player.setExternalAudio(!on);
  }

  private voice(name: string): Voice | null {
    const existing = this.voices.get(name);
    if (existing) return existing;
    const stem = this.stems.find((s) => s.name === name);
    if (!stem) return null;
    const make =
      this.opts.createElement ??
      ((url: string) => {
        const a = new Audio();
        a.preload = 'auto';
        a.src = url;
        return a as unknown as StemElement;
      });
    const el = make(stem.url);
    let gain: GainNode | null = null;
    if (this.ac && el instanceof HTMLMediaElement) {
      try {
        gain = this.ac.createGain();
        gain.gain.value = 0;
        this.ac.createMediaElementSource(el).connect(gain).connect(this.ac.destination);
      } catch {
        gain = null;
      }
    }
    const v = { el, gain };
    this.voices.set(name, v);
    return v;
  }

  private release(v: Voice): void {
    v.el.pause();
    v.el.removeAttribute('src');
    v.el.load();
    v.gain?.disconnect();
  }

  private applyGains(): void {
    if (!this.state.engaged) return;
    const g = effectiveGains(this.state.channels);
    const m = this.master();
    this.setVideoAudible(false);
    for (const [name, value] of Object.entries(g)) {
      if (value <= 0 && !this.voices.has(name)) continue;
      const v = this.voice(name);
      if (!v) continue;
      if (v.gain) {
        v.el.volume = 1;
        this.ramp(v.gain, value * m);
      } else {
        v.el.volume = Math.min(1, value * m);
        v.el.muted = value * m <= 0;
      }
    }
  }

  // ---------------------------------------------------------------- sync
  private audible(): [string, Voice][] {
    const g = effectiveGains(this.state.channels);
    return [...this.voices.entries()].filter(([n]) => (g[n] ?? 0) > 0);
  }

  private listen(video: MediaLike): void {
    const on = (ev: string, f: () => void) => {
      video.addEventListener(ev, f);
      this.offMedia.push(() => video.removeEventListener(ev, f));
    };
    on('play', () => this.syncAll(true));
    on('playing', () => this.syncAll(true));
    on('pause', () => this.syncAll(true));
    on('seeking', () => this.syncAll(true));
    on('seeked', () => this.syncAll(true));
    on('ratechange', () => this.syncAll(false));
    on('waiting', () => this.audible().forEach(([, v]) => v.el.pause()));
  }

  /** Bring every audible stem to the video's state; `seek` also resets their position. */
  private syncAll(seek: boolean): void {
    const video = this.player.element;
    if (!video || !this.state.engaged) return;
    const g = effectiveGains(this.state.channels);
    const playing = !video.paused && !video.seeking;
    for (const [name, v] of this.voices) {
      const audible = (g[name] ?? 0) > 0;
      if (!audible) {
        v.el.pause();
        continue;
      }
      v.el.playbackRate = video.playbackRate;
      if (seek || Math.abs(v.el.currentTime - video.currentTime) > this.cfg.hardSeekS)
        v.el.currentTime = video.currentTime;
      if (playing && v.el.paused) {
        const p = v.el.play();
        if (p && typeof p.catch === 'function') p.catch(() => undefined);
      } else if (!playing && !v.el.paused) v.el.pause();
    }
    if (seek) this.settledAt = this.now() + this.cfg.settleMs;
  }

  /** One drift-control step (also called directly by tests). */
  tick(): void {
    const video = this.player.element;
    if (!video || !this.state.engaged) return;
    const cfg = this.cfg;
    const playing = !video.paused && !video.seeking;
    const buffering: string[] = [];
    let worst: number | null = null;
    let nudges = 0;
    let seeks = 0;
    for (const [name, v] of this.audible()) {
      if (v.el.readyState < 3 || v.el.seeking) {
        buffering.push(name);
        continue;
      }
      if (!playing) continue;
      if (v.el.paused) {
        const p = v.el.play();
        if (p && typeof p.catch === 'function') p.catch(() => undefined);
      }
      const drift = v.el.currentTime - video.currentTime;
      worst = worst === null ? Math.abs(drift) : Math.max(worst, Math.abs(drift));
      const c = correction(drift, video.playbackRate, cfg);
      if (c.kind === 'seek') {
        v.el.currentTime = video.currentTime;
        seeks++;
        this.settledAt = this.now() + cfg.settleMs;
      } else {
        if (c.kind === 'nudge') nudges++;
        v.el.playbackRate = c.rate;
      }
    }
    const s = this.state.sync;
    const steady = playing && worst !== null && this.now() >= this.settledAt;
    const samples = s.samples + (steady ? 1 : 0);
    if (steady) this.driftSum += worst! * 1000;
    this.store.setState({
      sync: {
        driftMs: worst === null ? null : Math.round(worst * 1000),
        maxDriftMs: steady ? Math.max(s.maxDriftMs, Math.round(worst! * 1000)) : s.maxDriftMs,
        meanDriftMs: samples ? Math.round((this.driftSum / samples) * 10) / 10 : 0,
        samples,
        nudges: s.nudges + nudges,
        hardSeeks: s.hardSeeks + seeks,
        buffering,
      },
    });
  }
}
