import { test, expect } from '@playwright/test';

test.beforeEach(async ({ context }) => {
  await context.route('**/*', route => new URL(route.request().url()).origin === 'http://127.0.0.1:5198' ? route.continue() : route.abort());
});

test('real timeline: drag order, trim, music, save versions, export and download', async ({ page, request }, info) => {
  const fixture = await (await request.get('/api/exports-qa')).json();
  expect(fixture).toMatchObject({ temporary_data: true, external_network: false, orders: 0, export_router_registrations: 1, export_worker_started: true });
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  const pid = fixture.project_id;
  await page.goto(`/src/features/exports/qa.html?project=${pid}`);
  await expect(page.locator('html')).toHaveAttribute('data-ui-theme', 'light');
  await page.getByRole('button', { name: '添加 red.mp4', exact: true }).click();
  await page.getByRole('button', { name: '添加 blue.mp4', exact: true }).click();
  const clips = page.getByRole('list', { name: '剪辑时间线' }).locator('li');
  await clips.nth(1).dragTo(clips.nth(0));
  await expect(clips.nth(0)).toContainText('blue.mp4');
  await page.getByLabel('片段1入点').fill('0.2'); await page.getByLabel('片段1出点').fill('0.7');
  await page.getByLabel('片段2入点').fill('0.1'); await page.getByLabel('片段2出点').fill('0.6');
  const sources = await (await request.get(`/api/projects/${pid}/exports/sources`)).json();
  const music = sources.sources.find((s: { kind: string }) => s.kind === 'audio');
  await page.getByLabel('项目配乐').selectOption(music.asset_id); await page.getByLabel('配乐音量').fill('0.2');
  await page.getByRole('button', { name: '保存时间线', exact: true }).click();
  await expect(page.getByLabel('时间线版本')).toHaveValue('1');
  await page.getByLabel('片段1出点').fill('0.8');
  await expect(page.getByRole('button', { name: '导出 MP4', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: '保存时间线', exact: true }).click();
  await expect(page.getByLabel('时间线版本')).toHaveValue('2');
  await page.getByLabel('时间线版本').selectOption('1');
  await expect(page.getByLabel('片段1出点')).toHaveValue('0.7');
  await page.getByRole('button', { name: '导出 MP4', exact: true }).click();
  const job = page.getByTestId('export-job').first();
  await expect(job).toContainText('导出成功', { timeout: 30000 });
  const downloadPromise = page.waitForEvent('download'); await job.getByText('下载 MP4').click();
  const download = await downloadPromise; expect(download.suggestedFilename()).toBe('export-v1.mp4');
  expect(await download.failure()).toBeNull();
  await download.saveAs(info.outputPath('timeline-v1.mp4'));
  await page.reload(); await expect(page.getByLabel('时间线版本')).toHaveValue('2');
  await expect(page.getByTestId('export-job').first()).toContainText('导出成功');
  expect((await (await request.get('/api/exports-qa')).json()).orders).toBe(0);
  expect(errors).toEqual([]);
  const themeEvidence = [];
  for (const theme of ['light', 'bright', 'dark', 'light']) {
    await page.evaluate(value => {
      localStorage.setItem('frameforge:theme:workspace', value);
      window.dispatchEvent(new StorageEvent('storage', { key: 'frameforge:theme:workspace' }));
    }, theme);
    await expect(page.locator('html')).toHaveAttribute('data-ui-theme', theme);
    const colors = await page.getByTestId('export-workspace').evaluate(workspace => {
      const token = (name: string) => {
        const probe = document.createElement('span'); probe.style.color = `var(${name})`;
        workspace.append(probe); const color = getComputedStyle(probe).color; probe.remove(); return color;
      };
      const style = (selector: string) => getComputedStyle(workspace.querySelector(selector)!);
      return {
        background: getComputedStyle(workspace).backgroundColor, text: getComputedStyle(workspace).color,
        card: style('.export-timeline li').backgroundColor, field: style('input').backgroundColor,
        fieldText: style('input').color, hint: style('.export-hint').color,
        surface: token('--surface'), surface2: token('--surface2'), expectedText: token('--text'), muted: token('--muted'),
      };
    });
    expect(colors.background).toBe(colors.surface); expect(colors.card).toBe(colors.surface2);
    expect(colors.text).toBe(colors.expectedText); expect(colors.fieldText).toBe(colors.expectedText);
    expect(colors.field).toBe(colors.surface); expect(colors.hint).toBe(colors.muted);
    expect(colors.background).not.toBe(colors.text);
    themeEvidence.push({ theme, ...colors });
    await page.screenshot({ path: info.outputPath(`workspace-${theme}.png`), fullPage: true });
  }
  await info.attach('export-theme-colors', { body: JSON.stringify(themeEvidence), contentType: 'application/json' });
  await page.screenshot({ path: info.outputPath('workspace.png'), fullPage: true });
});

test('real failure is visible, restore source then explicitly retry; CAS preserves edits', async ({ page, request }) => {
  const { project_id: pid } = await (await request.get('/api/exports-qa')).json();
  const base = `/api/projects/${pid}/exports`;
  const before = await (await request.get(base + '/versions')).json();
  const sources = await (await request.get(base + '/sources')).json();
  const source = sources.sources.find((s: { kind: string }) => s.kind === 'video');
  const initial = await request.post(base + '/versions', { data: { expected_version: before.head_version, clips: [{ asset_id: source.asset_id, in_sec: 0, out_sec: 0.6 }] } });
  expect(initial.status()).toBe(201);
  const current = (await initial.json()).version;
  await page.goto(`/src/features/exports/qa.html?project=${pid}`);
  await expect(page.getByLabel('时间线版本')).toHaveValue(String(current));
  const versions = await (await request.get(base + '/versions')).json();
  const doc = versions.versions[0];
  const { version: _, created_at: __, source_mode: _source, current_adoption_status: _status, ...body } = doc;
  expect((await request.post(base + '/versions', { data: { ...body, expected_version: current } })).status()).toBe(201);
  await page.getByLabel('片段1出点').fill('0.9');
  await page.getByRole('button', { name: '保存时间线', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('版本冲突');
  await expect(page.getByLabel('片段1出点')).toHaveValue('0.9');
  await page.getByRole('button', { name: '刷新素材与状态', exact: true }).click();
  await page.getByRole('button', { name: '保存时间线', exact: true }).click();
  await expect(page.getByLabel('时间线版本')).toHaveValue(String(current + 2));
  const aid = doc.clips[0].asset_id;
  await request.post(`/api/exports-qa/media/${aid}?hidden=true`);
  try {
    await page.getByRole('button', { name: '导出 MP4', exact: true }).click();
    await expect(page.getByTestId('export-job').first()).toContainText('导出失败', { timeout: 20000 });
    await expect(page.getByTestId('export-job').first().getByText('下载 MP4')).toHaveCount(0);
  } finally { await request.post(`/api/exports-qa/media/${aid}?hidden=false`); }
  await page.getByRole('button', { name: '重试导出', exact: true }).click();
  await expect(page.getByTestId('export-job').first()).toContainText('导出成功', { timeout: 30000 });
  await expect(page.getByTestId('export-job').first()).toContainText('第 2/3 次');
  expect((await (await request.get('/api/exports-qa')).json()).orders).toBe(0);
});

test('lost export response reuses persisted request id after reload', async ({ page, request }) => {
  const { project_id: pid } = await (await request.get('/api/exports-qa')).json();
  const base = `/api/projects/${pid}/exports`;
  const before = await (await request.get(base + '/versions')).json();
  const sources = await (await request.get(base + '/sources')).json();
  const source = sources.sources.find((s: { kind: string }) => s.kind === 'video');
  const created = await request.post(base + '/versions', { data: { expected_version: before.head_version, clips: [{ asset_id: source.asset_id, in_sec: 0, out_sec: 0.5 }] } });
  expect(created.status()).toBe(201);
  const version = (await created.json()).version;
  const initialJobs = (await (await request.get(base + '/jobs')).json()).jobs.length;
  await page.goto(`/src/features/exports/qa.html?project=${pid}`);
  await expect(page.getByLabel('时间线版本')).toHaveValue(String(version));
  await page.route(`**${base}/jobs`, async route => {
    if (route.request().method() === 'POST') { await route.fetch(); await route.abort('failed'); }
    else await route.continue();
  });
  await page.getByRole('button', { name: '导出 MP4', exact: true }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await page.unroute(`**${base}/jobs`);
  await page.reload();
  await expect(page.getByLabel('时间线版本')).toHaveValue(String(version));
  await page.getByRole('button', { name: '导出 MP4', exact: true }).click();
  await expect(page.getByTestId('export-job').first()).toContainText('导出成功', { timeout: 30000 });
  expect((await (await request.get(base + '/jobs')).json()).jobs.length).toBe(initialJobs + 1);
  expect((await (await request.get('/api/exports-qa')).json()).orders).toBe(0);
});

test('dirty timeline blocks store navigation until explicitly discarded', async ({ page, request }) => {
  const { project_id: pid } = await (await request.get('/api/exports-qa')).json();
  await page.goto(`/src/features/exports/qa.html?project=${pid}`);
  await page.getByRole('button', { name: '添加 red.mp4', exact: true }).click();
  const guarded = await page.evaluate(async () => {
    const modulePath = '/src/state/store.ts';
    const { useStudioStore } = await import(modulePath);
    useStudioStore.setState({ tab: 'export' });
    useStudioStore.getState().setTab('canvas');
    return { tab: useStudioStore.getState().tab, guard: useStudioStore.getState().navigationGuard };
  });
  expect(guarded.tab).toBe('export'); expect(guarded.guard).toContain('未保存');
  await page.getByRole('button', { name: '放弃修改', exact: true }).click();
  const cleared = await page.evaluate(async () => {
    const modulePath = '/src/state/store.ts'; const { useStudioStore } = await import(modulePath);
    useStudioStore.getState().setTab('canvas'); return useStudioStore.getState().tab;
  });
  expect(cleared).toBe('canvas');
  await expect(page.getByText('手动选择素材（非镜头采用）', { exact: false }).first()).toBeVisible();
});
