/** Shape of the Timeline lab's test hook (src/pages/dev-timeline), as e2e/perf.spec.ts uses it. */
interface TimelineLabHook {
  tracks: number;
  player: { play(): void; pause(): void; seek(t: number): void };
  engine: {
    setView(v: { start: number; end: number }, animate?: boolean): void;
    fit(): void;
    invalidate(): void;
    drawNow(): void;
    stats: { maxDrawMs: number; lastDrawMs: number; rowsDrawn: number };
  };
}

interface Window {
  __timelineLab?: TimelineLabHook;
}
