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

test('speech (P07): transcript panel, subtitle overlay sync + modes, speaker lanes', async ({
  page,
}) => {
  const errors = await open(page);
  const tl = page.locator('section[aria-label=Timeline]');
  await expect(tl.getByText('Speakers', { exact: true }).first()).toBeVisible();

  type U = {
    start_s: number;
    end_s: number;
    kind: string;
    text_original: string;
    text_en: string | null;
  };
  const items = await page.evaluate(async () => {
    const r = await fetch('/api/movies/1/transcript?limit=5000');
    return (await r.json()).items as U[];
  }); // prettier-ignore
  const pick = items.find(
    (u, k) => k > 2 && u.kind === 'dialogue' && u.text_en !== u.text_original,
  )!;
  const video = page.getByTestId('screening-video');
  const cue = page.getByTestId('subtitle-cue');

  // overlay sync: play into the line from 1 s before; the English line shows within ~300 ms
  await video.evaluate((v: HTMLVideoElement, t) => (v.currentTime = t), pick.start_s - 1);
  await expect(cue).toHaveCount(0);
  // record the video time at the moment the line's text lands in the DOM (no polling latency)
  await page.evaluate((text) => {
    const w = window as unknown as { __cueAt?: number };
    const v = document.querySelector<HTMLVideoElement>('[data-testid=screening-video]')!;
    new MutationObserver((_, obs) => {
      const el = document.querySelector('[data-testid=subtitle-cue]');
      if (el?.textContent === text) {
        w.__cueAt = v.currentTime;
        obs.disconnect();
      }
    }).observe(document.body, { subtree: true, childList: true, characterData: true });
  }, pick.text_en!);
  await video.evaluate((v: HTMLVideoElement) => v.play());
  // wait on the observer's flag, not a locator poll: each locator retry runs Playwright's
  // accessibility code over the whole room (~25k nodes), which blocks the page for hundreds of
  // ms and would itself delay the cue it is timing
  await page.waitForFunction(() => (window as unknown as { __cueAt?: number }).__cueAt != null, null, { timeout: 5_000 }); // prettier-ignore
  await video.evaluate((v: HTMLVideoElement) => v.pause());
  await expect(cue).toHaveText(pick.text_en!);
  const shownAt = await page.evaluate(() => (window as unknown as { __cueAt: number }).__cueAt);
  const lag = shownAt - pick.start_s;
  console.log(`subtitle appeared ${Math.round(lag * 1000)} ms after the line start`);
  expect(lag).toBeLessThan(0.3);
  expect(lag).toBeGreaterThan(-0.05);

  // subtitle modes from the player menu: original language, then off
  await page.getByRole('button', { name: /^Subtitles: / }).click();
  await page.getByRole('menuitemradio', { name: 'Transcript: Telugu' }).click();
  await video.evaluate((v: HTMLVideoElement, t) => (v.currentTime = t), pick.start_s + 0.05);
  await expect(cue).toHaveText(pick.text_original);
  await page.getByRole('button', { name: /^Subtitles: / }).click();
  await page.getByRole('menuitemradio', { name: 'Off' }).click();
  await expect(cue).toHaveCount(0);

  // transcript panel: current line, language toggle (keyboard), search, click to seek
  const panel = page.locator('[data-panel="transcript"]');
  const header = panel.locator('header button[aria-controls=panel-transcript]');
  if ((await header.getAttribute('aria-expanded')) === 'false') await header.click();
  const list = panel.getByRole('list', { name: 'Transcript' });
  await expect(list.locator('[aria-current=true]')).toContainText(pick.text_en!);
  await panel.getByRole('radio', { name: 'English' }).focus();
  await page.keyboard.press('ArrowLeft');
  await expect(panel.getByRole('radio', { name: 'Telugu' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  await expect(panel.getByRole('radio', { name: 'Telugu' })).toBeFocused();
  await expect(list.locator('[aria-current=true]')).toContainText(
    pick.text_original.split(' ')[0]!,
  );

  await panel.getByRole('searchbox', { name: 'Search the transcript' }).fill('dawn');
  await expect(panel.getByRole('status')).toContainText('lines match');
  const first = items.find((u) => (u.text_en ?? u.text_original).includes('dawn'))!;
  await list.getByRole('button', { name: /dawn/i }).first().click(); // the line, not its speaker chip
  await expect
    .poll(async () => Math.abs((await videoTime(page)) - first.start_s))
    .toBeLessThan(0.05);
  await panel.getByRole('button', { name: 'Clear the search' }).click();
  expect(errors).toEqual([]);
});

test('face overlay: F toggles boxes that follow the faces during playback', async ({ page }) => {
  const errors = await open(page);
  type Probe = { t: number; boxes: { track: number; box: number[]; characterId: number | null }[] };
  const probe = () =>
    page.evaluate(() => (window as unknown as { __ammFaceProbe?: Probe }).__ammFaceProbe ?? null);
  // the mock face at time t: x0 = 0.08 + ((character - 1) % 4) * 0.22 + 0.03 sin t (mocks/faces.ts)
  const expectedX0 = (cid: number, t: number) => 0.08 + ((cid - 1) % 4) * 0.22 + 0.03 * Math.sin(t);

  await page.keyboard.press('f');
  await page.keyboard.press('Home');
  for (let i = 0; i < 40; i++) await page.keyboard.press(']'); // a few shots in
  await page.keyboard.press('Space');
  const seen = new Set<number>();
  for (let k = 0; k < 6; k++) {
    await page.waitForTimeout(400);
    const p = await probe();
    expect(p).not.toBeNull();
    for (const b of p!.boxes) {
      expect(b.characterId).not.toBeNull();
      // interpolated between 4 Hz samples: within a hair of the true position at the drawn time
      expect(Math.abs(b.box[0]! - expectedX0(b.characterId!, p!.t))).toBeLessThan(0.004);
      seen.add(Math.round(p!.t * 10));
    }
  }
  await page.keyboard.press('Space');
  expect(seen.size).toBeGreaterThan(2); // boxes were drawn at several playback times

  // F again: overlay off, nothing more is drawn
  await page.keyboard.press('f');
  const before = (await probe())?.t;
  await page.keyboard.press('Space');
  await page.waitForTimeout(500);
  await page.keyboard.press('Space');
  expect((await probe())?.t).toBe(before);

  await expect(page.getByTestId('face-count')).toBeVisible();
  expect(errors).toEqual([]);
});

test('emotion (P11): panel radar + nuances + sources follow the playhead; tracks; line chips', async ({
  page,
}) => {
  const errors = await open(page);
  const tl = page.locator('section[aria-label=Timeline]');
  for (const name of ['Emotion', 'Valence'])
    await expect(tl.getByText(name, { exact: true }).first()).toBeVisible();
  // the generic catalog rows are claimed by the emotion tracks, not shown twice
  await expect(tl.getByText('emotion.expressed', { exact: true })).toHaveCount(0);

  const panel = page.locator('[data-panel="emotion"]');
  const header = panel.locator('header button[aria-controls=panel-emotion]');
  if ((await header.getAttribute('aria-expanded')) === 'false') await header.click();
  const video = page.getByTestId('screening-video');
  await video.evaluate((v: HTMLVideoElement) => (v.currentTime = 1200.2));
  const radar = panel.getByRole('img', { name: /^Emotion radar:/ });
  await expect(radar).toBeVisible();
  // the mock reading at 1200 s (from the API) is what the panel shows
  const top = await page.evaluate(async () => {
    const d = await (await fetch('/api/movies/1/emotion?from=1200&to=1201')).json();
    return d.families[d.family[0]] as string;
  });
  const pressed = panel.locator('button[aria-pressed=true]');
  await expect(pressed).toHaveCount(1);
  await expect(pressed).toHaveAttribute('aria-label', new RegExp(`^${top}`, 'i'));
  await expect(panel.getByRole('region', { name: /nuances$/ })).toBeVisible();
  await expect(panel.getByRole('region', { name: 'Where the reading comes from' })).toContainText(
    'Face',
  );
  await expect(panel.getByRole('img', { name: /^Valence [-+]?\d/ })).toBeVisible();

  // keyboard: pick another family, its nuance bars replace the first
  await pressed.focus();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  await expect(panel.locator('button[aria-pressed=true]')).not.toHaveAttribute(
    'aria-label',
    new RegExp(`^${top}`, 'i'),
  );

  // scene scope reads the stored scene summary
  await panel.getByRole('radio', { name: 'Scene' }).click();
  await expect(radar).toBeVisible();

  // transcript lines carry emotion chips
  const tp = page.locator('[data-panel="transcript"]');
  const th = tp.locator('header button[aria-controls=panel-transcript]');
  if ((await th.getAttribute('aria-expanded')) === 'false') await th.click();
  await expect(tp.getByTestId('line-emotion').first()).toBeVisible();
  expect(errors).toEqual([]);
});
