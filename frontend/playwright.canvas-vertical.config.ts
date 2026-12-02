import {defineConfig} from '@playwright/test';
import path from 'node:path';
const python = process.env.FRAMEFORGE_QA_PYTHON ?? path.resolve(process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python');
export default defineConfig({
 testDir:'./e2e',testMatch:'canvas-vertical.spec.ts',workers:1,retries:0,timeout:45000,
 outputDir:'../docs/production-20261202/evidence/vertical-artifacts',
 reporter:[['list'],['json',{outputFile:'../docs/production-20261202/evidence/vertical-results.json'}]],
 use:{baseURL:'http://127.0.0.1:8792',channel:'chrome',headless:true,viewport:{width:1440,height:1000},serviceWorkers:'block',trace:'on',screenshot:'only-on-failure'},
 // Run serially with image QA: both intentionally use the disposable dist-qa build.
 webServer:{command:`node node_modules/vite/bin/vite.js build --config vite.qa.config.mjs --configLoader native && "${python}" -B "${path.resolve('../tools/run_canvas_vertical_qa.py')}"`,url:'http://127.0.0.1:8792/api/qa-isolation',reuseExistingServer:false,timeout:60000}
});
