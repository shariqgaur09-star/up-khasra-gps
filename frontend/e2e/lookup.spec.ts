/**
 * End-to-end: GPS permission → village → Khasra → map → plot selection.
 * Uses only the SYNTHETIC demo village (81°E on the equator), never real village data.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';

const VILLAGE = 'SYNTHETIC-DEMO-VILLAGE';

interface PlotFeature {
  properties: { plot_id: string; khasra_number: string; label_point: [number, number] };
}

async function labelPoint(request: APIRequestContext, khasra: string): Promise<[number, number]> {
  const resp = await request.get(`/api/v1/villages/${VILLAGE}/plots`);
  expect(resp.ok(), 'run `make e2e` (it seeds the synthetic demo village)').toBeTruthy();
  const body = (await resp.json()) as { features: PlotFeature[] };
  const plot = body.features.find((f) => f.properties.khasra_number === khasra);
  if (!plot) throw new Error(`synthetic plot ${khasra} not found`);
  return plot.properties.label_point;
}

test('GPS lookup identifies the Khasra and shows it on the map', async ({ page, context, request }) => {
  const [lng, lat] = await labelPoint(request, 'SYN-1');
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: lat, longitude: lng, accuracy: 3 });

  await page.goto('/');
  await expect(page.getByText('Informational tool — not a legal land record')).toBeVisible();
  await page.getByRole('link', { name: 'Find my Khasra' }).click();
  await page.getByRole('button', { name: 'Use my location' }).click();

  await expect(page.getByTestId('khasra-number')).toHaveText('SYN-1');
  await expect(page.getByTestId('village-name')).toHaveText('Synthetic Demo Village (TEST DATA)');
  await expect(page.getByText('Synthetic (test data)').first()).toBeVisible();
  await expect(page.getByTestId('accuracy-badge')).toContainText('±3 m');

  await page.getByRole('link', { name: 'View on map' }).click();
  await expect(page.getByRole('heading', { name: 'Synthetic Demo Village (TEST DATA)' })).toBeVisible();
  await expect(page.getByTestId('selected-khasra')).toHaveText('SYN-1');
  // MapLibre actually rendered (WebGL canvas present).
  await expect(page.locator('canvas.maplibregl-canvas')).toBeVisible();

  // Manual selection by search, then via a neighbouring plot.
  await page.getByRole('searchbox', { name: 'Search Khasra number' }).fill('SYN-5/1');
  await page.getByRole('button', { name: 'Find' }).click();
  await expect(page.getByTestId('selected-khasra')).toHaveText('SYN-5/1');
  await page.getByRole('button', { name: 'SYN-4' }).click();
  await expect(page.getByTestId('selected-khasra')).toHaveText('SYN-4');
});

test('a position on a shared boundary is never reported as one definitive Khasra', async ({ page, context, request }) => {
  const [lng1, lat1] = await labelPoint(request, 'SYN-1');
  const [lng2] = await labelPoint(request, 'SYN-2');
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: lat1, longitude: (lng1 + lng2) / 2, accuracy: 3 });

  await page.goto('/locate');
  await page.getByRole('button', { name: 'Use my location' }).click();

  await expect(page.getByText('More than one plot is possible')).toBeVisible();
  await expect(page.getByTestId('khasra-number')).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'View', exact: true })).toHaveCount(2);
});

test('denied location permission is explained', async ({ page }) => {
  await page.goto('/locate');
  await page.getByRole('button', { name: 'Use my location' }).click();
  await expect(page.getByRole('alert')).toContainText('Location permission was denied');
});

test('typed GPS coordinates look up the Khasra without device location', async ({ page, request }) => {
  const [lng, lat] = await labelPoint(request, 'SYN-2');

  await page.goto('/locate');
  const form = page.getByRole('form', { name: 'Enter coordinates' });
  await form.getByLabel('Latitude, longitude').fill('not a coordinate');
  await form.getByRole('button', { name: 'Look up' }).click();
  await expect(form.getByRole('alert')).toContainText('Enter latitude and longitude');

  await form.getByLabel('Latitude, longitude').fill(`${String(lat)}, ${String(lng)}`);
  await form.getByLabel('Accuracy (m)').fill('3');
  await form.getByRole('button', { name: 'Look up' }).click();
  await expect(page.getByTestId('khasra-number')).toHaveText('SYN-2');
});
