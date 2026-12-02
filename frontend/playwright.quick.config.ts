import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const evidence = new URL('../docs/production-20261202/evidence/', import.meta.url);
const runId = new Date().toISOString().replace(/[:.]/g, '-');
const python = process.env.FRAMEFORGE_QA_PYTHON ?? fileURLToPath(new URL(
  process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python', import.meta.url));
export default defineConfig({
  testDir: './e2e', testMatch: 'quick-creation.spec.ts', workers: 1, retries: 0,
  timeout: 45000, expect: { timeout: 10000 },
  outputDir: fileURLToPath(new URL(`quick-artifacts/${runId}/`, evidence)),
  reporter: [['list'], ['json', { outputFile: fileURLToPath(new URL(`quick-results-${runId}.json`, evidence)) }]],
  use: {
    baseURL: 'http://127.0.0.1:8794', channel: 'chrome', headless: true,
    viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block',
    trace: 'retain-on-failure', screenshot: 'only-on-failure', reducedMotion: 'reduce',
  },
  webServer: {
    command: `node node_modules/vite/bin/vite.js build --config vite.qa.config.mjs --configLoader native --outDir dist-quick-qa && "${python}" -B "${fileURLToPath(new URL('../tools/run_quick_qa.py', import.meta.url))}"`,
    url: 'http://127.0.0.1:8794/api/qa-isolation', reuseExistingServer: false, timeout: 60000,
  },
});
