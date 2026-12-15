import { expect, test, type Page } from '@playwright/test';

/* Screening Room (P04) on the mock API + generated demo media (e2e/make-demo-media.mjs):
 * a 9240 s, 24 fps test-pattern proxy for mock movie #1. */

const FPS = 24;

const videoTime = (page: Page) =>
  page.getByTestId('screening-video').evaluate((v: HTMLVideoElement) => v.currentTime);

/** Playhead x vs the x the current video time should map to (px, inside the track column). */
async function playheadSync(page: Page) {
  return page.evaluate(() => {
    const ph = document.querySelector('[data-testid=timeline-playhead]')!;
    const layer = ph.parentElement!.getBoundingClientRect();
    const x = ph.getBoundingClientRect().left - layer.left;
    return { x, width: layer.width, visible: getComputedStyle(ph).visibility === 'visible' };
  });
}

async function open(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/movies/1/screening');
  await expect(page.getByTestId('screening-room')).toBeVisible();
  const video = page.getByTestId('screening-video');
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 })
    .toBeGreaterThanOrEqual(2);
  return errors;
}

test('screening room: tracks, seek + playhead sync, frames, shots, playback', async ({ page }) => {
  const errors = await open(page);
  const tl = page
    .getByRole('region', { name: 'Timeline' })
    .or(page.locator('section[aria-label=Timeline]'));
  for (const name of [
    'Scenes',
    'Shots',
    'Chapters',
    'Filmstrip',
    'Waveform',
    'Subtitles',
    'emotion.audience',
  ])
    await expect(tl.getByText(name, { exact: true }).first()).toBeVisible();

  // click the ruler at 25% → seek to a quarter of the film, frame-snapped
  const ruler = page.getByRole('slider', { name: 'Playhead' });
  const box = (await ruler.boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.25, box.y + 8);
  await expect.poll(() => videoTime(page)).toBeGreaterThan(9240 * 0.24);
  const t = await videoTime(page);
  expect(Math.abs(t - 9240 * 0.25)).toBeLessThan(9240 / box.width + 0.1);
  expect(Math.abs(((t * FPS) % 1) - 0.5)).toBeLessThan(0.01); // mid-frame target
  const s1 = await playheadSync(page);
  expect(s1.visible).toBe(true);
  expect(Math.abs(s1.x - (t / 9240) * s1.width)).toBeLessThan(1.5);

  // frame stepping
  await page.keyboard.press('Home');
  for (let i = 0; i < 5; i++) await page.keyboard.press('.');
  await expect.poll(() => videoTime(page)).toBeCloseTo(5.5 / FPS, 3);
  await expect(page.getByTestId('current-timecode')).toHaveText('0:00:00:05');
  await page.keyboard.press(',');
  await expect.poll(() => videoTime(page)).toBeCloseTo(4.5 / FPS, 3);

  // → jumps to the next shot boundary (snapped to its frame)
  const shots = await page.evaluate(async () => {
    const r = await fetch('/api/movies/1/segments?kinds=shot');
    return ((await r.json()).kinds.shot.items as { start_s: number }[]).map((s) => s.start_s);
  });
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect
    .poll(async () => Math.abs((await videoTime(page)) - shots[2]!))
    .toBeLessThan(1 / FPS);

  // play ~1.5 s: time advances and the playhead tracks it
  await page.keyboard.press('Space');
  await page.waitForTimeout(1500);
  const during = await page.evaluate(() => {
    const v = document.querySelector('video')!;
    const ph = document.querySelector('[data-testid=timeline-playhead]')!;
    const layer = ph.parentElement!.getBoundingClientRect();
    return {
      t: v.currentTime,
      x: ph.getBoundingClientRect().left - layer.left,
      w: layer.width,
      paused: v.paused,
    };
  });
  expect(during.paused).toBe(false);
  expect(during.t).toBeGreaterThan(shots[2]! + 0.8);
  expect(Math.abs(during.x - (during.t / 9240) * during.w)).toBeLessThan(2);
  await page.keyboard.press('k');
  await expect
    .poll(() => page.getByTestId('screening-video').evaluate((v: HTMLVideoElement) => v.paused))
    .toBe(true);

  // L twice → 2× shuttle indicator
  await page.keyboard.press('l');
  await page.keyboard.press('l');
  await expect(page.getByRole('status').filter({ hasText: '2×' })).toBeVisible();
  await page.keyboard.press('k');
  expect(errors).toEqual([]);
});

test('timeline zooms from the full film to a 2 s window, with hover previews', async ({ page }) => {
  await open(page);
  const span = page.getByTestId('timeline-span');
  await expect(span).toHaveText('2.6 h');
  await page.keyboard.press('Home');
  for (let i = 0; i < 20; i++) await page.keyboard.press(']');
  await expect(span).toHaveText('2.0 s');
  // the playhead stays in view while zoomed in and still matches the time
  const s = await page.evaluate(() => {
    const ph = document.querySelector('[data-testid=timeline-playhead]')!;
    return getComputedStyle(ph).visibility;
  });
  expect(s).toBe('visible');
  await page.keyboard.press('\\');
  await expect(span).toHaveText('2.6 h');

  // hover the ruler → thumbnail preview with a timecode
  const ruler = page.getByRole('slider', { name: 'Playhead' });
  const box = (await ruler.boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.5, box.y + 8);
  const preview = page.getByTestId('thumb-preview');
  await expect(preview).toBeVisible();
  await expect(preview).toContainText('1:17:00');

  // ⌘/Ctrl + wheel zooms at the cursor
  await page.keyboard.down(process.platform === 'darwin' ? 'Meta' : 'Control');
  await page.mouse.wheel(0, -400);
  await page.keyboard.up(process.platform === 'darwin' ? 'Meta' : 'Control');
  await expect(span).not.toHaveText('2.6 h');
});

test('track layout persists: hide, collapse, reorder', async ({ page }) => {
  await open(page);
  const header = (name: string) =>
    page.locator('[data-track-id]').filter({ has: page.getByText(name, { exact: true }) });
  await page.getByRole('button', { name: 'Collapse Waveform' }).click();
  await expect(page.getByRole('button', { name: 'Expand Waveform' })).toBeVisible();
  await page.getByRole('button', { name: /^Tracks/ }).click();
  await page.getByRole('menuitemcheckbox', { name: 'Subtitles' }).click();
  await page.keyboard.press('Escape');
  await expect(header('Subtitles')).toHaveCount(0);
  const ids = () =>
    page
      .locator('[data-track-id]')
      .evaluateAll((els) => els.map((e) => e.getAttribute('data-track-id')));
  const before = await ids();
  await page.getByRole('button', { name: /^Move Shots/ }).focus();
  await page.keyboard.press('ArrowUp');
  const after = await ids();
  expect(after.indexOf('shots')).toBe(before.indexOf('shots') - 1);
  await page.reload();
  await expect(page.getByRole('button', { name: 'Expand Waveform' })).toBeVisible();
  await expect(header('Subtitles')).toHaveCount(0);
  expect(await ids()).toEqual(after);
});

test('scenes (P05): ⇧→ jumps by scene, Current Scene panel, split at the playhead + undo', async ({
  page,
}) => {
  const errors = await open(page);
  const tl = page.locator('section[aria-label=Timeline]');
  await expect(tl.getByText('Credits', { exact: true }).first()).toBeVisible();
  const scenes = async () =>
    page.evaluate(async () => {
      const r = await fetch('/api/movies/1/segments?kinds=scene');
      return (await r.json()).kinds.scene.items as { start_s: number; end_s: number }[];
    });
  const before = await scenes();
  const panel = page.locator('[data-panel="scene"]');

  await page.keyboard.press('Home');
  await page.keyboard.press('Shift+ArrowRight');
  await expect
    .poll(async () => Math.abs((await videoTime(page)) - before[1]!.start_s))
    .toBeLessThan(1 / FPS);
  await expect(panel.getByText(`Scene 2 of ${before.length}`)).toBeVisible();
  await page.keyboard.press('Shift+ArrowRight');
  await expect(panel.getByText(`Scene 3 of ${before.length}`)).toBeVisible();
  await page.keyboard.press('Shift+ArrowLeft');
  await expect(panel.getByText(`Scene 2 of ${before.length}`)).toBeVisible();

  // move into the middle of scene 2 by shots, then S splits it there (snapped to a cut)
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('s');
  await expect(page.getByText(/^Scene split at /)).toBeVisible();
  await expect.poll(async () => (await scenes()).length).toBe(before.length + 1);
  await expect(panel.getByText(`Scene 3 of ${before.length + 1}`)).toBeVisible();
  await expect(panel.getByText('Edited', { exact: true })).toBeVisible();

  // undo from the edit log
  await panel.getByText('1 scene edit').click();
  await panel.getByRole('button', { name: /^Undo split/ }).click();
  await expect.poll(async () => (await scenes()).length).toBe(before.length);
  await expect(panel.getByText(`Scene 2 of ${before.length}`)).toBeVisible();

  // merge with the next scene from the panel
  await panel.getByRole('button', { name: 'Merge with the next scene' }).click();
  await expect(page.getByText(/^Scenes merged at /)).toBeVisible();
  await expect.poll(async () => (await scenes()).length).toBe(before.length - 1);
  expect(errors).toEqual([]);
});

test('audio (P06): tracks, stem mixer plays dialogue only in sync with the video', async ({
  page,
}) => {
  const stemRequests: string[] = [];
  page.on('request', (r) => {
    if (r.url().includes('/stems/')) stemRequests.push(r.url().split('/stems/')[1]!);
  });
  const errors = await open(page);
  const tl = page.locator('section[aria-label=Timeline]');
  for (const name of ['Audio classes', 'Loudness', 'Music energy', 'Audio events', 'BGM cues'])
    await expect(tl.getByText(name, { exact: true }).first()).toBeVisible();

  const panel = page.locator('[data-panel="audio"]');
  const header = panel.locator('header button[aria-controls=panel-audio]');
  if ((await header.getAttribute('aria-expanded')) === 'false') await header.click();
  await expect(panel.getByRole('radio', { name: 'Original' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  expect(stemRequests).toEqual([]); // nothing loads until a stem is heard

  await page.keyboard.press('Home');
  await panel.getByRole('radio', { name: 'Dialogue only' }).click();
  await page.getByTestId('screening-video').evaluate((v: HTMLVideoElement) => v.play());
  const sync = panel.getByTestId('stem-sync');
  await expect(sync).toContainText('In sync', { timeout: 15_000 });
  await page.waitForTimeout(8_000);
  const text = (await sync.textContent()) ?? '';
  const max = Number(/max (\d+) ms/.exec(text)?.[1] ?? NaN);
  const mean = Number(/mean ([\d.]+)/.exec(text)?.[1] ?? NaN);
  console.log(`stem sync after 8 s: ${text}`);
  expect(max).toBeLessThan(80);
  expect(mean).toBeLessThan(40);
  expect(new Set(stemRequests.map((u) => u.split('?')[0]))).toEqual(new Set(['dialogue.flac']));
  await expect(page.getByTestId('screening-video')).toHaveJSProperty('paused', false);

  // seek while playing: the stem follows
  await page.keyboard.press('Shift+ArrowRight');
  await page.waitForTimeout(2_500);
  await expect(sync).toContainText('In sync');

  // keyboard: arrows move the preset selection and focus (roving tabindex), wrapping around
  await panel.getByRole('radio', { name: 'Dialogue only' }).click();
  await page.keyboard.press('ArrowRight');
  const music = panel.getByRole('radio', { name: 'Music only' });
  await expect(music).toHaveAttribute('aria-checked', 'true');
  await expect(music).toBeFocused();
  await expect(music).toHaveAttribute('tabindex', '0');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect(panel.getByRole('radio', { name: 'Original' })).toBeFocused();
  await expect(sync).toContainText('original soundtrack');
  expect(errors).toEqual([]);
});
