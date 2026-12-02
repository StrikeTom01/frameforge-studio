import {test,expect,type Page} from '@playwright/test';
import {fileURLToPath} from 'node:url';
async function fixture(page:Page,bound=false){
  const shots=['s1','s2'].map((id,i)=>({id,project_id:'p',title:'镜头'+(i+1),description:'独立镜头内容',prompt:'提示词'+(i+1),camera:'前推',duration_sec:i?7:4,sort_order:i+1,status:'approved',created_at:'2026-12-02'}));
  const asset={id:'a2',url:'/media/offline-second.mp4',filename:'second.mp4',media_type:'video/mp4'};
  const image={id:'i2',url:'/media/offline-reference.png',filename:'reference.png',media_type:'image/png'};
  const project={id:'p',title:'逐镜制作离线验收',concept:'旅人走过木桥',genre:'短片',visual_style:'电影',aspect_ratio:'16:9',status:'ready_for_generation',script:'旅人走过木桥',revision:4,shots,assets:[asset,image],events:[],generation_settings:{duration_sec:4,resolution:'720P'}};
  let adoption:any=null;const posts:any[]=[];
  await page.addInitScript(()=>localStorage.setItem('frameforge:session',JSON.stringify({view:'studio',projectId:'p',tab:'storyboard'})));
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());if(url.origin!=='http://127.0.0.1:5189')return route.abort();
    const path=url.pathname;
    if(path.startsWith('/media/'))return route.fulfill({contentType:path.endsWith('.png')?'image/png':'video/mp4',path:fileURLToPath(new URL('../../backend/app/production/qa/'+(path.endsWith('.png')?'offline-image.png':'offline-clip.mp4'),import.meta.url))});
    if(!path.startsWith('/api/'))return route.continue();
    const body=route.request().postDataJSON();if(route.request().method()==='POST')posts.push({path,body});
    let data:any={};
    if(path==='/api/projects')data=[project];
    else if(path==='/api/projects/p')data=project;
    else if(path.endsWith('/production'))data={project_id:'p',project_revision:project.revision,shots:shots.map(s=>({shot_id:s.id,current_shot_version_id:'v'+s.id,blockers:[],reference_assets:s.id==='s2'&&bound?[image]:[],adoption:s.id==='s2'?adoption:null,candidates:s.id==='s2'?[{task_id:'t2',shot_version_id:'vs2',kind:'video',mode:'real',status:'completed',assets:[asset],eligible:true,invalid_reasons:[]}]:[{task_id:'t1',kind:'video',mode:'real',status:'running',assets:[],eligible:false,invalid_reasons:['任务尚未完成']}]}))};
    else if(path.endsWith('/adoptions')){adoption={id:'adopt-2',task_id:'t2',asset_id:'a2',valid:true,invalid_reasons:[],asset};data=adoption;}
    else if(path.endsWith('/visual-bindings'))data=bound?{id:'b2',version:2,digest:'exact-digest',stale:false,character_refs:[],references:[{asset_id:'i2',purpose:'first_frame'}]}:{id:null,version:0,stale:false,references:[]};
    else if(path.endsWith('/runs'))data={runs:[]};
    else if(path.endsWith('/generation-tasks'))data={tasks:[]};
    else if(path.endsWith('/capabilities'))data={providers:[{name:'minimax-h3',enabled:true}]};
    else if(path.endsWith('/models'))data={models:[]};
    else if(path.endsWith('/drafts'))data={drafts:[]};
    else if(path.endsWith('/characters'))data={characters:[]};
    else if(path.endsWith('/scenes'))data={scenes:[]};
    else if(path.endsWith('/generation-quote'))data={quote_id:'q2',estimated_rmb:1,maximum_rmb:2,expires_in_seconds:300};
    return route.fulfill({json:data});
  });
  await page.goto('/');return {posts,project};
}
test('real candidate belongs to second shot, explicit adoption, then load unbound shot',async({page},testInfo)=>{
  const {posts}=await fixture(page);const cards=page.locator('.shot-card');await expect(cards).toHaveCount(2);
  await expect(cards.nth(0).locator('video')).toHaveCount(0);await expect(cards.nth(1).locator('video')).toHaveAttribute('src','/media/offline-second.mp4');
  await expect.poll(()=>cards.nth(1).locator('video').evaluate((v:HTMLVideoElement)=>v.videoWidth)).toBe(320);
  await expect(page.getByText('示意占位 · 非生成画面')).toHaveCount(0);
  await cards.nth(1).getByRole('button',{name:'采用此完成版本'}).click();await expect(cards.nth(1).getByText(/已采用当前成片/)).toBeVisible();
  expect(posts[0].body).toEqual({task_id:'t2',asset_id:'a2',expected_revision:4,expected_shot_version_id:'vs2',expected_adoption_id:null});
  await cards.nth(1).getByRole('button',{name:'制作此镜头'}).click();
  await expect(page.getByLabel('视频提示词')).toHaveValue('提示词2；前推');await expect(page.getByLabel('视频时长')).toHaveValue('7');
  await page.getByRole('button',{name:'获取实时估价（不生成）'}).click();
  await expect.poll(()=>posts.some(p=>p.path.endsWith('/generation-quote'))).toBeTruthy();
  const quote=posts.find(p=>p.path.endsWith('/generation-quote'));expect(quote.body.parameters.shot_id).toBe('s2');expect(quote.body.parameters.binding_digest).toBeUndefined();
  expect(posts.filter(p=>p.path.endsWith('/generation-tasks'))).toHaveLength(0);
  await page.evaluate(()=>window.scrollTo(0,0));
  await page.screenshot({path:testInfo.outputPath('shot-production.png'),fullPage:true});
});
test('bound shot loads exact media purpose and immutable digest',async({page})=>{
  const {posts}=await fixture(page,true);await page.locator('.shot-card').nth(1).getByRole('button',{name:'制作此镜头'}).click();
  await expect(page.getByLabel('生成方式')).toHaveValue('first-frame');await expect(page.getByLabel('生成方式')).toBeDisabled();
  await page.getByRole('button',{name:'获取实时估价（不生成）'}).click();
  await expect.poll(()=>posts.length).toBe(1);expect(posts[0].body.parameters).toMatchObject({shot_id:'s2',binding_digest:'exact-digest',image_asset_ids:['i2'],duration_sec:7,mode:'first-frame'});
});
