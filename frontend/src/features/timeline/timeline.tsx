import {
  ChevronDown,
  ChevronRight,
  Eye,
  GripVertical,
  Layers,
  Loader2,
  Maximize2,
  MoreHorizontal,
  RotateCcw,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from 'react';

import {
  IconButton,
  Menu,
  MenuCheckboxItem,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuTrigger,
  Tooltip,
} from '@/components/ui';
import { useClockEffect } from '@/features/player/context';
import type { PlayerController } from '@/features/player/controller';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { TimelineEngine } from './engine';
import { applyOrder, timelineLayoutStore } from './layout-store';
import { span, xToTime, type FollowMode, type PeakLevel } from './math';
import { getTrackType, type TrackDataCtx, type TrackDef } from './registry';
import { drawOverview, drawRuler } from './ruler';
import { thumbAt, type ThumbIndex } from './thumbnails';
import './tracks/types';

export const HEADER_W = 184;
const COLLAPSED_H = 24;
const RULER_H = 26;
const OVERVIEW_H = 14;
const PREVIEW_W = 176;

/** Create (once) the engine for a player; started/stopped with the component. */
export function useTimelineEngine(player: PlayerController): TimelineEngine {
  const [engine] = useState(() => new TimelineEngine(player.clock, () => player.state.playing));
  useEffect(() => {
    engine.start();
    return () => engine.stop();
  }, [engine]);
  useEffect(() => {
    const sync = () => engine.setDuration(player.state.duration);
    sync();
    return player.store.subscribe(sync);
  }, [engine, player]);
  return engine;
}

export interface TimelineProps {
  engine: TimelineEngine;
  tracks: TrackDef[];
  dataCtx: TrackDataCtx;
  /** localStorage namespace for the layout ("screening", "lab"). */
  layoutNs: string;
  thumbs: ThumbIndex | null;
  overviewPeaks: PeakLevel[] | null;
  onSeek: (t: number, opts?: { scrub?: boolean }) => void;
  follow: FollowMode;
  onFollowChange: (f: FollowMode) => void;
  className?: string;
  /** Tracks hidden until the user shows them (P16 presets); default: the track's own flag. */
  defaultHidden?: ((d: TrackDef) => boolean) | undefined;
  /** Order used until the user reorders (P16 presets). */
  defaultOrder?: string[] | undefined;
}

function formatSpan(s: number): string {
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)} s`;
  if (s < 3600) return `${(s / 60).toFixed(s < 600 ? 1 : 0)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

export function Timeline({
  engine,
  tracks,
  dataCtx,
  layoutNs,
  thumbs,
  overviewPeaks,
  onSeek,
  follow,
  onFollowChange,
  className,
  defaultHidden,
  defaultOrder,
}: TimelineProps) {
  const theme = useTheme();
  const useLayout = timelineLayoutStore(layoutNs);
  const layout = useLayout();
  const rootRef = useRef<HTMLElement>(null);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const layerRef = useRef<HTMLDivElement>(null);
  const rulerCanvas = useRef<HTMLCanvasElement>(null);
  const rulerBox = useRef<HTMLDivElement>(null);
  const overviewCanvas = useRef<HTMLCanvasElement>(null);
  const rowEls = useRef(new Map<string, HTMLElement>());
  const hoverEls = useRef<HTMLDivElement[]>([]);
  const previewRef = useRef<HTMLDivElement>(null);
  const previewImg = useRef<HTMLDivElement>(null);
  const previewTime = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const spanRef = useRef<HTMLSpanElement>(null);
  const [drag, setDrag] = useState<{ id: string; target: number } | null>(null);

  useEffect(() => engine.setTheme(theme), [engine, theme]);
  useEffect(() => engine.setFollow(follow), [engine, follow]);
  useEffect(() => engine.setScroller(scrollerRef.current), [engine]);

  // canvas column width
  useEffect(() => {
    const el = layerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => engine.setWidth(el.clientWidth));
    ro.observe(el);
    engine.setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, [engine]);

  // ruler + overview rows (pinned: outside the vertical scroller)
  useEffect(() => {
    const rc = rulerCanvas.current;
    const oc = overviewCanvas.current;
    if (!rc || !oc) return;
    const a = engine.attachRow('__ruler', rc, rc, true);
    const b = engine.attachRow('__overview', oc, oc, true);
    engine.setRowDraw('__ruler', drawRuler);
    return () => {
      a();
      b();
    };
  }, [engine]);
  useEffect(() => {
    engine.setRowDraw('__overview', (rc) => drawOverview(rc, overviewPeaks));
  }, [engine, overviewPeaks]);

  // zoom readout without re-rendering
  useEffect(
    () =>
      engine.onView((v) => {
        if (spanRef.current) spanRef.current.textContent = formatSpan(span(v));
      }),
    [engine],
  );

  // playheads (ruler + tracks) follow the clock imperatively
  const playheadRefs = useCallback(
    (el: HTMLDivElement | null) => {
      if (el) engine.addPlayhead(el);
    },
    [engine],
  );

  // ------------------------------------------------------------------ ordering
  const ids = useMemo(() => tracks.map((t) => t.id), [tracks]);
  const order = useMemo(
    () => applyOrder(ids, layout.order.length ? layout.order : (defaultOrder ?? [])),
    [ids, layout.order, defaultOrder],
  );
  const byId = useMemo(() => new Map(tracks.map((t) => [t.id, t])), [tracks]);
  const isHidden = (d: TrackDef) =>
    layout.hidden[d.id] ?? (defaultHidden ? defaultHidden(d) : (d.defaultHidden ?? false));
  const visible = order.map((id) => byId.get(id)!).filter((d) => d && !isHidden(d));

  const moveBy = (id: string, delta: number) => {
    const vis = visible.map((d) => d.id);
    const i = vis.indexOf(id);
    const target = vis[i + delta];
    if (i < 0 || target === undefined) return;
    layout.move(id, order.indexOf(target), order);
  };

  const startDrag = (id: string, e: ReactPointerEvent) => {
    e.preventDefault();
    const vis = visible.map((d) => d.id);
    const compute = (y: number) => {
      let target = vis.length - 1;
      for (let i = 0; i < vis.length; i++) {
        const r = rowEls.current.get(vis[i]!)?.getBoundingClientRect();
        if (r && y < r.top + r.height / 2) {
          target = i;
          break;
        }
      }
      return target;
    };
    setDrag({ id, target: vis.indexOf(id) });
    const onMove = (ev: PointerEvent) => setDrag({ id, target: compute(ev.clientY) });
    const onUp = (ev: PointerEvent) => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      const t = compute(ev.clientY);
      const targetId = vis[t];
      if (targetId && targetId !== id) layout.move(id, order.indexOf(targetId), order);
      setDrag(null);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  // ------------------------------------------------------------------ pointer: hover, scrub
  const timeAt = (clientX: number) => {
    const r = layerRef.current?.getBoundingClientRect();
    if (!r) return 0;
    const x = Math.min(Math.max(0, clientX - r.left), r.width);
    return Math.min(Math.max(0, xToTime(x, engine.view, r.width)), engine.duration);
  };

  const showHover = (clientX: number, clientY: number, target: EventTarget | null) => {
    const layer = layerRef.current;
    const root = rootRef.current;
    if (!layer || !root) return;
    const r = layer.getBoundingClientRect();
    const x = clientX - r.left;
    if (x < 0 || x > r.width) return hideHover();
    const t = timeAt(clientX);
    for (const el of hoverEls.current) {
      el.style.transform = `translate3d(${x}px,0,0)`;
      el.style.visibility = 'visible';
    }
    const rootR = root.getBoundingClientRect();
    // thumbnail preview above the timeline
    const pv = previewRef.current;
    if (pv) {
      const th = thumbs ? thumbAt(thumbs, t) : null;
      const left = Math.min(
        Math.max(0, r.left - rootR.left + x - PREVIEW_W / 2),
        rootR.width - PREVIEW_W,
      );
      pv.style.transform = `translate3d(${left}px,0,0)`;
      pv.style.visibility = 'visible';
      if (previewTime.current) previewTime.current.textContent = formatTimecode(t);
      const img = previewImg.current;
      if (img) {
        img.style.display = th ? 'block' : 'none';
        if (th) {
          const k = PREVIEW_W / th.w;
          img.style.width = `${th.w}px`;
          img.style.height = `${th.h}px`;
          img.style.backgroundImage = `url("${th.url}")`;
          img.style.backgroundPosition = `-${th.x}px -${th.y}px`;
          img.style.transform = `scale(${k})`;
          img.parentElement!.style.height = `${th.h * k}px`;
        }
      }
    }
    // track tooltip
    const tip = tipRef.current;
    const cell = (target as HTMLElement | null)?.closest?.(
      '[data-track-cell]',
    ) as HTMLElement | null;
    const id = cell?.dataset.trackCell;
    const rd = id ? engine.rowData(id) : null;
    const type = rd?.type ? getTrackType(rd.type) : undefined;
    const text =
      cell && rd && type?.hit
        ? type.hit(
            rd.data,
            rd.opts,
            t,
            clientY - cell.getBoundingClientRect().top,
            cell.clientHeight,
          )
        : null;
    if (tip) {
      if (text) {
        tip.textContent = text;
        tip.style.visibility = 'visible';
        const tw = tip.offsetWidth;
        const left = Math.min(Math.max(0, clientX - rootR.left + 12), rootR.width - tw - 4);
        tip.style.transform = `translate3d(${left}px,${clientY - rootR.top + 14}px,0)`;
      } else tip.style.visibility = 'hidden';
    }
  };

  const hideHover = () => {
    for (const el of hoverEls.current) el.style.visibility = 'hidden';
    if (previewRef.current) previewRef.current.style.visibility = 'hidden';
    if (tipRef.current) tipRef.current.style.visibility = 'hidden';
  };

  const touches = useRef(new Map<number, number>());
  const pinch = useRef<{ dist: number } | null>(null);

  const onPointerDown = (e: ReactPointerEvent<HTMLElement>) => {
    if ((e.target as HTMLElement).closest('[data-track-header],button,[role="menu"]')) return;
    if (e.pointerType === 'touch') {
      touches.current.set(e.pointerId, e.clientX);
      if (touches.current.size === 2) {
        const [a, b] = [...touches.current.values()];
        pinch.current = { dist: Math.abs(a! - b!) || 1 };
        return;
      }
    }
    if (e.button !== 0) return;
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    onSeek(timeAt(e.clientX), { scrub: true });
    const move = (ev: PointerEvent) => {
      if (pinch.current) return;
      onSeek(timeAt(ev.clientX), { scrub: true });
      showHover(ev.clientX, ev.clientY, null);
    };
    const up = (ev: PointerEvent) => {
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('pointercancel', up);
      touches.current.delete(ev.pointerId);
      if (touches.current.size < 2) pinch.current = null;
      if (ev.type === 'pointerup') onSeek(timeAt(ev.clientX));
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
    el.addEventListener('pointercancel', up);
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    if (e.pointerType === 'touch' && touches.current.has(e.pointerId)) {
      touches.current.set(e.pointerId, e.clientX);
      if (pinch.current && touches.current.size === 2) {
        const [a, b] = [...touches.current.values()];
        const dist = Math.abs(a! - b!) || 1;
        engine.zoom(pinch.current.dist / dist, timeAt((a! + b!) / 2));
        pinch.current.dist = dist;
      }
      return;
    }
    if ((e.target as HTMLElement).closest('[data-track-header]')) return hideHover();
    showHover(e.clientX, e.clientY, e.target);
  };

  // wheel: ⌘/Ctrl (and trackpad pinch) zooms at the cursor; horizontal or ⇧ pans; plain vertical
  // wheel scrolls tracks, except over the ruler/overview where it zooms.
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const onWheel = (e: WheelEvent) => {
      const overRuler = !!(e.target as HTMLElement).closest('[data-timeline-ruler]');
      const horizontal = e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY);
      const px = e.deltaMode === 1 ? 16 : 1;
      if (e.ctrlKey || e.metaKey || (overRuler && !horizontal)) {
        e.preventDefault();
        engine.zoom(
          Math.exp(e.deltaY * px * (e.ctrlKey && !e.metaKey ? 0.01 : 0.002)),
          timeAt(e.clientX),
        );
      } else if (horizontal) {
        e.preventDefault();
        const d = e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX;
        engine.pan(d * px * engine.secPerPx);
      }
    };
    root.addEventListener('wheel', onWheel, { passive: false });
    return () => root.removeEventListener('wheel', onWheel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engine]);

  // overview drag: pan the window (or jump there first)
  const onOverviewDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const c = e.currentTarget;
    const r = c.getBoundingClientRect();
    const toT = (cx: number) => ((cx - r.left) / r.width) * engine.duration;
    const t = toT(e.clientX);
    const v = engine.view;
    const w = span(v);
    let offset = t - v.start;
    if (t < v.start || t > v.end) {
      engine.setView({ start: t - w / 2, end: t + w / 2 });
      offset = w / 2;
    }
    c.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => {
      const s = toT(ev.clientX) - offset;
      engine.setView({ start: s, end: s + w });
    };
    const up = () => {
      c.removeEventListener('pointermove', move);
      c.removeEventListener('pointerup', up);
    };
    c.addEventListener('pointermove', move);
    c.addEventListener('pointerup', up);
  };

  // the ruler is the playhead slider for assistive tech; values written at 4 Hz, no re-render
  useClockEffect((t) => {
    const el = rulerBox.current;
    if (!el) return;
    el.setAttribute('aria-valuenow', t.toFixed(1));
    el.setAttribute('aria-valuetext', formatTimecode(t));
  }, 4);

  const hiddenCount = tracks.filter(isHidden).length;

  return (
    <section
      ref={rootRef}
      aria-label="Timeline"
      className={cn('relative flex min-h-0 flex-col bg-surface-1', className)}
      onPointerLeave={hideHover}
    >
      {/* toolbar */}
      <div className="flex h-9 shrink-0 items-center gap-1 border-b border-border px-2">
        <div style={{ width: HEADER_W - 8 }} className="flex items-center gap-1">
          <IconButton label="Zoom out" shortcut="[" size="sm" onClick={() => engine.zoom(1.6)}>
            <ZoomOut aria-hidden />
          </IconButton>
          <IconButton label="Zoom in" shortcut="]" size="sm" onClick={() => engine.zoom(1 / 1.6)}>
            <ZoomIn aria-hidden />
          </IconButton>
          <IconButton label="Fit whole film" shortcut="\" size="sm" onClick={() => engine.fit()}>
            <Maximize2 aria-hidden />
          </IconButton>
          <Tooltip content="Visible span">
            <span
              ref={spanRef}
              data-testid="timeline-span"
              className="tabular ml-1 font-mono text-2xs text-ink-subtle"
            >
              {formatSpan(span(engine.view))}
            </span>
          </Tooltip>
        </div>
        <div className="flex-1" />
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex h-7 items-center gap-1.5 rounded-lg px-2 text-xs text-ink-muted hover:bg-surface-2 hover:text-ink"
            >
              Follow: <span className="text-ink">{follow}</span>
              <ChevronDown aria-hidden className="size-3.5" />
            </button>
          </MenuTrigger>
          <MenuContent>
            <MenuLabel>While playing</MenuLabel>
            <MenuRadioGroup value={follow} onValueChange={(v) => onFollowChange(v as FollowMode)}>
              <MenuRadioItem value="page">Page (flip when the playhead leaves)</MenuRadioItem>
              <MenuRadioItem value="smooth">Smooth (keep the playhead at 30%)</MenuRadioItem>
              <MenuRadioItem value="off">Off</MenuRadioItem>
            </MenuRadioGroup>
          </MenuContent>
        </Menu>
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex h-7 items-center gap-1.5 rounded-lg px-2 text-xs text-ink-muted hover:bg-surface-2 hover:text-ink"
            >
              <Layers aria-hidden className="size-3.5" /> Tracks
              {hiddenCount > 0 && <span className="text-ink-subtle">({hiddenCount} hidden)</span>}
            </button>
          </MenuTrigger>
          <MenuContent className="max-h-96 overflow-y-auto">
            <MenuLabel>Show tracks</MenuLabel>
            {order.map((id) => {
              const d = byId.get(id)!;
              return (
                <MenuCheckboxItem
                  key={id}
                  checked={!isHidden(d)}
                  onCheckedChange={(on) => layout.setHidden(id, !on)}
                  onSelect={(e) => e.preventDefault()}
                >
                  {d.label}
                </MenuCheckboxItem>
              );
            })}
            <MenuSeparator />
            <MenuItem icon={<RotateCcw />} onSelect={() => layout.reset()}>
              Reset layout
            </MenuItem>
          </MenuContent>
        </Menu>
      </div>

      {/* overview + ruler */}
      <div data-timeline-ruler className="shrink-0 border-b border-border">
        <div className="flex">
          <div style={{ width: HEADER_W }} className="shrink-0" />
          <div className="relative min-w-0 flex-1 px-0 py-1">
            <canvas
              ref={overviewCanvas}
              aria-label="Film overview: drag to move the visible window"
              role="img"
              onPointerDown={onOverviewDown}
              className="block w-full cursor-grab rounded active:cursor-grabbing"
              style={{ height: OVERVIEW_H }}
            />
          </div>
        </div>
        <div className="flex" onPointerDown={onPointerDown} onPointerMove={onPointerMove}>
          <div
            style={{ width: HEADER_W }}
            className="flex shrink-0 items-center px-3 text-2xs text-ink-subtle"
          >
            Time
          </div>
          <div
            ref={rulerBox}
            role="slider"
            tabIndex={0}
            aria-label="Playhead"
            aria-valuemin={0}
            aria-valuemax={Math.round(engine.duration)}
            onKeyDown={(e) => {
              // ←/→ (shot jumps) come from the page shortcuts; Home/End work even without them
              if (e.key !== 'Home' && e.key !== 'End') return;
              e.preventDefault();
              onSeek(e.key === 'Home' ? 0 : engine.duration);
            }}
            className="relative min-w-0 flex-1 cursor-pointer overflow-hidden rounded-sm"
          >
            <canvas ref={rulerCanvas} className="block w-full" style={{ height: RULER_H }} />
            <div
              ref={(el) => {
                if (el && !hoverEls.current.includes(el)) hoverEls.current.push(el);
              }}
              className="pointer-events-none invisible absolute inset-y-0 left-0 w-px bg-ink-subtle/60"
            />
            <div
              ref={playheadRefs}
              data-testid="ruler-playhead"
              className="pointer-events-none absolute inset-y-0 left-0 w-0"
            >
              <div className="absolute -left-[5px] top-0 size-0 border-x-[5px] border-t-[7px] border-x-transparent border-t-accent" />
              <div className="absolute -left-px top-0 h-full w-0.5 bg-accent" />
            </div>
          </div>
        </div>
      </div>

      {/* tracks */}
      <div ref={scrollerRef} className="relative min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
        <div
          className="relative"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          style={{ touchAction: 'pan-y' }}
        >
          {visible.map((d, i) => (
            <TrackRow
              key={d.id}
              def={d}
              engine={engine}
              dataCtx={dataCtx}
              collapsed={!!layout.collapsed[d.id]}
              height={layout.heights[d.id] ?? d.height}
              index={i}
              count={visible.length}
              dropBefore={drag !== null && drag.target === i && drag.id !== d.id}
              dragging={drag?.id === d.id}
              registerEl={(el) => {
                if (el) rowEls.current.set(d.id, el);
                else rowEls.current.delete(d.id);
              }}
              onToggleCollapsed={() => layout.toggleCollapsed(d.id)}
              onHide={() => layout.setHidden(d.id, true)}
              onMove={(delta) => moveBy(d.id, delta)}
              onDragStart={(e) => startDrag(d.id, e)}
              onResize={(h) => layout.setHeight(d.id, h)}
            />
          ))}
          {visible.length === 0 && (
            <p className="px-4 py-6 text-sm text-ink-muted">
              No tracks shown. Use <span className="text-ink">Tracks</span> to turn some on.
            </p>
          )}
          <div
            ref={layerRef}
            className="pointer-events-none absolute inset-y-0 right-0 overflow-hidden"
            style={{ left: HEADER_W }}
          >
            <div
              ref={(el) => {
                if (el && !hoverEls.current.includes(el)) hoverEls.current.push(el);
              }}
              className="invisible absolute inset-y-0 left-0 w-px bg-ink-subtle/50"
            />
            <div
              ref={playheadRefs}
              data-testid="timeline-playhead"
              className="absolute inset-y-0 left-0 w-0"
            >
              <div className="absolute -left-px h-full w-0.5 bg-accent shadow-glow" />
            </div>
          </div>
        </div>
      </div>

      {/* hover preview (above the timeline) + tooltip */}
      <div
        ref={previewRef}
        aria-hidden
        data-testid="thumb-preview"
        className="pointer-events-none invisible absolute bottom-full left-0 z-raised mb-2 overflow-hidden rounded-lg bg-surface-3 shadow-3 ring-1 ring-border"
        style={{ width: PREVIEW_W }}
      >
        <div className="relative overflow-hidden" style={{ height: (PREVIEW_W * 9) / 16 }}>
          <div ref={previewImg} className="absolute left-0 top-0 origin-top-left bg-no-repeat" />
        </div>
        <span
          ref={previewTime}
          className="tabular block px-2 py-1 text-center font-mono text-2xs text-ink"
        />
      </div>
      <div
        ref={tipRef}
        role="tooltip"
        className="pointer-events-none invisible absolute left-0 top-0 z-tooltip max-w-xs rounded-md bg-surface-3 px-2 py-1 text-2xs text-ink shadow-2 ring-1 ring-border"
      />
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
interface TrackRowProps {
  def: TrackDef;
  engine: TimelineEngine;
  dataCtx: TrackDataCtx;
  collapsed: boolean;
  height: number;
  index: number;
  count: number;
  dropBefore: boolean;
  dragging: boolean;
  registerEl: (el: HTMLElement | null) => void;
  onToggleCollapsed: () => void;
  onHide: () => void;
  onMove: (delta: number) => void;
  onDragStart: (e: ReactPointerEvent) => void;
  onResize: (h: number) => void;
}

function TrackRow({
  def,
  engine,
  dataCtx,
  collapsed,
  height,
  index,
  count,
  dropBefore,
  dragging,
  registerEl,
  onToggleCollapsed,
  onHide,
  onMove,
  onDragStart,
  onResize,
}: TrackRowProps) {
  const res = def.useData(dataCtx);
  const [canvas, setCanvas] = useState<HTMLCanvasElement | null>(null);
  const [rowEl, setRowEl] = useState<HTMLElement | null>(null);
  const empty = res.status === 'empty' && def.hideWhenEmpty !== false;

  useEffect(() => {
    if (!canvas || !rowEl) return;
    return engine.attachRow(def.id, canvas, rowEl);
  }, [engine, def.id, canvas, rowEl]);

  useEffect(() => {
    if (canvas && res.status === 'ready' && res.data != null)
      engine.setRowData(def.id, def.type, res.data, def.options);
  }, [engine, canvas, def, res.status, res.data]);

  useEffect(() => {
    if (canvas) engine.invalidate(def.id);
  }, [engine, canvas, def.id, collapsed, height]);

  if (empty) return null;
  const Icon = def.icon;
  const h = collapsed ? COLLAPSED_H : height;

  const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const y0 = e.clientY;
    const h0 = height;
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => onResize(h0 + ev.clientY - y0);
    const up = () => {
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
  };

  return (
    <div
      ref={(el) => {
        setRowEl(el);
        registerEl(el);
      }}
      data-track-id={def.id}
      className={cn(
        'relative flex border-b border-border/70',
        dragging && 'opacity-50',
        dropBefore &&
          'before:absolute before:inset-x-0 before:-top-px before:z-raised before:h-0.5 before:bg-accent',
      )}
      style={{ height: h }}
    >
      <div
        data-track-header
        style={{ width: HEADER_W }}
        className="group/header flex shrink-0 items-start gap-0.5 border-r border-border bg-surface-1 py-1 pl-0.5 pr-1"
      >
        <button
          type="button"
          aria-label={`Move ${def.label} (↑/↓ or drag)`}
          title="Drag or use ↑/↓ to reorder"
          className="grid h-5 w-4 shrink-0 cursor-grab place-items-center rounded text-ink-subtle opacity-60 hover:bg-surface-2 hover:text-ink group-hover/header:opacity-100 active:cursor-grabbing"
          onPointerDown={onDragStart}
          onKeyDown={(e) => {
            if (e.key === 'ArrowUp' && index > 0) {
              e.preventDefault();
              e.stopPropagation();
              onMove(-1);
            } else if (e.key === 'ArrowDown' && index < count - 1) {
              e.preventDefault();
              e.stopPropagation();
              onMove(1);
            }
          }}
        >
          <GripVertical aria-hidden className="size-3.5" />
        </button>
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${def.label}`}
          onClick={onToggleCollapsed}
          className="grid size-5 shrink-0 place-items-center rounded text-ink-muted hover:bg-surface-2 hover:text-ink"
        >
          {collapsed ? (
            <ChevronRight aria-hidden className="size-3.5" />
          ) : (
            <ChevronDown aria-hidden className="size-3.5" />
          )}
        </button>
        <div className="min-w-0 flex-1 pt-px">
          <p className="flex items-center gap-1.5 truncate text-xs font-medium text-ink">
            {Icon && <Icon aria-hidden className="size-3.5 shrink-0 text-ink-muted" />}
            <span className="truncate">{def.label}</span>
          </p>
          {!collapsed && h >= 40 && res.note && (
            <p className="truncate text-2xs text-ink-subtle">{res.note}</p>
          )}
        </div>
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              aria-label={`${def.label} options`}
              className="grid size-5 shrink-0 place-items-center rounded text-ink-subtle opacity-0 hover:bg-surface-2 hover:text-ink focus-visible:opacity-100 group-hover/header:opacity-100 data-[state=open]:opacity-100"
            >
              <MoreHorizontal aria-hidden className="size-3.5" />
            </button>
          </MenuTrigger>
          <MenuContent align="start">
            <MenuItem icon={<Eye />} onSelect={onHide}>
              Hide track
            </MenuItem>
            <MenuItem disabled={index === 0} onSelect={() => onMove(-1)}>
              Move up
            </MenuItem>
            <MenuItem disabled={index === count - 1} onSelect={() => onMove(1)}>
              Move down
            </MenuItem>
            <MenuItem onSelect={() => onResize(def.height)}>Reset height</MenuItem>
          </MenuContent>
        </Menu>
      </div>
      <div data-track-cell={def.id} className="relative min-w-0 flex-1 cursor-pointer">
        <canvas
          ref={setCanvas}
          aria-label={`${def.label} track`}
          role="img"
          className={cn('block size-full', collapsed && 'hidden')}
        />
        {res.status === 'loading' && (
          <div className="absolute inset-0 flex items-center gap-2 px-3 text-2xs text-ink-subtle">
            <Loader2 aria-hidden className="size-3 animate-spin" /> Loading…
          </div>
        )}
        {res.status === 'error' && (
          <p className="absolute inset-0 flex items-center px-3 text-2xs text-bad">
            Could not load this track.
          </p>
        )}
        {res.status === 'empty' && (
          <p className="absolute inset-0 flex items-center px-3 text-2xs text-ink-subtle">
            {res.note ?? 'No data yet.'}
          </p>
        )}
      </div>
      {!collapsed && (
        <div
          aria-hidden
          onPointerDown={startResize}
          className="absolute inset-x-0 -bottom-0.5 z-raised h-1.5 cursor-row-resize"
        />
      )}
    </div>
  );
}
