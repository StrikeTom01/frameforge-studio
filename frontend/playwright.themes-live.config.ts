import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './e2e', testMatch: 'themes-live.spec.ts', workers: 1, retries: 0,
  timeout: 60000, expect: {timeout: 15000},
  outputDir: './test-results/themes-live',
  reporter: [['list'], ['json', {outputFile:'./test-results/themes-live-results.json'}]],
  use: {baseURL:'http://127.0.0.1:8765', channel:'chrome', headless:true, viewport:{width:1440,height:1000}, screenshot:'only-on-failure', trace:'retain-on-failure'},
});
