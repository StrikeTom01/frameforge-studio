import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
export default defineConfig({
  outputDir: fileURLToPath(new URL('./test-results/productivity-artifacts', import.meta.url)),
  testDir: './e2e', testMatch: 'productivity.spec.ts', workers: 1, retries: 0, timeout: 30000,
  reporter: [['list'], ['json', { outputFile: fileURLToPath(new URL('./test-results/productivity-results.json', import.meta.url)) }]],
  use: { baseURL: 'http://127.0.0.1:5179', channel: 'chrome', headless: true, viewport: { width: 1440, height: 1000 }, screenshot: 'only-on-failure', trace: 'retain-on-failure' },
  webServer: { command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5179 --strictPort', url: 'http://127.0.0.1:5179', reuseExistingServer: false, timeout: 30000 },
});
