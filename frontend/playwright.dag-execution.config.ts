import { defineConfig } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import canvas from './playwright.canvas.config';
const evidence = new URL('../docs/canvas-plan-20261121/evidence/', import.meta.url);
export default defineConfig({
  ...canvas, testMatch: 'dag-execution.spec.ts', workers: 1, retries: 0, timeout: 60000,
  outputDir: fileURLToPath(new URL('qa-dag-execution-artifacts/', evidence)),
  reporter: [['list'], ['json', { outputFile: fileURLToPath(new URL('qa-dag-execution-results.json', evidence)) }]],
});
