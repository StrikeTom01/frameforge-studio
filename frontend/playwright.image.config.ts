import {defineConfig} from '@playwright/test';
import path from 'node:path';
const python = process.env.FRAMEFORGE_QA_PYTHON ?? path.resolve(process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python');
export default defineConfig({
 testDir:'./e2e',testMatch:['image-generation.spec.ts','image-workspace-acceptance.spec.ts'],workers:1,retries:0,timeout:50000,
 outputDir:'../docs/production-20261202/evidence/image-browser-artifacts',
 reporter:[['list'],['json',{outputFile:'../docs/production-20261202/evidence/image-browser-results.json'}]],
 use:{baseURL:'http://127.0.0.1:8793',channel:'chrome',headless:true,viewport:{width:1440,height:1000},serviceWorkers:'block',trace:'on',screenshot:'only-on-failure'},
 // Run serially with vertical QA so its dist-qa output is never replaced mid-test.
 webServer:{command:`node node_modules/vite/bin/vite.js build --config vite.qa.config.mjs --configLoader native && "${python}" -B "${path.resolve('../tools/run_image_qa.py')}"`,url:'http://127.0.0.1:8793/api/qa-isolation',reuseExistingServer:false,timeout:60000}
});
