import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

// Dedicated Vite instance; every API request is intercepted in themes.spec.ts.
// No backend server, operator data, credentials, or existing browser is used.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'themes.spec.ts',
  outputDir: fileURLToPath(new URL('./test-results/themes', import.meta.url)),
  workers: 1,
  retries: 0,
  timeout: 45000,
  expect: { timeout: 10000 },
  reporter: [
    ['list'],
    ['json', { outputFile: fileURLToPath(new URL('./test-results/themes/results.json', import.meta.url)) }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:5183',
    channel: 'chrome',
    headless: true,
    viewport: { width: 1440, height: 1000 },
    colorScheme: 'dark', // workspace auto must still default to light.
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5183 --strictPort',
    url: 'http://127.0.0.1:5183',
    reuseExistingServer: false,
    timeout: 30000,
  },
});
