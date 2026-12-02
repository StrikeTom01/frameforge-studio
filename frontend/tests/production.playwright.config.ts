import {defineConfig} from '@playwright/test';
import {fileURLToPath} from 'node:url';
const run = new Date().toISOString().replace(/[:.]/g, '-');
export default defineConfig({testDir:'.',testMatch:'production.browser.spec.ts',workers:1,retries:0,timeout:30000,
  globalSetup:fileURLToPath(new URL('./production.setup.ts',import.meta.url)),
  reporter:[['list'],['json',{outputFile:fileURLToPath(new URL(`../../backend/app/production/qa/browser-results-${run}.json`,import.meta.url))}]],
  outputDir:fileURLToPath(new URL(`../../backend/app/production/qa/browser-${run}`,import.meta.url)),
  use:{baseURL:'http://127.0.0.1:5189',channel:'chrome',headless:true,viewport:{width:1440,height:1100},trace:'retain-on-failure',screenshot:'only-on-failure'},
  webServer:{command:'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5189 --strictPort',cwd:fileURLToPath(new URL('../',import.meta.url)),url:'http://127.0.0.1:5189',reuseExistingServer:false}});
