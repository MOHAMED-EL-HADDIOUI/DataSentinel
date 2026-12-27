import { expect, test } from '@playwright/test';

test.describe('navigation, tables and responsive shell', () => {
  test('primary navigation reaches every section with real headings', async ({ page }) => {
    const routes: [string, RegExp][] = [
      ['/overview', /Data health overview/],
      ['/assets', /Data assets/],
      ['/sources', /Data sources/],
      ['/contracts', /Contracts & checks/],
      ['/runs', /Runs/],
      ['/incidents', /Incidents/],
      ['/lineage', /Lineage/],
      ['/integrations', /Integrations/],
      ['/settings', /Settings/],
    ];
    for (const [path, heading] of routes) {
      await page.goto(path);
      await expect(page.getByRole('heading', { level: 1 })).toContainText(heading);
    }
  });

  test('assets table filters by search and health', async ({ page }) => {
    await page.goto('/assets');
    await expect(page.locator('table tbody tr').first()).toBeVisible();
    await page.getByLabel('Search assets').fill('customers');
    await expect(page.locator('table tbody tr')).toHaveCount(2);
    await expect(page.locator('table tbody tr').first()).toContainText('customers.csv');
    await expect(page.locator('table tbody tr').nth(1)).toContainText('customers');
    await page.getByLabel('Search assets').fill('');
    await page.getByLabel('Filter by health').selectOption('CRITICAL');
    await expect(page.locator('table tbody tr').first()).toContainText('CRITICAL');
    await expect(
      page.locator('table tbody tr').filter({ hasText: 'orders.csv' }).first(),
    ).toBeVisible();
    await page.getByLabel('Filter by health').selectOption('HEALTHY');
    await expect(page.locator('table tbody tr').first()).toContainText('HEALTHY');
  });

  test('runs table filters and opens a run detail page', async ({ page }) => {
    await page.goto('/runs');
    await page.getByLabel('Filter by kind').selectOption('VALIDATION');
    await expect(page.locator('table tbody tr').first()).toBeVisible();
    await expect(page.locator('table tbody tr').first()).toContainText('VALIDATION');
    await page.locator('table tbody tr a[href^="/runs/"]').first().click();
    await expect(page).toHaveURL(/\/runs\/[0-9a-f-]+/);
    await expect(page.getByText('Execution details')).toBeVisible();
  });

  test('settings tabs cover workspace, members, API keys and audit log', async ({ page }) => {
    await page.goto('/settings');
    await expect(page.getByText('Your identity')).toBeVisible();
    await page.getByRole('link', { name: 'Members' }).click();
    await expect(page.getByRole('heading', { name: 'Members' })).toBeVisible();
    await expect(page.getByText('demo@datasentinel.local')).toBeVisible();
    await page.getByRole('link', { name: 'API keys' }).click();
    await expect(page.getByRole('heading', { name: 'API keys' })).toBeVisible();
    await page.getByRole('link', { name: 'Audit log' }).click();
    await expect(page.getByRole('heading', { name: 'Audit log' })).toBeVisible();
    await expect(page.getByText('organization.created').first()).toBeVisible();
  });

  test('mobile navigation drawer works on a phone viewport', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/overview');
    await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
    await page.getByRole('button', { name: 'Open navigation' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('link', { name: 'Incidents' })).toBeVisible();
    await dialog.getByRole('link', { name: 'Data Assets' }).click();
    await page.waitForURL('**/assets');
    await expect(page.getByRole('heading', { name: 'Data assets' })).toBeVisible();
  });
});
