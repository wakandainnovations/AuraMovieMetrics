import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useStore } from 'zustand';

import { PlayerController, type PlayerState } from './controller';

const Ctx = createContext<PlayerController | null>(null);

/** One PlayerController per Screening Room (or Timeline lab); children share its clock. */
export function PlayerProvider({
  children,
  fps,
  duration,
  controller,
}: {
  children: ReactNode;
  fps?: number | null;
  duration?: number | null;
  /** Inject a controller (tests, lab); otherwise one is created and destroyed with the tree. */
  controller?: PlayerController;
}) {
  const [own] = useState(
    () => controller ?? new PlayerController({ fps: fps ?? null, duration: duration ?? null }),
  );
  // the Player detaches its element itself; here only the clock loop is stopped on unmount
  useEffect(() => () => own.clock.detach(), [own]);
  useEffect(() => own.setFps(fps), [own, fps]);
  return <Ctx.Provider value={own}>{children}</Ctx.Provider>;
}

export function usePlayer(): PlayerController {
  const c = useContext(Ctx);
  if (!c) throw new Error('usePlayer must be used inside <PlayerProvider>');
  return c;
}

export function usePlayerState<T>(selector: (s: PlayerState) => T): T {
  return useStore(usePlayer().store, selector);
}

/**
 * Current playback time, re-rendering at most `hz` times a second (and immediately on seeks).
 * Panels use 4–10 Hz; anything per-frame should use `useClockEffect` and write to the DOM directly.
 */
export function usePlaybackTime(hz = 4): number {
  const { clock } = usePlayer();
  const [t, setT] = useState(() => clock.now());
  useEffect(() => clock.subscribe(setT, hz), [clock, hz]);
  return t;
}

/** Run `fn(t)` on clock ticks without re-rendering (playhead, timecode text, overlays). */
export function useClockEffect(fn: (t: number) => void, hz = 60): void {
  const { clock } = usePlayer();
  const ref = useRef(fn);
  useLayoutEffect(() => {
    ref.current = fn;
  });
  useEffect(() => clock.subscribe((t) => ref.current(t), hz), [clock, hz]);
}

/** A derived value from playback time that only re-renders when the value itself changes. */
export function usePlaybackDerived<T>(
  fn: (t: number) => T,
  hz = 10,
  deps: unknown[] = [],
  /** Keep the previous value (no re-render) when this says it is unchanged. */
  equal?: (a: T, b: T) => boolean,
): T {
  const { clock } = usePlayer();
  const ref = useRef(fn);
  const eq = useRef(equal);
  useLayoutEffect(() => {
    ref.current = fn;
    eq.current = equal;
  });
  const [v, setV] = useState(() => fn(clock.now()));
  useEffect(
    () =>
      clock.subscribe(
        (t) =>
          setV((prev) => {
            const next = ref.current(t);
            return eq.current?.(prev, next) ? prev : next;
          }),
        hz,
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [clock, hz, ...deps],
  );
  return v;
}
