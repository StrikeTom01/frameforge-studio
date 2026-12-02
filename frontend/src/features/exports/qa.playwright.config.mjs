import { defineConfig } from '@playwright/test';
import path from 'node:path';
const frontend = path.resolve(import.meta.dirname, '../../..');
const repo = path.resolve(frontend, '..');
const python = process.env.EXPORT_QA_PYTHON ?? path.join(repo, '.venv/Scripts/python.exe');
export default defineConfig({
  testDir: path.join(frontend, 'e2e'), testMatch: 'export*.spec.ts', workers: 1, retries: 0, timeout: 60000,
  outputDir: path.join(frontend, 'src/features/exports/qa-results'),
  reporter: [['list'], ['json', { outputFile: path.join(frontend, 'src/features/exports/qa-results/results.json') }]],
  use: { baseURL: 'http://127.0.0.1:5198', channel: 'chrome', headless: true, viewport: { width: 1440, height: 1000 }, trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: [
    { command: `"${python}" -m backend.app.exports.qa_server`, cwd: repo, url: 'http://127.0.0.1:8798/api/exports-qa', reuseExistingServer: false, timeout: 30000 },
    { command: 'node node_modules/vite/bin/vite.js --config src/features/exports/qa.vite.config.ts', cwd: frontend, url: 'http://127.0.0.1:5198/src/features/exports/qa.html', reuseExistingServer: false, timeout: 30000 },
  ],
});
