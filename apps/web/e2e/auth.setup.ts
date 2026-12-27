import { expect, test as setup } from '@playwright/test';
import { EMAIL, PASSWORD } from './helpers';

export const AUTH_FILE = 'e2e/.auth/state.json';

setup('authenticate demo user', async ({ page }) => {
  await page.goto('/login');
  await page.fill('#email', EMAIL);
  await page.fill('#password', PASSWORD);
  await page.click('button[type=submit]');
  await page.waitForURL('**/overview', { timeout: 20_000 });
  await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
  await page.context().storageState({ path: AUTH_FILE });
});
