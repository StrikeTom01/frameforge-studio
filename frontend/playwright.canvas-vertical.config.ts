import {defineConfig} from '@playwright/test';
import path from 'node:path';
export default defineConfig({
 testDir:'./e2e',testMatch:'canvas-vertical.spec.ts',workers:1,retries:0,timeout:45000,
 outputDir:'../docs/canvas-plan-20261121/evidence/vertical-artifacts',
 reporter:[['list'],['json',{outputFile:'../docs/canvas-plan-20261121/evidence/vertical-results.json'}]],
 use:{baseURL:'http://127.0.0.1:8792',channel:'chrome',headless:true,viewport:{width:1440,height:1000},trace:'on',screenshot:'only-on-failure'},
 webServer:{command:`"${path.resolve('../.venv/Scripts/python.exe')}" "${path.resolve('../tools/run_canvas_vertical_qa.py')}"`,url:'http://127.0.0.1:8792/api/qa-isolation',reuseExistingServer:false,timeout:30000}
});
