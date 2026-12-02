import { test as base, expect, type APIRequestContext, type Locator } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';

const frontend = 'http://127.0.0.1:5184';
const backend = 'http://127.0.0.1:8791';
const fixtureDir = new URL('./fixtures/canvas/', import.meta.url);
const test = base.extend<{ isolatedApi: APIRequestContext; projectId: string }>({
  isolatedApi: async ({ playwright }, use) => {
    const api = await playwright.request.newContext({ baseURL: backend });
    const check = await api.get('/api/qa-isolation');
    expect(await check.json()).toEqual({ suite: 'canvas-C01', temporary_data: true, external_network: false });
    const proxied = await api.get(`${frontend}/api/qa-isolation`);
    expect(await proxied.json()).toEqual({ suite: 'canvas-C01', temporary_data: true, external_network: false });
    await use(api);
    await api.dispose();
  },
  projectId: async ({ isolatedApi, context, page }, use, info) => {
    const forbidden: string[] = [], reads: string[] = [], writes: string[] = [], errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin !== frontend) {
        forbidden.push(`${request.method()} ${url.origin}${url.pathname}`);
        return route.abort('blockedbyclient');
      }
      if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/media/')) {
        const write = !['GET', 'HEAD'].includes(request.method());
        // This suite may create/save/upload assets, never start any generator.
        if (write && /\/(runs|assist\/drafts|generation-tasks|generation-quote)(\/|$)/.test(url.pathname)) {
          forbidden.push(`${request.method()} ${url.pathname}`);
          return route.abort('blockedbyclient');
        }
        (write ? writes : reads).push(`${request.method()} ${url.pathname}`);
        // Dedicated QA Vite config streams multipart bytes to the real isolated
        // backend. route.fetch loses Chromium file bodies; never use it here.
        return route.continue();
      }
      return route.continue();
    });
    await context.routeWebSocket(/.*/, socket => {
      if (new URL(socket.url()).host === '127.0.0.1:5184') socket.connectToServer();
      else { forbidden.push(`WS ${socket.url()}`); socket.close(); }
    });
    const created = await isolatedApi.post('/api/projects', { data: {
      title: 'C01 独立临时库验收', concept: '几何角色与几何场景资产验收，不含真人、不调用模型。',
      genre: '短片', visual_style: 'FIXTURE geometry', aspect_ratio: '16:9',
    } });
    expect(created.status()).toBe(201);
    const id = (await created.json()).id as string;
    await page.addInitScript(id => {
      if (!sessionStorage.getItem('qa-c01-initialized')) {
        localStorage.setItem('frameforge:session', JSON.stringify({ view: 'studio', projectId: id, tab: 'canvas' }));
        sessionStorage.setItem('qa-c01-initialized', 'yes');
      }
    }, id);
    await use(id);
    await info.attach('real-backend-isolation', { body: JSON.stringify({ backend, temporary: true, forbidden, reads, writes, errors }, null, 2), contentType: 'application/json' });
    expect(forbidden).toEqual([]);
    expect(errors).toEqual([]);
  },
});

test('C01: selecting art opens actionable character and scene editor', async ({ page, projectId }, info) => {
  await page.goto('/');
  const art = page.locator('.react-flow__node[data-id="art"]');
  await expect(art).toBeVisible();
  const before = await page.locator('.inspector').innerText();
  await art.click();
  // Art may navigate to the real design page; it need not keep a sidebar open.
  await page.screenshot({ path: info.outputPath('qa-art-selected.png'), fullPage: true });
  await info.attach('art-selection-observation', { body: JSON.stringify({ projectId,
    selected: await art.count() ? await art.getAttribute('class') : 'navigated-to-editor', inspectorBefore: before,
    inspectorAfter: await page.locator('.inspector').count() ? await page.locator('.inspector').innerText() : null,
    characterCreateButtons: await page.getByRole('button', { name: '新建角色', exact: true }).count(),
    fileInputs: await page.locator('input[type=file]').count(),
  }, null, 2), contentType: 'application/json' });
  // A highlighted rectangle is not an editor. Both operations must be usable.
  const design = page.getByTestId('design-workspace');
  await expect(design).toBeVisible();
  await expect(design.getByLabel('创建角色名称', { exact: true })).toBeVisible();
  await design.getByLabel('创建角色名称', { exact: true }).fill('入口验证角色');
  await expect(design.getByRole('button', { name: '新建角色', exact: true })).toBeEnabled();
  const sceneTab = design.getByRole('tab', { name: /^场景\s*\d*$/ });
  await sceneTab.click();
  await expect(design.getByRole('button', { name: '新建场景', exact: true })).toBeVisible();
  await expect(design.getByRole('button', { name: '返回流程画布', exact: true })).toBeVisible();
});

test('C01: A/B identities retain six distinct view images after save lock and reload', async ({ page, projectId, isolatedApi }, info) => {
  await page.goto('/');
  await page.locator('.react-flow__node[data-id="art"]').click();
  const design = page.getByTestId('design-workspace');
  await expect(design).toBeVisible();
  const manifest = JSON.parse(await readFile(new URL('manifest.json', fixtureDir), 'utf8')) as
    Array<{ file: string; sha256: string; identity?: string; view?: string }>;
  const observations: Array<{ identity: string; view: string; src: string; sha256: string }> = [];
  for (const identity of ['A', 'B']) {
    await design.getByLabel('创建角色名称', { exact: true }).fill(`角色 ${identity}`);
    await design.getByRole('button', { name: '新建角色', exact: true }).click();
    await expect(design.getByRole('heading', { name: `角色 ${identity}`, exact: true })).toBeVisible();
    for (const [view, label] of [['front', '正面图'], ['side', '侧面图'], ['back', '背面图']] as const) {
      await expect(design.getByLabel(label, { exact: true })).toBeEnabled();
      await design.getByLabel(label, { exact: true }).setInputFiles(fileURLToPath(new URL(`${identity}-${view}.png`, fixtureDir)));
      await expect(design.getByRole('img', { name: label, exact: true })).toBeVisible();
    }
    await design.getByRole('button', { name: '保存版本', exact: true }).click();
    await expect(design.getByRole('button', { name: '确认并锁定版本', exact: true })).toBeEnabled();
    await design.getByRole('button', { name: '确认并锁定版本', exact: true }).click();
    await expect(design.getByText('已锁定', { exact: true })).toBeVisible();
  }
  await page.reload();
  await expect(design).toBeVisible();
  for (const identity of ['A', 'B', 'A']) {
    await design.getByRole('button', { name: `角色 ${identity}`, exact: true }).click();
    await expect(design.getByText('已锁定', { exact: true })).toBeVisible();
    for (const [view, label] of [['front', '正面图'], ['side', '侧面图'], ['back', '背面图']] as const) {
      const image = design.getByRole('img', { name: label, exact: true });
      await expect(image).toBeVisible();
      await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true);
      const src = await image.getAttribute('src');
      expect(src, 'Preview must reference a persisted asset, not a transient blob').toBeTruthy();
      const url = new URL(src!, frontend);
      expect([frontend, backend]).toContain(url.origin);
      expect(url.pathname).toMatch(/^\/media\//);
      const response = await isolatedApi.get(url.pathname + url.search);
      expect(response.status()).toBe(200);
      const hash = createHash('sha256').update(await response.body()).digest('hex');
      expect(hash, `${identity} ${view} must not show another identity or view`).toBe(manifest.find(item => item.identity === identity && item.view === view)!.sha256);
      observations.push({ identity, view, src: src!, sha256: hash });
    }
  }
  await info.attach('persisted-identity-view-evidence', { body: JSON.stringify({ projectId, observations }, null, 2), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-character-views-readback.png'), fullPage: true });
  await assertLockedCatalog(isolatedApi, projectId, 'character', [
    { name: '角色 A', slots: { front: 'A-front.png', side_right: 'A-side.png', back: 'A-back.png' } },
    { name: '角色 B', slots: { front: 'B-front.png', side_right: 'B-side.png', back: 'B-back.png' } },
  ]);
});

async function assertLockedCatalog(api: APIRequestContext, projectId: string, kind: string, expected: Array<{ name: string; slots: Record<string, string> }>) {
  const response = await api.get(`/api/projects/${projectId}/visual-assets`);
  expect(response.status()).toBe(200);
  const catalog = await response.json();
  const entities = catalog.entities.filter((entity: { kind: string }) => entity.kind === kind);
  expect(entities).toHaveLength(expected.length);
  expect(new Set(entities.map((entity: { id: string }) => entity.id)).size).toBe(expected.length);
  for (const item of expected) {
    const entity = entities.find((value: { name: string }) => value.name === item.name);
    expect(entity, `Persisted ${item.name}`).toBeTruthy();
    expect(entity.latest_version).toBe(1);
    expect(entity.versions).toHaveLength(1);
    const version = entity.versions[0];
    expect(version.entity_id).toBe(entity.id);
    expect(version.approved).toBe(true);
    expect(version.digest).toBeTruthy();
    for (const [slot, filename] of Object.entries(item.slots)) {
      const hash = createHash('sha256').update(await readFile(new URL(filename, fixtureDir))).digest('hex');
      expect(version.slots[slot]).toBe(version.slot_assets[slot].asset_id);
      expect(version.slot_assets[slot].sha256).toBe(hash);
    }
  }
}

test('C01: two scenes retain independent locked previews after switching and reload', async ({ page, projectId, isolatedApi }, info) => {
  await page.goto('/');
  await page.locator('.react-flow__node[data-id="art"]').click();
  const design = page.getByTestId('design-workspace');
  await expect(design).toBeVisible();
  await design.getByRole('tab', { name: /^场景\s*\d*$/ }).click();
  for (const [name, file] of [['房间场景', 'scene-room.png'], ['花园场景', 'scene-garden.png']]) {
    await design.getByLabel('创建场景名称', { exact: true }).fill(name);
    await design.getByRole('button', { name: '新建场景', exact: true }).click();
    await expect(design.getByRole('heading', { name, exact: true })).toBeVisible();
    await expect(design.getByLabel('场景主图', { exact: true })).toBeEnabled();
    await design.getByLabel('场景主图', { exact: true }).setInputFiles(fileURLToPath(new URL(file, fixtureDir)));
    await expect(design.getByRole('img', { name: '场景预览', exact: true })).toBeVisible();
    await design.getByRole('button', { name: '保存版本', exact: true }).click();
    await design.getByRole('button', { name: '确认并锁定版本', exact: true }).click();
    await expect(design.getByText('已锁定', { exact: true })).toBeVisible();
  }
  await page.reload();
  await expect(design).toBeVisible();
  await design.getByRole('tab', { name: /^场景\s*\d*$/ }).click();
  for (const [name, file] of [['房间场景', 'scene-room.png'], ['花园场景', 'scene-garden.png'], ['房间场景', 'scene-room.png']]) {
    await design.getByRole('button', { name, exact: true }).click();
    const preview = design.getByRole('img', { name: '场景预览', exact: true });
    await expect(preview).toBeVisible();
    await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
    const src = new URL((await preview.getAttribute('src'))!, frontend);
    expect(src.origin).toBe(frontend);
    expect(src.pathname).toMatch(/^\/media\//);
    const asset = await isolatedApi.get(src.pathname);
    expect(asset.status()).toBe(200);
    const expectedHash = createHash('sha256').update(await readFile(new URL(file, fixtureDir))).digest('hex');
    expect(createHash('sha256').update(await asset.body()).digest('hex')).toBe(expectedHash);
    await expect(design.getByLabel('查看资产版本')).not.toHaveValue('');
    await expect(design.getByText('已锁定', { exact: true })).toBeVisible();
  }
  await assertLockedCatalog(isolatedApi, projectId, 'scene', [
    { name: '房间场景', slots: { main: 'scene-room.png' } },
    { name: '花园场景', slots: { main: 'scene-garden.png' } },
  ]);
  await info.attach('scene-catalog-readback', { body: JSON.stringify(await (await isolatedApi.get(`/api/projects/${projectId}/visual-assets`)).json(), null, 2), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-scene-switch-readback.png'), fullPage: true });
});

test('C01 fixtures: six identity/view images and two scenes are distinct valid PNGs', async ({ isolatedApi }, info) => {
  // Verifies isolation even for the fixture-only test.
  expect((await isolatedApi.get('/api/qa-isolation')).ok()).toBeTruthy();
  const manifest = JSON.parse(await readFile(new URL('manifest.json', fixtureDir), 'utf8')) as
    Array<{ file: string; sha256: string; identity?: string; view?: string; scene?: string }>;
  expect(manifest).toHaveLength(8);
  expect(new Set(manifest.map(item => item.sha256)).size).toBe(8);
  for (const item of manifest) {
    const bytes = await readFile(new URL(item.file, fixtureDir));
    expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
    expect(bytes.readUInt32BE(16)).toBe(512);
    expect(bytes.readUInt32BE(20)).toBe(512);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(item.sha256);
  }
  for (const id of ['A', 'B']) expect(manifest.filter(item => item.identity === id).map(item => item.view).sort()).toEqual(['back', 'front', 'side']);
  await info.attach('fixture-manifest', { path: fileURLToPath(new URL('manifest.json', fixtureDir)), contentType: 'application/json' });
});

async function seedApprovedStoryboard(api: APIRequestContext, pid: string) {
  // Ordinary manual endpoints only: no agent/template-generation/provider request.
  expect((await api.put(`/api/projects/${pid}/script`, { data: { script: 'FIXTURE 几何角色走入房间，随后切换到空花园。所有画面仅用于离线验收。' } })).status()).toBe(200);
  expect((await api.post(`/api/projects/${pid}/script/approve`)).status()).toBe(200);
  const result = await api.post(`/api/projects/${pid}/storyboard/approve`);
  expect(result.status()).toBe(200);
  const project = await result.json();
  expect(project.status).toBe('ready_for_generation');
  expect(project.shots.length).toBeGreaterThanOrEqual(2);
  return project;
}

async function seedLockedAssets(api: APIRequestContext, pid: string) {
  const versions: Record<string, any> = {};
  for (const [kind, name, files] of [
    ['character', '绑定角色 A', { front: 'A-front.png', side_right: 'A-side.png', back: 'A-back.png' }],
    ['scene', '绑定房间', { main: 'scene-room.png' }],
  ] as const) {
    const created = await api.post(`/api/projects/${pid}/visual-assets/entities`, { data: { kind, name } });
    expect(created.status()).toBe(201);
    const entity = await created.json();
    const slots: Record<string, string> = {};
    for (const [slot, filename] of Object.entries(files)) {
      const upload = await api.post(`/api/projects/${pid}/assets`, { multipart: { file: { name: filename, mimeType: 'image/png', buffer: await readFile(new URL(filename, fixtureDir)) } } });
      expect(upload.status()).toBe(201);
      const asset = (await upload.json()).assets.find((a: { filename: string }) => a.filename === filename);
      expect(asset.size_bytes).toBeGreaterThan(0);
      slots[slot] = asset.id;
    }
    const saved = await api.post(`/api/projects/${pid}/visual-assets/entities/${entity.id}/versions`, { data: { expected_version: 0, slots, description: 'FIXTURE 几何资产' } });
    expect(saved.status()).toBe(201);
    const version = await saved.json();
    const approved = await api.post(`/api/projects/${pid}/visual-assets/versions/${version.id}/approve`, { data: { expected_digest: version.digest, confirm: true, request_id: randomUUID() } });
    expect(approved.status()).toBe(200);
    versions[kind] = await approved.json();
    expect(versions[kind].approved).toBe(true);
  }
  return versions;
}

test('C01 layout: drag save refresh reads server positions without content approval changes', async ({ page, projectId, isolatedApi }, info) => {
  const projectBefore = await seedApprovedStoryboard(isolatedApi, projectId);
  const path = `/api/projects/${projectId}/canvases/default`;
  const before = await (await isolatedApi.get(path)).json();
  await page.goto('/');
  const canvas = page.getByTestId('canvas-workspace');
  const node = page.locator('.react-flow__node[data-id="script"]');
  await expect(node).toBeVisible();
  const box = (await node.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + 22);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 65, box.y + 72, { steps: 16 });
  await page.mouse.up();
  await expect(canvas.getByRole('status')).toHaveText('布局未保存');
  const moved = await node.evaluate(el => (el as HTMLElement).style.transform);
  const response = page.waitForResponse(r => r.url().endsWith('/canvases/default/layout') && r.request().method() === 'PATCH');
  await canvas.getByRole('button', { name: '保存布局', exact: true }).click();
  expect((await response).status()).toBe(200);
  const saved = await (await isolatedApi.get(path)).json();
  expect(saved.layout_revision).toBe(before.layout_revision + 1);
  expect(saved.definition_revision).toBe(before.definition_revision);
  expect(saved.nodes.find((n: any) => n.id === 'script').position).not.toEqual(before.nodes.find((n: any) => n.id === 'script').position);
  expect(saved.edges).toEqual(before.edges);
  await page.reload();
  await expect(node).toBeVisible();
  await expect.poll(() => node.evaluate(el => (el as HTMLElement).style.transform)).toBe(moved);
  expect(await (await isolatedApi.get(path)).json()).toEqual(saved);
  const after = await (await isolatedApi.get(`/api/projects/${projectId}`)).json();
  expect(after.revision).toBe(projectBefore.revision);
  expect(after.status).toBe('ready_for_generation');
  expect(after.shots).toEqual(projectBefore.shots);
  await info.attach('layout-server-readback', { body: JSON.stringify({ before, saved, contentRevision: after.revision }, null, 2), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-layout-reloaded.png'), fullPage: true });
});

test('C01 binding: UI saves pinned character scene versions and requires fresh storyboard approval', async ({ page, projectId, isolatedApi }, info) => {
  const project = await seedApprovedStoryboard(isolatedApi, projectId);
  const versions = await seedLockedAssets(isolatedApi, projectId);
  const shot = project.shots[0];
  await page.goto('/');
  await page.getByRole('button', { name: '分镜脚本', exact: true }).click();
  await page.locator('.shot-card').first().getByRole('button', { name: '绑定角色与场景' }).click();
  const editor = page.getByTestId(`shot-binding-${shot.id}`);
  await editor.getByRole('button', { name: '添加人物引用' }).click();
  await editor.getByLabel('人物 1', { exact: true }).selectOption(versions.character.id);
  await editor.getByLabel('镜头场景', { exact: true }).selectOption(versions.scene.id);
  await expect(editor.getByRole('img', { name: '参考 1', exact: true })).toBeVisible();
  await expect(editor.getByRole('img', { name: '参考 2', exact: true })).toBeVisible();
  await page.locator('.shot-card').nth(1).getByRole('button', { name: '绑定角色与场景' }).click();
  await expect(editor).toBeVisible();
  await expect(page.getByTestId(`shot-binding-${project.shots[1].id}`)).toHaveCount(0);
  await page.locator('.work-tabs').getByRole('button', { name: '视频创作', exact: true }).click();
  await expect(editor).toBeVisible();
  await expect(page.locator('.error-bar')).toContainText('未保存');
  const response = page.waitForResponse(r => r.url().endsWith(`/shots/${shot.id}/visual-bindings`) && r.request().method() === 'PUT');
  await editor.getByRole('button', { name: '保存镜头引用' }).click();
  expect((await response).status()).toBe(200);
  const binding = await (await isolatedApi.get(`/api/projects/${projectId}/shots/${shot.id}/visual-bindings`)).json();
  expect(binding.character_refs).toEqual([{ entity_id: versions.character.entity_id, version_id: versions.character.id, view: 'front', purpose: 'reference' }]);
  expect(binding.scene_ref.version_id).toBe(versions.scene.id);
  expect(binding.stale).toBe(false);
  const after = await (await isolatedApi.get(`/api/projects/${projectId}`)).json();
  expect(after.status).toBe('storyboard_review');
  expect(after.revision).toBe(project.revision + 1);
  expect(after.shots.find((s: any) => s.id === shot.id).status).toBe('draft');
  await expect(editor.getByRole('status')).toContainText('已保存');
  await page.locator('.work-tabs').getByRole('button', { name: '视频创作', exact: true }).click();
  await expect(page.getByRole('region', { name: '视频创作', exact: true })).toBeVisible();
  await page.locator('.work-tabs').getByRole('button', { name: '分镜脚本', exact: true }).click();
  await page.reload();
  await page.locator('.shot-card').first().getByRole('button', { name: '绑定角色与场景' }).click();
  await expect(editor.getByLabel('人物 1', { exact: true })).toHaveValue(versions.character.id);
  await expect(editor.getByLabel('镜头场景', { exact: true })).toHaveValue(versions.scene.id);
  await page.screenshot({ path: info.outputPath('qa-binding-requires-approval.png'), fullPage: true });
  const approval = page.waitForResponse(r => r.url().endsWith('/storyboard/approve') && r.request().method() === 'POST');
  await page.getByRole('button', { name: '确认当前分镜', exact: true }).click();
  expect((await approval).status()).toBe(200);
  expect((await (await isolatedApi.get(`/api/projects/${projectId}`)).json()).status).toBe('ready_for_generation');
  await info.attach('binding-server-readback', { body: JSON.stringify({ binding, after }, null, 2), contentType: 'application/json' });
});

test('C01 projection: bound shot A projects references and unbound B clears them including refresh', async ({ page, projectId, isolatedApi }, info) => {
  const project = await seedApprovedStoryboard(isolatedApi, projectId);
  const versions = await seedLockedAssets(isolatedApi, projectId);
  const [a, b] = project.shots;
  const result = await isolatedApi.put(`/api/projects/${projectId}/shots/${a.id}/visual-bindings`, { data: {
    expected_revision: project.revision, expected_binding_version: 0, request_id: randomUUID(),
    character_refs: [{ entity_id: versions.character.entity_id, version_id: versions.character.id, view: 'front', purpose: 'reference' }],
    scene_ref: { entity_id: versions.scene.entity_id, version_id: versions.scene.id, view: 'main', purpose: 'reference' },
  } });
  expect(result.status()).toBe(200);
  expect((await isolatedApi.post(`/api/projects/${projectId}/storyboard/approve`)).status()).toBe(200);
  const expectedImages = [versions.character.slots.front, versions.scene.slots.main];
  await page.goto('/');
  await page.getByRole('button', { name: '视频创作', exact: true }).click();
  const panel = page.getByRole('region', { name: '视频创作', exact: true });
  const draft = () => page.evaluate(pid => JSON.parse(localStorage.getItem(`frameforge:video-draft:${pid}`) || '{}'), projectId);
  await panel.getByLabel('选择分镜').selectOption(a.id);
  await expect(panel.getByText(/已载入镜头引用 V1/)).toBeVisible();
  await expect(panel.getByRole('checkbox', { checked: true })).toHaveCount(2);
  await expect.poll(async () => (await draft()).images).toEqual(expectedImages);
  await expect(panel.getByRole('combobox', { name: '生成方式', exact: true })).toHaveValue('reference');
  for (const name of ['A-front.png', 'scene-room.png']) await expect(panel.getByRole('checkbox', { name: new RegExp(name) })).toBeChecked();
  const referenceEvidence: Array<{ assetId: string; sha256: string; filename: string }> = [];
  for (const [assetId, filename] of [[expectedImages[0], 'A-front.png'], [expectedImages[1], 'scene-room.png']]) {
    const image = panel.locator(`.reference-choice img[src="/media/${assetId}.png"]`);
    const choice = panel.locator('.reference-choice').filter({ has: page.locator(`img[src="/media/${assetId}.png"]`) });
    await expect(choice).toHaveCount(1);
    await choice.scrollIntoViewIfNeeded();
    await expect(choice.getByRole('checkbox')).toBeChecked();
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth === 512 && img.naturalHeight === 512)).toBe(true);
    const response = await isolatedApi.get(`/media/${assetId}.png`);
    expect(response.status()).toBe(200);
    const sha256 = createHash('sha256').update(await response.body()).digest('hex');
    expect(sha256).toBe(createHash('sha256').update(await readFile(new URL(filename, fixtureDir))).digest('hex'));
    referenceEvidence.push({ assetId, sha256, filename });
    await page.screenshot({ path: info.outputPath(`qa-pinned-${filename}`), fullPage: true });
  }
  await info.attach('exact-projected-assets', { body: JSON.stringify(referenceEvidence, null, 2), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-video-shot-A-pinned.png'), fullPage: true });
  await panel.getByLabel('选择分镜').selectOption(b.id);
  await expect(panel.getByText(/已载入镜头引用/)).toHaveCount(0);
  await expect.poll(async () => (await draft()).images).toEqual([]);
  await expect(panel.getByRole('combobox', { name: '生成方式', exact: true })).toHaveValue('text-to-video');
  await expect(panel.getByRole('checkbox', { checked: true })).toHaveCount(0);
  // Expose the image picker: old choices must be cleared, not merely hidden.
  await panel.getByRole('combobox', { name: '生成方式', exact: true }).selectOption('reference');
  await expect(panel.getByRole('checkbox', { checked: true })).toHaveCount(0);
  await page.reload();
  await expect(panel.getByLabel('选择分镜')).toHaveValue(b.id);
  await expect.poll(async () => (await draft()).images).toEqual([]);
  await panel.getByRole('combobox', { name: '生成方式', exact: true }).selectOption('reference');
  await expect(panel.getByRole('checkbox', { checked: true })).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('qa-video-shot-B-empty.png'), fullPage: true });
  await panel.getByLabel('选择分镜').selectOption(a.id);
  await expect.poll(async () => (await draft()).images).toEqual(expectedImages);
  await expect(panel.getByRole('checkbox', { checked: true })).toHaveCount(2);
  expect((await (await isolatedApi.get(`/api/projects/${projectId}/shots/${b.id}/visual-bindings`)).json()).id).toBeNull();
  expect((await (await isolatedApi.get(`/api/projects/${projectId}/generation-tasks`)).json()).tasks).toEqual([]);
  await info.attach('video-projection-draft', { body: JSON.stringify(await draft(), null, 2), contentType: 'application/json' });
});

test('C01 guard: dirty and in-flight design blocks navigation until save or discard', async ({ page, projectId, isolatedApi }, info) => {
  const otherResponse = await isolatedApi.post('/api/projects', { data: { title: '导航目标项目', concept: '用于验证导航保护的独立几何项目', genre: '短片', visual_style: 'FIXTURE', aspect_ratio: '16:9' } });
  expect(otherResponse.status()).toBe(201);
  const other = await otherResponse.json();
  await page.goto('/');
  await page.locator('.react-flow__node[data-id="art"]').click();
  const design = page.getByTestId('design-workspace');
  await design.getByLabel('创建角色名称', { exact: true }).fill('导航保护角色');
  await design.getByRole('button', { name: '新建角色', exact: true }).click();
  await expect(design.getByRole('heading', { name: '导航保护角色', exact: true })).toBeVisible();
  await design.getByLabel('角色设定内容').fill('必须保留的几何角色草稿');
  for (const locator of [page.getByRole('button', { name: '剧本编辑', exact: true }), page.locator('.global-nav').getByRole('button', { name: '首页', exact: true }), page.getByRole('button', { name: '导航目标项目', exact: true })]) {
    await locator.click();
    await expect(design).toBeVisible();
    await expect(design.getByLabel('角色设定内容')).toHaveValue('必须保留的几何角色草稿');
    await expect(page.locator('.error-bar')).toContainText('未保存');
  }
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const started = new Promise<void>(resolve => { entered = resolve; });
  await page.route('**/visual-assets/entities/*/versions', async route => { entered(); await gate; await route.fallback(); });
  const savedResponse = page.waitForResponse(r => r.url().includes('/visual-assets/entities/') && r.url().endsWith('/versions') && r.request().method() === 'POST');
  try {
    await design.getByRole('button', { name: '保存版本', exact: true }).click();
    await started;
    await expect(design.getByRole('button', { name: '保存版本', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: '剧本编辑', exact: true }).click();
    await expect(design).toBeVisible();
    await page.locator('.global-nav').getByRole('button', { name: '首页', exact: true }).click();
    await expect(design).toBeVisible();
    await page.getByRole('button', { name: '导航目标项目', exact: true }).click();
    await expect(design).toBeVisible();
  } finally { release(); }
  expect((await savedResponse).status()).toBe(201);
  await expect(design.getByText('新修改未保存', { exact: true })).toHaveCount(0);
  await expect(design.getByLabel('角色设定内容')).toBeEnabled();
  const catalog = await (await isolatedApi.get(`/api/projects/${projectId}/visual-assets`)).json();
  expect(catalog.entities[0].versions[0].description).toBe('必须保留的几何角色草稿');
  await page.getByRole('button', { name: '剧本编辑', exact: true }).click();
  await expect(design).toHaveCount(0);
  await page.getByRole('button', { name: '角色与场景', exact: true }).click();
  await design.getByRole('button', { name: '导航保护角色', exact: true }).click();
  await design.getByLabel('角色设定内容').fill('要放弃的草稿');
  await design.getByRole('button', { name: '放弃修改', exact: true }).click();
  await expect(design.getByLabel('角色设定内容')).toHaveValue('必须保留的几何角色草稿');
  await page.getByRole('button', { name: '导航目标项目', exact: true }).click();
  await expect(page.getByRole('heading', { name: '导航目标项目', exact: true })).toBeVisible();
  expect((await (await isolatedApi.get(`/api/projects/${other.id}/visual-assets`)).json()).entities).toEqual([]);
  await info.attach('guard-persisted-catalog', { body: JSON.stringify(catalog, null, 2), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-guard-released.png'), fullPage: true });
});

test('C01 style: binding offers only approved styles with reference images', async ({ page, projectId, isolatedApi }, info) => {
  const project = await seedApprovedStoryboard(isolatedApi, projectId);
  const ids: Record<string, string> = {};
  for (const [name, image, approve] of [['文字锁定风格', false, true], ['图片锁定风格', true, true], ['图片未锁定风格', true, false]] as const) {
    const entityResponse = await isolatedApi.post(`/api/projects/${projectId}/visual-assets/entities`, { data: { kind: 'style', name } });
    expect(entityResponse.status()).toBe(201);
    const entity = await entityResponse.json();
    const slots: Record<string, string> = {};
    if (image) {
      const uploaded = await isolatedApi.post(`/api/projects/${projectId}/assets`, { multipart: { file: { name: `${name}.png`, mimeType: 'image/png', buffer: await readFile(new URL('scene-garden.png', fixtureDir)) } } });
      expect(uploaded.status()).toBe(201);
      slots.reference = (await uploaded.json()).assets.find((a: any) => a.filename === `${name}.png`).id;
    }
    const saved = await isolatedApi.post(`/api/projects/${projectId}/visual-assets/entities/${entity.id}/versions`, { data: { expected_version: 0, description: '明亮几何风格 FIXTURE', slots } });
    expect(saved.status()).toBe(201);
    const version = await saved.json(); ids[name] = version.id;
    if (approve) expect((await isolatedApi.post(`/api/projects/${projectId}/visual-assets/versions/${version.id}/approve`, { data: { confirm: true, expected_digest: version.digest, request_id: randomUUID() } })).status()).toBe(200);
  }
  await page.goto('/');
  await page.getByRole('button', { name: '分镜脚本', exact: true }).click();
  await page.locator('.shot-card').first().getByRole('button', { name: '绑定角色与场景' }).click();
  const editor = page.getByTestId(`shot-binding-${project.shots[0].id}`);
  const select = editor.getByLabel('镜头风格');
  await expect(select.locator('option')).toHaveCount(2);
  expect(await select.locator('option').evaluateAll(options => options.map(o => (o as HTMLOptionElement).value))).toEqual(['', ids['图片锁定风格']]);
  await select.selectOption(ids['图片锁定风格']);
  await expect(editor.getByRole('img', { name: '参考 1', exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath('qa-style-reference-filter.png'), fullPage: true });
  await editor.getByRole('button', { name: '放弃镜头引用修改', exact: true }).click();
  await page.locator('.work-tabs').getByRole('button', { name: '视频创作', exact: true }).click();
  await expect(page.getByRole('region', { name: '视频创作', exact: true })).toBeVisible();
});

test('C01 pending: legacy six-field prompt signature restores via GET without resubmission', async ({ page, projectId, isolatedApi }, info) => {
  const project = await (await isolatedApi.get(`/api/projects/${projectId}`)).json();
  const body = { model_id: 'local-mock', purpose: 'prompt', input: project.concept, instruction: '保持几何图形，不出现人物', project_id: projectId, request_id: randomUUID(), confirm_usage: true };
  const created = await isolatedApi.post('/api/assist/drafts', { data: body });
  expect([200, 201, 202]).toContain(created.status());
  const draft = await created.json();
  expect(draft.status).toBe('completed');
  const origin = JSON.stringify([projectId, project.revision, 'prompt', project.concept, project.concept, body.instruction]);
  await page.addInitScript(({ key, pending }) => localStorage.setItem(key, JSON.stringify(pending)), { key: `frameforge:assist:pending:${projectId}:prompt`, pending: { body, origin } });
  await page.goto('/');
  await page.getByRole('button', { name: '视频创作', exact: true }).click();
  const assistant = page.getByTestId('generation-prompt');
  await expect(assistant.getByLabel('生成要求')).toHaveValue(body.instruction);
  await assistant.getByRole('button', { name: '查询原请求状态' }).click();
  await expect(assistant.getByLabel('生成结果预览')).toHaveValue(draft.content);
  await expect(assistant.getByText(/输入或项目版本已变化/)).toHaveCount(0);
  await expect(assistant.getByRole('button', { name: '采用到当前输入' })).toBeEnabled();
  await assistant.getByRole('button', { name: '采用到当前输入' }).click();
  await expect(page.getByLabel('视频提示词')).toHaveValue(draft.content);
  expect(await (await isolatedApi.get(`/api/projects/${projectId}`)).json()).toEqual(project);
  await page.screenshot({ path: info.outputPath('qa-legacy-pending-adopted.png'), fullPage: true });
});

for (const theme of ['light', 'dark', 'bright'] as const) test(`C01 mobile ${theme}: 390px design has no horizontal overflow and preserves draft on navigation`, async ({ page, projectId }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByTestId('canvas-workspace')).toBeVisible();
  await page.getByRole('combobox', { name: '界面主题' }).selectOption(theme);
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme', theme);
  await page.locator('.work-tabs').getByRole('button', { name: '角色与场景', exact: true }).click();
  const design = page.getByTestId('design-workspace');
  await design.getByLabel('创建角色名称', { exact: true }).fill('小屏几何角色');
  if (theme === 'bright') {
    await page.keyboard.press('Tab');
    const create = design.getByRole('button', { name: '新建角色', exact: true });
    await expect(create).toBeFocused();
    expect(await create.evaluate(el => { const s = getComputedStyle(el); return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2; })).toBe(true);
    await page.screenshot({ path: info.outputPath('qa-bright-keyboard-focus.png'), fullPage: true });
    await page.keyboard.press('Enter');
  } else await design.getByRole('button', { name: '新建角色', exact: true }).click();
  await expect(design.getByRole('heading', { name: '小屏几何角色', exact: true })).toBeVisible();
  await expect(design.getByLabel('正面图', { exact: true })).toBeEnabled();
  await design.getByLabel('正面图', { exact: true }).setInputFiles(fileURLToPath(new URL('A-front.png', fixtureDir)));
  await expect(design.getByRole('img', { name: '正面图', exact: true })).toBeVisible();
  await design.getByLabel('角色设定内容').fill('390px 不能丢失的角色草稿');
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme', theme);
  await expect(page.getByRole('combobox', { name: '界面主题' })).toHaveValue(theme);
  const dimensions = await page.evaluate(() => ({ viewport: innerWidth, document: document.documentElement.scrollWidth, body: document.body.scrollWidth }));
  await info.attach('mobile-dimensions', { body: JSON.stringify({ projectId, ...dimensions }), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('qa-mobile-design.png'), fullPage: true });
  expect(dimensions.document).toBeLessThanOrEqual(390);
  expect(dimensions.body).toBeLessThanOrEqual(390);
  await page.getByRole('button', { name: '剧本编辑', exact: true }).click();
  await expect(design).toBeVisible();
  await expect(design.getByLabel('角色设定内容')).toHaveValue('390px 不能丢失的角色草稿');
  await page.locator('.global-nav').getByRole('button', { name: '首页', exact: true }).click();
  await expect(design).toBeVisible();
  await expect(design.getByLabel('角色设定内容')).toHaveValue('390px 不能丢失的角色草稿');
  await expect(page.locator('.error-bar')).toContainText('未保存');
  await page.screenshot({ path: info.outputPath('qa-mobile-draft-guard.png'), fullPage: true });
});

test('E01: all five template nodes select the matching inspector and open real editors', async ({ page, projectId, isolatedApi }, info) => {
  const project = await seedApprovedStoryboard(isolatedApi, projectId);
  await page.goto('/');
  await expect(page.locator('.react-flow__node')).toHaveCount(5);
  const inspector = page.getByTestId('node-inspector');
  for (const [id, label] of [['brief', '创意 Brief'], ['script', '剧本编排'], ['storyboard', '分镜规划'], ['render', '视频生成'], ['art', '角色 / 风格']]) {
    const node = page.locator(`.react-flow__node[data-id="${id}"]`);
    await node.click();
    if (id === 'art') {
      await expect(page.getByTestId('design-workspace')).toBeVisible();
      await expect(page.getByLabel('创建角色名称', { exact: true })).toBeEnabled();
      await page.getByRole('button', { name: '返回流程画布', exact: true }).click();
    }
    await expect(node).toHaveClass(/selected/);
    await expect(inspector.locator('.inspector-head strong')).toHaveText(label);
    await inspector.getByRole('button', { name: `打开${label}`, exact: true }).click();
    if (id === 'brief') {
      const dialog = page.getByRole('dialog');
      await expect(dialog.getByLabel('项目名称', { exact: true })).toHaveValue(project.title);
      await expect(dialog.getByLabel('创作简报')).toHaveValue(project.concept);
      await dialog.getByRole('button', { name: '取消', exact: true }).click();
    } else {
      if (id === 'script') { await expect(page.getByLabel('剧本内容')).toHaveValue(project.script); await expect(page.getByRole('button', { name: '保存剧本', exact: true })).toBeEnabled(); }
      if (id === 'storyboard') { await expect(page.locator('.shot-card')).toHaveCount(project.shots.length); await expect(page.locator('.shot-card').first()).toContainText(project.shots[0].title); }
      if (id === 'render') { await expect(page.getByLabel('视频提示词')).toBeEditable(); await expect(page.getByLabel('选择分镜').locator('option')).toHaveCount(project.shots.length + 1); }
      if (id === 'art') { await expect(page.getByTestId('design-workspace')).toBeVisible(); await expect(page.getByLabel('创建角色名称', { exact: true })).toBeEnabled(); }
      await page.screenshot({ path: info.outputPath(`qa-e01-${id}-editor.png`), fullPage: true });
      await page.locator('.work-tabs').getByRole('button', { name: '流程画布', exact: true }).click();
    }
    await expect(inspector.locator('.inspector-head strong')).toHaveText(label);
    await page.screenshot({ path: info.outputPath(`qa-e01-${id}-inspector.png`), fullPage: true });
  }
  expect(await (await isolatedApi.get(`/api/projects/${projectId}`)).json()).toEqual(project);
});

async function exactImage(image: Locator, api: APIRequestContext, filename: string) {
 await expect(image).toBeVisible(); await expect.poll(()=>image.evaluate((i:HTMLImageElement)=>i.complete&&i.naturalWidth===512)).toBe(true);
 const url=new URL((await image.getAttribute('src'))!,frontend);expect(url.origin).toBe(frontend);expect(url.pathname).toMatch(/^\/media\//);
 const r=await api.get(url.pathname);expect(r.status()).toBe(200);
 expect(createHash('sha256').update(await r.body()).digest('hex')).toBe(createHash('sha256').update(await readFile(new URL(filename,fixtureDir))).digest('hex'));
}
async function bindSeed(api:APIRequestContext,pid:string,p:any,v:Record<string,any>){
 const path=`/api/projects/${pid}/shots/${p.shots[0].id}/visual-bindings`;
 const r=await api.put(path,{data:{expected_revision:p.revision,expected_binding_version:0,request_id:randomUUID(),character_refs:[{entity_id:v.character.entity_id,version_id:v.character.id,view:'side_right',purpose:'reference'}],scene_ref:{entity_id:v.scene.entity_id,version_id:v.scene.id,view:'main',purpose:'reference'}}});expect(r.status()).toBe(200);return{path,binding:await r.json()};
}
test('E06: same names and filenames retain distinct identities views hashes',async({page,projectId,isolatedApi},info)=>{
 await page.goto('/');await page.locator('.react-flow__node[data-id="art"]').click();const d=page.getByTestId('design-workspace'),ids:string[]=[];
 for(const identity of ['A','B']){
  await d.getByLabel('创建角色名称',{exact:true}).fill('同名角色');await d.getByRole('button',{name:'新建角色',exact:true}).click();await expect(d.getByLabel('查看资产版本')).toHaveValue('');
  for(const [view,label]of [['front','正面图'],['side','侧面图'],['back','背面图']]){
   const input=d.getByLabel(label,{exact:true});await expect(input).toBeEnabled();await input.setInputFiles({name:'same.png',mimeType:'image/png',buffer:await readFile(new URL(`${identity}-${view}.png`,fixtureDir))});await exactImage(d.getByRole('img',{name:label,exact:true}),isolatedApi,`${identity}-${view}.png`);
  }
  await d.getByRole('button',{name:'保存版本',exact:true}).click();await d.getByRole('button',{name:'确认并锁定版本',exact:true}).click();await expect(d.getByText('已锁定',{exact:true})).toBeVisible();ids.push(await d.getByLabel('查看资产版本').inputValue());
 }
 expect(new Set(ids).size).toBe(2);await page.reload();const buttons=d.getByRole('button',{name:'同名角色',exact:true});await expect(buttons).toHaveCount(2);
 for(const i of [0,1,0]){await buttons.nth(i).click();await expect(d.getByLabel('查看资产版本')).toHaveValue(ids[i]);for(const [view,label]of [['front','正面图'],['side','侧面图'],['back','背面图']])await exactImage(d.getByRole('img',{name:label,exact:true}),isolatedApi,`${['A','B'][i]}-${view}.png`);}
 const c=await(await isolatedApi.get(`/api/projects/${projectId}/visual-assets`)).json();expect(new Set(c.entities.map((e:any)=>e.id)).size).toBe(2);expect(new Set(c.entities.flatMap((e:any)=>Object.values(e.versions[0].slots))).size).toBe(6);
 await info.attach('same-name-catalog',{body:JSON.stringify(c,null,2),contentType:'application/json'});await page.screenshot({path:info.outputPath('qa-e06.png'),fullPage:true});
});
test('E07: V2 side replacement preserves V1 and pinned shot with history comparison',async({page,projectId,isolatedApi},info)=>{
 const p=await seedApprovedStoryboard(isolatedApi,projectId),v=await seedLockedAssets(isolatedApi,projectId),{path,binding}=await bindSeed(isolatedApi,projectId,p,v);
 await page.goto('/');await page.locator('.react-flow__node[data-id="art"]').click();const d=page.getByTestId('design-workspace');await d.getByRole('button',{name:'绑定角色 A',exact:true}).click();
 // The old preview remains a fully loaded 512px image while replacement uploads.
 // Wait for this upload's actual asset URL before checking the unchanged hash contract.
 const uploaded=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(`/api/projects/${projectId}/assets`));
 await d.getByLabel('侧面图',{exact:true}).setInputFiles(fileURLToPath(new URL('B-side.png',fixtureDir)));
 const uploadResponse=await uploaded;expect(uploadResponse.status()).toBe(201);
 const uploadedProject=await uploadResponse.json();const replacement=uploadedProject.assets.find((a:any)=>a.filename==='B-side.png');expect(replacement).toBeTruthy();
 await expect(d.getByRole('img',{name:'侧面图',exact:true})).toHaveAttribute('src',replacement.url);
 await exactImage(d.getByRole('img',{name:'侧面图',exact:true}),isolatedApi,'B-side.png');
 await d.getByRole('button',{name:'保存版本',exact:true}).click();await d.getByRole('button',{name:'确认并锁定版本',exact:true}).click();await expect(d.getByText('已锁定',{exact:true})).toBeVisible();const v2=await d.getByLabel('查看资产版本').inputValue();expect(v2).not.toBe(v.character.id);
 await d.getByText('对比历史版本',{exact:true}).click();await d.getByLabel('对比版本',{exact:true}).selectOption(v.character.id);
 await exactImage(d.getByRole('img',{name:'V1 侧面图',exact:true}),isolatedApi,'A-side.png');await exactImage(d.getByRole('img',{name:'V2 侧面图',exact:true}),isolatedApi,'B-side.png');await expect(d.getByText('侧面图 · 已改变',{exact:true})).toBeVisible();
 const c=await(await isolatedApi.get(`/api/projects/${projectId}/visual-assets`)).json(),e=c.entities.find((e:any)=>e.id===v.character.entity_id);expect(e.versions).toHaveLength(2);expect(e.versions.find((x:any)=>x.id===v.character.id)).toEqual(v.character);expect(await(await isolatedApi.get(path)).json()).toEqual(binding);
 await page.screenshot({path:info.outputPath('qa-e07-history.png'),fullPage:true});await page.reload();await d.getByRole('button',{name:'绑定角色 A',exact:true}).click();await d.getByLabel('查看资产版本').selectOption(v.character.id);await exactImage(d.getByRole('img',{name:'侧面图',exact:true}),isolatedApi,'A-side.png');await d.getByLabel('查看资产版本').selectOption(v2);await exactImage(d.getByRole('img',{name:'侧面图',exact:true}),isolatedApi,'B-side.png');
});
test('E08: night variant and alternate preview never silently rebind original scene',async({page,projectId,isolatedApi},info)=>{
 const p=await seedApprovedStoryboard(isolatedApi,projectId),v=await seedLockedAssets(isolatedApi,projectId),{path,binding}=await bindSeed(isolatedApi,projectId,p,v);
 await page.goto('/');await page.locator('.react-flow__node[data-id="art"]').click();const d=page.getByTestId('design-workspace');await d.getByRole('tab',{name:/^场景\s*\d*$/}).click();await d.getByRole('button',{name:'绑定房间',exact:true}).click();
 await d.getByLabel('变体名称',{exact:true}).fill('night');await d.getByLabel('时段与天气').fill('夜晚');const uploaded = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith(`/api/projects/${projectId}/assets`));
 await d.getByLabel('场景主图',{exact:true}).setInputFiles(fileURLToPath(new URL('scene-garden.png',fixtureDir)));
 const uploadResponse = await uploaded; expect(uploadResponse.status()).toBe(201);
 const uploadedProject = await uploadResponse.json();
 const garden = uploadedProject.assets.find((a:any) => a.filename === 'scene-garden.png'); expect(garden).toBeTruthy();
 // An already-decoded old image can satisfy complete/naturalWidth while the upload is pending.
 // Wait for the exact uploaded asset URL before retaining the unchanged decode + byte-hash check.
 await expect(d.getByRole('img',{name:'场景预览',exact:true})).toHaveAttribute('src',garden.url);
 await exactImage(d.getByRole('img',{name:'场景预览',exact:true}),isolatedApi,'scene-garden.png');await expect(d.getByLabel('补充机位',{exact:true})).toBeEnabled();await d.getByLabel('补充机位',{exact:true}).setInputFiles(fileURLToPath(new URL('scene-room.png',fixtureDir)));await exactImage(d.getByRole('img',{name:'补充机位',exact:true}),isolatedApi,'scene-room.png');
 await d.getByRole('button',{name:'保存版本',exact:true}).click();await d.getByRole('button',{name:'确认并锁定版本',exact:true}).click();await expect(d.getByText('已锁定',{exact:true})).toBeVisible();const night=await d.getByLabel('查看资产版本').inputValue();
 for(const[label,file]of [['预览补充机位','scene-room.png'],['预览场景主图','scene-garden.png']]){await d.getByRole('button',{name:label,exact:true}).click();await exactImage(d.getByRole('img',{name:'场景预览',exact:true}),isolatedApi,file);expect(await(await isolatedApi.get(path)).json()).toEqual(binding);}
 await page.reload();await d.getByRole('tab',{name:/^场景\s*\d*$/}).click();await d.getByRole('button',{name:'绑定房间',exact:true}).click();await d.getByLabel('查看资产版本').selectOption(v.scene.id);await exactImage(d.getByRole('img',{name:'场景预览',exact:true}),isolatedApi,'scene-room.png');await d.getByLabel('查看资产版本').selectOption(night);await expect(d.getByLabel('变体名称',{exact:true})).toHaveValue('night');await exactImage(d.getByRole('img',{name:'场景预览',exact:true}),isolatedApi,'scene-garden.png');expect(await(await isolatedApi.get(path)).json()).toEqual(binding);await page.screenshot({path:info.outputPath('qa-e08.png'),fullPage:true});
});
test('E02: canvas script and form edit share saved text and revision',async({page,projectId,isolatedApi},info)=>{
 await page.goto('/');await page.locator('.react-flow__node[data-id="script"]').dblclick();
 for(const body of ['画布打开编辑：几何角色在房间里转身，看向清晨花园。','表单继续编辑：几何角色走向花园，光线由清晨变化到正午。']){
  await page.getByLabel('剧本内容',{exact:true}).fill(body);const saved=page.waitForResponse(r=>r.url().endsWith(`/projects/${projectId}/script`)&&r.request().method()==='PUT');await page.getByRole('button',{name:'保存剧本',exact:true}).click();expect((await saved).status()).toBe(200);const state=await(await isolatedApi.get(`/api/projects/${projectId}`)).json();expect(state.script).toBe(body);expect(state.status).toBe('script_review');
  await page.locator('.work-tabs').getByRole('button',{name:'流程画布',exact:true}).click();await expect(page.getByTestId('node-inspector')).toContainText(body);await page.reload();await expect(page.getByTestId('node-inspector')).toContainText(body);await page.locator('.work-tabs').getByRole('button',{name:'剧本编辑',exact:true}).click();await expect(page.getByLabel('剧本内容')).toHaveValue(body);expect((await(await isolatedApi.get(`/api/projects/${projectId}`)).json()).revision).toBe(state.revision);
 }
 await page.screenshot({path:info.outputPath('qa-e02.png'),fullPage:true});
});
test('E03: fixed handles cannot create fake connections',async({page,projectId,isolatedApi},info)=>{
 await page.goto('/');await expect(page.locator('.react-flow__node')).toHaveCount(5);const path=`/api/projects/${projectId}/canvases/default`,before=await(await isolatedApi.get(path)).json();const edges=await page.locator('.react-flow__edge').count();expect(edges).toBe(before.edges.length);
 const s=page.locator('.react-flow__node[data-id="script"] .react-flow__handle.source'),t=page.locator('.react-flow__node[data-id="render"] .react-flow__handle.target');await expect(s).not.toHaveClass(/(?:^|\s)connectable(?:\s|$)/);await expect(t).not.toHaveClass(/(?:^|\s)connectable(?:\s|$)/);const a=(await s.boundingBox())!,b=(await t.boundingBox())!;await page.mouse.move(a.x+a.width/2,a.y+a.height/2);await page.mouse.down();await page.mouse.move(b.x+b.width/2,b.y+b.height/2,{steps:12});await page.mouse.up();await expect(page.locator('.react-flow__edge')).toHaveCount(edges);await expect(page.locator('.react-flow__connection')).toHaveCount(0);await expect(page.getByTestId('canvas-workspace')).toContainText('固定制作模板');expect((await(await isolatedApi.get(path)).json()).edges).toEqual(before.edges);await page.screenshot({path:info.outputPath('qa-e03.png'),fullPage:true});
});
for(const fault of ['corrupt','disabled'] as const)test(`E04 ${fault}: server layout readable despite localStorage fault`,async({page,projectId,isolatedApi},info)=>{
 const unique=`存储故障-${projectId.slice(0,8)}`;expect((await isolatedApi.patch(`/api/projects/${projectId}`,{data:{title:unique}})).status()).toBe(200);const p=await seedApprovedStoryboard(isolatedApi,projectId),path=`/api/projects/${projectId}/canvases/default`,initial=await(await isolatedApi.get(path)).json();const positions=Object.fromEntries(initial.nodes.map((n:any)=>[n.id,n.id==='script'?{x:335,y:142}:n.position]));expect((await isolatedApi.patch(path+'/layout',{data:{expected_revision:0,positions,viewport:{x:0,y:0,zoom:0.6}}})).status()).toBe(200);
 await page.goto('/');await expect(page.getByTestId('canvas-workspace')).toBeVisible();
 await page.addInitScript(({fault,pid})=>{if(fault==='corrupt'){localStorage.setItem(`frameforge:positions:${pid}`,'{bad');localStorage.setItem('frameforge:session','{bad');}else for(const method of ['getItem','setItem','removeItem'] as const){const original=Storage.prototype[method];Storage.prototype[method]=function(...args:any[]){if(this===window.localStorage)throw new DOMException('QA disabled localStorage','SecurityError');return(original as any).apply(this,args);};}},{fault,pid:projectId});
 await page.reload();await page.locator('.global-nav').getByRole('button',{name:'创作工作台',exact:true}).click();await page.locator('.sidebar').getByRole('button',{name:unique,exact:true}).click();await page.locator('.work-tabs').getByRole('button',{name:'流程画布',exact:true}).click();const node=page.locator('.react-flow__node[data-id="script"]');await expect(node).toBeVisible();await expect.poll(()=>node.evaluate(el=>(el as HTMLElement).style.transform)).toBe('translate(335px, 142px)');await node.dblclick();await expect(page.getByLabel('剧本内容')).toHaveValue(p.script);await page.screenshot({path:info.outputPath(`qa-e04-${fault}.png`),fullPage:true});
});

test('E05: delayed real Mock run response cannot change project B content tab or run',async({page,projectId,isolatedApi},info)=>{
 const created=await isolatedApi.post('/api/projects',{data:{title:'迟到响应目标B',concept:'几何场景B不会被项目A的迟到响应覆盖'}});expect(created.status()).toBe(201);const b=await created.json();
 let release!:()=>void,received!:()=>void;const gate=new Promise<void>(r=>release=r),ready=new Promise<void>(r=>received=r);let calls=0;
 await page.route(`**/api/projects/${projectId}/runs`,async route=>{
  if(route.request().method()!=='POST')return route.fallback();
  expect(route.request().postDataJSON()).toEqual({mode:'mock'});calls++;
  const response=await route.fetch({url:`${backend}/api/projects/${projectId}/runs`,headers:{...route.request().headers(),origin:backend,host:'127.0.0.1:8791'}});expect(response.status()).toBe(201);received();await gate;await route.fulfill({response});
 });
 await page.goto('/');await page.locator('.work-tabs').getByRole('button',{name:'剧本编辑',exact:true}).click();
 try{
  await page.getByRole('button',{name:'创建规则剧本',exact:true}).click();await ready;
  await page.locator('.sidebar').getByRole('button',{name:'迟到响应目标B',exact:true}).click();await expect(page.getByRole('heading',{name:'迟到响应目标B',exact:true})).toBeVisible();
  await page.locator('.work-tabs').getByRole('button',{name:'分镜脚本',exact:true}).click();
 }finally{release();}
 await expect.poll(()=>calls).toBe(1);
 await page.waitForLoadState('networkidle');
 await expect(page.getByRole('heading',{name:'迟到响应目标B',exact:true})).toBeVisible();await expect(page.locator('.work-tabs .active')).toHaveText('分镜脚本');
 await expect(page.getByRole('button',{name:'批准当前剧本版本',exact:true})).toHaveCount(0);await expect(page.locator('.toast').filter({hasText:'规则剧本已创建'})).toHaveCount(0);
 expect(await(await isolatedApi.get(`/api/projects/${b.id}`)).json()).toEqual(b);expect((await(await isolatedApi.get(`/api/projects/${b.id}/runs`)).json()).runs).toEqual([]);
 expect((await(await isolatedApi.get(`/api/projects/${projectId}/runs`)).json()).runs).toHaveLength(1);
 await page.screenshot({path:info.outputPath('qa-e05-late-response-B.png'),fullPage:true});
});
