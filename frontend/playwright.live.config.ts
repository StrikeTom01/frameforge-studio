import { defineConfig } from '@playwright/test';
const runId = new Date().toISOString().replace(/[:.]/g, '-');
export default defineConfig({
  testDir: './e2e', testMatch: 'live-workbench.spec.ts', workers: 1, retries: 0,
  timeout: 480000, expect: { timeout: 20000 },
  outputDir: `./test-results/live-workbench-${runId}`,
  reporter: [['list'], ['json', {outputFile: `./test-results/live-workbench-${runId}-results.json`}]],
  use: {baseURL: 'http://127.0.0.1:8765', channel: 'chrome', headless: true,
    viewport: {width:1440,height:1000}, screenshot: 'only-on-failure', trace: 'retain-on-failure'},
});
