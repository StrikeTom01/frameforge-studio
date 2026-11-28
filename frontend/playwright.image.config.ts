import {defineConfig} from '@playwright/test';
import path from 'node:path';
export default defineConfig({
 testDir:'./e2e',testMatch:['image-generation.spec.ts','image-workspace-acceptance.spec.ts'],workers:1,retries:0,timeout:50000,
 outputDir:'../docs/canvas-plan-20261121/evidence/image-browser-artifacts',
 reporter:[['list'],['json',{outputFile:'../docs/canvas-plan-20261121/evidence/image-browser-results.json'}]],
 use:{baseURL:'http://127.0.0.1:8793',channel:'chrome',headless:true,viewport:{width:1440,height:1000},trace:'on',screenshot:'only-on-failure'},
 webServer:{command:`"${path.resolve('../.venv/Scripts/python.exe')}" "${path.resolve('../tools/run_image_qa.py')}"`,url:'http://127.0.0.1:8793/api/qa-isolation',reuseExistingServer:false,timeout:30000}
});
