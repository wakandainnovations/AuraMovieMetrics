import type { Theme } from '@/design/emotions';
import type { PlaybackClock } from '@/features/player/clock';

import {
  clampViewport,
  followViewport,
  span,
  timeToX,
  zoomAround,
  type FollowMode,
  type Viewport,
} from './math';
import { getTrackType, palette, type RenderCtx } from './registry';

export type DrawFn = (rc: RenderCtx) => void;

interface Row {
  id: string;
  canvas: HTMLCanvasElement;
  /** Element whose position decides visibility inside the scroller (the row). */
  el: HTMLElement;
  /** Rows outside the scroller (ruler, overview) are always visible. */
  pinned: boolean;
  type: string | null;
  draw: DrawFn | null;
  data: unknown;
  opts: unknown;
  version: number;
  drawnKey: string;
}

const MANUAL_GRACE_MS = 2500;

/**
 * Imperative timeline renderer. React owns the DOM structure (rows, headers, menus); the engine
 * owns pixels: it redraws a row's canvas only when that row is visible and its view, size, theme or
 * data changed, and it moves the playhead by CSS transform from the playback clock (60 Hz, no React
 * renders). With `page` follow, tracks redraw only when the playhead flips a page.
 */
export class TimelineEngine {
  view: Viewport = { start: 0, end: 1 };
  duration = 0;
  width = 0;
  theme: Theme = 'dark';
  follow: FollowMode = 'page';
  /** Last draw cost, for the Debug panel. */
  stats = { lastDrawMs: 0, maxDrawMs: 0, draws: 0, rowsDrawn: 0 };

  private rows = new Map<string, Row>();
  private raf = 0;
  private viewListeners = new Set<(v: Viewport) => void>();
  private playheads = new Set<HTMLElement>();
  private scroller: HTMLElement | null = null;
  private unsubClock: (() => void) | null = null;
  private lastManual = -Infinity;
  private lastT = 0;

  constructor(
    private readonly clock: PlaybackClock,
    private readonly isPlaying: () => boolean = () => false,
  ) {}

  // ------------------------------------------------------------------ lifecycle
  start(): void {
    this.unsubClock?.();
    this.unsubClock = this.clock.subscribe((t) => this.onTime(t), 60);
  }

  /** Stop listening to the clock. Rows/playheads stay registered (their owners remove them), so
   * a StrictMode remount that calls start() again keeps working. */
  stop(): void {
    this.unsubClock?.();
    this.unsubClock = null;
    cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  // ------------------------------------------------------------------ view
  setDuration(d: number): void {
    if (!(d > 0) || d === this.duration) return;
    const first = this.duration === 0;
    this.duration = d;
    this.applyView(first ? { start: 0, end: d } : this.view);
  }

  /** User-initiated view change (zoom, pan): suspends follow briefly. */
  setView(v: Viewport, manual = true): void {
    if (manual) this.lastManual = performance.now();
    this.applyView(v);
  }

  private applyView(v: Viewport): void {
    const c = clampViewport(v, this.duration);
    if (c.start === this.view.start && c.end === this.view.end) return;
    this.view = c;
    this.viewListeners.forEach((l) => l(c));
    this.positionPlayheads(this.lastT);
    this.schedule();
  }

  zoom(factor: number, anchor?: number): void {
    const t = this.lastT;
    const a =
      anchor ??
      (t >= this.view.start && t <= this.view.end ? t : (this.view.start + this.view.end) / 2);
    this.setView(zoomAround(this.view, factor, a, this.duration));
  }

  pan(dt: number): void {
    this.setView({ start: this.view.start + dt, end: this.view.end + dt });
  }

  fit(): void {
    this.setView({ start: 0, end: this.duration });
  }

  onView(fn: (v: Viewport) => void): () => void {
    this.viewListeners.add(fn);
    return () => this.viewListeners.delete(fn);
  }

  setWidth(w: number): void {
    const width = Math.max(0, Math.floor(w));
    if (width === this.width) return;
    this.width = width;
    this.positionPlayheads(this.lastT);
    this.schedule();
  }

  setFollow(mode: FollowMode): void {
    this.follow = mode;
  }

  setTheme(theme: Theme): void {
    if (theme === this.theme) return;
    this.theme = theme;
    this.schedule();
  }

  // ------------------------------------------------------------------ rows
  attachRow(id: string, canvas: HTMLCanvasElement, el: HTMLElement, pinned = false): () => void {
    const prev = this.rows.get(id);
    this.rows.set(id, {
      id,
      canvas,
      el,
      pinned,
      type: prev?.type ?? null,
      draw: prev?.draw ?? null,
      data: prev?.data,
      opts: prev?.opts,
      version: (prev?.version ?? 0) + 1,
      drawnKey: '',
    });
    this.schedule();
    return () => {
      if (this.rows.get(id)?.canvas === canvas) this.rows.delete(id);
    };
  }

  setRowData(id: string, type: string, data: unknown, opts?: unknown): void {
    const row = this.rows.get(id);
    if (!row) return;
    row.type = type;
    row.draw = null;
    row.data = data;
    row.opts = opts;
    row.version++;
    this.schedule();
  }

  setRowDraw(id: string, draw: DrawFn): void {
    const row = this.rows.get(id);
    if (!row) return;
    row.draw = draw;
    row.type = null;
    row.version++;
    this.schedule();
  }

  /** Redraw one row (or all): new tiles/images arrived. */
  invalidate(id?: string): void {
    if (id) {
      const r = this.rows.get(id);
      if (r) r.version++;
    } else for (const r of this.rows.values()) r.version++;
    this.schedule();
  }

  rowData(id: string): { type: string | null; data: unknown; opts: unknown } | null {
    const r = this.rows.get(id);
    return r ? { type: r.type, data: r.data, opts: r.opts } : null;
  }

  setScroller(el: HTMLElement | null): () => void {
    this.scroller = el;
    if (!el) return () => undefined;
    const onScroll = () => this.schedule();
    el.addEventListener('scroll', onScroll, { passive: true });
    return () => el.removeEventListener('scroll', onScroll);
  }

  // ------------------------------------------------------------------ playhead
  addPlayhead(el: HTMLElement): () => void {
    this.playheads.add(el);
    this.positionPlayheads(this.lastT);
    return () => this.playheads.delete(el);
  }

  private onTime(t: number): void {
    this.lastT = t;
    if (
      this.isPlaying() &&
      this.follow !== 'off' &&
      performance.now() - this.lastManual > MANUAL_GRACE_MS
    ) {
      const next = followViewport(this.view, t, this.follow, this.duration);
      if (next !== this.view) this.applyView(next);
    }
    this.positionPlayheads(t);
  }

  get time(): number {
    return this.lastT;
  }

  private positionPlayheads(t: number): void {
    const x = timeToX(t, this.view, this.width);
    const inView = t >= this.view.start && t <= this.view.end && this.width > 0;
    for (const el of this.playheads) {
      el.style.transform = `translate3d(${x.toFixed(2)}px,0,0)`;
      el.style.visibility = inView ? 'visible' : 'hidden';
    }
  }

  // ------------------------------------------------------------------ drawing
  private schedule(): void {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      this.drawNow();
    });
  }

  private isVisible(row: Row): boolean {
    if (row.pinned || !this.scroller) return true;
    if (!row.el.isConnected || row.canvas.clientHeight === 0) return false;
    const top = row.el.offsetTop;
    const bottom = top + row.el.offsetHeight;
    const st = this.scroller.scrollTop;
    return bottom >= st - 40 && top <= st + this.scroller.clientHeight + 40;
  }

  /** Draw every visible stale row now (normally called from rAF). */
  drawNow(): void {
    const t0 = performance.now();
    let n = 0;
    const colors = palette(this.theme);
    const dpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1;
    const viewKey = `${this.view.start}|${this.view.end}|${this.width}|${this.theme}|${dpr}`;
    for (const row of this.rows.values()) {
      if (!row.draw && !row.type) continue;
      if (!this.isVisible(row)) continue;
      const h = row.canvas.clientHeight;
      const w = this.width || row.canvas.clientWidth;
      const key = `${viewKey}|${h}|${row.version}`;
      if (key === row.drawnKey || w === 0 || h === 0) continue;
      row.drawnKey = key;
      const pw = Math.round(w * dpr);
      const ph = Math.round(h * dpr);
      if (row.canvas.width !== pw) row.canvas.width = pw;
      if (row.canvas.height !== ph) row.canvas.height = ph;
      const ctx = row.canvas.getContext('2d');
      if (!ctx) continue;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const rc: RenderCtx = {
        ctx,
        width: w,
        height: h,
        view: this.view,
        duration: this.duration,
        colors,
        invalidate: () => this.invalidate(row.id),
      };
      try {
        if (row.draw) row.draw(rc);
        else getTrackType(row.type!)?.draw(rc, row.data, row.opts);
      } catch (err) {
        console.error(`timeline: track ${row.id} failed to draw`, err);
      }
      n++;
    }
    const ms = performance.now() - t0;
    if (n) {
      this.stats.lastDrawMs = ms;
      this.stats.maxDrawMs = Math.max(this.stats.maxDrawMs, ms);
      this.stats.draws++;
      this.stats.rowsDrawn = n;
    }
  }

  /** Seconds per CSS pixel at the current zoom. */
  get secPerPx(): number {
    return span(this.view) / (this.width || 1);
  }
}
