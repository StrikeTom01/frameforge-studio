import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const evidence = new URL('../docs/production-20261202/evidence/', import.meta.url);
const python = process.env.FRAMEFORGE_QA_PYTHON ?? fileURLToPath(new URL(
  process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python', import.meta.url));
export default defineConfig({
  testDir: './e2e', testMatch: 'canvas-acceptance.spec.ts', workers: 1, retries: 0,
  timeout: 30000, expect: { timeout: 7000 },
  outputDir: fileURLToPath(new URL('qa-c01-artifacts/', evidence)),
  reporter: [['list'], ['json', { outputFile: fileURLToPath(new URL('qa-c01-results.json', evidence)) }]],
  use: {
    baseURL: 'http://127.0.0.1:5184', channel: 'chrome', headless: true,
    viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block',
    trace: 'on', screenshot: 'only-on-failure', reducedMotion: 'reduce',
  },
  webServer: [
    { command: `"${python}" -B "${fileURLToPath(new URL('../tools/qa_canvas_server.py', import.meta.url))}"`,
      url: 'http://127.0.0.1:8791/api/qa-isolation', reuseExistingServer: false, timeout: 30000 },
    { command: 'node node_modules/vite/bin/vite.js --config vite.qa.config.mjs --configLoader native --host 127.0.0.1 --port 5184 --strictPort',
      url: 'http://127.0.0.1:5184', reuseExistingServer: false, timeout: 30000 },
  ],
});
