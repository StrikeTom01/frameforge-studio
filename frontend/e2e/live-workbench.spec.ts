import { test, expect } from '@playwright/test';

test('read back persisted production documents without inference', async ({page}, info) => {
  const id = process.env.FRAMEFORGE_QA_PROJECT_ID;
  test.skip(!id, 'Requires the project ID returned by the live acceptance test');
  await page.route('**/api/assist/drafts', route => route.request().method()==='POST' ? route.abort('blockedbyclient') : route.continue());
  await page.addInitScript(id => localStorage.setItem('frameforge:session',JSON.stringify({view:'studio',tab:'script',projectId:id})),id);
  await page.goto('/');
  await expect(page.getByLabel('剧本内容',{exact:true})).toBeVisible();
  expect(await page.getByLabel('剧本内容',{exact:true}).inputValue()).toContain('[人工编辑]');
  const scene = page.locator('.design-notes > details').filter({has:page.locator(':scope > summary').filter({hasText:'场景设定'})});
  await expect(scene.locator(':scope > summary')).toContainText('V1');
  await scene.locator(':scope > summary').click();
  await expect(page.getByLabel('场景设定输入',{exact:true})).not.toHaveValue('');
  const generator = scene.getByTestId('generation-scene');
  await expect(generator.getByLabel('生成模型')).toHaveValue('minimax-m3');
  await expect(generator.getByRole('button',{name:'智能生成',exact:true})).toBeEnabled();
  await expect(generator.locator('.assistant-history > summary')).toContainText('1');
  await scene.screenshot({path:info.outputPath('saved-scene.png')});
  await page.getByRole('button',{name:'分镜脚本',exact:true}).click();
  await expect(page.locator('.shot-grid .shot-card')).toHaveCount(2);
  await page.locator('.shot-grid').screenshot({path:info.outputPath('saved-storyboard.png')});
});

// Explicit opt-in: real text calls only; zero video orders. No API mocks.
test('real browser: create, generate, edit, save, reload and approve', async ({page}, info) => {
  test.skip(process.env.FRAMEFORGE_LIVE_TEXT_TEST !== '1', 'Real text inference requires an explicit test opt-in');
  const errors: string[] = [], generations: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/projects/*/generation-tasks', route => route.request().method() === 'POST' ? route.abort('blockedbyclient') : route.continue());
  page.on('request', request => { if(request.method()==='POST' && request.url().endsWith('/api/assist/drafts')) generations.push(request.postDataJSON().purpose); });
  await page.goto('/');
  await page.getByRole('button', {name:'新建项目',exact:true}).first().click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('项目名称', {exact:true}).fill(`浏览器真实验收-${Date.now()}`);
  await dialog.getByLabel('创作简报').fill('清晨湖畔，一名成年摄影师收起相机，望向薄雾中的山峦，温暖自然的电影短片。');
  const creation = page.waitForResponse(r=>r.url().endsWith('/api/projects') && r.request().method()==='POST');
  await dialog.getByRole('button',{name:'创建并进入工作台'}).click();
  const created = await (await creation).json();
  expect(created.id).toBeTruthy();
  await expect(page.getByLabel('剧本内容', {exact:true})).toBeVisible();
  const evidence: Record<string, unknown> = {project_id:created.id, generations:[]};
  async function generate(purpose: string, instruction: string) {
    const panel = page.getByTestId(`generation-${purpose}`);
    await panel.getByLabel('生成要求', {exact:true}).fill(instruction);
    await panel.getByLabel('生成模型', {exact:true}).selectOption('minimax-m3');
    await panel.getByRole('button',{name:'智能生成',exact:true}).click();
    await expect(panel.locator('.assistant-preview')).toContainText(/completed|failed|interrupted/, {timeout:190000});
    await expect(panel.locator('.assistant-preview')).toContainText('completed');
    const result = panel.getByLabel('生成结果预览',{exact:true});
    if (purpose !== 'storyboard') await expect(result).not.toHaveValue('');
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({path:info.outputPath(`${purpose}-generated.png`),fullPage:true});
    (evidence.generations as string[]).push(purpose);
    return panel;
  }
  const scriptPanel = await generate('script','写一个120字左右、2镜头的完整中文短剧本，不要解释，人物为成年摄影师。');
  const edited = (await scriptPanel.getByLabel('生成结果预览').inputValue()) + '\n[人工编辑] 结尾停留在湖面金色倒影。';
  await scriptPanel.getByLabel('生成结果预览').fill(edited);
  await scriptPanel.getByRole('button',{name:'采用并保存新版本'}).click();
  await expect(page.getByLabel('剧本内容',{exact:true})).toHaveValue(edited);
  await page.reload();
  await expect(page.getByLabel('剧本内容',{exact:true})).toHaveValue(edited);

  for(const [purpose,name] of [['character','角色设定'],['scene','场景设定']]) {
    const details = page.locator('.design-notes > details').filter({has:page.locator(':scope > summary').filter({hasText:name})});
    await details.locator(':scope > summary').click();
    const panel = await generate(purpose, `按当前剧本生成可直接使用的${name}，150字以内，条目清楚，不要解释。`);
    const content = await panel.getByLabel('生成结果预览').inputValue();
    await panel.getByRole('button',{name:'采用并保存新版本'}).click();
    await expect(details.locator(':scope > summary')).toContainText('V1');
    await details.locator(':scope > summary').click();
    await expect(page.getByLabel(name+'输入',{exact:true})).toHaveValue(content);
    await page.reload();
    await expect(details.locator(':scope > summary')).toContainText('V1');
    await details.locator(':scope > summary').click();
    await expect(page.getByLabel(name+'输入',{exact:true})).toHaveValue(content);
  }
  await page.getByRole('button',{name:'确认剧本并创建分镜',exact:true}).click();
  const storyboard = await generate('storyboard','按已保存剧本拆为2个镜头，每个镜头4秒，画面简洁，保留摄影师与湖泊，不增加人物。');
  await expect(storyboard.locator('.assistant-shot-drafts fieldset')).toHaveCount(2);
  await storyboard.getByRole('button',{name:'采用并保存新版本'}).click();
  await expect(page.locator('.shot-grid .shot-card')).toHaveCount(2);
  await page.reload();
  await expect(page.locator('.shot-grid .shot-card')).toHaveCount(2);
  await page.getByRole('button',{name:'确认当前分镜',exact:true}).click();
  await page.getByRole('button',{name:'进入视频创作',exact:true}).click();
  await expect(page.getByLabel('视频模型',{exact:true})).toHaveValue('minimax-h3');
  await expect(page.getByRole('button',{name:'获取实时估价（不生成）',exact:true})).toBeEnabled();
  await page.screenshot({path:info.outputPath('ready-for-video.png'),fullPage:true});
  const project = await (await page.request.get(`/api/projects/${created.id}`)).json();
  const tasks = await (await page.request.get(`/api/projects/${created.id}/generation-tasks`)).json();
  expect(project.status).toBe('ready_for_generation');
  expect(project.shots).toHaveLength(2); expect(tasks.tasks).toHaveLength(0);
  expect(errors).toEqual([]);expect(generations).toEqual(['script','character','scene','storyboard']);
  await info.attach('acceptance.json',{body:JSON.stringify({...evidence,status:project.status,revision:project.revision,shots:2,video_orders:0,page_errors:errors},null,2),contentType:'application/json'});
});
