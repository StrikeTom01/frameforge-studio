import {test as base, expect, type Page, type APIRequestContext, type Locator} from '@playwright/test';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';

const origin='http://127.0.0.1:8793';
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
const test=base.extend<{project:any; initialOrders:number}>({
  project:async({page,context,request},use,info)=>{
    expect(await(await request.get('/api/qa-isolation')).json()).toEqual({suite:'image-c11',temporary_data:true,external_network:false});
    const errors:string[]=[],external:string[]=[],forbidden:string[]=[];
    page.on('pageerror',e=>errors.push(e.message));
    await context.route('**/*',route=>{
      const req=route.request(),url=new URL(req.url());
      if(url.origin!==origin){external.push(req.url());return route.abort();}
      if(req.method()==='POST'&&(/\/generation-quote|\/runs(?:\/|$)|\/assist\//.test(url.pathname)||/\/generation-tasks$/.test(url.pathname))){forbidden.push(url.pathname);return route.abort();}
      return route.continue();
    });
    const response=await request.post('/api/projects',{data:{title:`独立图片QA ${info.title}`.slice(0,85),concept:'几何图形 FIXTURE，仅用于离线功能验证，不是AI质量验收'}});
    expect(response.status()).toBe(201);const p=await response.json();
    await page.addInitScript(({id,origin})=>{if(location.origin===origin)localStorage.setItem('frameforge:session',JSON.stringify({view:'studio',projectId:id,tab:'design'}));},{id:p.id,origin});
    await use(p);
    expect(errors).toEqual([]);expect(external).toEqual([]);expect(forbidden).toEqual([]);
    const events=await(await request.get('/api/qa-events')).json();expect(events.blocked).toEqual([]);
    await info.attach('independent-image-boundary',{body:JSON.stringify({origin,project_id:p.id,errors,external,forbidden,blocked:events.blocked}),contentType:'application/json'});
  },
  initialOrders:async({request},use)=>{await use((await(await request.get('/api/qa-events')).json()).orders);},
});

async function catalog(request:APIRequestContext,pid:string){return (await(await request.get(`/api/projects/${pid}/visual-assets`)).json()).entities;}
async function entity(page:Page,request:APIRequestContext,pid:string,kind:'角色'|'场景'|'风格'){
  await page.goto('/');await expect(page.getByTestId('design-workspace')).toBeVisible();
  await page.getByRole('tab',{name:new RegExp(`^${kind}`)}).click();
  const name=`${kind} FIXTURE`;
  await page.getByLabel(`创建${kind}名称`,{exact:true}).fill(name);
  await page.getByRole('button',{name:`新建${kind}`,exact:true}).click();
  await expect(page.getByTestId('image-generation-panel')).toBeVisible();
  return (await catalog(request,pid)).find((e:any)=>e.name===name);
}
async function exactImage(img:Locator,request:APIRequestContext,url:string,hash:string){
  await expect(img).toHaveAttribute('src',url);
  await expect.poll(()=>img.evaluate((el:HTMLImageElement)=>el.complete&&el.naturalWidth===512&&el.naturalHeight===512)).toBe(true);
  const response=await request.get(url);expect(response.ok()).toBe(true);expect(sha(await response.body())).toBe(hash);
}
async function generate(page:Page,request:APIRequestContext,pid:string,initialOrders:number){
  const panel=page.getByTestId('image-generation-panel');
  await panel.getByLabel('图像画面描述',{exact:true}).fill('几何立方体、柔和蓝色与白色，标记FIXTURE，不含真人。');
  await panel.getByRole('button',{name:'智能生成',exact:true}).click();
  await expect(panel.getByLabel('图片生成确认')).toBeVisible();
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders);
  await panel.getByLabel('确认本次费用',{exact:true}).check();
  const submitted=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(`/projects/${pid}/visual-assets/image-tasks`));
  await panel.getByRole('button',{name:'确认生成',exact:true}).click();
  const response=await submitted;expect([200,201]).toContain(response.status());const task=await response.json();
  await panel.getByRole('button',{name:'刷新原任务',exact:true}).click();
  await expect(panel.getByRole('button',{name:'采用为新版本',exact:true})).toBeEnabled({timeout:20000});
  const saved=await(await request.get(`/api/projects/${pid}/generation-tasks/${task.id}`)).json();
  expect(saved.status).toBe('completed');expect(saved.kind).toBe('image');expect(saved.result.outputs).toHaveLength(1);
  const output=saved.result.outputs[0];expect(output.state).toBe('available');expect(output.adopted_version_ids).toEqual([]);
  await exactImage(panel.locator('.image-candidates img'),request,output.preview_url,output.sha256);
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders+1);
  return {task:saved,output,panel};
}

test('TaskCenter image decode/download hash opens correct design project; image never becomes video version',async({page,request,project,initialOrders},info)=>{
  await entity(page,request,project.id,'角色');
  const {output}=await generate(page,request,project.id,initialOrders);
  await page.locator('.global-nav').getByRole('button',{name:'任务',exact:true}).click();
  await page.getByLabel('筛选任务项目').selectOption(project.id);
  const card=page.locator('.task-result');await expect(card).toHaveCount(1);
  await exactImage(card.getByAltText('图像生成任务成果'),request,output.preview_url,output.sha256);
  const downloadEvent=page.waitForEvent('download');await card.getByRole('link',{name:'下载图片',exact:true}).click();
  const download=await downloadEvent;expect(await download.failure()).toBeNull();expect(sha(await readFile((await download.path())!))).toBe(output.sha256);
  await expect(card.getByRole('link',{name:'下载视频'})).toHaveCount(0);
  await card.getByRole('button',{name:'打开项目',exact:true}).click();
  await expect(page.getByTestId('design-workspace')).toBeVisible();await expect(page.locator('.studio-head h1')).toHaveText(project.title);
  await page.locator('.work-tabs').getByRole('button',{name:'视频创作',exact:true}).click();
  await expect(page.locator('.real-video-output').getByText('从一个镜头开始',{exact:true})).toBeVisible();
  await expect(page.getByLabel('视频版本列表').getByRole('button')).toHaveCount(0);
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders+1);
  await info.attach('download-proof',{body:JSON.stringify({project_id:project.id,asset_id:output.asset_id,sha256:output.sha256}),contentType:'application/json'});
  await page.screenshot({path:info.outputPath('image-excluded-from-video.png'),fullPage:true});
});

for(const [kind,slot,preview] of [['场景','main','场景预览'],['风格','reference','风格预览']] as const){
  test(`${kind} candidate explicit adoption creates unapproved version; reload preserves exact asset`,async({page,request,project,initialOrders},info)=>{
    const e=await entity(page,request,project.id,kind);
    const {output,panel,task}=await generate(page,request,project.id,initialOrders);
    expect((await catalog(request,project.id))[0].versions).toHaveLength(0);
    await panel.getByRole('button',{name:'采用为新版本',exact:true}).click();await expect(panel.getByText(/已采用为 V1/)).toBeVisible();
    const saved=(await catalog(request,project.id)).find((x:any)=>x.id===e.id);expect(saved.versions).toHaveLength(1);
    const v=saved.versions[0];expect(v.approved).toBe(false);expect(v.slots[slot]).toBe(output.asset_id);
    // Scene explicitly freezes its variant; a new style has no variant in ImageTarget and uses the API default.
    expect(task.parameters.target.variant_key).toBe(kind==='场景'?'base':null);
    expect(v.variant_key).toBe(kind==='场景'?'base':'default');
    await exactImage(page.getByAltText(preview,{exact:true}),request,v.slot_assets[slot].url,output.sha256);
    await page.reload();await page.getByRole('tab',{name:new RegExp(`^${kind}`)}).click();await page.getByRole('button',{name:e.name,exact:true}).click();
    await expect(page.getByLabel('查看资产版本')).toHaveValue(v.id);
    await exactImage(page.getByAltText(preview,{exact:true}),request,v.slot_assets[slot].url,output.sha256);
    expect((await catalog(request,project.id)).find((x:any)=>x.id===e.id).versions).toEqual(saved.versions);
    const readback=await(await request.get(`/api/projects/${project.id}/generation-tasks/${task.id}`)).json();expect(readback.result.outputs[0].adopted_version_ids).toEqual([v.id]);
    expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders+1);
    await page.screenshot({path:info.outputPath(`adopted-${slot}.png`),fullPage:true});
  });
}

test('real adoption 409 preserves candidate, current version and explicit retry ability',async({page,request,project,initialOrders},info)=>{
  const e=await entity(page,request,project.id,'角色');const {task,output,panel}=await generate(page,request,project.id,initialOrders);
  const concurrent=await request.post(`/api/projects/${project.id}/visual-assets/entities/${e.id}/versions`,{data:{expected_version:0,description:'并发手动保存版本，不得被迟到候选覆盖',slots:{},variant_key:'base',attributes:{}}});
  expect(concurrent.status()).toBe(201);const before=await catalog(request,project.id);
  const responseEvent=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(`/image-tasks/${task.id}/adopt`));
  await panel.getByRole('button',{name:'采用为新版本',exact:true}).click();expect((await responseEvent).status()).toBe(409);
  await expect(panel.getByRole('alert')).toBeVisible();await expect(panel.getByRole('button',{name:'采用为新版本',exact:true})).toBeEnabled();
  await expect(panel.getByLabel('图片候选历史')).toHaveValue(task.id);await exactImage(panel.locator('.image-candidates img'),request,output.preview_url,output.sha256);
  expect(await catalog(request,project.id)).toEqual(before);
  const readback=await(await request.get(`/api/projects/${project.id}/generation-tasks/${task.id}`)).json();expect(readback.result.outputs[0]).toEqual(output);
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders+1);
  await info.attach('conflict-proof',{body:JSON.stringify({status:409,task_id:task.id,entity_id:e.id,candidate:output,current_versions:before}),contentType:'application/json'});
  await page.screenshot({path:info.outputPath('adoption-409-candidate-retained.png'),fullPage:true});
});

test('definitive image submit 409 plus receipt404 unlocks pending and permits a fresh quote',async({page,request,project,initialOrders},info)=>{
  const asset=await entity(page,request,project.id,'角色'),panel=page.getByTestId('image-generation-panel');
  await panel.getByLabel('图像画面描述',{exact:true}).fill('蓝色几何角色 FIXTURE 正面图');
  await panel.getByRole('button',{name:'智能生成',exact:true}).click();await expect(panel.getByLabel('图片生成确认')).toBeVisible();
  const before=await(await request.get(`/api/projects/${project.id}`)).json();
  const changed=await request.put(`/api/projects/${project.id}/script`,{data:{script:'FIXTURE 并发修改剧本内容使原图片报价失效，不调用模型。'}});
  expect(changed.status()).toBe(200);expect((await changed.json()).revision).toBeGreaterThan(before.revision);
  const lookups:Array<{url:string;status:number}>=[];page.on('response',r=>{if(r.url().includes('/image-requests/'))lookups.push({url:r.url(),status:r.status()});});
  await panel.getByLabel('确认本次费用',{exact:true}).check();
  const rejected=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(`/projects/${project.id}/visual-assets/image-tasks`));
  await panel.getByRole('button',{name:'确认生成',exact:true}).click();const response=await rejected;expect(response.status()).toBe(409);
  const requestId=response.request().postDataJSON().request_id;
  expect((await request.get(`/api/projects/${project.id}/visual-assets/image-requests/${requestId}`)).status()).toBe(404);
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders);
  expect((await(await request.get(`/api/projects/${project.id}/generation-tasks`)).json()).tasks).toEqual([]);
  await info.attach('definitive-rejection-before-unlock',{body:JSON.stringify({request_id:requestId,submit_status:409,receipt_status:404,pending:await page.evaluate(k=>localStorage.getItem(k),`frameforge:image-request:${project.id}:${asset.id}`),lookups}),contentType:'application/json'});
  await expect(panel.getByRole('button',{name:'智能生成',exact:true})).toBeEnabled();
  await expect(panel.locator('.image-pending')).toHaveCount(0);await expect(panel.getByLabel('图片生成确认')).toHaveCount(0);
  expect(lookups.some(x=>x.url.endsWith(requestId)&&x.status===404)).toBe(true);
  expect(await page.evaluate(k=>localStorage.getItem(k),`frameforge:image-request:${project.id}:${asset.id}`)).toBeNull();
  // Refresh reads the changed project revision; only a new explicit quote+confirmation creates an order.
  await page.reload();await page.getByRole('button',{name:asset.name,exact:true}).click();
  const {task}=await generate(page,request,project.id,initialOrders);expect(task.client_request_id).not.toBe(requestId);
  expect((await(await request.get(`/api/projects/${project.id}/generation-tasks`)).json()).tasks).toHaveLength(1);
});

test('recovered image errors are collapsed but auditable; current failure stays visible (presentation fixture)',async({page,request,project,initialOrders},info)=>{
  const asset=await entity(page,request,project.id,'角色');
  // Presentation-only GET records. No synthetic failure/success is written to the real database.
  const common={project_id:project.id,kind:'image',mode:'real',provider:'FIXTURE presentation only',attempt:1,created_at:'2026-11-21T00:00:00Z',can_retry:false,result:{outputs:[]},parameters:{target:{entity_id:asset.id,kind:'character',slot:'front'}}};
  const historical='FIXTURE此前下载中断，之后已恢复',current='FIXTURE当前仍下载失败';
  const records=[{...common,id:'recovered-fixture',status:'completed',errors:[{code:'PRIOR_DOWNLOAD',message:historical}]},{...common,id:'failed-fixture',status:'failed',errors:[{code:'CURRENT_DOWNLOAD',message:current}]}];
  await page.route(`**/api/projects/${project.id}/generation-tasks`,route=>route.request().method()==='GET'?route.fulfill({json:{tasks:records}}):route.fallback());
  await page.reload();await page.getByRole('button',{name:asset.name,exact:true}).click();
  const panel=page.getByTestId('image-generation-panel');
  await panel.getByLabel('图片候选历史').selectOption('recovered-fixture');
  const history=panel.locator('details.task-error-history');await expect(history.locator('summary')).toHaveText('已恢复 · 查看此前错误记录（1）');
  await expect(panel.getByText(`PRIOR_DOWNLOAD: ${historical}`,{exact:true})).toBeHidden();
  await history.locator('summary').click();await expect(panel.getByText(`PRIOR_DOWNLOAD: ${historical}`,{exact:true})).toBeVisible();
  await panel.getByLabel('图片候选历史').selectOption('failed-fixture');
  await expect(panel.locator('details.task-error-history')).toHaveCount(0);await expect(panel.getByText(`CURRENT_DOWNLOAD: ${current}`,{exact:true})).toBeVisible();
  await page.locator('.global-nav').getByRole('button',{name:'任务',exact:true}).click();await page.getByLabel('筛选任务项目').selectOption(project.id);
  const cards=page.locator('.task-result');await expect(cards).toHaveCount(2);
  const recovered=cards.filter({has:page.locator('.section-head').getByText('completed',{exact:true})});
  const failed=cards.filter({has:page.locator('.section-head').getByText('failed',{exact:true})});
  await expect(recovered.getByText(`PRIOR_DOWNLOAD: ${historical}`,{exact:true})).toBeHidden();
  await recovered.locator('summary').click();await expect(recovered.getByText(`PRIOR_DOWNLOAD: ${historical}`,{exact:true})).toBeVisible();
  await expect(failed.locator('details.task-error-history')).toHaveCount(0);await expect(failed.getByText(`CURRENT_DOWNLOAD: ${current}`,{exact:true})).toBeVisible();
  expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders);
  expect((await(await request.get(`/api/projects/${project.id}/generation-tasks`)).json()).tasks).toEqual([]);
  await info.attach('error-presentation-scope',{body:JSON.stringify({stub:'task-list GET only',real_recovery_verified:false,records}),contentType:'application/json'});
  await page.screenshot({path:info.outputPath('recovered-and-current-errors.png'),fullPage:true});
});

test('delayed real all-project task response cannot overwrite a newer empty-project filter',async({page,request,project,initialOrders},info)=>{
  await entity(page,request,project.id,'角色');const {task}=await generate(page,request,project.id,initialOrders);
  const made=await request.post('/api/projects',{data:{title:'QA EMPTY FILTER FIXTURE',concept:'空项目用于隔离任务筛选竞态，无生成调用'}});expect(made.status()).toBe(201);const empty=await made.json();
  await page.reload();await expect(page.getByTestId('design-workspace')).toBeVisible();
  let release!:()=>void,entered!:()=>void;
  const gate=new Promise<void>(r=>{release=r;}),captured=new Promise<void>(r=>{entered=r;});
  await page.route(`**/api/projects/${project.id}/generation-tasks`,async route=>{
    const response=await route.fetch();expect(response.status()).toBe(200);expect((await response.json()).tasks.some((t:any)=>t.id===task.id)).toBe(true);
    entered();await gate;await route.fulfill({response});
  },{times:1});
  try {
    await page.locator('.global-nav').getByRole('button',{name:'任务',exact:true}).click();await captured;
    const filter=page.getByLabel('筛选任务项目');await filter.selectOption(empty.id);
    await expect(page.getByRole('button',{name:'刷新任务',exact:true})).toBeEnabled();await expect(page.locator('.task-result')).toHaveCount(0);
    const delivered=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/generation-tasks`));release();const old=await delivered;await old.finished();
    await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    await expect(filter).toHaveValue(empty.id);await expect(page.locator('.task-result')).toHaveCount(0);
    await expect(page.getByText('还没有生成任务。请打开项目，完成内容审核后开始视频创作。',{exact:true})).toBeVisible();
    expect((await(await request.get(`/api/projects/${project.id}/generation-tasks`)).json()).tasks.map((t:any)=>t.id)).toEqual([task.id]);
    expect((await(await request.get(`/api/projects/${empty.id}/generation-tasks`)).json()).tasks).toEqual([]);
    expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders+1);
    await info.attach('late-all-filter-proof',{body:JSON.stringify({delayed_project:project.id,selected_project:empty.id,task_id:task.id,delayed_status:old.status(),business_response_stub:false}),contentType:'application/json'});
    await page.screenshot({path:info.outputPath('late-all-filter-preserved.png'),fullPage:true});
  } finally {release();}
});

test('legacy task without kind remains video; image and dry-run are filtered (GET compatibility fixture)',async({page,request,project,initialOrders},info)=>{
  // Only the task-list GET is stubbed; this is a client compatibility test, not backend persistence evidence.
  const common={project_id:project.id,mode:'real',status:'failed',created_at:'2026-11-21T00:00:00Z',result:{},errors:[],can_retry:false,attempt:1};
  const tasks=[{...common,id:'legacy',parameters:{prompt:'LEGACY VIDEO'}},{...common,id:'explicit',kind:'video',parameters:{prompt:'EXPLICIT VIDEO'}},{...common,id:'image',kind:'image',parameters:{prompt:'IMAGE MUST NOT APPEAR'}},{...common,id:'dry',kind:'video',mode:'dry_run',parameters:{prompt:'DRY MUST NOT APPEAR'}}];
  let gets=0;await page.route(`**/api/projects/${project.id}/generation-tasks`,route=>{if(route.request().method()!=='GET')return route.fallback();gets++;return route.fulfill({json:{tasks}});});
  await page.goto('/');await page.locator('.work-tabs').getByRole('button',{name:'视频创作',exact:true}).click();
  const list=page.getByLabel('视频版本列表');await expect(list.getByRole('button')).toHaveCount(2);
  await expect(list.getByText('LEGACY VIDEO',{exact:true})).toBeVisible();await expect(list.getByText('EXPLICIT VIDEO',{exact:true})).toBeVisible();
  await expect(list.getByText('IMAGE MUST NOT APPEAR')).toHaveCount(0);await expect(list.getByText('DRY MUST NOT APPEAR')).toHaveCount(0);
  await list.getByRole('button').filter({hasText:'LEGACY VIDEO'}).click();await expect(page.locator('.real-video-output').getByText('任务号：legacy',{exact:true})).toBeVisible();
  expect(gets).toBeGreaterThan(0);expect((await(await request.get('/api/qa-events')).json()).orders).toBe(initialOrders);
  expect((await(await request.get(`/api/projects/${project.id}/generation-tasks`)).json()).tasks).toEqual([]);
  await info.attach('compatibility-scope',{body:JSON.stringify({stub:'task-list GET only',backend_generation:false,kind_missing_supported:true}),contentType:'application/json'});
});
