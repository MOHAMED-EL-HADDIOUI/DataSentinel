import { expect, test, type Page } from '@playwright/test';
import { PASSWORD } from './helpers';

async function publishStarterContract(page: Page, name: string) {
  await page.goto('/contracts');
  await page.getByRole('link', { name: 'New contract' }).click();
  await expect(page.getByRole('heading', { name: 'New data contract' })).toBeVisible();
  await page.getByLabel('Asset').selectOption({ label: 'warehouse / public.customers (table)' });
  await page.getByLabel('Contract name').fill(name);
  const validateButton = page.getByRole('button', { name: 'Validate draft' });
  await expect(validateButton).toBeEnabled({ timeout: 15_000 });
  await validateButton.click();
  await expect(page.getByText('Contract is valid').first()).toBeVisible();
  await page.getByRole('button', { name: 'Create contract' }).click();
  await page.waitForURL(/\/contracts\/[0-9a-f-]+/, { timeout: 15_000 });
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
}

test.describe('critical data-quality workflow', () => {
  test('test a source connection', async ({ page }) => {
    await page.goto('/sources');
    await expect(page.getByRole('heading', { name: 'Data sources' })).toBeVisible();
    const filesRow = page.locator('tr', { hasText: 'files' }).first();
    await filesRow.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByText('Connection OK').first()).toBeVisible();
  });

  test('run a contract, inspect check results, acknowledge and resolve an incident', async ({
    page,
  }) => {
    await page.goto('/contracts');
    await expect(page.getByRole('heading', { name: 'Contracts & checks' })).toBeVisible();
    // Open the "orders" contract (demo seed).
    await page.getByRole('link', { name: 'orders', exact: true }).click();
    await expect(page).toHaveURL(/\/contracts\/[0-9a-f-]+/);
    await expect(page.getByText('Check definitions')).toBeVisible();
    // Execute the contract -> redirected to the run page.
    await page.getByRole('button', { name: 'Run checks' }).first().click();
    await page.waitForURL(/\/runs\/[0-9a-f-]+/, { timeout: 20_000 });
    await expect(page.getByRole('heading', { name: 'Check results' })).toBeVisible();
    await expect(
      page.locator('table tbody tr').filter({ hasText: 'orders-id-not-null' }),
    ).toBeVisible({ timeout: 25_000 });
    await expect(
      page.locator('table tbody tr').filter({ hasText: 'orders-status-valid' }).getByText('FAILED'),
    ).toBeVisible();
    // Expand evidence for the failing check.
    const failedRow = page.locator('table tbody tr').filter({ hasText: 'orders-id-not-null' });
    await failedRow.getByText('Observed / expected').click();
    await expect(failedRow.getByText('Observed (aggregate)')).toBeVisible();

    // Incidents: trigger created/updated open incidents for the failing checks.
    await page.goto('/incidents?state=OPEN');
    await expect(page.getByRole('heading', { name: 'Incidents' })).toBeVisible();
    const firstIncident = page.locator('table tbody tr a[href^="/incidents/"]').first();
    await expect(firstIncident).toBeVisible({ timeout: 15_000 });
    await firstIncident.click();
    await expect(page).toHaveURL(/\/incidents\/[0-9a-f-]+/);
    await expect(page.getByText('Evidence at last occurrence')).toBeVisible();
    await expect(page.getByText('Observed', { exact: true })).toBeVisible();

    // Acknowledge with a note.
    await page.getByRole('button', { name: 'Acknowledge' }).click();
    await page.getByLabel('Note (optional)').fill('Investigating upstream ingestion (E2E)');
    await page.getByRole('dialog').getByRole('button', { name: 'Acknowledge' }).click();
    await expect(page.getByText('Acknowledged', { exact: true }).first()).toBeVisible();
    // Resolve with a required note.
    await page.getByRole('button', { name: 'Resolve' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Resolve incident' }).click();
    await expect(page.getByText('A resolution note is required.')).toBeVisible();
    await page.getByLabel('Resolution note').fill('Backfilled missing rows (E2E resolution)');
    await page.getByRole('dialog').getByRole('button', { name: 'Resolve incident' }).click();
    await expect(page.getByText(/Resolved \d{4}-/).first()).toBeVisible();
    await expect(page.getByText('Backfilled missing rows (E2E resolution)').first()).toBeVisible();
  });

  test('browse asset schema and profile with exact/approximate labels', async ({ page }) => {
    await page.goto('/assets');
    await page.getByLabel('Search assets').fill('orders.csv');
    await expect(page.getByRole('link', { name: 'orders.csv', exact: true })).toBeVisible();
    await page.getByRole('link', { name: 'orders.csv', exact: true }).click();
    await expect(page.getByText('Schema', { exact: true })).toBeVisible();
    await expect(page.getByText('order_id', { exact: true }).first()).toBeVisible();
    await page.getByRole('link', { name: /Profile/ }).click();
    await expect(page.getByText('Profile explorer')).toBeVisible();
    await expect(page.getByText('EXACT RESULTS')).toBeVisible();
    // Inspecting a column updates the distribution/statistics inspector.
    await page.locator('table tbody tr').filter({ hasText: 'total_amount' }).click();
    await expect(page.getByText('Quantiles')).toBeVisible();
  });

  test('edit asset metadata from the asset overview and restore it', async ({ page }) => {
    await page.goto('/assets');
    await page.getByLabel('Search assets').fill('customers.csv');
    await page.getByRole('link', { name: 'customers.csv', exact: true }).click();
    await expect(page.getByText('Details', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Edit metadata' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: 'Edit asset metadata' })).toBeVisible();
    const originalOwner = await dialog.getByLabel('Owner').inputValue();
    const originalTags = await dialog.getByLabel('Tags').inputValue();
    const originalDescription = await dialog.getByLabel('Description').inputValue();
    expect(originalOwner).not.toBe('');
    const owner = `growth-e2e-${Date.now()}`;
    await dialog.getByLabel('Owner').fill(owner);
    await dialog.getByLabel('Tags').fill('customer, e2e-tag');
    await dialog.getByLabel('Description').fill('Edited from the Playwright workflow.');
    await dialog.getByRole('button', { name: 'Save metadata' }).click();
    await expect(page.getByText('Asset metadata updated').last()).toBeVisible();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(`Owner · ${owner}`)).toBeVisible();
    await expect(page.getByText('e2e-tag', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('Edited from the Playwright workflow.').first()).toBeVisible();

    // Reload to confirm persistence, then restore the seeded metadata.
    await page.reload();
    await page.getByRole('button', { name: 'Edit metadata' }).click();
    const reopened = page.getByRole('dialog');
    await expect(reopened.getByLabel('Owner')).toHaveValue(owner);
    await expect(reopened.getByLabel('Tags')).toHaveValue('customer, e2e-tag');
    await reopened.getByLabel('Owner').fill(originalOwner);
    await reopened.getByLabel('Tags').fill(originalTags);
    await reopened.getByLabel('Description').fill(originalDescription);
    await reopened.getByRole('button', { name: 'Save metadata' }).click();
    await expect(page.getByText('Asset metadata updated').last()).toBeVisible();
    await expect(page.getByText(`Owner · ${originalOwner}`)).toBeVisible();
  });

  test('ingest an OpenLineage event from the integrations page and view lineage', async ({
    page,
  }) => {
    await page.goto('/integrations');
    await expect(page.getByRole('heading', { name: 'Integrations' })).toBeVisible();
    await page.getByRole('button', { name: 'Reset to sample event' }).click();
    await page.getByRole('button', { name: 'Send event' }).click();
    await expect(page.getByText('Event accepted', { exact: true })).toBeVisible();
    await expect(page.getByText('edges_touched')).toBeVisible();
    await page.goto('/lineage');
    await expect(page.getByRole('heading', { name: 'Lineage' })).toBeVisible();
    await page
      .getByRole('button', { name: /orders\.csv/ })
      .first()
      .click();
    await expect(page.getByText('focus asset')).toBeVisible();
    await expect(page.getByText(/nodes · \d+ edges|nodes · \d+ edge/)).toBeVisible();
    // Table fallback gives an accessible alternative to the graph.
    await page.getByRole('button', { name: 'Table fallback' }).click();
    await expect(page.getByRole('columnheader', { name: 'Relation' })).toBeVisible();
    await expect(page.getByText('target', { exact: true }).first()).toBeVisible();
  });

  test('create a workspace and switch workspaces without signing out', async ({ page }) => {
    await page.goto('/settings?tab=workspace');
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();
    const name = `E2E Workspace ${Date.now()}`;
    await page.getByLabel('New workspace name').fill(name);
    await page.getByRole('button', { name: 'Create workspace' }).click();
    await expect(page.getByText(/Workspace created/).first()).toBeVisible();
    const row = page.locator('li', { hasText: name });
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Switch' }).click();
    await page.waitForURL('**/overview');
    await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
    await expect(page.getByText(name).first()).toBeVisible();
    // Switch back through the sidebar workspace switcher.
    await page.getByRole('button', { name: 'Switch workspace' }).first().click();
    await page.getByRole('menuitem', { name: /DataSentinel Demo/ }).click();
    await expect(page.getByText('DataSentinel Demo').first()).toBeVisible();

    // Retention settings persist for the current workspace (OWNER).
    await page.goto('/settings?tab=workspace');
    await page.getByLabel(/Completed runs \(days\)/).fill('30');
    const downloadPromise = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save retention' }).click();
    await expect(page.getByText('Retention updated')).toBeVisible();
    await page.getByRole('button', { name: 'Export workspace JSON' }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe('datasentinel-workspace-export.json');
  });

  test('change the account password and rotate it back', async ({ page }) => {
    const rotated = 'datasentinel-demo-rotated';
    await page.goto('/settings?tab=workspace');
    await expect(page.getByRole('heading', { name: 'Change password' })).toBeVisible();

    await page.getByLabel('Current password').fill(PASSWORD);
    await page.getByLabel('New password', { exact: true }).fill(rotated);
    await page.getByLabel('Confirm new password').fill(rotated);
    await page.getByRole('button', { name: /Update password/ }).click();
    await expect(page.getByText('Password changed').last()).toBeVisible();

    await page.getByLabel('Current password').fill(rotated);
    await page.getByLabel('New password', { exact: true }).fill(PASSWORD);
    await page.getByLabel('Confirm new password').fill(PASSWORD);
    await page.getByRole('button', { name: /Update password/ }).click();
    await expect(page.getByText('Password changed').last()).toBeVisible();
  });

  test('rename the workspace from settings and restore it', async ({ page }) => {
    await page.goto('/settings?tab=workspace');
    await expect(page.getByRole('heading', { name: 'Rename workspace' })).toBeVisible();
    const nameInput = page.getByLabel('Workspace name', { exact: true });
    const original = await nameInput.inputValue();
    const renamed = `${original} E2E`;
    await nameInput.fill(renamed);
    await page.getByRole('button', { name: 'Save workspace name' }).click();
    await expect(page.getByText('Workspace renamed').last()).toBeVisible();
    await expect(page.getByText(renamed, { exact: true }).first()).toBeVisible();

    // Reload to confirm persistence, then restore the demo workspace name.
    await page.reload();
    await expect(page.getByLabel('Workspace name', { exact: true })).toHaveValue(renamed);
    await page.getByLabel('Workspace name', { exact: true }).fill(original);
    await page.getByRole('button', { name: 'Save workspace name' }).click();
    await expect(page.getByText('Workspace renamed').last()).toBeVisible();
    await expect(page.getByLabel('Workspace name', { exact: true })).toHaveValue(original);
  });

  test('update the account display name from settings and restore it', async ({ page }) => {
    await page.goto('/settings?tab=workspace');
    await expect(page.getByRole('heading', { name: 'Your profile' })).toBeVisible();
    const original = await page.getByLabel('Display name').inputValue();
    const renamed = `${original} E2E`;
    await page.getByLabel('Display name').fill(renamed);
    await page.getByRole('button', { name: 'Save display name' }).click();
    await expect(page.getByText('Display name updated').last()).toBeVisible();
    await expect(page.getByText(renamed, { exact: true }).first()).toBeVisible();

    // Reload to confirm persistence, then restore the demo display name.
    await page.reload();
    await expect(page.getByLabel('Display name')).toHaveValue(renamed);
    await page.getByLabel('Display name').fill(original);
    await page.getByRole('button', { name: 'Save display name' }).click();
    await expect(page.getByText('Display name updated').last()).toBeVisible();
    await expect(page.getByText(original, { exact: true }).first()).toBeVisible();
  });

  test('create an invitation and accept it as a new member', async ({ page }) => {
    await page.goto('/settings?tab=members');
    await expect(page.getByRole('heading', { name: 'Members' })).toBeVisible();
    const email = `e2e-invite-${Date.now()}@example.com`;
    await page.getByLabel('Email').fill(email);
    await page.getByLabel('Role').selectOption('ANALYST');
    await page.getByRole('button', { name: 'Send invitation' }).click();
    await expect(page.getByText('Invitation created')).toBeVisible();
    const link = await page.locator('#invitation-link').inputValue();
    expect(link).toContain('/accept-invite?token=');

    // Accept as the invited user in a clean browser state (no owner session).
    await page.context().clearCookies();
    await page.goto(link);
    await expect(page.getByRole('heading', { name: 'Accept your invitation' })).toBeVisible();
    await page.getByLabel('Display name').fill('Invited Teammate');
    await page.getByLabel('Password').fill('invited-password-1');
    await page.getByRole('button', { name: /Accept invitation/ }).click();
    await page.waitForURL('**/overview', { timeout: 20_000 });
    await expect(page.getByRole('heading', { name: 'Data health overview' })).toBeVisible();
  });

  test('add a member directly from settings and change their role', async ({ page }) => {
    await page.goto('/settings?tab=members');
    await expect(page.getByRole('heading', { name: 'Members' })).toBeVisible();
    const suffix = Date.now();
    const email = `e2e-member-${suffix}@example.com`;
    await page.getByRole('button', { name: 'Add member' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: 'Add a member' })).toBeVisible();
    await dialog.getByLabel('Full name').fill('Direct Member');
    await dialog.getByLabel('Email').fill(email);
    await dialog.getByLabel('Temporary password').fill('member-password-1');
    await dialog.getByLabel('Role', { exact: true }).selectOption('ANALYST');
    await dialog.getByRole('button', { name: 'Add member' }).click();
    await expect(page.getByText('Member added')).toBeVisible();

    const roleSelect = page.getByLabel(`Role for ${email}`);
    await expect(roleSelect).toHaveValue('ANALYST');
    await expect(page.getByText(email, { exact: true })).toBeVisible();
    await roleSelect.selectOption('VIEWER');
    await expect(page.getByText('Role updated')).toBeVisible();
    await expect(roleSelect).toHaveValue('VIEWER');
  });

  test('create Slack and PagerDuty notification channels from settings', async ({ page }) => {
    await page.goto('/settings?tab=notifications');
    await expect(page.getByRole('heading', { name: 'Notification channels' })).toBeVisible();
    const slackName = `e2e-slack-${Date.now()}`;
    await page.getByRole('button', { name: 'Add channel' }).click();
    await page.getByLabel('Name').fill(slackName);
    await page.getByLabel('Type').selectOption('SLACK');
    await page.getByLabel('Slack webhook URL').fill('http://127.0.0.1:9/e2e-slack');
    await page.getByRole('dialog').getByRole('button', { name: 'Create channel' }).click();
    await expect(page.getByText(slackName)).toBeVisible();
    await page
      .locator('tr', { hasText: slackName })
      .getByRole('button', { name: 'Delete' })
      .click();
    await expect(page.getByText(slackName)).toHaveCount(0);

    const pdName = `e2e-pd-${Date.now()}`;
    await page.getByRole('button', { name: 'Add channel' }).click();
    await page.getByLabel('Name').fill(pdName);
    await page.getByLabel('Type').selectOption('PAGERDUTY');
    await page.getByLabel('Routing key').fill('e2e-routing-key');
    await page.getByRole('dialog').getByRole('button', { name: 'Create channel' }).click();
    await expect(page.getByText(pdName)).toBeVisible();
    await page.locator('tr', { hasText: pdName }).getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByText(pdName)).toHaveCount(0);
  });

  test('ingest dbt sample artifacts and open the ingested validation run', async ({ page }) => {
    await page.goto('/integrations');
    await page.getByRole('tab', { name: /dbt/i }).click();
    await page.getByRole('button', { name: 'Load sample artifacts' }).click();
    await page.getByRole('button', { name: 'Ingest artifacts' }).click();
    await expect(page.getByText('Artifacts ingested', { exact: true })).toBeVisible();
    const runLink = page.getByRole('link', { name: /Open ingested validation run/ });
    await expect(runLink).toBeVisible();
    await runLink.click();
    await expect(page).toHaveURL(/\/runs\/[0-9a-f-]+/);
    await expect(page.getByText('Check results')).toBeVisible();
    const dbtRow = page
      .locator('table tbody tr')
      .filter({ hasText: 'test.demo.accepted_values_orders_status' })
      .first();
    await expect(dbtRow).toContainText('dbt_test');
    await expect(dbtRow).toContainText('FAILED');
  });

  test('notification channel lifecycle in settings', async ({ page }) => {
    await page.goto('/settings?tab=notifications');
    await expect(page.getByRole('heading', { name: 'Notification channels' })).toBeVisible();
    const channelName = `e2e-webhook-${Date.now()}`;
    await page.getByRole('button', { name: 'Add channel' }).click();
    await page.getByLabel('Name').fill(channelName);
    await page.getByLabel('Webhook URL').fill('http://127.0.0.1:9/e2e-hook');
    await page.getByRole('dialog').getByRole('button', { name: 'Create channel' }).click();
    await expect(page.getByText(channelName)).toBeVisible();
    const row = page.locator('tr', { hasText: channelName });
    await row.getByRole('button', { name: 'Edit' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: 'Edit notification channel' })).toBeVisible();
    await expect(dialog.getByLabel('Webhook URL')).toHaveValue('http://127.0.0.1:9/e2e-hook');
    const editedName = `${channelName}-edited`;
    await dialog.getByLabel('Name').fill(editedName);
    await dialog.getByLabel('Webhook URL').fill('http://127.0.0.1:9/e2e-hook-edited');
    await dialog.getByLabel('Signing secret (optional)').fill('e2e-signing-secret');
    await dialog.getByRole('button', { name: 'Save channel' }).click();
    await expect(page.getByText('Notification channel updated').last()).toBeVisible();
    const editedRow = page.locator('tr', { hasText: editedName });
    await expect(editedRow).toContainText('e2e-hook-edited');
    await expect(page.getByText(channelName, { exact: true })).toHaveCount(0);
    await editedRow.getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByText(editedName)).toHaveCount(0);
  });

  test('register a SQLite source, test the connection and discover its assets', async ({
    page,
  }) => {
    const name = `e2e-sqlite-${Date.now()}`;
    await page.goto('/sources');
    await expect(page.getByRole('heading', { name: 'Data sources' })).toBeVisible();
    await page.getByRole('button', { name: 'Add data source' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Name').fill(name);
    await dialog.getByLabel('Source type').selectOption('sqlite');
    await dialog.getByLabel('SQLite database path').fill('examples/sample-data/support.sqlite');
    await dialog.getByRole('button', { name: 'Add data source' }).click();
    await expect(page.getByText('Data source registered')).toBeVisible();

    const row = page.locator('tr', { hasText: name });
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByText('Connection OK').first()).toBeVisible();
    await row.getByRole('button', { name: 'Discover' }).click();
    await expect(page.getByText('Run succeeded')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole('status').filter({ hasText: 'Discovered 2 assets' })).toBeVisible();

    await page.goto('/assets');
    await page.getByLabel('Search assets').fill('support_tickets');
    await expect(
      page.locator('tr', { hasText: 'support_tickets' }).filter({ hasText: name }).first(),
    ).toBeVisible();
  });

  test('edit a SQLite source configuration, bump its version and reset its status', async ({
    page,
  }) => {
    const name = `e2e-edit-${Date.now()}`;
    const renamed = `${name}-v2`;
    await page.goto('/sources');
    await expect(page.getByRole('heading', { name: 'Data sources' })).toBeVisible();
    await page.getByRole('button', { name: 'Add data source' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Name').fill(name);
    await dialog.getByLabel('Source type').selectOption('sqlite');
    await dialog.getByLabel('SQLite database path').fill('examples/sample-data/support.sqlite');
    await dialog.getByRole('button', { name: 'Add data source' }).click();
    await expect(page.getByText('Data source registered')).toBeVisible();

    const row = page.locator('tr', { hasText: name });
    await expect(row.getByText('UNTESTED')).toBeVisible();
    await row.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByText('Connection OK').first()).toBeVisible();
    await expect(row.getByText('OK', { exact: true })).toBeVisible();

    await row.getByRole('button', { name: `More actions for ${name}` }).click();
    await page.getByRole('menuitem', { name: 'Edit configuration' }).click();
    const editDialog = page.getByRole('dialog');
    await expect(editDialog.getByRole('heading', { name: 'Edit data source' })).toBeVisible();
    await expect(editDialog.getByLabel('Source type')).toBeDisabled();
    await editDialog.getByLabel('Name').fill(renamed);
    await editDialog.getByRole('button', { name: 'Save changes' }).click();
    await expect(page.getByText('Data source updated')).toBeVisible();

    const updated = page.locator('tr', { hasText: renamed });
    await expect(updated).toBeVisible();
    await expect(updated).toContainText('v2');
    await expect(updated.getByText('UNTESTED')).toBeVisible();
    await updated.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByText('Connection OK').first()).toBeVisible();
    await expect(updated.getByText('OK', { exact: true })).toBeVisible();
  });

  test('author a contract from the starter YAML, validate and publish version 1', async ({
    page,
  }) => {
    const name = `e2e-contract-${Date.now()}`;
    await publishStarterContract(page, name);
    await expect(page.getByText('Check definitions · v1')).toBeVisible();
    await expect(
      page.locator('table tbody tr').filter({ hasText: 'row-count-present' }),
    ).toBeVisible();

    await page.goto('/contracts');
    await page.getByLabel('Search contracts').fill(name);
    await page.getByRole('button', { name: 'Filter' }).click();
    await expect(page.getByRole('link', { name, exact: true })).toBeVisible();
  });

  test('edit a contract to v2, inspect version history and toggle its status', async ({ page }) => {
    const name = `e2e-edit-contract-${Date.now()}`;
    await publishStarterContract(page, name);

    await page.getByRole('link', { name: 'Edit & validate' }).click();
    await expect(page).toHaveURL(/\?tab=edit$/);
    const editor = page.locator('.cm-content');
    await expect(editor).toBeVisible();
    await editor.click();
    await page.keyboard.press('Control+End');
    await page.keyboard.press('Enter');
    await page.keyboard.type('# e2e edit note');
    await expect(editor).toContainText('# e2e edit note');

    await page.getByRole('button', { name: 'Validate draft' }).click();
    await expect(page.getByText('Contract is valid').first()).toBeVisible();
    await expect(
      page.getByText('Draft is valid against the contract schema and target asset.'),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Save as v2' }).click();
    await expect(page.getByText('Saved version 2').first()).toBeVisible();

    await page.getByRole('link', { name: 'Versions' }).click();
    await expect(page).toHaveURL(/\?tab=versions$/);
    await expect(page.getByText('Version history')).toBeVisible();
    await expect(
      page.locator('li').filter({ hasText: 'v2' }).filter({ hasText: 'current' }),
    ).toBeVisible();
    await expect(
      page.locator('li').filter({ hasText: 'v1' }).filter({ hasText: 'archived' }),
    ).toBeVisible();

    await page.getByRole('button', { name: 'Disable' }).click();
    await expect(page.getByText('Contract disabled').first()).toBeVisible();
    await expect(
      page.getByText('Contract is disabled — re-enable it to run checks.'),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: 'Run checks' }).first()).toBeDisabled();
    await page.getByRole('button', { name: 'Enable' }).click();
    await expect(page.getByText('Contract active').first()).toBeVisible();
    await expect(page.getByText('Contract is disabled — re-enable it to run checks.')).toHaveCount(
      0,
    );
    await expect(page.getByRole('button', { name: 'Run checks' }).first()).toBeEnabled();
  });

  test('create a scoped API key, use it via Bearer auth and revoke it', async ({ page }) => {
    const keyName = `e2e-key-${Date.now()}`;
    await page.goto('/settings?tab=api-keys');
    await expect(page.getByRole('heading', { name: 'API keys' })).toBeVisible();
    await page.getByRole('button', { name: 'Create API key' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Name').fill(keyName);
    await dialog.getByLabel('Role', { exact: true }).selectOption('VIEWER');
    await dialog.getByLabel('Full access within the selected role (*)').uncheck();
    await dialog.getByLabel('sources:read', { exact: true }).check();
    await dialog.getByRole('button', { name: 'Create key' }).click();

    const secret = await page.getByLabel('API key secret').textContent();
    expect(secret).toMatch(/^ds_.+/);
    const headers = { Authorization: `Bearer ${secret}` };
    const allowed = await page.request.get('/api/backend/api/v1/data-sources', { headers });
    expect(allowed.status()).toBe(200);
    const denied = await page.request.post('/api/backend/api/v1/data-sources', {
      headers,
      data: {
        name: 'should-not-exist',
        type: 'csv',
        config_safe: { path: 'examples/sample-data' },
      },
    });
    expect(denied.status()).toBe(403);
    expect((await denied.json()).error.code).toBe('permission_denied');

    await page.reload();
    const row = page.locator('tr', { hasText: keyName });
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Revoke' }).click();
    await expect(page.getByText('API key revoked')).toBeVisible();
    await expect(row.getByText('Revoked')).toBeVisible();
    const revoked = await page.request.get('/api/backend/api/v1/auth/me', { headers });
    expect(revoked.status()).toBe(401);
  });
});
