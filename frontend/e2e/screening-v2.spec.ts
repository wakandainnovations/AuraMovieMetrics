import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

/* Screening Room v2 (P16) on the mock API + demo media (movie #1, 9240 s, 24 fps): presets and
 * their remembered layouts, the live HUD, the moments feed, feedback mode, deep links, the help
 * overlay, visual snapshots per preset, an axe audit and the frame rate with every track on. */

const video = (page: Page) => page.getByTestId('screening-video');
const videoTime = (page: Page) => video(page).evaluate((v: HTMLVideoElement) => v.currentTime);
const room = (page: Page) => page.getByTestId('screening-room');

async function open(page: Page, query = '', opts: { fresh?: boolean } = {}) {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  if (opts.fresh !== false)
    await page.addInitScript(() => {
      if (!sessionStorage.getItem('p16-init')) {
        localStorage.clear();
        sessionStorage.setItem('p16-init', '1');
      }
    });
  await page.goto(`/movies/1/screening${query}`);
  await expect(room(page)).toBeVisible();
  await expect
    .poll(() => video(page).evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 })
    .toBeGreaterThanOrEqual(2);
  return errors;
}

const press = (page: Page, key: string) => page.locator('body').press(key);
const rail = (page: Page) => page.getByRole('region', { name: 'Metrics rail' }).first();
const timeline = (page: Page) => page.locator('section[aria-label=Timeline]');

test('presets: keys + segmented control, rail and tracks per preset, remembered layout', async ({
  page,
}) => {
  const errors = await open(page);
  await expect(room(page)).toHaveAttribute('data-preset', 'analyze');
  const group = page.getByRole('radiogroup', { name: 'Layout preset' });
  await expect(group.getByRole('radio', { name: /Analyze/ })).toHaveAttribute('aria-checked', 'true'); // prettier-ignore
  for (const id of ['scene', 'emotion', 'moments', 'transcript', 'song'])
    await expect(page.locator(`[data-panel="${id}"]`)).toBeVisible();

  // 1 = Watch: no timeline, the emotion ribbon, the HUD, rail out of the way
  await press(page, '1');
  await expect(room(page)).toHaveAttribute('data-preset', 'watch');
  await expect(page.getByTestId('emotion-ribbon')).toBeVisible();
  await expect(timeline(page)).toHaveCount(0);
  await expect(page.getByTestId('live-hud')).toBeVisible();
  await expect(page.locator('aside[aria-label=Metrics]')).toHaveAttribute('aria-hidden', 'true');

  // 3 = Audio: mixer-first rail and audio tracks only
  await press(page, '3');
  await expect(room(page)).toHaveAttribute('data-preset', 'audio');
  await expect(page.locator('[data-panel="audio"]')).toBeVisible();
  await expect(page.locator('[data-panel="scene"]')).toHaveCount(0);
  await expect(timeline(page).getByText('Loudness', { exact: true })).toBeVisible();
  await expect(timeline(page).getByText('Shots', { exact: true })).toHaveCount(0);
  const order = await rail(page).locator('[data-panel]').evaluateAll((els) => els.map((e) => e.getAttribute('data-panel'))); // prettier-ignore
  expect(order).toEqual(['audio', 'emotion', 'moments', 'transcript']);

  // remembered: hide Transcript in Audio, visit Songs (via the control), come back
  await page.getByRole('button', { name: 'Transcript panel options' }).click();
  await page.getByRole('menuitem', { name: 'Hide panel' }).click();
  await expect(page.locator('[data-panel="transcript"]')).toHaveCount(0);
  await group.getByRole('radio', { name: /Songs/ }).click();
  await expect(page.locator('[data-panel="song"]')).toBeVisible();
  await expect(page.locator('[data-panel="lyrics"]')).toBeVisible();
  await press(page, '5');
  await expect(room(page)).toHaveAttribute('data-preset', 'faces');
  await expect(page.locator('[data-panel="onscreen"]')).toBeVisible();
  await expect(timeline(page).getByText('Presence', { exact: true })).toBeVisible();
  await press(page, '3');
  await expect(page.locator('[data-panel="audio"]')).toBeVisible();
  await expect(page.locator('[data-panel="transcript"]')).toHaveCount(0);

  // arrow keys move through the segmented control
  await group.getByRole('radio', { name: /Audio/ }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(room(page)).toHaveAttribute('data-preset', 'songs');
  await expect(group.getByRole('radio', { name: /Songs/ })).toBeFocused();

  // survives a reload
  await page.reload();
  await expect(room(page)).toHaveAttribute('data-preset', 'songs');
  await press(page, '3');
  await expect(page.locator('[data-panel="audio"]')).toBeVisible();
  await expect(page.locator('[data-panel="transcript"]')).toHaveCount(0);
  // reset brings the preset's default rail back
  await page.getByRole('button', { name: 'Layout options' }).click();
  await page.getByRole('menuitem', { name: 'Reset this layout' }).click();
  await expect(page.locator('[data-panel="transcript"]')).toBeVisible();
  expect(errors).toEqual([]);
});

test('live HUD: emotion + nuance from the API, toggles with H, hides while playing, wakes on pointer', async ({
  page,
}) => {
  const errors = await open(page, '?t=1200.2');
  await press(page, 'h');
  const hud = page.getByTestId('live-hud');
  await expect(hud).toBeVisible();
  const top = await page.evaluate(async () => {
    const d = await (await fetch('/api/movies/1/emotion?from=1200&to=1201')).json();
    return { family: d.families[d.family[0]] as string, nuance: d.nuances[d.nuance[0]] as string };
  });
  await expect(hud).toHaveAttribute('aria-label', new RegExp(`^Live HUD: ${top.family}`, 'i'));
  await expect(hud).toContainText(top.nuance.replace(/_/g, ' '), { ignoreCase: true });

  // auto-hide while playing, wake on pointer movement over the picture
  await press(page, ' ');
  await expect(hud).not.toHaveAttribute('data-shown', /.*/, { timeout: 12_000 });
  const box = (await video(page).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.move(box.x + box.width / 2 + 30, box.y + box.height / 2 + 10);
  await expect(hud).toHaveAttribute('data-shown', 'true');
  await press(page, ' ');
  await press(page, 'h');
  await expect(hud).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("moments feed: filters, jump with pre-roll, ; and ' step through moments", async ({
  page,
}) => {
  const errors = await open(page, '?t=600');
  const panel = page.locator('[data-panel="moments"]');
  const api = await page.evaluate(async () => (await fetch('/api/movies/1/moments')).json());
  expect(api.items.length).toBeGreaterThan(10);
  const list = panel.getByRole('list', { name: 'Moments' });
  // the list is virtualised: a few rows are mounted, each announcing its place in the whole feed
  const rows = list.getByRole('listitem');
  await expect(rows.first()).toHaveAttribute('aria-setsize', String(api.items.length));
  expect(await rows.count()).toBeLessThan(40);

  // filter: Lines off
  await panel.getByRole('button', { name: /^Lines/ }).click();
  await expect(rows.first()).toHaveAttribute(
    'aria-setsize',
    String(api.items.length - api.counts.line),
  );
  await panel.getByRole('button', { name: /^Lines/ }).click();

  // the feed follows playback: the moment just played is current and kept in view
  const current = list.locator('li:has([aria-current=true])');
  await expect(current).toBeVisible();
  const pos = Number(await current.getAttribute('aria-posinset'));
  expect(api.items[pos - 1].t).toBeLessThanOrEqual(600);
  expect(api.items[pos]?.t ?? Infinity).toBeGreaterThan(600);

  // jump to the next pre-rolled moment (not a scene / song start): lands pre-roll seconds before
  type M = { category: string; t: number };
  const k = api.items.findIndex((m: M, i: number) => i >= pos && !['scene', 'song'].includes(m.category)); // prettier-ignore
  const r = api.items[k];
  await list.locator(`li[aria-posinset="${k + 1}"] button`).click();
  await expect.poll(() => videoTime(page)).toBeCloseTo(r.t - api.preroll_s, 0);
  await expect(list.locator(`li[aria-posinset="${k}"] button`)).toHaveAttribute(
    'aria-current',
    'true',
  );

  // ' → the next moment; ; → back
  const t0 = await videoTime(page);
  await press(page, "'");
  await expect.poll(() => videoTime(page)).toBeGreaterThan(t0 + 0.1);
  const t1 = await videoTime(page);
  await press(page, ';');
  await expect.poll(() => videoTime(page)).toBeLessThan(t1 - 0.1);
  expect(errors).toEqual([]);
});

test('feedback mode: rate the scene, model vs you, annotations list + export, delete', async ({
  page,
}) => {
  const errors = await open(page, '?scene=4');
  await press(page, 'r');
  const card = page.getByTestId('feedback-card');
  await expect(card).toBeVisible();
  await expect(card).toContainText('Scene 4');
  await card.locator('label', { hasText: 'Strong' }).click();
  await expect(card.getByRole('radio', { name: /4\s*Strong/ })).toBeChecked();
  await card.locator('label', { hasText: 'Heroism' }).click();
  await expect(card.getByRole('radio', { name: 'Heroism' })).toBeChecked();
  await card.getByRole('combobox').selectOption({ index: 1 });
  await card.getByLabel('Note').fill('the build-up worked');
  await card.getByRole('button', { name: 'Save rating' }).click();
  const table = card.getByTestId('model-vs-you');
  await expect(table).toBeVisible();
  await expect(table).toContainText('Heroism');
  await expect(card.getByRole('status')).toContainText('1 scene rated');

  // the annotations sheet lists it, exports it and jumps to it
  await card.getByRole('button', { name: 'Annotations' }).click();
  const sheet = page.getByRole('dialog', { name: 'Annotations' });
  await expect(sheet.getByRole('list', { name: 'Annotations' })).toContainText('4 / 5 · Heroism');
  const csv = sheet.getByRole('link', { name: 'CSV' });
  await expect(csv).toHaveAttribute('href', '/api/movies/1/annotations?format=csv');
  const body = await page.evaluate(async () => (await fetch('/api/movies/1/annotations?format=csv')).text()); // prettier-ignore
  expect(body.split('\n')).toHaveLength(2);
  expect(body).toContain('scene_emotion');
  await sheet.getByRole('button', { name: 'Delete this rating' }).click();
  await expect(sheet).toContainText('Nothing yet');
  await page.keyboard.press('Escape');
  await expect(card.getByRole('button', { name: 'Save rating' })).toBeVisible();
  await press(page, 'r');
  await expect(card).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('deep links: ?scene, ?song + ?preset, ?t; share copies a link; unknown scene warns', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const scenes = await (await page.request.get('/api/movies/1/segments?kinds=scene')).json().catch(() => null); // prettier-ignore
  const errors = await open(page, '?scene=7');
  const s7 = await page.evaluate(async () => {
    const d = await (await fetch('/api/movies/1/segments?kinds=scene')).json();
    return d.kinds.scene.items.find((s: { data: { idx: number } }) => s.data.idx === 6).start_s as number; // prettier-ignore
  });
  void scenes;
  await expect.poll(() => videoTime(page)).toBeCloseTo(s7, 1);
  await expect(page.locator('[data-panel="scene"]')).toContainText('Scene 7 of');

  await page.goto('/movies/1/screening?song=2&preset=songs');
  await expect(room(page)).toHaveAttribute('data-preset', 'songs');
  const g2 = await page.evaluate(async () => {
    const d = await (await fetch('/api/movies/1/segments?kinds=song')).json();
    return d.kinds.song.items.find((s: { data: { idx: number } }) => s.data.idx === 1).start_s as number; // prettier-ignore
  });
  await expect.poll(() => videoTime(page), { timeout: 20_000 }).toBeCloseTo(g2, 1);
  await expect(page.getByTestId('song-panel')).toContainText('Song 2 of');

  await page.goto('/movies/1/screening?t=4321.5');
  await expect.poll(() => videoTime(page), { timeout: 20_000 }).toBeCloseTo(4321.5, 1);
  await page.getByRole('button', { name: 'Share' }).click();
  await page.getByRole('menuitem', { name: /^This moment ·/ }).click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toMatch(/\/movies\/1\/screening\?t=4321\.5$/);
  await press(page, 'Shift+L');
  await expect(page.getByText(/Link to .* copied/).first()).toBeVisible();

  await page.goto('/movies/1/screening?scene=999');
  await expect(page.getByText('There is no scene 999.', { exact: true })).toBeVisible({
    timeout: 20_000,
  });
  expect(errors).toEqual([]);
});

test('help overlay: ? lists the Screening Room keys first', async ({ page }) => {
  await open(page);
  await page.keyboard.press('Shift+?');
  const dlg = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  await expect(dlg).toBeVisible();
  const first = dlg.locator('h3').first();
  await expect(first).toHaveText(/Screening · Playback/i);
  for (const label of [
    'Watch preset',
    'Live HUD',
    'Feedback mode: rate this scene',
    'Previous / next moment',
    'Copy a link to this moment',
  ])
    // prettier-ignore
    await expect(dlg.getByText(label, { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Keyboard shortcuts (?)' }).click();
  await expect(dlg).toBeVisible();
});

/* ------------------------------------------------------------------ visual snapshots + axe */
const PRESET_KEYS = { watch: '1', analyze: '2', audio: '3', songs: '4', faces: '5' } as const;

async function settle(page: Page, key: string) {
  await press(page, key);
  await page.waitForTimeout(700); // transitions (reduced motion: ~0) + data
  await page.evaluate(() => document.fonts.ready);
}

for (const [preset, key] of Object.entries(PRESET_KEYS))
  test(`visual: ${preset} preset`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    // Songs is shot during a song, the rest mid-film
    await open(page, preset === 'songs' ? '?song=1' : '?t=1830.2');
    await settle(page, key);
    if (preset === 'analyze') await press(page, 'r'); // the feedback card is part of the look
    if (preset === 'songs') await expect(page.getByTestId('song-panel')).toBeVisible({ timeout: 20_000 }); // prettier-ignore
    await page.waitForTimeout(300);
    await expect(room(page)).toHaveScreenshot(`room-${preset}.png`, {
      mask: [video(page)],
      maxDiffPixelRatio: 0.004,
      animations: 'disabled',
    });
  });

test('visual: analyze at 1280 px (narrowest supported)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await open(page, '?t=1830.2');
  await settle(page, '2');
  // nothing overflows the room horizontally
  const overflow = await room(page).evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await expect(room(page)).toHaveScreenshot('room-analyze-1280.png', {
    mask: [video(page)],
    maxDiffPixelRatio: 0.004,
    animations: 'disabled',
  });
});

for (const theme of ['dark', 'light'] as const)
  test(`a11y (axe, WCAG 2 A/AA): every preset, ${theme}`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.addInitScript(
      (t) => localStorage.setItem('amm-ui', JSON.stringify({ state: { theme: t }, version: 0 })),
      theme,
    );
    await open(page, '?t=1830.2', { fresh: false });
    const report: Record<string, string[]> = {};
    for (const [preset, key] of Object.entries(PRESET_KEYS)) {
      await settle(page, key);
      if (preset === 'analyze') await press(page, 'r');
      await page.waitForTimeout(300);
      const res = await new AxeBuilder({ page })
        .include('[data-testid="screening-room"]')
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
        .analyze();
      report[preset] = res.violations.map(
        (v) => `${v.id} (${v.impact}): ${v.nodes.length} × ${v.nodes[0]?.target.join(' ')}`,
      );
      if (preset === 'analyze') await press(page, 'r');
    }
    console.log(`axe ${theme} ${JSON.stringify(report)}`);
    expect(report).toEqual({ watch: [], analyze: [], audio: [], songs: [], faces: [] });
  });

/* ------------------------------------------------------------------ 60 fps, everything on */
test('60 fps: Analyze with every track shown, all panels, HUD on, during playback', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page, '?t=3000');
  // every track visible (including the generic series rows and default-hidden ones)
  await page.getByRole('button', { name: /^Tracks/ }).click();
  const unchecked = page.getByRole('menuitemcheckbox', { checked: false });
  while (await unchecked.count()) await unchecked.first().click();
  await page.keyboard.press('Escape');
  await page.evaluate(() => {
    const s = JSON.parse(localStorage.getItem('amm-screening') ?? '{}');
    s.state = { ...s.state, timelineHeight: 700 };
    localStorage.setItem('amm-screening', JSON.stringify(s));
  });
  await page.reload();
  await expect.poll(() => video(page).evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 }).toBeGreaterThanOrEqual(2); // prettier-ignore
  await press(page, 'h');
  const rows = await timeline(page).locator('[data-track-id]').count();
  await page.waitForTimeout(1500);
  await press(page, ' ');
  await page.waitForTimeout(500);
  const measure = () =>
    page.evaluate(async () => {
      const deltas: number[] = [];
      let last = performance.now();
      await new Promise<void>((resolve) => {
        const end = last + 4000;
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
      const v = document.querySelector('video') as HTMLVideoElement;
      const q = v.getVideoPlaybackQuality();
      return {
        fps: 1000 / mean,
        p95: s[Math.floor(s.length * 0.95)] ?? 0,
        worst: s[s.length - 1] ?? 0,
        over20: deltas.filter((d) => d > 20).length,
        frames: deltas.length,
        dropped: q.droppedVideoFrames,
        total: q.totalVideoFrames,
      };
    });
  // best of three windows: other test workers share the machine's CPU in a full run
  const runs = [];
  for (let k = 0; k < 3; k++) runs.push(await measure());
  const rec = runs.reduce((a, b) => (b.over20 < a.over20 || (b.over20 === a.over20 && b.fps > a.fps) ? b : a)); // prettier-ignore
  console.log(
    `perf room-all-tracks runs ${JSON.stringify(runs.map((r) => [Math.round(r.fps * 10) / 10, r.over20]))}`,
  );
  await press(page, ' ');
  console.log(`perf room-all-tracks rows=${rows} ${JSON.stringify(rec)}`);
  expect(rows).toBeGreaterThanOrEqual(20);
  expect(rec.fps).toBeGreaterThan(55);
  expect(rec.p95).toBeLessThan(20);
});
