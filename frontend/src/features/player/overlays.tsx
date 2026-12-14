import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';

import { useScreeningPrefs } from '@/features/screening-room/prefs';

import { usePlayer } from './context';

/** Where the picture actually is inside the player box (object-fit: contain letterboxing). */
export interface ContentRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface OverlayDrawArgs {
  t: number;
  /** Canvas size in CSS pixels (the context is already scaled for devicePixelRatio). */
  width: number;
  height: number;
  content: ContentRect;
}

/**
 * A canvas overlay on the video (face boxes + names + emotion chips arrive in P16). Register once at
 * module load; the user switches overlays on/off (F toggles "faces").
 */
export interface OverlayDef {
  id: string;
  label: string;
  shortcut?: string;
  draw: (ctx: CanvasRenderingContext2D, args: OverlayDrawArgs) => void;
}

const registry = new Map<string, OverlayDef>();
const listeners = new Set<() => void>();
let snapshot: OverlayDef[] = [];

export function registerOverlay(def: OverlayDef): () => void {
  registry.set(def.id, def);
  snapshot = [...registry.values()];
  listeners.forEach((l) => l());
  return () => {
    registry.delete(def.id);
    snapshot = [...registry.values()];
    listeners.forEach((l) => l());
  };
}

export function useOverlays(): OverlayDef[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => snapshot,
  );
}

export function contentRect(
  boxW: number,
  boxH: number,
  videoW: number,
  videoH: number,
): ContentRect {
  if (!(videoW > 0 && videoH > 0 && boxW > 0 && boxH > 0)) return { x: 0, y: 0, w: boxW, h: boxH };
  const scale = Math.min(boxW / videoW, boxH / videoH);
  const w = videoW * scale;
  const h = videoH * scale;
  return { x: (boxW - w) / 2, y: (boxH - h) / 2, w, h };
}

/** The canvas overlay slot: draws enabled overlays on every clock tick (only while any is on). */
export function OverlayCanvas({ video }: { video: HTMLVideoElement | null }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const { clock } = usePlayer();
  const overlays = useOverlays();
  const enabled = useScreeningPrefs((s) => s.overlays);
  const active = useMemo(() => overlays.filter((o) => enabled[o.id]), [overlays, enabled]);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !active.length) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    let w = 0;
    let h = 0;
    const resize = () => {
      const dpr = window.devicePixelRatio || 1;
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const unsub = clock.subscribe((t) => {
      ctx.clearRect(0, 0, w, h);
      const content = contentRect(w, h, video?.videoWidth ?? 0, video?.videoHeight ?? 0);
      for (const o of active) {
        ctx.save();
        o.draw(ctx, { t, width: w, height: h, content });
        ctx.restore();
      }
    }, 60);
    return () => {
      unsub();
      ro.disconnect();
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    };
  }, [active, clock, video]);

  return (
    <canvas
      ref={ref}
      aria-hidden
      data-testid="overlay-canvas"
      className="pointer-events-none absolute inset-0 size-full"
    />
  );
}
