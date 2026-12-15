/**
 * Admin and offline flows against the SYNTHETIC demo village (never real data).
 * `make e2e` provides a temporary administrator via E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD.
 */
import { expect, test } from '@playwright/test';

const VILLAGE = 'SYNTHETIC-DEMO-VILLAGE';
const email = process.env.E2E_ADMIN_EMAIL ?? '';
const password = process.env.E2E_ADMIN_PASSWORD ?? '';

test('administrator signs in and reviews the published synthetic map', async ({ page }) => {
  test.skip(!email || !password, 'E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD not provided (run via `make e2e`)');

  await page.goto('/admin');
  await expect(page.getByRole('heading', { name: 'Administrator sign in' })).toBeVisible();
  await page.getByLabel('Email or username').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();

  await page.getByRole('link', { name: 'Synthetic Demo Village (TEST DATA)' }).click();
  await expect(page.getByRole('heading', { name: `Village ${VILLAGE}` })).toBeVisible();
  const sheet = page.getByRole('region', { name: 'Map sheet SYNTHETIC demo sheet' });
  await expect(sheet.getByRole('cell', { name: 'published' })).toBeVisible();

  await sheet.getByRole('link', { name: /^v\d+$/ }).first().click();
  await expect(page.getByText('Publication published')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Khasra plots (7)' })).toBeVisible();
  await expect(page.getByTestId('plot-editor-map').locator('canvas')).toBeVisible();
  await page.getByText(/Processing jobs/).click();
  await expect(page.getByText('georeference').first()).toBeVisible();

  await page.getByRole('link', { name: 'Audit log' }).click();
  await expect(page.getByRole('heading', { name: 'Audit log' })).toBeVisible();
  await expect(page.getByText('auth.login').first()).toBeVisible();

  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'Administrator sign in' })).toBeVisible();
});

test('a saved village map answers GPS lookups while offline', async ({ page, context, request }) => {
  const resp = await request.get(`/api/v1/villages/${VILLAGE}/plots`);
  const plots = (await resp.json()) as { features: { properties: { khasra_number: string; label_point: [number, number] } }[] };
  const target = plots.features.find((f) => f.properties.khasra_number === 'SYN-4');
  if (!target) throw new Error('synthetic plot SYN-4 missing');
  const [lng, lat] = target.properties.label_point;

  await page.goto(`/villages/${VILLAGE}/map`);
  await page.getByRole('button', { name: 'Save for offline use' }).click();
  await expect(page.getByTestId('offline-status')).toContainText('Saved for offline use: v1');

  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: lat, longitude: lng, accuracy: 4 });
  await page.goto('/locate');
  await context.setOffline(true);
  await expect(page.getByRole('status').filter({ hasText: 'Offline' }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Use my location' }).click();

  await expect(page.getByText(/Offline — result from a map saved on this device/)).toBeVisible();
  await expect(page.getByTestId('khasra-number')).toHaveText('SYN-4');
  await expect(page.getByText(/map version v1/)).toBeVisible();
  await context.setOffline(false);
});
