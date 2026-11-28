import { test as base, expect, type Page, type Locator } from '@playwright/test';

type Theme = 'dark' | 'light' | 'bright';
type ApiCall = { path: string; method: string };
type Isolation = { calls: ApiCall[]; external: string[]; unexpected: string[]; pageErrors: string[] };
const origin = 'http://127.0.0.1:5183';
const idea = '主题验收专用：晨雾湖泊与金色阳光，镜头缓慢前推。';
const project = {
  id: 'theme-qa-p1', title: '主题隔离验收项目', concept: idea, genre: '短片', visual_style: '电影',
  aspect_ratio: '16:9', status: 'storyboard_review', script: idea, revision: 4,
  created_at: '2026-11-20', updated_at: '2026-11-20', shot_count: 1,
  generation_settings: { duration_sec: 4, resolution: '720P' },
  shots: [{ id: 'theme-shot-1', project_id: 'theme-qa-p1', title: '晨雾湖泊', description: idea,
    prompt: idea, camera: '缓慢前推', duration_sec: 4, sort_order: 1, status: 'approved', created_at: '2026-11-20' }],
  assets: [], events: [],
};

const test = base.extend<{ isolation: Isolation }>({
  isolation: [async ({ context, page }, use, testInfo) => {
    const state: Isolation = { calls: [], external: [], unexpected: [], pageErrors: [] };
    page.on('pageerror', error => state.pageErrors.push(error.message));
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin !== origin) {
        state.external.push(`${request.method()} ${url.origin}${url.pathname}`);
        return route.abort('blockedbyclient');
      }
      if (!url.pathname.startsWith('/api/')) {
        if (request.method() !== 'GET' && request.method() !== 'HEAD') {
          state.unexpected.push(`${request.method()} ${url.pathname}`);
          return route.abort('blockedbyclient');
        }
        if (url.pathname.startsWith('/v1/') || url.pathname.startsWith('/media/')) {
          state.unexpected.push(url.pathname);
          return route.abort('blockedbyclient');
        }
        return route.continue();
      }
      state.calls.push({ path: url.pathname, method: request.method() });
      // Theme/navigation/editing must never submit generation or save user data.
      if (request.method() !== 'GET') {
        state.unexpected.push(`${request.method()} ${url.pathname}`);
        return route.fulfill({ status: 409, json: { detail: 'Theme QA forbids all API mutations' } });
      }
      let data: unknown;
      if (url.pathname === '/api/projects') data = [project];
      else if (url.pathname === `/api/projects/${project.id}`) data = project;
      else if (url.pathname === '/api/providers/capabilities') data = { providers: [
        { name: 'mock-dry-run', enabled: true, external: false, output_kinds: ['video'], description: '本地 Mock 预演' },
      ] };
      else if (url.pathname === '/api/assist/models') data = {
        models: [{ id: 'local-mock', name: '离线 Mock', enabled: true, external: false,
          purposes: ['idea', 'prompt', 'script', 'character', 'scene', 'storyboard'], billing: '免费规则示例' }],
        default_model_id: 'local-mock',
      };
      else if (url.pathname === '/api/assist/drafts') data = { drafts: [] };
      else if (url.pathname === `/api/projects/${project.id}/runs`) data = { runs: [] };
      else if (url.pathname === `/api/projects/${project.id}/creative-documents`) data = { documents: [] };
      else if (url.pathname === `/api/projects/${project.id}/characters`) data = { characters: [] };
      else if (url.pathname === `/api/projects/${project.id}/scenes`) data = { scenes: [] };
      else if (url.pathname === `/api/projects/${project.id}/generation-tasks`) data = { tasks: [] };
      else {
        state.unexpected.push(`GET ${url.pathname}`);
        return route.fulfill({ status: 404, json: { detail: 'Unmocked endpoint in theme QA' } });
      }
      return route.fulfill({ json: data });
    });
    // Also block unmocked nonlocal WebSockets; no external channels are needed.
    await context.routeWebSocket(/.*/, socket => {
      const url = new URL(socket.url());
      if (url.host === new URL(origin).host) socket.connectToServer();
      else { state.external.push(`WS ${url.origin}${url.pathname}`); socket.close(); }
    });
    await use(state);
    if (!page.isClosed()) {
      await page.screenshot({ path: testInfo.outputPath('final.png'), fullPage: true, animations: 'disabled' });
    }
    await testInfo.attach('isolation-evidence', { body: JSON.stringify(state, null, 2), contentType: 'application/json' });
    expect(state.external, 'External requests must not be attempted').toEqual([]);
    expect(state.unexpected, 'All API reads must be mocked; mutations forbidden').toEqual([]);
    expect(state.pageErrors, 'No unhandled frontend exceptions').toEqual([]);
  }, { auto: true }],
});

const selector = (page: Page) => page.getByRole('combobox', { name: '界面主题', exact: true });
const nav = (page: Page) => page.locator('.global-nav');
const themeIs = (page: Page, theme: Theme) => expect(page.locator('html')).toHaveAttribute('data-ui-theme', theme);

async function start(page: Page) {
  await page.goto('/');
  await expect(selector(page)).toBeVisible();
  await expect(page.getByLabel('创作想法', { exact: true })).toBeVisible();
}

async function enterStudio(page: Page) {
  await nav(page).getByRole('button', { name: '创作工作台', exact: true }).click();
  await expect(page.getByLabel('创作想法', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: /工作台|专业/ }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: project.title, exact: true })).toBeVisible();
}

async function openProject(page: Page) {
  await enterStudio(page);
  await page.getByRole('button').filter({ has: page.getByRole('heading', { name: project.title, exact: true }) }).click();
  await expect(page.getByLabel('剧本内容', { exact: true })).toBeVisible();
  await expect(page.getByLabel('剧本内容', { exact: true })).toHaveValue(idea);
}

async function preference(page: Page, scope: 'home' | 'workspace') {
  return page.evaluate(scope => localStorage.getItem(`frameforge:theme:${scope}`), scope);
}

async function noHorizontalOverflow(page: Page) {
  const measure = () => page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    document: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
  }));
  await expect.poll(async () => {
    const size = await measure();
    return Math.max(size.document, size.body) - size.viewport;
  }, { message: 'Document/body must fit viewport without horizontal scrolling' }).toBeLessThanOrEqual(1);
}

async function contrast(locator: Locator) {
  return locator.evaluate(element => {
    type Color = [number, number, number, number];
    const parse = (value: string): Color => {
      const parts = value.match(/[\d.]+/g)?.map(Number) || [];
      if (!value.startsWith('rgb') || parts.length < 3) throw new Error(`Unsupported computed color: ${value}`);
      return [parts[0], parts[1], parts[2], parts[3] ?? 1];
    };
    const over = (front: Color, back: Color): Color => {
      const a = front[3] + back[3] * (1 - front[3]);
      return [0, 1, 2].map(i => (front[i] * front[3] + back[i] * back[3] * (1 - front[3])) / a).concat(a) as Color;
    };
    const ancestors: Element[] = [];
    for (let current: Element | null = element; current; current = current.parentElement) ancestors.unshift(current);
    let background: Color = [255, 255, 255, 1];
    for (const current of ancestors) background = over(parse(getComputedStyle(current).backgroundColor), background);
    const foreground = over(parse(getComputedStyle(element).color), background);
    const luminance = (color: Color) => color.slice(0, 3).map(c => c / 255)
      .map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4)
      .reduce((total, c, i) => total + c * [.2126, .7152, .0722][i], 0);
    const fg = luminance(foreground), bg = luminance(background);
    return { ratio: (Math.max(fg, bg) + .05) / (Math.min(fg, bg) + .05),
      foreground, background, backgroundImage: getComputedStyle(element).backgroundImage };
  });
}

test('no preference: home dark, professional entry light, project opens script', async ({ page }) => {
  await start(page);
  await themeIs(page, 'dark');
  await expect(selector(page)).toHaveValue('auto');
  expect(await selector(page).evaluate(el => el.tagName)).toBe('SELECT');
  expect(await selector(page).locator('option').evaluateAll(options => options.map(o => (o as HTMLOptionElement).value).sort()))
    .toEqual(['auto', 'bright', 'dark', 'light']);
  await openProject(page);
  await themeIs(page, 'light');
  await page.reload();
  await expect(page.getByLabel('剧本内容', { exact: true })).toBeVisible();
  await themeIs(page, 'light');
  await nav(page).getByRole('button', { name: '首页', exact: true }).click();
  await themeIs(page, 'dark');
});

test('no selected project: studio entry survives reload and stays reachable', async ({ page }) => {
  await start(page);
  await enterStudio(page);
  await themeIs(page, 'light');
  await page.reload();
  await expect(page.getByLabel('搜索项目', { exact: true })).toBeVisible();
  await expect(page.getByLabel('创作想法', { exact: true })).toHaveCount(0);
  await themeIs(page, 'light');
});

for (const theme of ['light', 'bright', 'dark'] as const) {
  test(`workspace ${theme} persists across reload without contaminating home`, async ({ page }) => {
    await start(page);
    await openProject(page);
    await selector(page).selectOption(theme);
    await themeIs(page, theme);
    expect(await preference(page, 'workspace')).toBe(theme);
    await page.reload();
    await expect(page.getByLabel('剧本内容', { exact: true })).toBeVisible();
    await themeIs(page, theme);
    await expect(selector(page)).toHaveValue(theme);
    await nav(page).getByRole('button', { name: '首页', exact: true }).click();
    await themeIs(page, 'dark');
    await expect(selector(page)).toHaveValue('auto');
    expect([null, 'auto']).toContain(await preference(page, 'home'));
    await nav(page).getByRole('button', { name: '创作工作台', exact: true }).click();
    await themeIs(page, theme);
  });
}

test('home preference persists independently; auto restores contextual defaults', async ({ page }) => {
  await start(page);
  await selector(page).selectOption('bright');
  expect(await preference(page, 'home')).toBe('bright');
  await page.reload();
  await themeIs(page, 'bright');
  await openProject(page);
  await themeIs(page, 'light');
  await selector(page).selectOption('dark');
  await selector(page).selectOption('auto');
  await themeIs(page, 'light');
  await page.reload();
  await themeIs(page, 'light');
  await nav(page).getByRole('button', { name: '首页', exact: true }).click();
  await themeIs(page, 'bright');
  await selector(page).selectOption('auto');
  await themeIs(page, 'dark');
  await page.reload();
  await themeIs(page, 'dark');
});

test('theme changes retain home input and all unsaved workspace editors', async ({ page }) => {
  await start(page);
  await page.getByLabel('创作想法', { exact: true }).fill('未保存的首页构思，不应因切换主题消失。');
  await page.getByTestId('generation-idea').getByLabel('生成要求', { exact: true }).fill('保留我输入的首页要求');
  for (const theme of ['light', 'bright', 'dark'] as const) {
    await selector(page).selectOption(theme);
    await themeIs(page, theme);
    await expect(page.getByLabel('创作想法', { exact: true })).toHaveValue('未保存的首页构思，不应因切换主题消失。');
    await expect(page.getByTestId('generation-idea').getByLabel('生成要求', { exact: true })).toHaveValue('保留我输入的首页要求');
  }
  await openProject(page);
  await page.getByLabel('剧本内容', { exact: true }).fill('未保存的新剧本，主题切换必须保留。');
  await page.getByTestId('generation-script').getByLabel('生成要求', { exact: true }).fill('保留剧本要求');
  await page.locator('.design-notes summary').filter({ hasText: '角色设定' }).click();
  await page.getByLabel('角色设定输入', { exact: true }).fill('未保存的角色衣着与动作设定');
  for (const theme of ['bright', 'dark', 'light'] as const) {
    await selector(page).selectOption(theme);
    await themeIs(page, theme);
    await expect(page.getByLabel('剧本内容', { exact: true })).toHaveValue('未保存的新剧本，主题切换必须保留。');
    await expect(page.getByTestId('generation-script').getByLabel('生成要求', { exact: true })).toHaveValue('保留剧本要求');
    await expect(page.getByLabel('角色设定输入', { exact: true })).toHaveValue('未保存的角色衣着与动作设定');
  }
});

for (const width of [390, 1440]) {
  for (const theme of ['light', 'bright', 'dark'] as const) {
    test(`${width}px ${theme}: home/workspace fit, modal contrast and keyboard focus`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await start(page);
      await selector(page).selectOption(theme);
      await themeIs(page, theme);
      await noHorizontalOverflow(page);
      await page.screenshot({ path: testInfo.outputPath('home.png'), fullPage: true, animations: 'disabled' });
      await openProject(page);
      await selector(page).selectOption(theme);
      await themeIs(page, theme);
      await noHorizontalOverflow(page);
      const readability: Record<string, unknown> = {};
      for (const target of ['.agent-msg strong', '.detail-row strong', '.script-toolbar>span', '.generation-preferences label']) {
        const fields = page.locator(target);
        expect(await fields.count(), `Readability target must exist: ${target}`).toBeGreaterThan(0);
        for (let i = 0; i < await fields.count(); i++) {
          const measured = await contrast(fields.nth(i));
          readability[`${target}[${i}]`] = measured;
          expect.soft(measured.ratio, `${width}px ${theme} ${target}[${i}] ${JSON.stringify(measured)}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      await testInfo.attach('workspace-contrast', { body: JSON.stringify(readability, null, 2), contentType: 'application/json' });
      await page.screenshot({ path: testInfo.outputPath('workspace.png'), fullPage: true, animations: 'disabled' });
      await page.locator('header.topbar').getByRole('button', { name: '新建项目', exact: true }).click();
      const dialog = page.getByRole('dialog');
      await expect(dialog).toBeVisible();
      const field = dialog.getByRole('textbox', { name: '项目名称', exact: true });
      await field.fill('主题模态框可读性验收');
      const result = await contrast(field);
      expect(result.ratio, JSON.stringify(result)).toBeGreaterThanOrEqual(4.5);
      const bodyLabel = dialog.locator('label').filter({ hasText: '项目名称' }).first();
      const labelResult = await contrast(bodyLabel);
      expect(labelResult.ratio, JSON.stringify(labelResult)).toBeGreaterThanOrEqual(4.5);
      await dialog.getByRole('button', { name: '关闭', exact: true }).focus();
      const unfocused = await field.evaluate(el => {
        const css = getComputedStyle(el); return [css.borderColor, css.outline, css.boxShadow];
      });
      await page.keyboard.press('Tab');
      await expect(field).toBeFocused();
      await expect.poll(() => field.evaluate(el => {
        const css = getComputedStyle(el); return [css.borderColor, css.outline, css.boxShadow];
      })).not.toEqual(unfocused);
      await page.keyboard.press('End');
      await page.keyboard.type(' QA');
      await expect(field).toHaveValue('主题模态框可读性验收 QA');
      const bounds = await dialog.boundingBox();
      expect(bounds).not.toBeNull();
      expect(bounds!.x).toBeGreaterThanOrEqual(-1);
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width + 1);
      await noHorizontalOverflow(page);
      await page.screenshot({ path: testInfo.outputPath('modal-focused.png'), fullPage: true, animations: 'disabled' });
      await dialog.getByRole('button', { name: '取消', exact: true }).click();
      await expect(dialog).toHaveCount(0);
    });
  }
}
