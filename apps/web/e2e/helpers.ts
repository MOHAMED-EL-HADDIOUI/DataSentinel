import { expect, type Page } from '@playwright/test';

export const EMAIL = process.env.E2E_EMAIL ?? 'demo@datasentinel.local';
export const PASSWORD = process.env.E2E_PASSWORD ?? 'datasentinel-demo';

export async function login(page: Page) {
  await page.goto('/login');
  await page.fill('#email', EMAIL);
  await page.fill('#password', PASSWORD);
  await page.click('button[type=submit]');
  await page.waitForURL('**/overview', { timeout: 20_000 });
  await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
}
