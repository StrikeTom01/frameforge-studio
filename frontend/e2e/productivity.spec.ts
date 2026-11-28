import { test, expect, type Page, type Route } from '@playwright/test';
const idea = '清晨山间湖泊，薄雾与金色阳光，镜头缓慢前推';
const project = { id:'p1', title:'生产力验收项目', concept:idea, genre:'短片', visual_style:'电影', aspect_ratio:'16:9', status:'ready_for_generation', script:idea, revision:4, created_at:'2026-11-20', updated_at:'2026-11-20', shot_count:1, generation_settings:{duration_sec:4,resolution:'720P'}, shots:[{id:'s1', project_id:'p1',title:'晨雾湖泊',description:idea,prompt:idea,camera:'缓慢前推',duration_sec:4,sort_order:1,status:'approved',created_at:'2026-11-20'}], assets:[{id:'asset-video',project_id:'p1',filename:'result.mp4',media_type:'video/mp4',url:'/media/result.mp4',size_bytes:5000,created_at:'2026-11-20'}], events:[] };
const models = {models:[{id:'dynamic-text-model',name:'目录动态文本模型',enabled:true,external:true,purposes:['idea','prompt','script','storyboard','character','scene'],billing:'按 tokens 计费'},{id:'offline',name:'本地规则 Mock',enabled:true,external:false,purposes:['idea','prompt','script','storyboard','character','scene'],billing:'免费'}],default_model_id:'dynamic-text-model'};
const draft = (body: any, extra = {}) => ({id:'draft-1',request_id:body.request_id,project_id:body.project_id,purpose:body.purpose,model_id:body.model_id,status:'completed',content:'由模型生成的可编辑画面描述',data:{},created_at:'2026-11-20',project_revision:4,...extra});
async function fixture(page: Page, tab?: string) {
  const calls: {path:string;method:string;body:any}[] = [];
  await page.addInitScript(({tab}) => { if (tab) localStorage.setItem('frameforge:session',JSON.stringify({view:'studio',projectId:'p1',tab})); }, {tab});
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== 'http://127.0.0.1:5179') return route.abort();
    if (!url.pathname.startsWith('/api/')) { if (url.pathname.startsWith('/media/')) return route.fulfill({status:404,body:''}); return route.continue(); }
    const path = url.pathname; const method = route.request().method(); const body = route.request().postDataJSON(); calls.push({path,method,body});
    let data: unknown = {};
    if (path === '/api/projects') data = [project];
    else if (path === '/api/projects/p1') data = project;
    else if (path.endsWith('/runs')) data = {runs:[]};
    else if (path.endsWith('/characters')) data = {characters:[]};
    else if (path.endsWith('/scenes')) data = {scenes:[]};
    else if (path.endsWith('/creative-documents')) data = {documents:[{purpose:'character',content:'长期制作设定'.repeat(1000),version:1}]};
    else if (path === '/api/providers/capabilities') data = {providers:[{name:'minimax-h3',enabled:true,external:true,output_kinds:['video'],description:'视频模型'}]};
    else if (path === '/api/assist/models') data = models;
    else if (path === '/api/assist/drafts' && method === 'GET') data = {drafts:[]};
    else if (path === '/api/assist/drafts' && method === 'POST') data = draft(body);
    else if (path === '/api/quick-projects') data = {...project,concept:body.concept};
    else if (path.endsWith('/generation-tasks')) data = {tasks:[{id:'t1',project_id:'p1',mode:'real',status:'completed',provider:'minimax-h3',attempt:1,result:{artifact_url:'/media/result.mp4'},errors:[],created_at:'2026-11-20',parameters:{prompt:'历史版本的湖泊画面',duration_sec:8,resolution:'2k',mode:'text-to-video',aspect_ratio:'9:16'}}]};
    return route.fulfill({json:data});
  });
  await page.goto('/'); return calls;
}
const panel = (page: Page, purpose='idea') => page.getByTestId(`generation-${purpose}`);
const authorize = async (_page: Page, _purpose='idea') => {}; // Explicit generate click authorizes displayed token billing.

test('dynamic model / explicit authorization / preview edit and local adoption',async({page})=>{
  const calls=await fixture(page); await page.getByLabel('创作想法').fill(idea);
  const p=panel(page); await expect(p.getByLabel('生成模型')).toHaveValue('dynamic-text-model');
  await expect(p.getByRole('button',{name:'智能生成'})).toBeEnabled(); expect(calls.filter(c=>c.method==='POST')).toHaveLength(0);
  await authorize(page); await p.getByRole('button',{name:'智能生成'}).click();
  await expect(p.getByLabel('生成结果预览')).toHaveValue('由模型生成的可编辑画面描述');
  await expect(page.getByLabel('创作想法')).toHaveValue(idea);
  await p.getByLabel('生成结果预览').fill('人工修改后的湖泊镜头描述'); await p.getByRole('button',{name:'采用到当前输入'}).click();
  await expect(page.getByLabel('创作想法')).toHaveValue('人工修改后的湖泊镜头描述');
  expect(calls.filter(c=>c.method==='POST')).toHaveLength(1);
  expect(calls.find(c=>c.path==='/api/assist/drafts'&&c.method==='POST')?.body).toMatchObject({model_id:'dynamic-text-model',purpose:'idea',confirm_usage:true});
});

test('late result cannot adopt after user edits the input',async({page})=>{
  await fixture(page); let release!:()=>void; const gate=new Promise<void>(r=>release=r);
  await page.route('**/api/assist/drafts',async route=>{if(route.request().method()!=='POST')return route.fallback();const body=route.request().postDataJSON();await gate;await route.fulfill({json:draft(body)});});
  await page.getByLabel('创作想法').fill(idea);await authorize(page);await panel(page).getByRole('button',{name:'智能生成'}).click();
  await page.getByLabel('创作想法').fill('这是用户已经改写的新创意文本');release();
  await expect(panel(page).getByRole('button',{name:'采用到当前输入'})).toBeDisabled();
  await expect(page.getByLabel('创作想法')).toHaveValue('这是用户已经改写的新创意文本');
});

test('quick video needs explicit content confirmation and never submits generation',async({page})=>{
  const calls=await fixture(page);await page.getByLabel('创作想法').fill(idea);
  const go=page.getByRole('button',{name:'确认内容并进入视频创作'});await expect(go).toBeDisabled();
  await page.getByRole('checkbox',{name:'确认以上画面、主体/场景和单镜头内容'}).check();
  await page.getByLabel('快速视频时长').selectOption('8');await expect(go).toBeDisabled();
  await page.getByRole('checkbox',{name:'确认以上画面、主体/场景和单镜头内容'}).check();await go.click();
  await expect(page.getByLabel('视频提示词')).toHaveValue(idea);
  expect(calls.filter(c=>c.path==='/api/quick-projects')[0].body).toMatchObject({duration_sec:8,confirm_content:true});
  expect(calls.filter(c=>c.method==='POST'&&c.path.includes('generation'))).toHaveLength(0);
});

test('versions reload parameters and use result as reference without submitting',async({page})=>{
  const calls=await fixture(page,'video');await expect(page.getByLabel('视频模型')).toHaveValue('minimax-h3');
  await expect(page.getByLabel('视频模型').locator('option')).toHaveCount(1);
  await page.getByRole('button',{name:'载入原参数再创作'}).click();
  await expect(page.getByLabel('视频提示词')).toHaveValue('历史版本的湖泊画面');await expect(page.getByLabel('视频画面比例')).toHaveValue('9:16');
  await page.getByRole('button',{name:'用作参考',exact:true}).click();await expect(page.getByLabel('生成方式')).toHaveValue('reference');
  await expect(page.getByRole('checkbox',{name:/result.mp4/})).toBeChecked();
  const stored=await page.evaluate(()=>JSON.parse(localStorage.getItem('frameforge:video-draft:p1')||'{}'));expect(stored.videos).toEqual(['asset-video']);
  expect(calls.filter(c=>c.method==='POST')).toHaveLength(0);
  await expect(page.getByRole('link',{name:'下载视频'})).toHaveAttribute('href','/media/result.mp4');
});

test('server validation rejection clears pending; mock requires no paid confirmation',async({page})=>{
  await fixture(page);await page.getByLabel('创作想法').fill(idea);
  await page.route('**/api/assist/drafts',async route=>route.request().method()==='POST'?route.fulfill({status:422,json:{detail:'输入不符合要求'}}):route.fallback());
  await authorize(page);await panel(page).getByRole('button',{name:'智能生成'}).click();await expect(panel(page).getByRole('alert')).toContainText('输入不符合要求');
  await expect(panel(page).getByRole('button',{name:'查询原请求状态'})).toHaveCount(0);
  await panel(page).getByLabel('生成模型').selectOption('offline');await expect(panel(page).getByRole('checkbox')).toHaveCount(0);
  await expect(panel(page).getByRole('button',{name:'智能生成'})).toBeEnabled();
});

test('ambiguous network failure preserves entire request and retries with same UUID',async({page})=>{
  await fixture(page);const bodies:any[]=[];
  await page.route('**/api/assist/drafts',async route=>{if(route.request().method()!=='POST')return route.fallback();bodies.push(route.request().postDataJSON());if(bodies.length===1)return route.abort('failed');return route.fulfill({json:draft(bodies[1])});});
  await page.route('**/api/assist/requests/*',route=>route.fulfill({status:404,json:{detail:'not found'}}));
  await page.getByLabel('创作想法').fill(idea);await authorize(page);await panel(page).getByRole('button',{name:'智能生成'}).click();
  await panel(page).getByRole('button',{name:'查询原请求状态'}).click();await expect(panel(page).getByRole('alert')).toContainText('暂未查到原请求');
  await page.getByLabel('创作想法').fill('后来编辑的新画面不能替换原请求');await panel(page).getByRole('button',{name:'重试原请求（相同内容与编号）'}).click();
  await expect(panel(page).getByLabel('生成结果预览')).toBeVisible();expect(bodies).toHaveLength(2);expect(bodies[0]).toEqual(bodies[1]);
  await expect(panel(page).getByRole('button',{name:'采用到当前输入'})).toBeDisabled();
});

test('script apply sends edited content and revision, saved notes are not duplicated in instruction',async({page})=>{
  const calls=await fixture(page,'script');let applyBody:any;
  await page.route('**/api/assist/drafts/draft-1/apply',async route=>{applyBody=route.request().postDataJSON();await route.fulfill({json:{...project,script:applyBody.content,revision:5,status:'script_review'}});});
  const p=panel(page,'script');await p.getByLabel('生成要求').fill('保留主角');await authorize(page,'script');await p.getByRole('button',{name:'智能生成'}).click();
  await expect(p.getByLabel('生成结果预览')).toBeVisible();await p.getByLabel('生成结果预览').fill('审核过的新剧本画面，晨雾缓缓散去。');
  expect(calls.find(c=>c.method==='POST'&&c.path==='/api/assist/drafts')?.body.instruction).toBe('保留主角');
  await p.getByRole('button',{name:'采用并保存新版本'}).click();await expect(page.getByLabel('剧本内容')).toHaveValue('审核过的新剧本画面，晨雾缓缓散去。');expect(applyBody.expected_revision).toBe(4);
});

test('model refresh asks backend to bypass catalog cache',async({page})=>{
  await fixture(page);const found=page.waitForRequest(r=>r.url().endsWith('/api/assist/models?refresh=true'));
  await panel(page).getByRole('button',{name:'刷新模型'}).click();await found;
});

// Regression from the real lost-draft report: saving one design must not remount its sibling.
test('saving character preserves the unsaved scene during and after document refresh', async ({ page }) => {
  await fixture(page, 'script');
  const savedScene = '已保存场景：晨雾中的山间湖泊';
  const unsavedScene = '未保存场景：湖边增加一座木桥，远山保留金色晨光。';
  const nextCharacter = '角色更新：旅行者穿蓝色外套，手持素描本。';
  let characterSaved = false;
  let saveBody: unknown;
  let releaseRefresh!: () => void;
  let markRefreshRequested!: () => void;
  const refreshGate = new Promise<void>(resolve => { releaseRefresh = resolve; });
  const refreshRequested = new Promise<void>(resolve => { markRefreshRequested = resolve; });
  const writes: Array<{ path: string; method: string }> = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith('/api/') && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(request.method())) {
      writes.push({ path, method: request.method() });
    }
  });
  await page.route('**/api/projects/p1/creative-documents', async route => {
    const afterSave = characterSaved;
    if (afterSave) { markRefreshRequested(); await refreshGate; }
    await route.fulfill({ json: { documents: [
      { purpose: 'character', content: afterSave ? nextCharacter : '已保存角色：湖边旅行者', version: afterSave ? 2 : 1 },
      { purpose: 'scene', content: savedScene, version: 1 },
    ] } });
  });
  await page.route('**/api/projects/p1/creative-documents/character', async route => {
    expect(route.request().method()).toBe('PUT');
    saveBody = route.request().postDataJSON();
    characterSaved = true;
    await route.fulfill({ json: { ...project, revision: 5, status: 'storyboard_review' } });
  });
  // Both saved documents start at V1; the refresh changes only the character version.
  await page.reload();
  const characterDetails = page.locator('.design-notes > details').filter({ has: page.locator('summary', { hasText: '角色设定' }) });
  const sceneDetails = page.locator('.design-notes > details').filter({ has: page.locator('summary', { hasText: '场景设定' }) });
  await expect(characterDetails.locator(':scope > summary')).toHaveText('角色设定 · V1');
  await expect(sceneDetails.locator(':scope > summary')).toHaveText('场景设定 · V1');
  await characterDetails.locator(':scope > summary').click();
  await sceneDetails.locator(':scope > summary').click();
  const sceneInput = page.getByLabel('场景设定输入', { exact: true });
  await expect(sceneInput).toHaveValue(savedScene);
  await sceneInput.fill(unsavedScene);
  const originalSceneElement = await sceneInput.elementHandle();
  expect(originalSceneElement).not.toBeNull();
  await page.getByLabel('角色设定输入', { exact: true }).fill(nextCharacter);
  await page.getByRole('button', { name: '保存角色设定', exact: true }).click();
  try {
    await refreshRequested;
    // Keep GET pending to expose the old version -> 0 remount, not only the final state.
    await expect(sceneInput).toHaveValue(unsavedScene);
    await expect(sceneInput).toBeVisible();
    expect(await originalSceneElement!.evaluate(node => node.isConnected)).toBe(true);
    await expect(sceneDetails.locator(':scope > summary')).toHaveText('场景设定 · V1');
  } finally {
    releaseRefresh();
  }
  await expect(characterDetails.locator(':scope > summary')).toHaveText('角色设定 · V2');
  await expect(page.getByLabel('角色设定输入', { exact: true })).toHaveValue(nextCharacter);
  await expect(sceneDetails.locator(':scope > summary')).toHaveText('场景设定 · V1');
  await expect(sceneInput).toHaveValue(unsavedScene);
  await expect(sceneInput).toBeVisible();
  await expect(page.getByRole('button', { name: '保存场景设定', exact: true })).toBeEnabled();
  expect(await originalSceneElement!.evaluate(node => node.isConnected)).toBe(true);
  expect(saveBody).toEqual({ content: nextCharacter, expected_revision: 4 });
  expect(writes).toEqual([{ path: '/api/projects/p1/creative-documents/character', method: 'PUT' }]);
});


test('step generates from requirements without prewritten content', async ({page}) => {
  const calls = await fixture(page);
  const p = panel(page);
  await expect(p.getByRole('button', {name:'智能生成'})).toBeDisabled();
  await p.getByLabel('生成要求').fill('写一个清晨湖泊的电影感画面，镜头缓缓前推');
  await expect(p.getByRole('button', {name:'智能生成'})).toBeEnabled();
  await p.getByRole('button', {name:'智能生成'}).click();
  await expect(p.getByLabel('生成结果预览')).toBeVisible();
  expect(calls.find(c => c.method === 'POST' && c.path === '/api/assist/drafts')?.body.input).toBe('写一个清晨湖泊的电影感画面，镜头缓缓前推');
  await expect(page.getByText('智能辅助', {exact:true})).toHaveCount(0);
});

test('changed generation requirements invalidate old result adoption', async ({page}) => {
  await fixture(page);
  const p = panel(page);
  await p.getByLabel('生成要求').fill('生成清晨湖泊的电影感画面');
  await p.getByRole('button', {name:'智能生成'}).click();
  await expect(p.getByLabel('生成结果预览')).toBeVisible();
  await p.getByLabel('生成要求').fill('改为夜晚都市雨景');
  await expect(p.getByRole('button', {name:'采用到当前输入'})).toBeDisabled();
});

test('uncertain text response resolves by polling original request without a second POST', async ({page}) => {
  await fixture(page);
  let original: any, posts = 0, reads = 0;
  await page.route('**/api/assist/drafts', async route => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts++; original = route.request().postDataJSON();
    await route.abort('failed');
  });
  await page.route('**/api/assist/requests/*', async route => {
    reads++;
    expect(route.request().url()).toContain(original.request_id);
    await route.fulfill({json:draft(original)});
  });
  const p = panel(page);
  await p.getByLabel('生成要求').fill('清晨湖泊的电影感短片');
  await p.getByRole('button',{name:'智能生成',exact:true}).click();
  await expect(p.getByLabel('生成结果预览')).toBeVisible({timeout:10000});
  expect(posts).toBe(1);expect(reads).toBeGreaterThan(0);
  await expect(p.getByRole('button',{name:'查询原请求状态'})).toHaveCount(0);
  await expect(p.getByRole('button',{name:'采用到当前输入'})).toBeEnabled();
});


test('successful adoption still updates project after editing requirements during save', async ({page}) => {
  await fixture(page,'script'); let release!:()=>void;
  const gate=new Promise<void>(r=>release=r);
  await page.route('**/api/assist/drafts/draft-1/apply',async route=>{
    const body=route.request().postDataJSON(); await gate;
    await route.fulfill({json:{...project,script:body.content,revision:5,status:'script_review'}});
  });
  const p=panel(page,'script');await p.getByRole('button',{name:'智能生成',exact:true}).click();
  await expect(p.getByLabel('生成结果预览')).toBeVisible();
  await p.getByLabel('生成结果预览').fill('已确认要保存的剧本内容，湖泊晨雾缓缓散去。');
  await p.getByRole('button',{name:'采用并保存新版本'}).click();
  await p.getByLabel('生成要求').fill('下一版的创作要求');release();
  await expect(page.getByLabel('剧本内容',{exact:true})).toHaveValue('已确认要保存的剧本内容，湖泊晨雾缓缓散去。');
});

test('reload recovers pending request requirements and allows adoption without repost', async ({page}) => {
  await fixture(page,'script'); let original:any,posts=0;
  await page.route('**/api/assist/drafts',async route=>{
    if(route.request().method()!=='POST') return route.fallback();
    original=route.request().postDataJSON();posts++;await route.abort('failed');
  });
  await page.route('**/api/assist/requests/*',route=>route.fulfill({json:draft(original)}));
  const p=panel(page,'script');await p.getByLabel('生成要求').fill('保持原有主角');
  await p.getByRole('button',{name:'智能生成',exact:true}).click();
  await expect(p.getByRole('button',{name:'查询原请求状态'})).toBeVisible();
  await page.reload();
  await expect(p.getByLabel('生成要求')).toHaveValue('保持原有主角');
  await expect(p.getByLabel('生成结果预览')).toBeVisible({timeout:10000});
  await expect(p.getByRole('button',{name:'采用并保存新版本'})).toBeEnabled();
  expect(posts).toBe(1);
});

test('late script save cannot switch project or clear new project draft', async ({page}) => {
  await fixture(page,'script');const second={...project,id:'p2',title:'第二个验收项目',script:'第二个项目的原始剧本'};
  await page.route('**/api/projects',route=>route.fulfill({json:[project,second]}));
  await page.route('**/api/projects/p2',route=>route.fulfill({json:second}));
  let release!:()=>void;const gate=new Promise<void>(r=>release=r);
  await page.route('**/api/projects/p1/script',async route=>{await gate;await route.fulfill({json:{...project,script:'A保存结果',revision:5}});});
  await page.reload();
  await page.getByLabel('剧本内容',{exact:true}).fill('第一个项目正在保存的剧本');
  await page.getByRole('button',{name:'保存剧本',exact:true}).click();
  await page.getByRole('button',{name:second.title,exact:true}).click();
  await page.getByRole('button',{name:'剧本编辑',exact:true}).click();
  await expect(page.getByLabel('剧本内容',{exact:true})).toHaveValue(second.script);
  await page.getByLabel('剧本内容',{exact:true}).fill('第二个项目尚未保存的新内容');
  const saved = page.waitForResponse(r=>r.url().endsWith('/api/projects/p1/script'));
  release();await (await saved).finished();
  await expect(page.getByRole('heading',{name:second.title,exact:true})).toBeVisible();
  await expect(page.getByLabel('剧本内容',{exact:true})).toHaveValue('第二个项目尚未保存的新内容');
});

test('storyboard generation waits for script approval before charging', async ({page}) => {
  await fixture(page,'storyboard');
  await page.route('**/api/projects/p1',route=>route.fulfill({json:{...project,status:'script_review',shots:[]}}));
  await page.reload();
  const p=panel(page,'storyboard');
  await expect(p.getByRole('button',{name:'智能生成',exact:true})).toBeDisabled();
  await expect(p.getByRole('status')).toContainText('请先在制作控制台确认剧本');
});
