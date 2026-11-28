import { test as base, expect, type APIRequestContext, type Page, type Locator } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { platform, release } from 'node:os';
import type { GraphDraft, GraphNode, GraphEdge } from '../src/features/canvas/commands';

const FRONT = 'http://127.0.0.1:5184', BACK = 'http://127.0.0.1:8791';
const isolation = { suite: 'canvas-C01', temporary_data: true, external_network: false };
const node = (id: string, type = 'comment', x = 40, y = 40, config: Record<string, unknown> = {}): GraphNode =>
  ({ id, type, type_version: 1, config, position: { x, y } });
const edge = (id: string, source: string, source_port: string, target: string, target_port: string): GraphEdge =>
  ({ id, source, source_port, target, target_port, order: 0 });
const pair = (): GraphDraft => ({ nodes: [node('brief-a', 'brief'), node('script-b', 'script', 360)], edges: [] });
const path = (pid: string) => `/api/projects/${pid}/canvases/custom`;
const test = base.extend<{ api: APIRequestContext; pid: string }>({
  api: async ({ playwright }, use) => {
    const api = await playwright.request.newContext({ baseURL: BACK });
    expect(await (await api.get('/api/qa-isolation')).json()).toEqual(isolation);
    expect(await (await api.get(`${FRONT}/api/qa-isolation`)).json()).toEqual(isolation);
    await use(api);
    await api.dispose();
  },
  pid: async ({ api, context }, use, info) => {
    const forbidden: string[] = [], requests: string[] = [], errors: string[] = [];
    const observe = (page: Page) => page.on('pageerror', error => errors.push(error.message));
    context.pages().forEach(observe);
    context.on('page', observe);
    await context.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.protocol === 'blob:' || url.protocol === 'data:') return route.continue();
      const write = !['GET', 'HEAD', 'OPTIONS'].includes(req.method());
      if (url.origin !== FRONT || (write && /\/(runs|assist\/drafts|generation-tasks|generation-quote|image-tasks)(\/|$)/.test(url.pathname))) {
        forbidden.push(`${req.method()} ${url.origin}${url.pathname}`);
        return route.abort('blockedbyclient');
      }
      if (url.pathname.startsWith('/api/')) requests.push(`${req.method()} ${url.pathname}`);
      return route.continue(); // Real QA Vite proxy, no business response stubs.
    });
    await context.routeWebSocket(/.*/, socket => {
      if (new URL(socket.url()).host === '127.0.0.1:5184') socket.connectToServer();
      else { forbidden.push(socket.url()); socket.close(); }
    });
    const created = await api.post('/api/projects', { data: {
      title: 'DAG QA FIXTURE 临时项目', concept: '离线受控画布验收，只编辑定义，不生成任何图片视频。',
    } });
    expect(created.status()).toBe(201);
    let original = await created.json(); const pid: string = original.id;
    if (info.title.startsWith('E30:')) {
      // Real owned inputs for the dense graph; baseline is captured AFTER fixture setup.
      expect((await api.put(`/api/projects/${pid}/script`, { data: { script: 'FIXTURE 非AI：蓝色立方体在白色房间，固定四秒镜头。' } })).status()).toBe(200);
      expect((await api.post(`/api/projects/${pid}/script/approve`)).status()).toBe(200);
      for (const filename of ['A-front.png', 'A-side.png', 'A-back.png']) {
        const upload = await api.post(`/api/projects/${pid}/assets`, { multipart: { file: {
          name: filename, mimeType: 'image/png', buffer: await readFile(new URL(`../../docs/canvas-plan-20261121/evidence/qa-fixtures/${filename}`, import.meta.url)),
        } } });
        expect(upload.status()).toBe(201);
      }
      original = await (await api.get(`/api/projects/${pid}`)).json();
    }
    await context.addInitScript(({ pid, origin }) => {
      // A second page first executes init scripts on opaque about:blank. Only
      // initialize the actual QA document; do not suppress product pageerrors.
      if (location.origin === origin) localStorage.setItem('frameforge:session', JSON.stringify({ view: 'studio', tab: 'canvas', projectId: pid }));
    }, { pid, origin: FRONT });
    try { await use(pid); }
    finally {
      await info.attach('dag-isolation', { body: JSON.stringify({ frontend: FRONT, backend: BACK, temporary: true, pid, requests, forbidden, errors }, null, 2), contentType: 'application/json' });
      expect(forbidden).toEqual([]);
      expect(errors).toEqual([]);
      expect(await (await api.get(`/api/projects/${pid}`)).json()).toEqual(original);
      expect((await (await api.get(`/api/projects/${pid}/generation-tasks`)).json()).tasks).toEqual([]);
      expect((await (await api.get(`/api/projects/${pid}/runs`)).json()).runs).toEqual([]);
    }
  },
});

async function read(api: APIRequestContext, pid: string) {
  const response = await api.get(path(pid)); expect(response.status()).toBe(200); return response.json();
}
async function seed(api: APIRequestContext, pid: string, graph: GraphDraft) {
  const before = await read(api, pid);
  const result = await api.put(path(pid) + '/definition', { data: { schema_version: 1, ...graph, expected_revision: before.definition_revision } });
  expect(result.status(), await result.text()).toBe(200);
  const saved = await result.json();
  const layout = await api.patch(path(pid) + '/layout', { data: { expected_revision: saved.layout_revision,
    positions: Object.fromEntries(graph.nodes.map(n => [n.id, n.position])), viewport: { x: 10, y: 10, zoom: 0.7 } } });
  expect(layout.status()).toBe(200); return layout.json();
}
async function open(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: '自定义工作流', exact: true }).click();
  const dag = page.getByTestId('dag-workspace');
  await expect(dag.getByRole('button', { name: '保存画布', exact: true })).toBeEnabled();
  await expect(dag.locator(':scope > .dag-toolbar')).toContainText('已同步');
  return dag;
}
async function select(dag: Locator, id: string) {
  await dag.locator('.dag-node-list').getByRole('button').filter({ hasText: id.slice(0, 6) }).click();
  await expect(dag.getByTestId('dag-inspector').locator('small').first()).toHaveText(id);
}
async function save(page: Page, dag: Locator, pid: string, kind: 'definition' | 'layout' = 'definition', status = 200) {
  const response = page.waitForResponse(r => new URL(r.url()).pathname === path(pid) + '/' + kind && r.request().method() === (kind === 'layout' ? 'PATCH' : 'PUT'));
  await dag.getByRole('button', { name: '保存画布', exact: true }).click();
  expect((await response).status()).toBe(status);
  if (status === 200) await expect(dag.locator(':scope > .dag-toolbar')).toContainText('已同步');
}
async function exported(page: Page, dag: Locator): Promise<GraphDraft & { schema_version: number }> {
  const download = page.waitForEvent('download');
  await dag.getByRole('button', { name: '导出 JSON', exact: true }).click();
  const file = await download; expect(file.suggestedFilename()).toBe('frameforge-workflow.json');
  expect(await file.failure()).toBeNull();
  return JSON.parse(await readFile((await file.path())!, 'utf8'));
}
async function importGraph(dag: Locator, value: unknown) {
  await dag.getByLabel('导入工作流 JSON', { exact: true }).setInputFiles({ name: 'FIXTURE-workflow.json', mimeType: 'application/json', buffer: Buffer.from(typeof value === 'string' ? value : JSON.stringify(value)) });
}
async function connect(dag: Locator, e: GraphEdge) {
  const editor = dag.locator('.dag-connect-editor');
  if (!(await editor.evaluate(el => (el as HTMLDetailsElement).open))) await editor.locator('summary').click();
  await editor.getByLabel('连接来源节点', { exact: true }).selectOption(e.source);
  await editor.getByLabel('连接输出端口', { exact: true }).selectOption(e.source_port);
  await editor.getByLabel('连接目标节点', { exact: true }).selectOption(e.target);
  await editor.getByLabel('连接输入端口', { exact: true }).selectOption(e.target_port);
  await editor.getByRole('button', { name: '建立连接', exact: true }).click();
}
async function drag(page: Page, dag: Locator, id: string, dx = 55, dy = 25) {
  const title = dag.locator(`.react-flow__node[data-id="${id}"] .dag-node > strong`);
  await title.scrollIntoViewIfNeeded();
  const b = (await title.boundingBox())!;
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
  await page.mouse.down(); await page.mouse.move(b.x + b.width / 2 + dx, b.y + b.height / 2 + dy, { steps: 8 }); await page.mouse.up();
}

test('E22: palette copy undo redo persist definitions without runtime identity', async ({ page, api, pid }, info) => {
  const dag = await open(page);
  await dag.getByLabel('搜索节点', { exact: true }).fill('备注');
  await expect(dag.locator('.dag-palette').getByRole('button')).toHaveCount(1);
  await dag.locator('.dag-palette').getByRole('button').click();
  await dag.getByLabel('备注内容', { exact: true }).fill('FIXTURE 独立备注');
  const originalId = await dag.getByTestId('dag-inspector').locator('small').first().innerText();
  await dag.getByRole('button', { name: '复制节点', exact: true }).click();
  const copyId = await dag.getByTestId('dag-inspector').locator('small').first().innerText();
  expect(copyId).not.toBe(originalId);
  await expect(dag.locator('.react-flow__node')).toHaveCount(2);
  await dag.getByRole('button', { name: '撤销', exact: true }).click();
  await expect(dag.locator('.react-flow__node')).toHaveCount(1);
  await dag.getByRole('button', { name: '重做', exact: true }).click();
  await expect(dag.locator('.react-flow__node')).toHaveCount(2);
  const draft = await exported(page, dag);
  for (const n of draft.nodes) {
    expect(Object.keys(n).sort()).toEqual(['config', 'id', 'position', 'type', 'type_version']);
    expect(n.config).toEqual({ text: 'FIXTURE 独立备注' });
  }
  await save(page, dag, pid);
  expect((await read(api, pid)).nodes).toEqual(draft.nodes);
  await open(page); expect((await exported(page, dag)).nodes).toEqual(draft.nodes);
  await page.screenshot({ path: info.outputPath('qa-dag-copy.png'), fullPage: true });
});

test('E22: deleting dependency confirms exact edges and undo redo never deletes project content', async ({ page, api, pid }) => {
  const graph = pair(); graph.edges = [edge('link-ab', 'brief-a', 'brief', 'script-b', 'brief')];
  await seed(api, pid, graph); const dag = await open(page); await select(dag, 'brief-a');
  await dag.getByRole('button', { name: '删除节点', exact: true }).click();
  const dialog = dag.getByRole('dialog', { name: '删除节点确认' });
  await expect(dialog).toContainText('1 条连接');
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  expect((await exported(page, dag)).edges).toEqual(graph.edges);
  await dag.getByRole('button', { name: '删除节点', exact: true }).click();
  await dialog.getByRole('button', { name: '确认删除节点及连接', exact: true }).click();
  expect((await exported(page, dag)).edges).toEqual([]);
  await dag.getByRole('button', { name: '撤销', exact: true }).click();
  expect((await exported(page, dag)).edges).toEqual(graph.edges);
  await dag.getByRole('button', { name: '重做', exact: true }).click();
  await save(page, dag, pid);
  expect((await read(api, pid)).nodes.map((n: GraphNode) => n.id)).toEqual(['script-b']);
});

test('E23/E25: real handle connection and node drag save distinct revisions and survive refresh', async ({ page, api, pid }) => {
  await seed(api, pid, pair()); const dag = await open(page);
  const source = dag.locator('.react-flow__node[data-id="brief-a"] .react-flow__handle.source[data-handleid="brief"]');
  const target = dag.locator('.react-flow__node[data-id="script-b"] .react-flow__handle.target[data-handleid="brief"]');
  // boundingBox() alone can observe ReactFlow's first, visibility:hidden
  // measurement pass. Wait for real interactive handles before mouse input.
  await dag.locator('.dag-flow').evaluate(el => el.scrollIntoView({ block: 'center' }));
  await expect(source).toBeVisible(); await expect(target).toBeVisible();
  for (const handle of [source, target]) await expect.poll(() => handle.evaluate(el => {
    const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return hit === el || el.contains(hit);
  })).toBe(true);
  const a = (await source.boundingBox())!, b = (await target.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2); await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 15 }); await page.mouse.up();
  await expect(dag.locator('.react-flow__edge')).toHaveCount(1);
  await save(page, dag, pid); const before = await read(api, pid);
  await drag(page, dag, 'brief-a');
  const draft = await exported(page, dag);
  expect(draft.nodes[0].position).not.toEqual(before.nodes[0].position);
  await save(page, dag, pid, 'layout'); const after = await read(api, pid);
  expect(after.definition_revision).toBe(before.definition_revision);
  expect(after.layout_revision).toBe(before.layout_revision + 1);
  expect(after.nodes).toEqual(draft.nodes); expect(after.edges).toEqual(before.edges);
  await open(page); expect((await exported(page, dag)).nodes).toEqual(after.nodes);
});

test('E23: type mismatch self and duplicate connections reject locally and remain unchanged on server', async ({ page, api, pid }) => {
  const graph = pair(); graph.nodes.push(node('story-c', 'storyboard', 40, 260));
  const before = await seed(api, pid, graph); const dag = await open(page);
  await connect(dag, edge('bad', 'brief-a', 'brief', 'story-c', 'script'));
  await expect(dag.getByRole('alert')).toContainText('端口类型不匹配');
  expect((await exported(page, dag)).edges).toEqual([]);
  await connect(dag, edge('self', 'script-b', 'script', 'script-b', 'brief'));
  await expect(dag.getByRole('alert')).toContainText('自身');
  const good = edge('good', 'brief-a', 'brief', 'script-b', 'brief'); await connect(dag, good);
  expect((await exported(page, dag)).edges).toHaveLength(1);
  await connect(dag, good); await expect(dag.getByRole('alert')).toContainText('重复');
  expect((await exported(page, dag)).edges).toHaveLength(1);
  expect(await read(api, pid)).toEqual(before);
});

// Registry currently has no type-compatible return path. Exercise the real backend
// cycle detector via imported cyclic data; do not invent pass-through node types.
test('E23/E24: cyclic import rejected atomically with explicit cycle evidence', async ({ page, api, pid }, info) => {
  const before = await seed(api, pid, pair()); const dag = await open(page), draft = await exported(page, dag);
  const cyclic = { schema_version: 1, ...pair(), edges: [edge('ab', 'brief-a', 'brief', 'script-b', 'brief'), edge('ba', 'script-b', 'script', 'brief-a', 'brief')] };
  const response = page.waitForResponse(r => r.url().endsWith('/custom/validate') && r.request().method() === 'POST');
  await importGraph(dag, cyclic); const check = await (await response).json();
  expect(check.structural_valid).toBe(false); expect(check.errors.map((e: any) => e.code)).toContain('CYCLE_DETECTED');
  await expect(dag.getByRole('alert')).toContainText('循环');
  expect(await exported(page, dag)).toEqual(draft); expect(await read(api, pid)).toEqual(before);
  await info.attach('cycle-validation', { body: JSON.stringify(check), contentType: 'application/json' });
});

for (const invalid of ['syntax', 'schema', 'unknown-type', 'unknown-port', 'runtime-fields', 'duplicate-node'] as const) {
  test(`E24/E29: ${invalid} import preserves dirty local draft and committed graph`, async ({ page, api, pid }) => {
    const before = await seed(api, pid, { nodes: [node('memo-a', 'comment', 40, 40, { text: '已保存' })], edges: [] });
    const dag = await open(page); await select(dag, 'memo-a'); await dag.getByLabel('备注内容').fill('必须保留的本地草稿');
    const draft = await exported(page, dag);
    const value: any = { schema_version: 1, ...pair() };
    if (invalid === 'schema') value.schema_version = 999;
    if (invalid === 'unknown-type') value.nodes[1].type = 'arbitrary_python';
    if (invalid === 'unknown-port') value.edges = [edge('bad', 'brief-a', 'does_not_exist', 'script-b', 'brief')];
    if (invalid === 'runtime-fields') value.nodes[0].job_id = 'must-not-import-job';
    if (invalid === 'duplicate-node') value.nodes[1].id = value.nodes[0].id;
    await importGraph(dag, invalid === 'syntax' ? '{invalid' : value);
    await expect(dag.getByRole('alert')).toBeVisible();
    expect(await exported(page, dag)).toEqual(draft); expect(await read(api, pid)).toEqual(before);
    await expect(dag.getByLabel('备注内容')).toHaveValue('必须保留的本地草稿');
  });
}

test('E29: foreign project image is rejected without leaking or partially importing nodes', async ({ page, api, pid }) => {
  const other = await api.post('/api/projects', { data: { title: 'DAG foreign FIXTURE', concept: '跨项目隔离几何素材，只供离线拒绝测试' } });
  expect(other.status()).toBe(201); const foreign = await other.json();
  const upload = await api.post(`/api/projects/${foreign.id}/assets`, { multipart: { file: { name: 'FIXTURE.png', mimeType: 'image/png', buffer: await readFile(new URL('../../docs/canvas-plan-20261121/evidence/qa-fixtures/A-front.png', import.meta.url)) } } });
  expect(upload.status()).toBe(201); const asset = (await upload.json()).assets[0];
  const before = await seed(api, pid, pair()); const dag = await open(page), draft = await exported(page, dag);
  const response = page.waitForResponse(r => r.url().endsWith('/custom/validate'));
  await importGraph(dag, { schema_version: 1, nodes: [...pair().nodes, node('foreign-image', 'image_asset', 40, 250, { asset_id: asset.id })], edges: [] });
  expect((await (await response).json()).errors.map((e: any) => e.code)).toContain('INVALID_REFERENCE');
  await expect(dag.getByRole('alert')).toBeVisible();
  expect(await exported(page, dag)).toEqual(draft); expect(await read(api, pid)).toEqual(before);
});

test('E24: valid import is draft-only until explicit save and export round-trips', async ({ page, api, pid }) => {
  const before = await seed(api, pid, pair()), dag = await open(page);
  const imported = { schema_version: 1, nodes: [node('memo-z', 'comment', 120, 90, { text: 'FIXTURE JSON 往返' })], edges: [] };
  await importGraph(dag, imported); await expect(dag.locator('.dag-node-list button')).toHaveCount(1);
  expect(await exported(page, dag)).toEqual(imported); expect(await read(api, pid)).toEqual(before);
  await save(page, dag, pid); expect((await read(api, pid)).nodes).toEqual(imported.nodes);
  await open(page); expect(await exported(page, dag)).toEqual(imported);
});

test('E25: two windows definition CAS keeps losing draft and winning server revision', async ({ page, context, api, pid }, info) => {
  await seed(api, pid, { nodes: [node('memo-a', 'comment', 40, 40, { text: '共同基线' })], edges: [] });
  const dagA = await open(page), other = await context.newPage(), dagB = await open(other);
  await select(dagA, 'memo-a'); await select(dagB, 'memo-a');
  await dagA.getByLabel('备注内容').fill('窗口A提交'); await dagB.getByLabel('备注内容').fill('窗口B未提交草稿');
  await save(page, dagA, pid); const winning = await read(api, pid);
  await save(other, dagB, pid, 'definition', 409);
  await expect(dagB.getByRole('alert')).toContainText('其他窗口');
  await expect(dagB.getByLabel('备注内容')).toHaveValue('窗口B未提交草稿');
  expect(await read(api, pid)).toEqual(winning);
  await other.screenshot({ path: info.outputPath('qa-dag-cas-conflict.png'), fullPage: true }); await other.close();
});

test('E25: stale layout conflicts and definition-only save preserves concurrent server positions', async ({ page, context, api, pid }) => {
  await seed(api, pid, { nodes: [node('memo-a', 'comment', 40, 40, { text: '共同基线' })], edges: [] });
  const dagA = await open(page), other = await context.newPage(), dagB = await open(other);
  await drag(page, dagA, 'memo-a'); await save(page, dagA, pid, 'layout'); const moved = await read(api, pid);
  await select(dagB, 'memo-a'); await dagB.getByLabel('备注内容').fill('B只改正文');
  await save(other, dagB, pid); const saved = await read(api, pid);
  expect(saved.nodes[0].position).toEqual(moved.nodes[0].position);
  expect(saved.layout_revision).toBe(moved.layout_revision);
  expect((await exported(other, dagB)).nodes[0].position).toEqual(moved.nodes[0].position);
  // Reopen both at the current revision, then create two genuine layout drafts.
  await open(page); await open(other);
  await drag(page, dagA, 'memo-a'); await drag(other, dagB, 'memo-a', 25, 40);
  const losing = await exported(other, dagB);
  await save(page, dagA, pid, 'layout'); const winning = await read(api, pid);
  await save(other, dagB, pid, 'layout', 409);
  await expect(dagB.getByRole('alert')).toContainText('其他窗口');
  expect(await exported(other, dagB)).toEqual(losing); expect(await read(api, pid)).toEqual(winning);
  await other.close();
});

test('C12 preflight explains missing data and selected dependency closure without starting execution', async ({ page, api, pid }) => {
  const graph = pair(); graph.edges = [edge('ab', 'brief-a', 'brief', 'script-b', 'brief')];
  const before = await seed(api, pid, graph); const dag = await open(page); await select(dag, 'script-b');
  const response = page.waitForResponse(r => r.url().endsWith('/custom/validate'));
  await dag.getByRole('button', { name: '预检选中节点', exact: true }).click();
  const report = await (await response).json();
  expect(report.structural_valid).toBe(true); expect(report.valid).toBe(false);
  expect(report.target_closure).toEqual(['brief-a', 'script-b']);
  expect(report.errors.map((e: any) => e.code)).toContain('MISSING_CONTENT');
  await expect(dag.getByRole('region', { name: '工作流预检' })).toContainText('2 个节点');
  expect(await read(api, pid)).toEqual(before);
});

for (const [width, theme] of [[390, 'light'], [390, 'bright'], [1440, 'dark']] as const) {
  test(`E20/E22: ${width}px ${theme} keyboard connection form and dirty navigation guard`, async ({ page, api, pid }, info) => {
    await seed(api, pid, pair()); await page.setViewportSize({ width, height: 900 }); const dag = await open(page);
    await page.getByRole('combobox', { name: '界面主题' }).selectOption(theme);
    await expect(page.locator('html')).toHaveAttribute('data-ui-theme', theme);
    await connect(dag, edge('ab', 'brief-a', 'brief', 'script-b', 'brief'));
    expect((await exported(page, dag)).edges).toHaveLength(1);
    const input = dag.getByLabel('连接输入端口'); await input.focus(); await page.keyboard.press('Tab');
    const button = dag.locator('.dag-connect-editor').getByRole('button', { name: '建立连接', exact: true });
    await expect(button).toBeFocused();
    expect(await button.evaluate(el => { const s = getComputedStyle(el); return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2; })).toBe(true);
    await page.keyboard.press('Enter'); await expect(dag.getByRole('alert')).toContainText('重复');
    await page.getByRole('button', { name: '固定制作流程', exact: true }).click();
    await expect(dag).toBeVisible(); await expect(page.locator('.error-bar')).toContainText('未保存');
    const dimensions = await page.evaluate(() => ({ viewport: innerWidth, doc: document.documentElement.scrollWidth, body: document.body.scrollWidth }));
    expect(dimensions.doc).toBeLessThanOrEqual(width); expect(dimensions.body).toBeLessThanOrEqual(width);
    await info.attach('dag-dimensions', { body: JSON.stringify({ theme, ...dimensions }), contentType: 'application/json' });
    await page.screenshot({ path: info.outputPath(`qa-dag-${width}-${theme}.png`), fullPage: true });
    await save(page, dag, pid); await page.getByRole('button', { name: '固定制作流程', exact: true }).click();
    await expect(page.getByTestId('canvas-workspace')).toBeVisible();
  });
}

test('E30: 100 nodes 150 valid edges selection drag and save p95 with persisted positions and 101st rejection', async ({ page, api, pid }, info) => {
  test.setTimeout(120000);
  const fixture = await (await api.get(`/api/projects/${pid}`)).json();
  expect(fixture.shots.length).toBeGreaterThan(0); expect(fixture.assets).toHaveLength(3);
  const nodes: GraphNode[] = [node('n000-shot', 'shot', 40, 40, { shot_id: fixture.shots[0].id })];
  for (let i = 0; i < 3; i++) nodes.push(node(`n00${i + 1}-image`, 'image_asset', 40, 250 + i * 210, { asset_id: fixture.assets[i].id }));
  const edges: GraphEdge[] = [];
  for (let i = 0; i < 48; i++) {
    const video = `n${String(4 + i).padStart(3, '0')}-video`, output = `n${String(52 + i).padStart(3, '0')}-output`;
    nodes.push(node(video, 'video', 360 + (i % 6) * 550, 40 + Math.floor(i / 6) * 210));
    nodes.push(node(output, 'output', 620 + (i % 6) * 550, 40 + Math.floor(i / 6) * 210));
    edges.push(edge(`shot-${i}`, 'n000-shot', 'shot', video, 'shot'), edge(`output-${i}`, video, 'video', output, 'video'));
    edges.push(edge(`image-${i}-0`, `n00${i % 3 + 1}-image`, 'image', video, 'images'));
    if (i < 6) edges.push({ ...edge(`image-${i}-1`, `n00${(i + 1) % 3 + 1}-image`, 'image', video, 'images'), order: 1 });
  }
  const graph: GraphDraft = { nodes, edges };
  expect(nodes).toHaveLength(100); expect(edges).toHaveLength(150);
  const validationResponse = await api.post(path(pid) + '/validate', { data: { schema_version: 1, ...graph } });
  expect(validationResponse.status()).toBe(200); const validation = await validationResponse.json();
  expect(validation.valid).toBe(true); expect(validation.structural_valid).toBe(true); expect(validation.errors).toEqual([]);
  await seed(api, pid, graph); const dag = await open(page);
  await expect(dag.locator('.react-flow__node')).toHaveCount(100); await expect(dag.locator('.react-flow__edge')).toHaveCount(150);
  const samples: Record<string, number[]> = { select: [], drag: [], save: [] };
  for (let i = 0; i < 20; i++) {
    let start = performance.now(); await select(dag, graph.nodes[(i * 7) % 100].id); samples.select.push(performance.now() - start);
    // Dense fitView can clip the root at the left edge, and list navigation can
    // put its screen point under the sticky header. Hit-test a central node;
    // never inject node coordinates or change product behavior to fake a drag.
    await dag.locator('.dag-flow').evaluate(el => el.scrollIntoView({ block: 'center' }));
    const draggedId = 'n018-video', title = dag.locator(`.react-flow__node[data-id="${draggedId}"] .dag-node > strong`);
    await expect.poll(() => title.evaluate(el => { const b = el.getBoundingClientRect(); return document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)?.closest('.react-flow__node')?.getAttribute('data-id'); })).toBe(draggedId);
    const beforeTransform = await dag.locator(`.react-flow__node[data-id="${draggedId}"]`).getAttribute('style');
    start = performance.now(); await drag(page, dag, draggedId, i % 2 ? -12 : 12, 0);
    await expect(dag.locator(`.react-flow__node[data-id="${draggedId}"]`)).not.toHaveAttribute('style', beforeTransform!);
    await expect(dag.locator(':scope > .dag-toolbar')).toContainText('未保存'); samples.drag.push(performance.now() - start);
    start = performance.now(); await save(page, dag, pid, 'layout'); samples.save.push(performance.now() - start);
  }
  const p95 = Object.fromEntries(Object.entries(samples).map(([key, values]) => [key, [...values].sort((a, b) => a - b)[Math.ceil(values.length * .95) - 1]]));
  await info.attach('dag-performance', { body: JSON.stringify({ environment: `${platform()} ${release()}`, browser: 'Chrome headless', viewport: '1440x1000', node_count: nodes.length, edge_count: edges.length, validation, sample_count: 20, samples_ms: samples, p95_ms: p95, limits_ms: { select: 200, drag: 2000, save: 1000 }, execution_requested: false }, null, 2), contentType: 'application/json' });
  expect(p95.select).toBeLessThanOrEqual(200); expect(p95.drag).toBeLessThan(2000); expect(p95.save).toBeLessThanOrEqual(1000);
  const current = await exported(page, dag), persisted = await read(api, pid);
  expect(persisted.nodes).toEqual(current.nodes); expect(persisted.nodes).toHaveLength(100);
  expect(persisted.edges).toEqual(current.edges); expect(persisted.edges).toHaveLength(150);
  await dag.getByLabel('搜索节点').fill('备注'); await dag.locator('.dag-palette').getByRole('button').click();
  await expect(dag.getByRole('alert')).toContainText('100'); await expect(dag.locator('.react-flow__node')).toHaveCount(100);
  await open(page); const reloaded = await exported(page, dag);
  expect(reloaded.nodes).toEqual(persisted.nodes); expect(reloaded.edges).toEqual(persisted.edges);
});
