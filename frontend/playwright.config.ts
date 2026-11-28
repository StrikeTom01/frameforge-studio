import { defineConfig } from '@playwright/test';
import path from 'node:path';

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  retries: 0,
  timeout: 45000,
  expect: { timeout: 10000 },
  reporter: [['list'], ['json', { outputFile: 'test-results/workspace-results.json' }]],
  use: { baseURL: 'http://127.0.0.1:8766', channel: 'chrome', headless: true, viewport: { width: 1600, height: 1000 }, trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: { command: `"${path.resolve('../.venv/Scripts/python.exe')}" "${path.resolve('../tools/run_ui_qa.py')}"`, url: 'http://127.0.0.1:8766/api/health', reuseExistingServer: false, timeout: 30000 },
});
