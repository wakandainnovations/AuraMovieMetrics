/**
 * The subset of HTMLMediaElement the player uses. A real <video> satisfies it; `SyntheticMedia` is a
 * wall-clock stand-in (no decoding) for the Timeline lab, perf checks and unit tests.
 */
export interface MediaLike extends EventTarget {
  currentTime: number;
  readonly duration: number;
  readonly paused: boolean;
  readonly seeking: boolean;
  readonly ended: boolean;
  playbackRate: number;
  volume: number;
  muted: boolean;
  play(): Promise<void> | void;
  pause(): void;
}

/** Plays a timeline of `duration` seconds against performance.now(). Fires the media events. */
export class SyntheticMedia extends EventTarget implements MediaLike {
  private base = 0;
  private wallStart = 0;
  private _paused = true;
  private _rate = 1;
  volume = 1;
  muted = false;
  readonly seeking = false;

  constructor(
    public readonly duration: number,
    private readonly nowFn: () => number = () => performance.now(),
  ) {
    super();
    queueMicrotask(() => {
      this.emit('loadedmetadata');
      this.emit('durationchange');
      this.emit('canplay');
    });
  }

  get paused() {
    return this._paused;
  }
  get ended() {
    return this.currentTime >= this.duration;
  }

  get currentTime(): number {
    if (this._paused) return this.base;
    const t = this.base + ((this.nowFn() - this.wallStart) / 1000) * this._rate;
    if (t >= this.duration) {
      this.base = this.duration;
      this._paused = true;
      queueMicrotask(() => {
        this.emit('pause');
        this.emit('ended');
      });
      return this.duration;
    }
    return Math.max(0, t);
  }

  set currentTime(t: number) {
    this.base = Math.min(Math.max(0, t), this.duration);
    this.wallStart = this.nowFn();
    this.emit('seeking');
    queueMicrotask(() => {
      this.emit('seeked');
      this.emit('timeupdate');
    });
  }

  get playbackRate() {
    return this._rate;
  }
  set playbackRate(r: number) {
    this.base = this.currentTime;
    this.wallStart = this.nowFn();
    this._rate = r;
    this.emit('ratechange');
  }

  play() {
    if (!this._paused) return;
    if (this.base >= this.duration) this.base = 0;
    this.wallStart = this.nowFn();
    this._paused = false;
    this.emit('play');
    this.emit('playing');
  }

  pause() {
    if (this._paused) return;
    this.base = this.currentTime;
    this._paused = true;
    this.emit('pause');
  }

  private emit(type: string) {
    this.dispatchEvent(new Event(type));
  }
}
