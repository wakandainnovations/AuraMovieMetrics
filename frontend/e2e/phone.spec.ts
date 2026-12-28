import { expect, test } from '@playwright/test';

// Every page fits a phone: nothing makes the page itself scroll sideways, and the menu works.
test.use({ viewport: { width: 390, height: 844 } });

const PAGES: [string, string | RegExp][] = [
  ['/library', 'Your screening slate'],
  ['/analysis', 'Analysis Monitor'],
  ['/compare', 'Compare movies'],
  ['/studio', /Studio/],
  ['/validation', 'Social validation'],
  ['/personas', /./],
  ['/settings', 'Settings'],
  ['/settings/health', 'System health'],
  ['/movies/1/report', /./],
  ['/movies/1/outlook', /./],
  ['/movies/1/scenes', /./],
  ['/movies/1/songs', /./],
  ['/movies/1/cast', /./],
  ['/movies/1/features', /./],
  ['/movies/1/analysis', /./],
];

for (const [path, heading] of PAGES) {
  test(`${path} fits a phone`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading }).first()).toBeVisible();
    // Pages with a running job poll, so the network never goes quiet: a short wait is enough.
    await page.waitForLoadState('networkidle', { timeout: 2_500 }).catch(() => undefined);
    const wide = await page.evaluate(() => {
      const w = document.documentElement.clientWidth;
      if (document.documentElement.scrollWidth <= w) return [];
      return [...document.querySelectorAll('main *, header *')]
        .filter((e) => {
          if (e.getBoundingClientRect().right <= w + 1) return false;
          for (let p = e.parentElement; p && p !== document.body; p = p.parentElement)
            if (getComputedStyle(p).overflowX !== 'visible') return false; // scrolls in its own box
          return true;
        })
        .slice(0, 6)
        .map((e) => `${e.tagName}.${String(e.className).slice(0, 80)}`);
    });
    expect(wide).toEqual([]);
  });
}

test('the menu opens, navigates and closes', async ({ page }) => {
  await page.goto('/library');
  await page.getByRole('button', { name: 'Open navigation' }).click();
  const menu = page.getByRole('dialog', { name: 'Aura Movie Metrics' });
  await menu.getByRole('link', { name: 'Settings' }).click();
  await expect(menu).toBeHidden();
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
});
