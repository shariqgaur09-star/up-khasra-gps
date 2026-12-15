import { defineConfig, devices } from '@playwright/test';

// Runs against a running stack (docker compose) that has the SYNTHETIC demo village
// published: `make e2e` seeds it and runs these tests in the Playwright container.
// The app must be reached via https:// or http://localhost — browsers only expose
// geolocation in secure contexts.
const baseURL = process.env.BASE_URL ?? 'http://localhost:8080';

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: {
    baseURL,
    trace: 'retain-on-failure',
    serviceWorkers: 'block',
  },
  projects: [
    {
      name: 'mobile-chromium',
      use: {
        ...devices['Pixel 7'],
        // Software WebGL so MapLibre renders in headless containers.
        launchOptions: {
          args: [
            '--enable-unsafe-swiftshader',
            '--use-gl=angle',
            '--use-angle=swiftshader',
          ],
        },
      },
    },
  ],
});
