import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import canvas from './playwright.canvas.config';

// Serial with canvas acceptance: same disposable backend/Vite ports, never 8765.
const evidence = new URL('../docs/canvas-plan-20261121/evidence/', import.meta.url);
export default defineConfig({
  ...canvas,
  testMatch: 'dag-acceptance.spec.ts',
  workers: 1, retries: 0, timeout: 45000,
  outputDir: fileURLToPath(new URL('qa-dag-artifacts/', evidence)),
  reporter: [['list'], ['json', { outputFile: fileURLToPath(new URL('qa-dag-results.json', evidence)) }]],
});
