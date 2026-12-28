import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

/** One player in a synced set: a stretch of a file, and its moment that lines up with the others. */
export interface SyncItem {
  id: string;
  /** Where the stretch starts in the file, and how long it is. */
  start: number;
  duration: number;
  /** Seconds into the stretch that sit at time 0. */
  anchor: number;
}

/** The shared time range: from the earliest start to the latest end. */
export function syncRange(items: readonly SyncItem[]): [number, number] {
  if (!items.length) return [0, 0];
  return [
    Math.min(...items.map((i) => 0 - i.anchor)),
    Math.max(...items.map((i) => i.duration - i.anchor)),
  ];
}

/** Position in the file at shared time t, and whether the stretch covers t. */
export function itemTime(i: SyncItem, t: number): { at: number; inside: boolean } {
  const local = t + i.anchor;
  return {
    at: i.start + Math.max(0, Math.min(i.duration, local)),
    inside: local >= 0 && local < i.duration,
  };
}

const TICK_MS = 100;
const MAX_DRIFT_S = 0.12;

/** Play several media elements against one clock. A player that drifts is pulled back; one whose
 * stretch has not begun or is over waits on its first or last frame. */
export function useSyncedPlayers(items: readonly SyncItem[]) {
  const els = useRef(new Map<string, HTMLMediaElement>());
  const [lo, hi] = syncRange(items);
  const [t, setT] = useState(lo);
  const [playing, setPlaying] = useState(false);
  const clock = useRef({ t: lo, wall: 0 });
  const live = useRef(items);
  useLayoutEffect(() => {
    live.current = items;
  });

  const place = useCallback((time: number, run: boolean) => {
    for (const item of live.current) {
      const el = els.current.get(item.id);
      if (!el) continue;
      const { at, inside } = itemTime(item, time);
      const go = run && inside;
      if (Math.abs(el.currentTime - at) > (go ? MAX_DRIFT_S : 0.01)) el.currentTime = at;
      if (go && el.paused) void el.play()?.catch(() => undefined);
      if (!go && !el.paused) el.pause();
    }
  }, []);

  const seek = useCallback(
    (time: number) => {
      const [a, b] = syncRange(live.current);
      const next = Math.max(a, Math.min(b, time));
      clock.current = { t: next, wall: performance.now() };
      setT(next);
      place(next, playing);
    },
    [place, playing],
  );

  // another alignment or another set of clips: start over from the earliest frame
  const key = items.map((i) => `${i.id}:${i.start}:${i.anchor}`).join('|');
  useEffect(() => {
    const [a] = syncRange(live.current);
    clock.current = { t: a, wall: performance.now() };
    setT(a);
    setPlaying(false);
    place(a, false);
  }, [key, place]);

  useEffect(() => {
    if (!playing) return;
    clock.current.wall = performance.now();
    const id = window.setInterval(() => {
      const now = performance.now();
      const next = clock.current.t + (now - clock.current.wall) / 1000;
      const [, end] = syncRange(live.current);
      clock.current = { t: Math.min(end, next), wall: now };
      setT(clock.current.t);
      place(clock.current.t, next < end);
      if (next >= end) setPlaying(false);
    }, TICK_MS);
    return () => window.clearInterval(id);
  }, [playing, place]);

  const toggle = useCallback(() => {
    const [a, b] = syncRange(live.current);
    if (!playing && clock.current.t >= b - 0.05) clock.current.t = a;
    clock.current.wall = performance.now();
    place(clock.current.t, !playing); // inside the click, so the browser allows sound
    setPlaying(!playing);
  }, [place, playing]);

  const ref = useCallback(
    (id: string) => (el: HTMLMediaElement | null) => {
      if (el) els.current.set(id, el);
      else els.current.delete(id);
    },
    [],
  );
  return { t, lo, hi, playing, toggle, seek, ref };
}
