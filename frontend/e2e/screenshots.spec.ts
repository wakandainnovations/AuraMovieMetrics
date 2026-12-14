import { expect, test } from '@playwright/test';

// Design review captures (npm run screenshots). Writes to docs/screenshots/p02/.
test.skip(!process.env.SCREENSHOTS, 'set SCREENSHOTS=1 to capture');

const OUT = '../docs/screenshots/p02';

for (const width of [1280, 1440, 1920]) {
  for (const theme of ['dark', 'light'] as const) {
    test(`library ${width} ${theme}`, async ({ page }) => {
      await page.addInitScript(
        (t) => localStorage.setItem('amm-ui', JSON.stringify({ state: { theme: t }, version: 0 })),
        theme,
      );
      await page.setViewportSize({ width, height: 1000 });
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.goto('/library');
      await expect(
        page.getByRole('region', { name: 'Movies' }).getByRole('link').first(),
      ).toBeVisible();
      await page.waitForTimeout(400);
      await page.screenshot({
        path: `${OUT}/library-grid-${width}-${theme}.jpg`,
        type: 'jpeg',
        quality: 85,
      });
      if (width === 1440) {
        await page.goto('/library?view=list');
        await expect(page.getByRole('grid', { name: 'Movies' })).toBeVisible();
        await page.waitForTimeout(300);
        await page.screenshot({
          path: `${OUT}/library-list-${width}-${theme}.jpg`,
          type: 'jpeg',
          quality: 85,
        });
      }
    });
  }
}

test('dev ui gallery', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/dev/ui');
  await expect(page.getByRole('heading', { name: 'Emotion palette' })).toBeVisible();
  await page.screenshot({
    path: `${OUT}/dev-ui-1920.jpg`,
    fullPage: true,
    type: 'jpeg',
    quality: 85,
  });
});

test('analyze dialog and command palette', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/library');
  await page.getByRole('button', { name: 'Analyze new movie' }).click();
  await page.getByLabel('Movie file').fill('/Volumes/Films/Kaala.Samudram.2025.mkv');
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/analyze-dialog-1440.jpg`, type: 'jpeg', quality: 85 });
  await page.keyboard.press('Escape');
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+k' : 'Control+k');
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/command-palette-1440.jpg`, type: 'jpeg', quality: 85 });
});
