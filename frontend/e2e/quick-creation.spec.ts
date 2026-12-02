import { test as base, expect, type APIRequestContext, type Page } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const origin = 'http://127.0.0.1:8794';
const key = 'frameforge:quick:v1';
const idea = '清晨的湖边，一只蓝色几何机器人迎着金色阳光挥手，镜头缓慢前推。离线验收非AI。';
const hash = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
type Evidence = { events: Array<any>; orders: number; counts: Record<string, number>; unexpected: string[]; blocked_network: string[]; artifact_sha256: string };
type Traffic = { method: string; path: string };
async function evidence(request: APIRequestContext): Promise<Evidence> {
  const response = await request.get('/api/qa-events');
  expect(response.ok()).toBeTruthy();
  return response.json();
}
async function scenario(request: APIRequestContext, name: string) {
  expect((await request.post('/api/qa-scenario', { data: { name } })).ok()).toBeTruthy();
}
async function session(page: Page) {
  return page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? 'null'), key);
}
const test = base.extend<{ baseline: Evidence; traffic: Traffic[] }>({
  baseline: async ({ request }, use) => {
    expect(await (await request.get('/api/qa-isolation')).json()).toEqual({
      suite: 'quick', temporary_data: true, external_network: false, provider: 'HTTP_MOCK_NOT_AI',
    });
    await scenario(request, 'success');
    await use(await evidence(request));
  },
  traffic: [async ({ context, page, request, baseline }, use, info) => {
    const requests: Traffic[] = [], forbidden: string[] = [], errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {
      const url = new URL(request.url());
      if (url.pathname.startsWith('/api/')) requests.push({ method: request.method(), path: url.pathname });
    });
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin !== origin) {
        forbidden.push(route.request().url()); return route.abort('blockedbyclient');
      }
      return route.continue();
    });
    await context.routeWebSocket(/.*/, socket => { forbidden.push(socket.url()); socket.close(); });
    await use(requests);
    const after = await evidence(request);
    await info.attach('quick-real-backend-evidence', {
      body: JSON.stringify({ baseline, after, requests, forbidden, errors, fixture: true, ai_quality_verified: false }, null, 2),
      contentType: 'application/json',
    });
    expect(after.unexpected).toEqual([]);
    expect(after.blocked_network).toEqual([]);
    expect(forbidden).toEqual([]);
    expect(errors).toEqual([]);
  }, { auto: true }],
});

async function start(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('quick-creation')).toBeVisible();
  await page.getByLabel('创作想法', { exact: true }).fill(idea);
  await expect(page.getByLabel('快速视频模型', { exact: true })).toBeEnabled();
}
async function quote(page: Page) {
  const quick = page.getByTestId('quick-creation');
  await quick.getByRole('button', { name: '即刻造梦', exact: true }).click();
  await expect(quick.getByRole('region', { name: '创作内容确认' })).toContainText(idea);
  await quick.getByRole('button', { name: '确认内容并估价', exact: true }).click();
  await expect(quick.getByLabel('确认本次视频费用')).toBeVisible();
  await expect(quick).toContainText('预计 ¥1.250');
  await expect(quick).toContainText('本次报价上界 ¥1.750');
}
async function submit(page: Page) {
  await page.getByLabel('确认本次视频费用').check();
  await page.getByRole('button', { name: '确认并生成视频', exact: true }).click();
}
async function completed(page: Page, request: APIRequestContext) {
  const result = page.getByTestId('quick-result');
  await expect(result.getByRole('heading', { name: '已完成', exact: true })).toBeVisible({ timeout: 25000 });
  const video = result.locator('video');
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState >= 2 && v.videoWidth > 0)).toBe(true);
  await video.evaluate((v: HTMLVideoElement) => { v.muted = true; return v.play(); });
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(0);
  const downloadEvent = page.waitForEvent('download');
  await result.getByRole('link', { name: '下载视频' }).click();
  const download = await downloadEvent;
  expect(await download.failure()).toBeNull();
  const downloaded = await download.path();
  expect(downloaded).not.toBeNull();
  expect(hash(await readFile(downloaded!))).toBe((await evidence(request)).artifact_sha256);
  await expect(page.getByTestId('quick-creation')).toBeVisible();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem('frameforge:session') ?? '{}').view)).not.toBe('studio');
}

test('Q01 homepage confirmation gates, double click creates one order, playable download and reload', async ({ page, request, baseline, traffic }) => {
  await start(page);
  await expect(page.getByLabel('快速视频清晰度')).toHaveValue('768p');
  await expect(page.getByLabel('快速视频比例')).toHaveValue('16:9');
  await expect(page.getByLabel('快速视频时长')).toHaveValue('4');
  await expect(page.getByTestId('quick-creation').locator('details').filter({
    has: page.getByText('智能生成创意 · 可选', { exact: true }),
  })).toHaveJSProperty('open', false);
  await expect(page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true })).toBeInViewport({ ratio: 1 });
  expect((await evidence(request)).counts).toEqual(baseline.counts);
  await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
  await expect(page.getByRole('region', { name: '创作内容确认' })).toContainText(idea);
  expect((await evidence(request)).counts).toEqual(baseline.counts);
  await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
  await expect(page.getByLabel('确认本次视频费用')).toBeVisible();
  await expect(page.getByTestId('quick-creation')).toContainText('预计 ¥1.250');
  await expect(page.getByTestId('quick-creation')).toContainText('本次报价上界 ¥1.750');
  await expect(page.getByRole('button', { name: '确认并生成视频', exact: true })).toBeDisabled();
  const before = await evidence(request);
  expect(before.counts.projects).toBe(baseline.counts.projects + 1);
  expect(before.counts.generation_tasks).toBe(baseline.counts.generation_tasks);
  expect(before.counts.usage_ledger).toBe(baseline.counts.usage_ledger);
  expect(before.orders).toBe(baseline.orders);
  const prepared = await session(page);
  const project = await (await request.get(`/api/projects/${prepared.projectId}`)).json();
  expect(project.shots).toHaveLength(1);
  expect(project.script).toBe(idea);
  expect(project.shots[0].prompt).toBe(idea);
  await page.getByLabel('确认本次视频费用').check();
  await page.getByRole('button', { name: '确认并生成视频', exact: true }).evaluate((button: HTMLButtonElement) => { button.click(); button.click(); });
  await completed(page, request);
  const original = await session(page);
  await page.reload();
  await expect(page.getByTestId('quick-result').getByRole('heading', { name: '已完成', exact: true })).toBeVisible();
  expect((await session(page)).taskId).toBe(original.taskId);
  const after = await evidence(request);
  expect(after.orders).toBe(baseline.orders + 1);
  expect(after.counts.generation_tasks).toBe(baseline.counts.generation_tasks + 1);
  expect(after.counts.usage_ledger).toBe(baseline.counts.usage_ledger + 1);
  expect(traffic.filter(r => r.method === 'POST' && /\/generation-tasks$/.test(r.path))).toHaveLength(1);
  expect(traffic.some(r => r.method === 'GET' && r.path.endsWith(`/generation-tasks/${original.taskId}`))).toBe(true);
});

test('Q02 image video audio references are stored and wired by hash only after fee confirmation', async ({ page, request, baseline }) => {
  await start(page);
  await page.getByText('参考素材与生成方式', { exact: false }).click();
  const png = await readFile(new URL('./fixtures/canvas/A-front.png', import.meta.url));
  const video = await (await request.get('/api/qa-fixtures/video')).body();
  const audio = await (await request.get('/api/qa-fixtures/audio')).body();
  await page.getByLabel('快速视频参考素材').setInputFiles([
    { name: 'reference.png', mimeType: 'image/png', buffer: png },
    { name: 'reference.mp4', mimeType: 'video/mp4', buffer: video },
    { name: 'reference.wav', mimeType: 'audio/wav', buffer: audio },
  ]);
  await quote(page);
  const s = await session(page);
  expect(s.mode).toBe('reference');
  expect(s.references).toHaveLength(3);
  for (const [kind, bytes] of [['image', png], ['video', video], ['audio', audio]] as const) {
    const ref = s.references.find((r: any) => r.media_type.startsWith(`${kind}/`));
    expect(s.parameters[`${kind}_asset_ids`]).toEqual([ref.id]);
    expect(hash(await (await request.get(ref.url)).body())).toBe(hash(bytes));
  }
  const quoted = await evidence(request);
  expect(quoted.orders).toBe(baseline.orders);
  const estimate = quoted.events.slice(baseline.events.length).find(e => e.type === 'estimate');
  for (const field of ['images', 'videos', 'audios']) {
    expect(estimate.payload.params[field]).toHaveLength(1);
    expect(estimate.payload.params[field][0]).toMatch(/^https:\/\/frameforge\.invalid\/reference\//);
  }
  await submit(page);
  await completed(page, request);
  const submits = (await evidence(request)).events.slice(baseline.events.length).filter(e => e.type === 'submit');
  expect(submits).toHaveLength(1);
  expect(submits[0].reference_hashes).toEqual({ images: [hash(png)], videos: [hash(video)], audios: [hash(audio)] });
  expect(submits[0].parameters.mode).toBe('reference');
});

test('Q03 accepted order response lost: reload queries original quote and never reposts', async ({ page, request, baseline, traffic }) => {
  await scenario(request, 'running');
  await start(page); await quote(page);
  let accepted!: () => void, release!: () => void;
  const didAccept = new Promise<void>(resolve => { accepted = resolve; });
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/projects/*/generation-tasks', async route => {
    if (route.request().method() !== 'POST') return route.fallback();
    const response = await route.fetch();
    expect(response.status()).toBe(201);
    accepted(); await gate;
    await route.abort('failed').catch(() => {});
  });
  try {
    await submit(page); await didAccept;
    const pending = await session(page);
    expect(pending.phase).toBe('submitting');
    await page.reload();
    await expect(page.getByTestId('quick-result')).toBeVisible();
    const restored = await session(page);
    expect(restored.quote.quote_id).toBe(pending.quote.quote_id);
    expect(restored.taskId).toBeTruthy();
    expect(traffic.filter(r => r.method === 'POST' && /\/generation-tasks$/.test(r.path))).toHaveLength(1);
    expect(traffic.some(r => r.method === 'GET' && r.path.endsWith(`/generation-orders/${pending.quote.quote_id}`))).toBe(true);
    expect((await evidence(request)).orders).toBe(baseline.orders + 1);
  } finally { release(); }
});

test('Q04 project response lost: reload reads original project without creating another', async ({ page, request, baseline, traffic }) => {
  await start(page);
  let accepted!: () => void, release!: () => void;
  const didAccept = new Promise<void>(resolve => { accepted = resolve; });
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/quick-projects', async route => {
    const response = await route.fetch();
    expect(response.status()).toBe(201);
    accepted(); await gate;
    await route.abort('failed').catch(() => {});
  });
  try {
    await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
    await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
    await didAccept;
    const pending = await session(page);
    expect(pending.phase).toBe('preparing');
    await page.reload();
    await expect(page.getByRole('button', { name: '重新获取估价', exact: true })).toBeVisible();
    expect((await session(page)).requestId).toBe(pending.requestId);
    expect(traffic.filter(r => r.method === 'POST' && r.path === '/api/quick-projects')).toHaveLength(1);
    expect(traffic.some(r => r.method === 'GET' && r.path.endsWith(`/quick-projects/requests/${pending.requestId}`))).toBe(true);
    const after = await evidence(request);
    expect(after.counts.projects).toBe(baseline.counts.projects + 1);
    expect(after.orders).toBe(baseline.orders);
  } finally { release(); }
});

test('Q05 incomplete upload blocks estimate and order, including after refresh', async ({ page, request, baseline }) => {
  await start(page);
  await page.getByText('参考素材与生成方式', { exact: false }).click();
  await page.getByLabel('快速视频参考素材').setInputFiles(fileURLToPath(new URL('./fixtures/canvas/A-front.png', import.meta.url)));
  await page.route('**/api/projects/*/assets', route => route.request().method() === 'POST' ? route.abort('failed') : route.fallback());
  await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
  await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
  await expect(page.getByTestId('quick-creation').getByRole('alert')).toBeVisible();
  expect((await session(page)).phase).toBe('uploading');
  await page.reload();
  await expect(page.getByLabel('确认本次视频费用')).toHaveCount(0);
  const after = await evidence(request);
  expect(after.events.slice(baseline.events.length).filter(e => e.type === 'estimate' || e.type === 'submit')).toEqual([]);
  expect(after.orders).toBe(baseline.orders);
});

test('Q06 quote failure and expired quote never authorize an order', async ({ page, request, baseline }) => {
  await scenario(request, 'quote_failure');
  await page.clock.install();
  await start(page);
  await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
  await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
  await expect(page.getByTestId('quick-creation').getByRole('alert')).toBeVisible();
  expect((await evidence(request)).orders).toBe(baseline.orders);
  await scenario(request, 'success');
  await page.getByRole('button', { name: '重新获取估价', exact: true }).click();
  await expect(page.getByLabel('确认本次视频费用')).toBeEnabled();
  await page.clock.fastForward(301000);
  await expect(page.getByTestId('quick-creation')).toContainText('报价已过期');
  await expect(page.getByLabel('确认本次视频费用')).toBeDisabled();
  await expect(page.getByRole('button', { name: '确认并生成视频', exact: true })).toBeDisabled();
  expect((await evidence(request)).orders).toBe(baseline.orders);
});

for (const mode of ['remote_failure', 'invalid_video', 'lost_provider_receipt']) {
  test(`Q07 ${mode}: visible failure, no fabricated download and no automatic new order`, async ({ page, request, baseline, traffic }) => {
    await scenario(request, mode);
    await start(page); await quote(page); await submit(page);
    const result = page.getByTestId('quick-result');
    await expect(result.getByRole('alert').first()).toBeVisible({ timeout: 25000 });
    await expect(result.getByRole('link', { name: '下载视频' })).toHaveCount(0);
    const startNew = page.getByRole('button', { name: '开始新的创作（保留已有项目）', exact: true });
    if (mode === 'remote_failure') {
      await expect(startNew).toBeVisible();
      await expect(startNew).toBeEnabled();
    } else {
      await expect(startNew).toHaveCount(0);
    }
    const original = await session(page);
    await page.reload();
    await expect(result.getByRole('alert').first()).toBeVisible();
    if (mode === 'remote_failure') {
      await expect(startNew).toBeVisible();
      await expect(startNew).toBeEnabled();
    } else {
      await expect(startNew).toHaveCount(0);
    }
    expect((await session(page)).taskId).toBe(original.taskId);
    expect((await evidence(request)).orders).toBe(baseline.orders + 1);
    expect(traffic.filter(r => r.method === 'POST' && /\/generation-tasks$/.test(r.path))).toHaveLength(1);
  });
}

test('Q12 task receipt read failure preserves recovery across reloads and cannot reset or reorder', async ({ page, request, baseline, traffic }, info) => {
  await start(page); await quote(page); await submit(page);
  await expect(page.getByTestId('quick-result')).toBeVisible();
  const original = await session(page);
  expect(original.phase).toBe('task');
  expect(original.taskId).toBeTruthy();
  const receiptUrl = `${origin}/api/projects/${original.projectId}/generation-tasks/${original.taskId}`;
  let lostReceipts = 0;
  await page.route(receiptUrl, async route => {
    // Execute the real backend read, then simulate its response being lost in transit.
    expect(route.request().method()).toBe('GET');
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    expect((await response.json()).id).toBe(original.taskId);
    lostReceipts += 1;
    await route.abort('failed');
  });
  for (let reload = 1; reload <= 2; reload += 1) {
    await page.reload();
    await expect(page.getByTestId('quick-creation').getByRole('alert')).toBeVisible();
    await expect(page.getByTestId('quick-result')).toContainText('正在读取原任务');
    await expect(page.getByRole('button', { name: '刷新原任务', exact: true })).toBeEnabled();
    await expect(page.getByRole('button', { name: '开始新的创作（保留已有项目）', exact: true })).toHaveCount(0);
    expect(await session(page)).toEqual(original);
    expect(lostReceipts).toBe(reload);
  }
  await page.unroute(receiptUrl);
  await page.getByRole('button', { name: '刷新原任务', exact: true }).click();
  await expect(page.getByTestId('quick-result')).not.toContainText('正在读取原任务');
  await expect(page.getByRole('button', { name: '开始新的创作（保留已有项目）', exact: true })).toHaveCount(0);
  await completed(page, request);
  const restored = await session(page);
  expect(restored).toEqual(original);
  const after = await evidence(request);
  expect(after.orders).toBe(baseline.orders + 1);
  expect(after.counts.projects).toBe(baseline.counts.projects + 1);
  expect(after.counts.generation_tasks).toBe(baseline.counts.generation_tasks + 1);
  expect(after.counts.usage_ledger).toBe(baseline.counts.usage_ledger + 1);
  expect(traffic.filter(r => r.method === 'POST' && /\/generation-tasks$/.test(r.path))).toHaveLength(1);
  expect(traffic.filter(r => r.method === 'POST' && r.path === '/api/quick-projects')).toHaveLength(1);
  await info.attach('task-receipt-recovery-proof', {
    body: JSON.stringify({ original, restored, lostReceipts, orderDelta: after.orders - baseline.orders }, null, 2),
    contentType: 'application/json',
  });
});

test('Q08 unavailable localStorage stops before creating any project or order', async ({ page, request, baseline }) => {
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function(name, value) {
      if (name === 'frameforge:quick:v1') throw new DOMException('QA storage disabled', 'QuotaExceededError');
      return original.call(this, name, value);
    };
  });
  await start(page);
  await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
  await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
  await expect(page.getByTestId('quick-creation').getByRole('alert')).toContainText('浏览器无法保存恢复记录');
  const after = await evidence(request);
  expect(after.counts.projects).toBe(baseline.counts.projects);
  expect(after.orders).toBe(baseline.orders);
});

for (const destination of ['main navigation', 'script mode']) {
  test(`Q09 busy ${destination} cannot unmount an in-flight quick creation`, async ({ page, request, baseline, traffic }) => {
    await start(page);
    let accepted!: () => void, release!: () => void;
    const didAccept = new Promise<void>(resolve => { accepted = resolve; });
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/quick-projects', async route => {
      const response = await route.fetch();
      expect(response.status()).toBe(201);
      accepted(); await gate;
      await route.fulfill({ response }).catch(() => {});
    });
    try {
      await page.getByTestId('quick-creation').getByRole('button', { name: '即刻造梦', exact: true }).click();
      await page.getByRole('button', { name: '确认内容并估价', exact: true }).click();
      await didAccept;
      const button = destination === 'main navigation'
        ? page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '项目', exact: true })
        : page.getByRole('button', { name: '剧本项目', exact: true });
      // Both disabling the control and explaining a navigation guard are acceptable.
      if (await button.isEnabled()) await button.click();
      await expect(page.getByTestId('quick-creation')).toBeVisible();
      expect((await session(page)).phase).toBe('preparing');
      expect(traffic.filter(r => r.method === 'POST' && r.path === '/api/quick-projects')).toHaveLength(1);
      expect((await evidence(request)).orders).toBe(baseline.orders);
    } finally { release(); }
  });
}

test('Q10 quoted refresh restores the project and quote but requires a fresh fee checkbox', async ({ page, request, baseline, traffic }) => {
  await start(page); await quote(page);
  await page.getByLabel('确认本次视频费用').check();
  const quoted = await session(page);
  await page.reload();
  await expect(page.getByLabel('确认本次视频费用')).toBeVisible();
  await expect(page.getByLabel('确认本次视频费用')).not.toBeChecked();
  await expect(page.getByRole('button', { name: '确认并生成视频', exact: true })).toBeDisabled();
  const restored = await session(page);
  expect(restored.projectId).toBe(quoted.projectId);
  expect(restored.quote.quote_id).toBe(quoted.quote.quote_id);
  expect(traffic.filter(r => r.method === 'POST' && /\/generation-quote$/.test(r.path))).toHaveLength(1);
  expect(traffic.filter(r => r.method === 'POST' && r.path === '/api/quick-projects')).toHaveLength(1);
  expect((await evidence(request)).orders).toBe(baseline.orders);
});

test('Q11 full user path: homepage generation, explicit shot adoption, timeline export and real MP4 download', async ({ page, request, baseline }, info) => {
  test.setTimeout(90000);
  await start(page); await quote(page); await submit(page);
  await completed(page, request);
  const quick = await session(page);
  expect(quick.parameters.shot_id).toBe(quick.shotId);
  await page.getByRole('button', { name: '进入专业工作台', exact: true }).click();
  await page.locator('.work-tabs').getByRole('button', { name: '分镜脚本', exact: true }).click();
  const card = page.locator('.shot-card');
  await expect(card).toHaveCount(1);
  const before = await (await request.get(`/api/projects/${quick.projectId}/production`)).json();
  expect(before.shots[0].shot_id).toBe(quick.shotId);
  const candidate = before.shots[0].candidates.find((item: any) => item.task_id === quick.taskId);
  expect(candidate.eligible).toBe(true);
  expect(before.shots[0].adoption).toBeNull();
  await card.getByRole('button', { name: '采用此完成版本', exact: true }).click();
  await expect(card.getByText(/已采用当前成片/)).toBeVisible();
  const adopted = await (await request.get(`/api/projects/${quick.projectId}/production`)).json();
  const adoption = adopted.shots[0].adoption;
  expect(adoption).toMatchObject({ task_id: quick.taskId, shot_id: quick.shotId, valid: true });
  expect(adoption.asset_id).toBe(candidate.assets[0].id);

  await page.locator('.work-tabs').getByRole('button', { name: '剪辑导出', exact: true }).click();
  const workspace = page.getByTestId('export-workspace');
  await expect(workspace).toBeVisible();
  await expect(workspace.getByRole('button', { name: '从逐镜采用创建版本', exact: true })).toBeEnabled();
  await workspace.getByRole('button', { name: '从逐镜采用创建版本', exact: true }).click();
  await expect(workspace.getByLabel('时间线版本')).toHaveValue('1');
  await expect(workspace.getByRole('list', { name: '剪辑时间线' }).locator('li')).toHaveCount(1);
  const versions = await (await request.get(`/api/projects/${quick.projectId}/exports/versions`)).json();
  expect(versions.versions[0].source_mode).toBe('adoption_snapshot');
  expect(versions.versions[0].clips[0].asset_id).toBe(adoption.asset_id);
  expect(versions.versions[0].adoptions[0]).toMatchObject({ id: adoption.id, task_id: quick.taskId, shot_id: quick.shotId });
  await workspace.getByRole('button', { name: '导出 MP4', exact: true }).click();
  const job = workspace.getByTestId('export-job');
  await expect(job).toHaveCount(1);
  await expect(job).toContainText('导出成功', { timeout: 60000 });
  const pendingDownload = page.waitForEvent('download');
  await job.getByRole('link', { name: '下载 MP4', exact: true }).click();
  const download = await pendingDownload;
  expect(download.suggestedFilename()).toBe('export-v1.mp4');
  expect(await download.failure()).toBeNull();
  const output = info.outputPath('quick-adopted-export.mp4');
  await download.saveAs(output);
  const bytes = await readFile(output);
  expect(bytes.subarray(4, 8).toString('ascii')).toBe('ftyp');
  const jobs = await (await request.get(`/api/projects/${quick.projectId}/exports/jobs`)).json();
  expect(jobs.jobs).toHaveLength(1);
  expect(jobs.jobs[0].status).toBe('succeeded');
  expect(hash(await (await request.get(jobs.jobs[0].download_url)).body())).toBe(hash(bytes));
  const python = process.env.FRAMEFORGE_QA_PYTHON ?? fileURLToPath(new URL(
    process.platform === 'win32' ? '../../.venv/Scripts/python.exe' : '../../.venv/bin/python', import.meta.url));
  const ffmpeg = execFileSync(python, ['-B', '-c', 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'], { encoding: 'utf8', timeout: 10000 }).trim();
  execFileSync(ffmpeg, ['-v', 'error', '-protocol_whitelist', 'file,pipe', '-i', output, '-frames:v', '1', '-f', 'null', '-'], { timeout: 30000 });
  const after = await evidence(request);
  expect(after.orders).toBe(baseline.orders + 1);
  expect(after.counts.generation_tasks).toBe(baseline.counts.generation_tasks + 1);
  await info.attach('homepage-adoption-export-proof', {
    body: JSON.stringify({ project_id: quick.projectId, task_id: quick.taskId, adoption, versions, jobs,
      downloaded_sha256: hash(bytes), downloaded_bytes: bytes.length, ffmpeg_decode: 'passed',
      external_order_delta: after.orders - baseline.orders, fixture: true, ai_quality_verified: false }, null, 2),
    contentType: 'application/json',
  });
  // Keep the completed export proof even when the separate reload check fails.
  const captureSession = () => page.evaluate(() => {
    const studio = JSON.parse(localStorage.getItem('frameforge:session') ?? 'null');
    const quick = JSON.parse(localStorage.getItem('frameforge:quick:v1') ?? 'null');
    return {
      url: location.href, studio,
      quick: quick ? { phase: quick.phase, projectId: quick.projectId, shotId: quick.shotId,
        taskId: quick.taskId, requestId: quick.requestId, quoteId: quick.quote?.quote_id } : null,
      quickVisible: !!document.querySelector('[data-testid="quick-creation"]'),
      exportVisible: !!document.querySelector('[data-testid="export-workspace"]'),
      exportJobCount: document.querySelectorAll('[data-testid="export-job"]').length,
      error: document.querySelector('.error-bar')?.textContent ?? null,
    };
  });
  const beforeReload = await captureSession();
  await info.attach('export-session-before-reload', { body: JSON.stringify(beforeReload, null, 2), contentType: 'application/json' });
  expect(beforeReload.studio).toMatchObject({ view: 'studio', tab: 'export', projectId: quick.projectId });
  await page.reload();
  try {
    await expect(page.getByTestId('export-job')).toContainText('导出成功');
    expect((await captureSession()).studio).toMatchObject({ view: 'studio', tab: 'export', projectId: quick.projectId });
  } finally {
    await info.attach('export-session-after-reload', { body: JSON.stringify(await captureSession(), null, 2), contentType: 'application/json' });
  }
});
