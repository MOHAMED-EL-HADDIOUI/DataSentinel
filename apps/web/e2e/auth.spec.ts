import { expect, test } from '@playwright/test';
import { EMAIL, PASSWORD } from './helpers';

test.use({ storageState: { cookies: [], origins: [] } });

test.describe('authentication', () => {
  test('unauthenticated visitors are redirected to the login page', async ({ page }) => {
    await page.goto('/overview');
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
    await expect(page.getByRole('button', { name: /Sign in/ })).toBeVisible();
  });

  test('invalid credentials show a safe error', async ({ page }) => {
    await page.goto('/login');
    await page.fill('#email', EMAIL);
    await page.fill('#password', 'definitely-wrong-password');
    await page.click('button[type=submit]');
    await expect(page.locator('form [role=alert]')).toContainText('Invalid email or password');
    await expect(page).toHaveURL(/\/login$/);
  });

  test('valid login reaches the overview and sign out ends the session', async ({ page }) => {
    await page.goto('/login');
    await page.fill('#email', EMAIL);
    await page.fill('#password', PASSWORD);
    await page.click('button[type=submit]');
    await page.waitForURL('**/overview', { timeout: 20_000 });
    await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
    await expect(page.getByText('Workspace health')).toBeVisible();
    await page.getByRole('button', { name: /Demo Admin/ }).click();
    await page.getByRole('menuitem', { name: /Sign out/ }).click();
    await page.waitForURL('**/login', { timeout: 15_000 });
    await page.goto('/overview');
    await expect(page).toHaveURL(/\/login$/);
  });
});
