import { expect, test, type Page } from '@playwright/test';

/* 60 fps playhead with 12 tracks on a 3 h film (Timeline lab, /dev/timeline). */

async function record(page: Page, ms: number) {
  return page.evaluate(async (dur) => {
    const lab = window.__timelineLab!;
    lab.engine.stats.maxDrawMs = 0;
    const deltas: number[] = [];
    let last = performance.now();
    await new Promise<void>((resolve) => {
      const end = last + dur;
      const loop = (ts: number) => {
        deltas.push(ts - last);
        last = ts;
        if (ts < end) requestAnimationFrame(loop);
        else resolve();
      };
      requestAnimationFrame(loop);
    });
    deltas.shift();
    const s = [...deltas].sort((a, b) => a - b);
    const mean = deltas.reduce((a, b) => a + b, 0) / deltas.length;
    return {
      fps: 1000 / mean,
      p95: s[Math.floor(s.length * 0.95)]!,
      worst: s[s.length - 1]!,
      over20: deltas.filter((d) => d > 20).length,
      frames: deltas.length,
      maxDrawMs: lab.engine.stats.maxDrawMs,
      lastDrawMs: lab.engine.stats.lastDrawMs,
      rows: lab.engine.stats.rowsDrawn,
      tracks: lab.tracks,
    };
  }, ms);
}

test.describe.configure({ mode: 'serial' });

test('playhead holds ~60 fps with 12 tracks on a 3 h film', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto('/dev/timeline');
  await expect.poll(() => page.evaluate(() => !!window.__timelineLab)).toBe(true);
  // a 10 min window in the middle of the film; let tiles load
  await page.evaluate(() => {
    const { engine, player } = window.__timelineLab!;
    engine.setView({ start: 5000, end: 5600 }, false);
    player.seek(5100);
  });
  await page.waitForTimeout(800);

  // 1. page follow: only the playhead moves between flips
  await page.evaluate(() => window.__timelineLab!.player.play());
  const page1 = await record(page, 3000);
  // 2. smooth follow (worst case): every track redraws every frame
  await page.getByRole('button', { name: /Follow:/ }).click();
  await page.getByRole('menuitemradio', { name: /Smooth/ }).click();
  const smooth = await record(page, 3000);
  await page.evaluate(() => window.__timelineLab!.player.pause());
  console.log(`perf page-follow ${JSON.stringify(page1)}`);
  console.log(`perf smooth-follow ${JSON.stringify(smooth)}`);

  expect(page1.tracks).toBeGreaterThanOrEqual(10);
  for (const r of [page1, smooth]) {
    expect(r.fps).toBeGreaterThan(55);
    expect(r.p95).toBeLessThan(20);
  }
  expect(smooth.maxDrawMs).toBeLessThan(12); // all 12 tracks + ruler + overview in one frame

  // whole film in view (most items on screen): a full redraw of every row
  const full = await page.evaluate(async () => {
    const { engine } = window.__timelineLab!;
    engine.fit();
    await new Promise((r) => setTimeout(r, 500)); // overview tiles
    const times: number[] = [];
    for (let i = 0; i < 20; i++) {
      engine.invalidate();
      const t0 = performance.now();
      engine.drawNow();
      times.push(performance.now() - t0);
    }
    return { median: times.sort((a, b) => a - b)[10]!, rows: engine.stats.rowsDrawn };
  });
  console.log(`perf full-film redraw ${JSON.stringify(full)}`);
  expect(full.median).toBeLessThan(12);
});
