import type { MediaLike } from './media';

type Listener = (t: number) => void;
type Driver = (ts: number) => void;

interface Sub {
  cb: Listener;
  interval: number;
  last: number;
  lastT: number;
}

const DISCRETE_EVENTS = [
  'seeking',
  'seeked',
  'timeupdate',
  'loadedmetadata',
  'durationchange',
  'pause',
  'ended',
  'emptied',
] as const;

/**
 * The one source of playback time. Runs a single requestAnimationFrame loop while the media plays
 * (or a driver such as reverse shuttle is active) and fans the time out to subscribers at their own
 * rate: the playhead at 60 Hz, panels at 4–10 Hz. Nothing here touches React, so the playhead
 * moves without re-rendering components each frame. Seeks and pauses notify everyone immediately.
 */
export class PlaybackClock {
  private media: MediaLike | null = null;
  private subs = new Set<Sub>();
  private drivers = new Set<Driver>();
  private raf = 0;
  private detachFns: (() => void)[] = [];
  /** Frames rendered by the loop (for the Debug panel's fps meter). */
  frames = 0;

  get attached(): MediaLike | null {
    return this.media;
  }

  attach(media: MediaLike | null): void {
    this.detach();
    this.media = media;
    if (!media) return;
    const onDiscrete = () => {
      this.notify(true);
      this.ensureLoop();
    };
    const onPlay = () => this.ensureLoop();
    for (const ev of DISCRETE_EVENTS) media.addEventListener(ev, onDiscrete);
    media.addEventListener('play', onPlay);
    media.addEventListener('playing', onPlay);
    this.detachFns.push(() => {
      for (const ev of DISCRETE_EVENTS) media.removeEventListener(ev, onDiscrete);
      media.removeEventListener('play', onPlay);
      media.removeEventListener('playing', onPlay);
    });
    this.notify(true);
    this.ensureLoop();
  }

  detach(): void {
    for (const f of this.detachFns.splice(0)) f();
    this.media = null;
    cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  now(): number {
    const t = this.media?.currentTime ?? 0;
    return Number.isFinite(t) ? t : 0;
  }

  /** Call `cb(t)` at most `hz` times a second while time changes (and on every seek/pause). */
  subscribe(cb: Listener, hz = 60): () => void {
    const sub: Sub = { cb, interval: hz >= 60 ? 0 : 1000 / hz, last: -Infinity, lastT: NaN };
    this.subs.add(sub);
    sub.lastT = this.now();
    cb(sub.lastT);
    this.ensureLoop();
    return () => {
      this.subs.delete(sub);
    };
  }

  /** Run `fn` every frame until removed (reverse shuttle, scrubbing, smooth follow). */
  addDriver(fn: Driver): () => void {
    this.drivers.add(fn);
    this.ensureLoop();
    return () => {
      this.drivers.delete(fn);
    };
  }

  /** Push the current time to every subscriber now (e.g. after a programmatic seek). */
  notify(force = false, ts = performance.now()): void {
    const t = this.now();
    for (const s of this.subs) {
      if (!force && (t === s.lastT || ts - s.last < s.interval)) continue;
      s.last = ts;
      s.lastT = t;
      s.cb(t);
    }
  }

  private running(): boolean {
    const m = this.media;
    return this.drivers.size > 0 || (!!m && !m.paused && !m.ended);
  }

  private ensureLoop(): void {
    if (this.raf || !this.running()) return;
    this.raf = requestAnimationFrame(this.loop);
  }

  private loop = (ts: number): void => {
    this.raf = 0;
    this.frames++;
    for (const d of this.drivers) d(ts);
    this.notify(false, ts);
    if (this.running()) this.raf = requestAnimationFrame(this.loop);
  };
}
