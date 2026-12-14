import { expect, test, type Page } from '@playwright/test';

const mod = process.platform === 'darwin' ? 'Meta' : 'Control';

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    // The backend is not required for the smoke test; ignore proxy failures for /api/health.
    if (m.type() === 'error' && !/api\/health|Failed to load resource/.test(m.text()))
      errors.push(m.text());
  });
  return errors;
}

test('library loads, filters, switches view and opens a movie', async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto('/');
  await expect(page).toHaveURL(/\/library$/);
  await expect(page.getByRole('heading', { name: 'Your screening slate' })).toBeVisible();
  const movies = page.getByRole('region', { name: 'Movies' }).getByRole('link');
  await expect(movies).toHaveCount(14);

  await page.getByRole('searchbox', { name: 'Search movies' }).fill('neel');
  await expect(page).toHaveURL(/q=neel/);
  await expect(movies).toHaveCount(1);
  await expect(movies.first()).toHaveAccessibleName(/Neelakasham/);
  await page.getByRole('button', { name: 'Clear filters' }).first().click();
  await expect(movies).toHaveCount(14);

  await page.getByRole('radio', { name: 'List' }).click();
  const grid = page.getByRole('grid', { name: 'Movies' });
  await expect(grid).toBeVisible();
  await grid.getByRole('button', { name: /Rating/ }).click();
  await expect(page).toHaveURL(/sort=rating/);

  await grid.getByRole('row').filter({ hasText: 'Kaala Samudram' }).click();
  await expect(page).toHaveURL(/\/movies\/1\/report$/);
  await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText(
    'Kaala Samudram',
  );
  expect(errors).toEqual([]);
});

test('analyze dialog validates, queues a job and shows it in the indicator', async ({ page }) => {
  await page.goto('/library');
  await page.getByRole('button', { name: 'Analyze new movie' }).click();
  const dialog = page.getByRole('dialog', { name: 'Analyze a movie' });
  await dialog.getByRole('button', { name: 'Start analysis' }).click();
  await expect(dialog.getByRole('alert')).toContainText('full path');

  await dialog.getByLabel('Movie file').fill('/Volumes/Films/Sapno.Ka.Safar.2026.mkv');
  await dialog.getByText('Deep', { exact: true }).click();
  await dialog.getByRole('button', { name: 'Start analysis' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText('Analysis queued', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: /Jobs: \d+ active job/ })).toBeVisible();
});

test('command palette, keyboard navigation and theme toggle', async ({ page }) => {
  await page.goto('/library');
  await expect(page.getByRole('heading', { name: 'Your screening slate' })).toBeVisible();
  await page.keyboard.press(`${mod}+k`);
  const palette = page.getByRole('dialog', { name: 'Command palette' });
  await expect(palette).toBeVisible();
  await page.keyboard.type('compare');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/compare$/);
  await expect(page.getByRole('heading', { name: 'Compare movies' })).toBeVisible();

  await page.locator('body').click({ position: { x: 600, y: 600 } });
  await page.keyboard.press('g');
  await page.keyboard.press('v');
  await expect(page).toHaveURL(/\/validation$/);

  await page.getByRole('button', { name: 'Switch to light theme' }).click();
  await expect(page.locator('html')).toHaveClass(/light/);
  await page.reload();
  await expect(page.locator('html')).toHaveClass(/light/);
});

test('every route renders inside the shell', async ({ page }) => {
  const errors = trackErrors(page);
  for (const [path, heading] of [
    ['/analysis', 'Analysis Monitor'],
    ['/compare', 'Compare movies'],
    ['/studio', 'Director Studio'],
    ['/validation', 'Social validation'],
    ['/settings', 'Settings'],
    ['/settings/health', 'System health'],
    ['/movies/2/screening', 'Screening Room'],
    ['/movies/2/report', 'Movie Report'],
    ['/movies/2/scenes', 'Scenes Explorer'],
    ['/movies/2/songs', 'Songs'],
    ['/movies/2/cast', 'Cast & Crew'],
    ['/movies/2/analysis', 'Analysis Monitor'],
    ['/nope', 'This reel is missing'],
  ] as const) {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Primary' })).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test('/dev/ui renders every section in both themes', async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto('/dev/ui');
  for (const name of [
    'Color tokens',
    'Emotion palette',
    'Buttons',
    'DataTable (1,000 rows, sortable, virtualized)',
  ]) {
    await expect(page.getByRole('heading', { level: 2, name })).toBeVisible();
  }
  expect(await page.locator('[data-theme-scope="dark"]').count()).toBe(12);
  expect(await page.locator('[data-theme-scope="light"]').count()).toBe(12);
  // Virtualized: far fewer than 1,000 rows in the DOM per table.
  const rows = await page
    .getByRole('grid', { name: 'Demo scenes' })
    .first()
    .getByRole('row')
    .count();
  expect(rows).toBeGreaterThan(5);
  expect(rows).toBeLessThan(60);
  expect(errors).toEqual([]);
});
