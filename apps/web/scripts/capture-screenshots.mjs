#!/usr/bin/env node
/**
 * Refresh the README screenshots in docs/assets/screenshots/.
 *
 * Requires the local stack running (API :8000, web :3000) with the seeded
 * demo workspace. Uses the Playwright storage state from the E2E suite when
 * present (apps/web/e2e/.auth/state.json), otherwise logs in fresh.
 *
 * Usage: pnpm --filter web screenshots
 */
import { chromium } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, '..');
const outDir = path.resolve(webRoot, '../../docs/assets/screenshots');
const baseURL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:3000';
const email = process.env.DEMO_EMAIL ?? 'demo@datasentinel.local';
const password = process.env.DEMO_PASSWORD ?? 'datasentinel-demo';
const statePath = path.join(webRoot, 'e2e/.auth/state.json');

fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch();

async function shot(page, name, { fullPage = true } = {}) {
  await page.waitForTimeout(900);
  const file = path.join(outDir, name);
  await page.screenshot({ path: file, fullPage });
  console.log(`wrote ${name}`);
}

async function step(label, fn) {
  try {
    await fn();
  } catch (error) {
    console.warn(`skip ${label}: ${error instanceof Error ? error.message : error}`);
  }
}

// 01 — login (fresh, unauthenticated context)
const anon = await browser.newContext({ viewport: { width: 1440, height: 960 } });
const anonPage = await anon.newPage();
await anonPage.goto(`${baseURL}/login`);
await anonPage.getByRole('heading', { name: 'Sign in to your workspace' }).waitFor();
await shot(anonPage, '01-login.png', { fullPage: false });
await anon.close();

// Authenticated context (reuse E2E storage state when available).
const contextOptions = { viewport: { width: 1440, height: 960 } };
if (fs.existsSync(statePath)) {
  contextOptions.storageState = statePath;
}
const context = await browser.newContext(contextOptions);
const page = await context.newPage();
if (!fs.existsSync(statePath)) {
  await page.goto(`${baseURL}/login`);
  await page.fill('#email', email);
  await page.fill('#password', password);
  await page.click('button[type=submit]');
  await page.waitForURL('**/overview', { timeout: 20_000 });
} else {
  await page.goto(`${baseURL}/overview`);
  if (page.url().includes('/login')) {
    // Stored session was invalidated (e.g. database reseeded): log in fresh.
    await page.fill('#email', email);
    await page.fill('#password', password);
    await page.click('button[type=submit]');
    await page.waitForURL('**/overview', { timeout: 20_000 });
  }
  await page.getByRole('heading', { name: 'Data health overview' }).waitFor({ timeout: 20_000 });
}
await shot(page, '02-overview.png');

await step('assets', async () => {
  await page.goto(`${baseURL}/assets`);
  await page.getByLabel('Search assets').fill('orders.csv');
  await page.getByRole('link', { name: 'orders.csv', exact: true }).waitFor();
  await shot(page, '03-assets.png');
});

let assetId = null;
await step('asset detail + profile', async () => {
  await page.getByRole('link', { name: 'orders.csv', exact: true }).click();
  await page.getByText('Schema', { exact: true }).waitFor();
  assetId =
    new URL(page.url()).searchParams.get('asset_id') ??
    page.url().match(/\/assets\/([0-9a-f-]+)/)?.[1] ??
    null;
  await shot(page, '04-asset-detail.png');
  await page.getByRole('link', { name: /Profile/ }).click();
  await page.getByText('Profile explorer').waitFor();
  await shot(page, '05-asset-profile.png');
});

await step('sources', async () => {
  await page.goto(`${baseURL}/sources`);
  await page.getByRole('heading', { name: 'Data sources' }).waitFor();
  await shot(page, '06-sources.png', { fullPage: false });
});

let contractId = null;
await step('contracts', async () => {
  await page.goto(`${baseURL}/contracts`);
  await page.getByRole('heading', { name: 'Contracts & checks' }).waitFor();
  await shot(page, '07-contracts.png', { fullPage: false });
  await page.getByRole('link', { name: 'orders', exact: true }).click();
  await page.waitForURL(/\/contracts\/[0-9a-f-]+/);
  contractId = page.url().match(/\/contracts\/([0-9a-f-]+)/)?.[1] ?? null;
  await page.getByText('Check definitions').waitFor();
  await shot(page, '08-contract-detail.png');
  if (contractId) {
    await page.goto(`${baseURL}/contracts/${contractId}?tab=edit`);
    await page
      .getByText(/Edit & validate/)
      .waitFor()
      .catch(() => {});
    await shot(page, '09-contract-edit.png');
  }
});

await step('runs', async () => {
  await page.goto(`${baseURL}/runs`);
  await page
    .getByRole('heading', { name: /Runs/ })
    .waitFor()
    .catch(() => {});
  await page.locator('table tbody tr').first().waitFor();
  await shot(page, '10-runs.png');
  await page.locator('table tbody tr a[href^="/runs/"]').first().click();
  await page.waitForURL(/\/runs\/[0-9a-f-]+/);
  await page
    .getByText('Check results')
    .waitFor()
    .catch(() => {});
  await shot(page, '11-run-detail.png');
});

await step('incidents', async () => {
  await page.goto(`${baseURL}/incidents`);
  await page.getByRole('heading', { name: 'Incidents' }).waitFor();
  await shot(page, '12-incidents.png', { fullPage: false });
  await page.locator('table tbody tr a[href^="/incidents/"]').first().click();
  await page.waitForURL(/\/incidents\/[0-9a-f-]+/);
  await page
    .getByText('Evidence at last occurrence')
    .waitFor()
    .catch(() => {});
  await shot(page, '13-incident-detail.png');
});

await step('lineage', async () => {
  await page.goto(`${baseURL}/lineage`);
  await page.waitForTimeout(1500);
  await shot(page, '14-lineage-all.png', { fullPage: false });
  if (!assetId) {
    const data = await page.evaluate(async () => {
      const res = await fetch('/api/backend/api/v1/assets?limit=5');
      return res.ok ? res.json() : null;
    });
    assetId = data?.items?.[0]?.id ?? null;
  }
  if (assetId) {
    await page.goto(`${baseURL}/lineage?asset=${assetId}`);
    await page.waitForTimeout(1500);
    await shot(page, '15-lineage-focus.png', { fullPage: false });
  }
});

await step('integrations', async () => {
  await page.goto(`${baseURL}/integrations`);
  await page.getByRole('heading', { name: 'Integrations' }).waitFor();
  await shot(page, '16-integrations.png', { fullPage: false });
});

await step('settings', async () => {
  await page.goto(`${baseURL}/settings?tab=workspace`);
  await page.getByRole('heading', { name: 'Settings' }).waitFor();
  await shot(page, '17-settings.png', { fullPage: false });
  await page.goto(`${baseURL}/settings?tab=notifications`);
  await page.getByRole('heading', { name: 'Notification channels' }).waitFor();
  await shot(page, '18-settings-notifications.png', { fullPage: false });
});

await context.close();
await browser.close();
console.log('screenshots refreshed in docs/assets/screenshots/');
