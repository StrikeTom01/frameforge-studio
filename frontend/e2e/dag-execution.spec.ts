import { test as base, expect, type APIRequestContext, type Page, type Locator } from '@playwright/test';
import { createHash, randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import type { GraphDraft, GraphNode, GraphEdge } from '../src/features/canvas/commands';
import type { RunDetail } from '../src/features/canvas/runner-api';

// Preparation only until C13 backend freezes. No real-model or image requests.
const FRONT = 'http://127.0.0.1:5184', BACK = 'http://127.0.0.1:8791';
const SCRIPT = 'FIXTURE 非AI：蓝色几何立方体位于白色房间，镜头缓慢前推，光线保持不变。';
const root = (pid: string) => `/api/projects/${pid}/canvases/custom`;
const n = (id: string, type: string, config = {}, x = 40): GraphNode => ({ id, type, type_version: 1, config, position: { x, y: 40 } });
const e = (id: string, source: string, source_port: string, target: string, target_port: string): GraphEdge => ({ id, source, source_port, target, target_port, order: 0 });
const textGraph = (): GraphDraft => ({
  nodes: [n('brief-a', 'brief'), n('script-b', 'script', {}, 330), n('unused-video', 'video', {}, 650)],
  edges: [e('brief-script', 'brief-a', 'brief', 'script-b', 'brief')],
});
const videoGraph = (shotId: string): GraphDraft => ({
  nodes: [n('shot-a', 'shot', { shot_id: shotId }), n('video-b', 'video', {}, 330), n('output-c', 'output', {}, 650)],
  edges: [e('shot-video', 'shot-a', 'shot', 'video-b', 'shot'), e('video-output', 'video-b', 'video', 'output-c', 'video')],
});

const test = base.extend<{ api: APIRequestContext; pid: string }>({
  api: async ({ playwright }, use) => {
    const api = await playwright.request.newContext({ baseURL: BACK });
    const sentinel = { suite: 'canvas-C01', temporary_data: true, external_network: false };
    expect(await (await api.get('/api/qa-isolation')).json()).toEqual(sentinel);
    expect(await (await api.get(FRONT + '/api/qa-isolation')).json()).toEqual(sentinel);
    await use(api); await api.dispose();
  },
  pid: async ({ api, context }, use, info) => {
    const forbidden: string[] = [], errors: string[] = [], writes: Array<{ path: string; body: unknown }> = [];
    const observe = (page: Page) => page.on('pageerror', err => errors.push(err.message));
    context.pages().forEach(observe); context.on('page', observe);
    await context.route('**/*', route => {
      const req = route.request(), url = new URL(req.url()), write = !['GET', 'HEAD', 'OPTIONS'].includes(req.method());
      let reject = url.origin !== FRONT;
      if (write && url.pathname.startsWith('/api/')) {
        const body = req.postDataJSON(); writes.push({ path: url.pathname, body });
        // DAG compile/start/rerun is allowed only in explicit offline mode.
        if (/\/custom\/(compile|runs)$/.test(url.pathname) || /\/custom\/runs\/[^/]+\/rerun$/.test(url.pathname)) reject ||= body?.mode !== 'dry_run';
        if (/\/custom\/runs\/[^/]+\/resume$/.test(url.pathname)) reject ||= Object.keys(body?.video_authorizations ?? {}).length > 0;
        if (/\/(generation-quote|image-quotes|image-tasks|assist\/drafts)(\/|$)/.test(url.pathname)) reject = true;
        if (/\/generation-tasks$/.test(url.pathname)) reject ||= body?.mode !== 'dry_run';
        if (/\/projects\/[^/]+\/runs(?:\/|$)/.test(url.pathname)) reject = true; // no separate P2 generator
      }
      if (reject) { forbidden.push(`${req.method()} ${url.origin}${url.pathname}`); return route.abort('blockedbyclient'); }
      return route.continue();
    });
    await context.routeWebSocket(/.*/, socket => {
      if (new URL(socket.url()).host === '127.0.0.1:5184') socket.connectToServer();
      else { forbidden.push(socket.url()); socket.close(); }
    });
    const created = await api.post('/api/projects', { data: { title: 'C13 QA FIXTURE 非AI', concept: SCRIPT } });
    expect(created.status()).toBe(201); const pid: string = (await created.json()).id;
    expect((await api.put(`/api/projects/${pid}/script`, { data: { script: SCRIPT } })).status()).toBe(200);
    await context.addInitScript(({ pid, origin }) => {
      if (location.origin === origin) localStorage.setItem('frameforge:session', JSON.stringify({ view: 'studio', tab: 'canvas', projectId: pid }));
    }, { pid, origin: FRONT });
    try { await use(pid); }
    finally {
      await info.attach('execution-isolation', { body: JSON.stringify({ temporary: true, frontend: FRONT, backend: BACK, pid, writes, forbidden, errors }, null, 2), contentType: 'application/json' });
      expect(errors).toEqual([]); expect(forbidden).toEqual([]);
      const tasks = (await (await api.get(`/api/projects/${pid}/generation-tasks`)).json()).tasks;
      expect(tasks.every((task: any) => task.mode === 'dry_run' && task.provider === 'mock-dry-run')).toBe(true);
      expect((await (await api.get(`/api/projects/${pid}/runs`)).json()).runs).toEqual([]);
    }
  },
});

async function seed(api: APIRequestContext, pid: string, graph: GraphDraft) {
  const current = await (await api.get(root(pid))).json();
  const response = await api.put(root(pid) + '/definition', { data: { schema_version: 1, ...graph, expected_revision: current.definition_revision } });
  expect(response.status(), await response.text()).toBe(200); return response.json();
}
async function open(page: Page) {
  await page.goto('/'); await page.getByRole('button', { name: '自定义工作流', exact: true }).click();
  const dag = page.getByTestId('dag-workspace'); await expect(dag.getByRole('button', { name: '保存画布', exact: true })).toBeEnabled();
  await expect(dag.getByTestId('dag-execution')).toBeVisible();
  await dag.getByLabel('画布视频执行模式', { exact: true }).selectOption('dry_run');
  return dag;
}
async function select(dag: Locator, id: string) {
  await dag.locator('.dag-node-list').getByRole('button').filter({ hasText: id.slice(0, 6) }).click();
  await expect(dag.getByTestId('dag-inspector').locator('small').first()).toHaveText(id);
}
async function runs(api: APIRequestContext, pid: string): Promise<RunDetail[]> {
  const response = await api.get(root(pid) + '/runs'); expect(response.status()).toBe(200); return (await response.json()).runs;
}
async function detail(api: APIRequestContext, pid: string, id: string): Promise<RunDetail> {
  const response = await api.get(root(pid) + '/runs/' + id); expect(response.status()).toBe(200); return response.json();
}
async function start(page: Page, dag: Locator, pid: string, selected: string, rerun = false) {
  await select(dag, selected);
  const response = page.waitForResponse(r => r.request().method() === 'POST' && (rerun ? /\/custom\/runs\/[^/]+\/rerun$/.test(new URL(r.url()).pathname) : new URL(r.url()).pathname === root(pid) + '/runs'));
  await dag.getByTestId('dag-execution').getByRole('button', { name: rerun ? '重跑选中节点' : '运行选中节点', exact: true }).click();
  const r = await response; expect([200, 201, 202]).toContain(r.status()); return r.json() as Promise<RunDetail>;
}
async function complete(api: APIRequestContext, pid: string, id: string, status = 'succeeded') {
  await expect.poll(async () => (await detail(api, pid, id)).status, { timeout: 30000 }).toBe(status);
  return detail(api, pid, id);
}
async function tasks(api: APIRequestContext, pid: string) { return (await (await api.get(`/api/projects/${pid}/generation-tasks`)).json()).tasks; }
async function pendingStoryboard(api: APIRequestContext, pid: string) {
  // Explicit fixture-stage script approval only; storyboard remains unapproved.
  const response = await api.post(`/api/projects/${pid}/script/approve`, { data: {} });
  expect(response.status()).toBe(200); const p = await response.json(); expect(p.status).toBe('storyboard_review'); return p;
}
async function humanApprove(page: Page, pid: string) {
  await page.goto('/'); await page.locator('.work-tabs').getByRole('button', { name: '剧本编辑', exact: true }).click();
  const script = page.waitForResponse(r => r.url().endsWith(`/projects/${pid}/script/approve`) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '确认剧本并创建分镜', exact: true }).click(); expect((await script).status()).toBe(200);
  const approved = page.waitForResponse(r => r.url().endsWith(`/projects/${pid}/storyboard/approve`) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '确认当前分镜', exact: true }).click(); const r = await approved; expect(r.status()).toBe(200);
  const p = await r.json(); expect(p.status).toBe('ready_for_generation'); return p;
}

async function lockedReferences(api: APIRequestContext, pid: string) {
  const versions: Record<string, any> = {};
  for (const [kind, files] of [
    ['character', { front: 'A-front.png', side_right: 'A-side.png', back: 'A-back.png' }],
    ['scene', { main: 'scene-room.png' }],
  ] as const) {
    const made = await api.post(`/api/projects/${pid}/visual-assets/entities`, { data: { kind, name: `C13 ${kind} FIXTURE` } });
    expect(made.status()).toBe(201); const entity = await made.json(), slots: Record<string, string> = {};
    for (const [slot, filename] of Object.entries(files)) {
      const bytes = await readFile(new URL(`../../docs/canvas-plan-20261121/evidence/qa-fixtures/${filename}`, import.meta.url));
      const uploaded = await api.post(`/api/projects/${pid}/assets`, { multipart: { file: { name: filename, mimeType: 'image/png', buffer: bytes } } });
      expect(uploaded.status()).toBe(201); const asset = (await uploaded.json()).assets.find((a: any) => a.filename === filename);
      expect(createHash('sha256').update(await (await api.get(asset.url)).body()).digest('hex')).toBe(createHash('sha256').update(bytes).digest('hex'));
      slots[slot] = asset.id;
    }
    const saved = await api.post(`/api/projects/${pid}/visual-assets/entities/${entity.id}/versions`, { data: { expected_version: 0, description: '几何图形 FIXTURE 非AI', slots } });
    expect(saved.status()).toBe(201); const version = await saved.json();
    const approved = await api.post(`/api/projects/${pid}/visual-assets/versions/${version.id}/approve`, { data: { expected_digest: version.digest, confirm: true, request_id: randomUUID() } });
    expect(approved.status()).toBe(200); versions[kind] = await approved.json(); expect(versions[kind].approved).toBe(true);
  }
  return versions;
}

test('E12 binding: selected video adopts its nonempty shot input, then requires human reapproval and a new snapshot', async ({ page, api, pid }, info) => {
  const project = await humanApprove(page, pid), shot = project.shots[0], versions = await lockedReferences(api, pid);
  const graph = videoGraph(shot.id);
  graph.nodes.push(n('char-ref', 'character', { version_id: versions.character.id, view: 'front', purpose: 'reference' }, 40), n('scene-ref', 'scene', { version_id: versions.scene.id, view: 'main', purpose: 'reference' }, 40));
  graph.edges.unshift(e('char-shot', 'char-ref', 'character', 'shot-a', 'characters'), e('scene-shot', 'scene-ref', 'scene', 'shot-a', 'scene'));
  await seed(api, pid, graph); const dag = await open(page);
  const begun = await start(page, dag, pid, 'video-b'); await complete(api, pid, begun.id, 'waiting_review');
  const nodeResponse = await api.get(root(pid) + `/runs/${begun.id}/nodes/video-b`); expect(nodeResponse.status()).toBe(200);
  const video = await nodeResponse.json(); expect(video.review_action).toBe('adopt_binding'); expect(video.outputs).toEqual({});
  const candidate = video.inputs.shot[0].value;
  const character = { entity_id: versions.character.entity_id, version_id: versions.character.id, view: 'front', purpose: 'reference' };
  const scene = { entity_id: versions.scene.entity_id, version_id: versions.scene.id, view: 'main', purpose: 'reference' };
  expect(candidate.character_refs).toEqual([character]); expect(candidate.scene_ref).toEqual(scene);
  expect(candidate.references.map((r: any) => r.asset_id)).toEqual([versions.character.slots.front, versions.scene.slots.main]);
  const snapshot = await (await api.get(root(pid) + `/runs/${begun.id}/snapshot`)).json();
  expect(await tasks(api, pid)).toEqual([]);
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  await expect(dag.locator('.dag-node-result').getByRole('button', { name: '采用镜头引用', exact: true })).toBeEnabled();
  const savedResponse = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith(`/shots/${shot.id}/visual-bindings`));
  await dag.locator('.dag-node-result').getByRole('button', { name: '采用镜头引用', exact: true }).click();
  const saved = await savedResponse; expect(saved.status()).toBe(200);
  expect(saved.request().postDataJSON().character_refs).toEqual([character]); expect(saved.request().postDataJSON().scene_ref).toEqual(scene);
  await expect(dag.getByText('镜头引用已保存。请人工确认分镜，再重新预检运行；旧运行快照保留。')).toBeVisible();
  const binding = await (await api.get(`/api/projects/${pid}/shots/${shot.id}/visual-bindings`)).json();
  expect(binding.character_refs).toEqual([character]); expect(binding.scene_ref).toEqual(scene);
  expect((await (await api.get(`/api/projects/${pid}`)).json()).status).toBe('storyboard_review');
  expect(await tasks(api, pid)).toEqual([]); expect(await runs(api, pid)).toHaveLength(1);
  expect(await (await api.get(root(pid) + `/runs/${begun.id}/snapshot`)).json()).toEqual(snapshot);
  await page.locator('.work-tabs').getByRole('button', { name: '分镜脚本', exact: true }).click();
  const approvedResponse = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith(`/projects/${pid}/storyboard/approve`));
  await page.getByRole('button', { name: '确认当前分镜', exact: true }).click(); expect((await approvedResponse).status()).toBe(200);
  const reopened = await open(page), next = await start(page, reopened, pid, 'video-b'), done = await complete(api, pid, next.id);
  expect(done.snapshot_id).not.toBe(begun.snapshot_id); expect(await runs(api, pid)).toHaveLength(2);
  const orders = await tasks(api, pid); expect(orders).toHaveLength(1);
  expect(orders[0].parameters.image_asset_ids).toEqual([versions.character.slots.front, versions.scene.slots.main]);
  expect(orders[0].parameters.binding_digest).toBe(binding.digest);
  expect(await (await api.get(root(pid) + `/runs/${begun.id}/snapshot`)).json()).toEqual(snapshot);
  await info.attach('nonempty-video-binding-adoption', { body: JSON.stringify({ fixture: true, video_before_adoption: video, binding, snapshot_id: begun.snapshot_id, new_snapshot_id: done.snapshot_id, task: orders[0] }), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('nonempty-binding-video.png'), fullPage: true });
});

test('E12 CAS: stale video candidate cannot overwrite a newer manually saved shot binding', async ({ page, api, pid }, info) => {
  const project = await humanApprove(page, pid), shot = project.shots[0], versions = await lockedReferences(api, pid);
  const graph = videoGraph(shot.id);
  graph.nodes.push(n('char-ref', 'character', { version_id: versions.character.id, view: 'front', purpose: 'reference' }));
  graph.edges.unshift(e('char-shot', 'char-ref', 'character', 'shot-a', 'characters'));
  await seed(api, pid, graph); const dag = await open(page), begun = await start(page, dag, pid, 'video-b');
  await complete(api, pid, begun.id, 'waiting_review');
  const video = await (await api.get(root(pid) + `/runs/${begun.id}/nodes/video-b`)).json();
  expect(video.review_action).toBe('adopt_binding'); expect(video.outputs).toEqual({});
  const candidate = video.inputs.shot[0].value;
  expect(candidate.character_refs).toHaveLength(1); expect(candidate.character_refs[0].view).toBe('front');
  const bindingPath = `/api/projects/${pid}/shots/${shot.id}/visual-bindings`;
  const latestProject = await (await api.get(`/api/projects/${pid}`)).json(), latestBinding = await (await api.get(bindingPath)).json();
  const manual = await api.put(bindingPath, { data: { expected_revision: latestProject.revision, expected_binding_version: latestBinding.binding_version ?? latestBinding.version ?? 0,
    character_refs: [{ entity_id: versions.character.entity_id, version_id: versions.character.id, view: 'side_right', purpose: 'reference' }], scene_ref: null, style_ref: null, request_id: randomUUID() } });
  expect(manual.status()).toBe(200); const before = await (await api.get(bindingPath)).json();
  expect(before.character_refs[0].view).toBe('side_right');
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  const adopted = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith(`/shots/${shot.id}/visual-bindings`));
  await dag.locator('.dag-node-result').getByRole('button', { name: '采用镜头引用', exact: true }).click();
  const response = await adopted, after = await (await api.get(bindingPath)).json();
  await info.attach('frozen-candidate-cas', { body: JSON.stringify({ candidate, before, after, submitted: response.request().postDataJSON(), response_status: response.status(), tasks: await tasks(api, pid) }), contentType: 'application/json' });
  expect(response.status()).toBe(409);
  expect(response.request().postDataJSON().expected_revision).toBe(candidate.adoption_request.expected_revision);
  expect(response.request().postDataJSON().expected_binding_version).toBe(candidate.adoption_request.expected_binding_version);
  expect(after).toEqual(before); expect(await tasks(api, pid)).toEqual([]); expect(await runs(api, pid)).toHaveLength(1);
  await expect(dag.getByTestId('dag-execution').getByRole('alert')).toBeVisible();
});

test('definitive DAG start409 plus command404 unlocks pending and permits fresh compile', async ({ page, api, pid }, info) => {
  await seed(api, pid, textGraph()); const dag = await open(page); await select(dag, 'script-b');
  // Interpose only between the REAL compile response and client start. Both writes hit the real backend.
  let changedRevision = 0, oldCommand = '', posts = 0;
  await page.route(`**${root(pid)}/compile`, async route => {
    const compiled = await route.fetch(); expect(compiled.status()).toBe(200); expect((await compiled.json()).valid).toBe(true);
    const changed = textGraph(); changed.nodes.push(n('revision-note', 'comment', { text: '并发保存使旧编译失效' }, 850));
    changedRevision = (await seed(api, pid, changed)).definition_revision;
    await route.fulfill({ response: compiled });
  }, { times: 1 });
  const lookups: number[] = [];
  page.on('response', r => { if (r.request().method() === 'GET' && r.url().includes('/custom/requests/')) lookups.push(r.status()); });
  page.on('request', r => { if (r.method() === 'POST' && new URL(r.url()).pathname === root(pid) + '/runs') { posts++; oldCommand ||= r.postDataJSON().command_id; } });
  const rejected = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === root(pid) + '/runs');
  await dag.getByRole('button', { name: '运行选中节点', exact: true }).click(); expect((await rejected).status()).toBe(409);
  expect((await api.get(root(pid) + `/requests/${oldCommand}`)).status()).toBe(404);
  expect(await runs(api, pid)).toEqual([]); expect(await tasks(api, pid)).toEqual([]);
  await expect(dag.getByRole('button', { name: '运行选中节点', exact: true })).toBeEnabled();
  await expect(dag.locator('.image-pending')).toHaveCount(0); expect(lookups).toContain(404);
  expect(await page.evaluate(key => localStorage.getItem(key), `frameforge:dag-command:${pid}`)).toBeNull();
  const reopened = await open(page), accepted = await start(page, reopened, pid, 'script-b'); const done = await complete(api, pid, accepted.id);
  expect(done.definition_revision).toBe(changedRevision); expect(posts).toBe(2); expect(await runs(api, pid)).toHaveLength(1);
  expect((await api.get(root(pid) + `/requests/${oldCommand}`)).status()).toBe(404);
  await info.attach('definitive-dag-rejection', { body: JSON.stringify({ oldCommand, posts, lookup_statuses: lookups, changedRevision, run: done }), contentType: 'application/json' });
});

test('E26: selected script executes only brief/script closure with exact saved content', async ({ page, api, pid }, info) => {
  await seed(api, pid, textGraph()); const dag = await open(page);
  const begun = await start(page, dag, pid, 'script-b'), done = await complete(api, pid, begun.id);
  expect(done.target_closure).toEqual(['brief-a', 'script-b']); expect(done.nodes.map(n => n.node_id).sort()).toEqual(['brief-a', 'script-b']);
  const script = done.nodes.find(n => n.node_id === 'script-b')!;
  expect(script.outputs.script.value.content).toBe(SCRIPT); expect(script.status).toBe('succeeded');
  expect(await tasks(api, pid)).toEqual([]); expect(await runs(api, pid)).toHaveLength(1);
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  await expect(dag.locator('.dag-node-result pre')).toHaveText(SCRIPT);
  await info.attach('selected-closure', { body: JSON.stringify(done, null, 2), contentType: 'application/json' });
});

test('E26/E18: human approval then shot/video/output dry-run produces playable downloadable owned MP4', async ({ page, api, pid }, info) => {
  const p = await humanApprove(page, pid), shot = p.shots[0];
  await seed(api, pid, videoGraph(shot.id)); const dag = await open(page);
  const begun = await start(page, dag, pid, 'output-c'), done = await complete(api, pid, begun.id);
  expect(done.target_closure).toEqual(['shot-a', 'video-b', 'output-c']);
  const orders = await tasks(api, pid); expect(orders).toHaveLength(1); expect(orders[0].mode).toBe('dry_run'); expect(orders[0].status).toBe('dry_run');
  expect(done.nodes.find(n => n.node_id === 'video-b')!.task_id).toBe(orders[0].id);
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click(); await select(dag, 'video-b');
  const output = dag.locator('.dag-node-result'), player = output.locator('video');
  await expect(player).toBeVisible(); await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThanOrEqual(2);
  expect(await player.evaluate((v: HTMLVideoElement) => v.duration)).toBeCloseTo(orders[0].result.duration_sec, 1);
  await player.evaluate((v: HTMLVideoElement) => v.play()); await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(0);
  const url = orders[0].result.artifact_url; await expect(player).toHaveAttribute('src', url);
  const media = await api.get(url); expect(media.status()).toBe(200); const sha = createHash('sha256').update(await media.body()).digest('hex');
  const download = page.waitForEvent('download'); await output.getByRole('link', { name: '下载视频', exact: true }).click();
  const file = await download; expect(await file.failure()).toBeNull(); expect(createHash('sha256').update(await readFile((await file.path())!)).digest('hex')).toBe(sha);
  const project = await (await api.get(`/api/projects/${pid}`)).json(); const assets = project.assets.filter((a: any) => a.url === url);
  expect(assets).toHaveLength(1); expect(assets[0].project_id).toBe(pid);
  await page.reload(); await open(page); expect(await runs(api, pid)).toHaveLength(1); expect(await tasks(api, pid)).toHaveLength(1);
  await info.attach('dry-run-mp4-proof', { body: JSON.stringify({ fixture: true, ai_quality_verified: false, sha256: sha, run: done, task: orders[0], asset: assets[0] }, null, 2), contentType: 'application/json' });
});

test('E12: unapproved storyboard waits for review with no generation task or implicit approval', async ({ page, api, pid }) => {
  const p = await pendingStoryboard(api, pid); await seed(api, pid, videoGraph(p.shots[0].id)); const dag = await open(page);
  const begun = await start(page, dag, pid, 'output-c'), waiting = await complete(api, pid, begun.id, 'waiting_review');
  expect(waiting.nodes.some(n => n.status === 'waiting_review')).toBe(true); expect(await tasks(api, pid)).toEqual([]);
  expect((await (await api.get(`/api/projects/${pid}`)).json()).status).toBe('storyboard_review');
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  await expect(dag.locator('.dag-run-summary [role="status"]')).toHaveText('等待人工处理');
});

test('E17: pause resume and reload preserve one waiting run without creating an order', async ({ page, api, pid }) => {
  const p = await pendingStoryboard(api, pid); await seed(api, pid, videoGraph(p.shots[0].id)); const dag = await open(page);
  const begun = await start(page, dag, pid, 'output-c'); await complete(api, pid, begun.id, 'waiting_review');
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  await dag.getByRole('button', { name: '暂停后续步骤', exact: true }).click(); await complete(api, pid, begun.id, 'paused');
  await open(page); await expect(dag.locator('.dag-run-summary [role="status"]')).toHaveText('已暂停');
  await dag.getByRole('button', { name: '继续运行', exact: true }).click(); await complete(api, pid, begun.id, 'waiting_review');
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  expect((await runs(api, pid)).map(r => r.id)).toEqual([begun.id]); expect(await tasks(api, pid)).toEqual([]);
});

test('E27: editing the graph preserves old snapshot identity closure and outputs', async ({ page, api, pid }) => {
  const definition = await seed(api, pid, textGraph()), dag = await open(page);
  const begun = await start(page, dag, pid, 'script-b'), original = await complete(api, pid, begun.id);
  const historical = await (await api.get(root(pid) + `/definitions/${definition.definition_revision}`)).json();
  await seed(api, pid, { ...textGraph(), edges: [] }); await open(page);
  await expect(dag.getByText('当前画布已修改。此运行使用原定义快照，编辑不会改变旧结果。')).toBeVisible();
  const current = await detail(api, pid, begun.id);
  expect(current.snapshot_id).toBe(original.snapshot_id); expect(current.snapshot_digest).toBe(original.snapshot_digest);
  expect(current.target_closure).toEqual(original.target_closure); expect(current.nodes).toEqual(original.nodes);
  expect(await (await api.get(root(pid) + `/definitions/${definition.definition_revision}`)).json()).toEqual(historical);
  expect(await runs(api, pid)).toHaveLength(1); expect(await tasks(api, pid)).toEqual([]);
});

test('E28: explicit rerun makes one new run and reuses unchanged upstream result', async ({ page, api, pid }) => {
  await seed(api, pid, textGraph()); const dag = await open(page);
  const first = await start(page, dag, pid, 'script-b'), old = await complete(api, pid, first.id);
  await dag.getByRole('button', { name: '刷新运行', exact: true }).click();
  const second = await start(page, dag, pid, 'script-b', true), next = await complete(api, pid, second.id);
  expect(next.id).not.toBe(old.id); expect(next.target_closure).toEqual(['brief-a', 'script-b']);
  expect(next.nodes.find(n => n.node_id === 'brief-a')!.reused_from).toEqual({ run_id: old.id, node_id: 'brief-a' });
  expect(next.nodes.find(n => n.node_id === 'script-b')!.reused_from).toBeNull();
  expect(next.nodes.find(n => n.node_id === 'brief-a')!.outputs).toEqual(old.nodes.find(n => n.node_id === 'brief-a')!.outputs);
  expect((await detail(api, pid, old.id)).nodes).toEqual(old.nodes);
  await open(page); expect(await runs(api, pid)).toHaveLength(2); expect(await tasks(api, pid)).toEqual([]);
});

test('E13/E17: lost start response reloads original command through GET without POST replay', async ({ page, api, pid }, info) => {
  await seed(api, pid, textGraph()); const dag = await open(page); await select(dag, 'script-b');
  let posts = 0, commandId = '';
  await page.route(`**${root(pid)}/runs`, async route => {
    if (route.request().method() !== 'POST') return route.fallback();
    const body = route.request().postDataJSON(); expect(body.mode).toBe('dry_run'); commandId = body.command_id; posts++;
    const response = await route.fetch(); expect([200, 201, 202]).toContain(response.status()); await route.abort('failed');
  });
  await dag.getByRole('button', { name: '运行选中节点', exact: true }).click();
  await expect(dag.locator('.image-pending')).toContainText('原命令'); expect(posts).toBe(1);
  const lookup = page.waitForResponse(r => new URL(r.url()).pathname === root(pid) + `/requests/${commandId}` && r.request().method() === 'GET');
  await open(page); expect((await lookup).status()).toBe(200);
  await expect(dag.getByText('已找回原运行。', { exact: true })).toBeVisible();
  expect(posts).toBe(1); expect(await runs(api, pid)).toHaveLength(1); expect(await tasks(api, pid)).toEqual([]);
  await info.attach('lost-command-proof', { body: JSON.stringify({ commandId, posts, runs: await runs(api, pid) }), contentType: 'application/json' });
});
