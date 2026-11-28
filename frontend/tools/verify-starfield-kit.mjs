import { chromium } from '@playwright/test';
import { createServer } from 'node:http';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';

const allowed = new Set(['example.html', 'starfield.css', 'starfield.umd.js', 'starfield.js']);
const server = createServer(async (request, response) => {
  const file = new URL(request.url, 'http://localhost').pathname.slice(1);
  if (!allowed.has(file)) { response.writeHead(404); response.end(); return; }
  try {
    response.setHeader('Content-Type', file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html');
    response.end(await readFile(`starfield-kit/${file}`));
  } catch { response.writeHead(500); response.end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ channel: 'chrome', headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'no-preference' });
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${server.address().port}/example.html`);
  await page.waitForFunction(() => window.nightSky?.snapshot().frames > 2);
  await page.mouse.move(1400, 700);
  await page.waitForFunction(() => window.nightSky.snapshot().center.x > 0.8);
  const snapshot = await page.evaluate(() => window.nightSky.snapshot());
  assert.equal(await page.locator('#sky canvas').count(), 1);
  assert.equal(snapshot.stars, 1050); assert.deepEqual(errors, []);
  await page.evaluate(() => window.nightSky.dispose());
  assert.equal(await page.locator('#sky canvas').count(), 0);
  const result = { timestamp: new Date().toISOString(), format: 'standalone UMD with bundled Three.js', renderer: snapshot.renderer, stars: snapshot.stars, pointer_followed: snapshot.center.x > 0.8, disposed_without_canvas: true, page_errors: errors };
  await mkdir('../docs/evaluation', { recursive: true });
  await writeFile('../docs/evaluation/portable-sky.json', JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally { await browser.close(); server.close(); }
