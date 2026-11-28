/** FrameForge Studio V0.1 — dependency-free client, backed by FastAPI. */
const I = {
  home:'<path d="m3 10 9-7 9 7v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 21v-8h6v8"/>',
  layers:'<rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/>',
  film:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 16h4M17 8h4M17 16h4"/>',
  folder:'<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  spark:'<path d="m12 3 1.9 6.1L20 11l-6.1 1.9L12 19l-1.9-6.1L4 11l6.1-1.9zM20 18l.6 1.4L22 20l-1.4.6L20 22l-.6-1.4L18 20l1.4-.6z"/>',
  chevron:'<path d="m9 18 6-6-6-6"/>',
  send:'<path d="m22 2-7 20-4-9-9-4zM22 2 11 13"/>',
  check:'<path d="m20 6-11 11-5-5"/>',
  lock:'<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  sliders:'<path d="M4 7h16M4 17h16M8 3v8M16 13v8"/>',
  image:'<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
  layout:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 9v12"/>',
  edit:'<path d="m16 5 3 3M3 21l4.5-1 12-12a2 2 0 0 0-3-3L4.5 17z"/>',
  play:'<path d="m8 5 12 7-12 7z"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  close:'<path d="M18 6 6 18M6 6l12 12"/>',
  download:'<path d="M12 3v12m-4-4 4 4 4-4M5 17v4h14v-4"/>',
  trash:'<path d="M4 7h16M10 7V4h4v3M6 7l1 14h10l1-14M10 11v6M14 11v6"/>',
  zoomin:'<circle cx="10" cy="10" r="7"/><path d="M21 21l-6-6M10 7v6M7 10h6"/>',
  zoomout:'<circle cx="10" cy="10" r="7"/><path d="M21 21l-6-6M7 10h6"/>',
  grid:'<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>',
  type:'<path d="M4 6V4h16v2M12 4v16M8 20h8"/>',
  wand:'<path d="m4 20 12-12 4 4-12 12M14 4l1-2M19 6l3-1M20 14l2 2M4 8 2 7"/>',
  eye:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  more:'<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
};
function icon(n,size=18){return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${I[n]||I.spark}</svg>`}
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function short(s,n=55){return s?.length>n?s.slice(0,n)+'…':s||''}
const stages={draft:'创意规划',script_review:'待审核剧本',storyboard_review:'待审核分镜',ready_for_generation:'准备生成'};
const stageIdx={draft:0,script_review:1,storyboard_review:2,ready_for_generation:3};
const state={view:'home',tab:'canvas',projects:[],project:null,error:'',modal:null,shotId:null,selected:'script',genre:'动画短片',idea:'',draftScript:null,zoom:.70,tx:5,ty:8,positions:{},dragging:null,toastTimer:null,notesDraft:''};
const app=document.getElementById('app');
async function req(path,opts={}){
  const options={...opts};if(opts.body && !(opts.body instanceof FormData)){options.body=JSON.stringify(opts.body);options.headers={...(opts.headers||{}),'Content-Type':'application/json'}}
  let response;try{response=await fetch('/api'+path, options)}catch(e){throw new Error('无法连接后端，请确认 FastAPI 服务已启动')}
  if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(data.detail instanceof Array? data.detail.map(x=>x.msg).join('; '):data.detail||`请求失败 (${response.status})`)}
  return response.status===204?null:response.json();
}
async function safe(fn){try{state.error='';await fn()}catch(e){state.error=e.message||String(e);render()}}
function toast(message){document.querySelector('.toast')?.remove();const el=document.createElement('div');el.className='toast';el.textContent=message;document.body.append(el);clearTimeout(state.toastTimer);state.toastTimer=setTimeout(()=>el.remove(),3500)}
async function refreshProjects(){state.projects=await req('/projects')}
async function openProject(id,tab='canvas'){
  state.project=await req('/projects/'+id);state.tab=tab;state.view='studio';state.draftScript=null;state.selected='script';state.zoom=.70;state.tx=5;state.ty=8;
  state.positions=loadPositions(id);render();
}
function loadPositions(id){try{return JSON.parse(localStorage.getItem('frameforge:positions:'+id)||'{}')}catch{return {}}}
async function updateProject(p){state.project=p;await refreshProjects();render()}
function sidebar(){const nav=[['home','home','创作首页'],['studio','layers','AI 创作工作台'],['library','folder','我的素材']];return `<aside class="sidebar">
    <div class="brand"><span class="brand-mark">F</span><span>frameforge<small>AI CREATIVE STUDIO</small></span></div>
    <div class="nav-label">工作空间</div>${nav.map(([key,ic,label])=>`<button class="side-link ${state.view===key?'active':''}" data-action="nav" data-id="${key}">${icon(ic)}<span>${label}</span>${state.view===key?'<span class="arrow">›</span>':''}</button>`).join('')}
    <button class="side-link" data-action="new">${icon('plus')}<span>新建项目</span></button>
    <hr/><div class="nav-label">最近的项目</div>${state.projects.slice(0,4).map(p=>`<button class="project-shortcut" data-action="open" data-id="${esc(p.id)}">${esc(short(p.title,20))}</button>`).join('')}
    <div class="side-bottom"><div class="icon-gem">${icon('spark',21)}</div><div class="small-title">从灵感，到好故事。</div><p>先让创意、剧本和分镜真正跑通，再逐步解锁多 Agent 视频生产。</p></div>
    <div class="user-pill"><div class="avatar">F</div><div><strong>Local Creator</strong><small>V0.1 · 本地演示</small></div></div>
  </aside>`}
function topbar(){return `<header class="topbar"><div class="crumb"><span>工作空间</span><span class="slash">/</span><strong>${state.view==='home'?'创作首页':state.view==='library'?'素材库':esc(short(state.project?.title||'创作工作台',30))}</strong></div>
  <div class="top-actions"><span class="pill warn"><span class="dot"></span>DEMO MODE · 未接入生成模型</span><button class="icon-btn" aria-label="项目说明" data-action="about">${icon('info')}</button><button class="primary-btn" data-action="new">${icon('plus')} 新建项目</button></div></header>`}
function projectCard(p,i){return `<article class="project-card" role="button" tabindex="0" data-action="open" data-id="${esc(p.id)}">
 <div class="cover ${i%3===1?'art2':i%3===2?'art3':''}"><div class="orb"></div><span class="time">${esc(p.aspect_ratio)}</span><span class="cover-mark">FRAME ${String(i+1).padStart(2,'0')}</span></div>
 <div class="project-meta"><strong>${esc(p.title)}</strong><div class="meta-tags"><span class="purple">${esc(stages[p.status]||p.status)}</span><span>${esc(p.genre)}</span><span>${p.shot_count||0} 个分镜</span></div></div></article>`}
function home(){return `<div class="body"><section class="hero">
 <span class="hero-badge">${icon('spark',14)} 一个想法，就是一部作品的开始</span>
 <h1>每个灵感，<br/><em>都值得被看见。</em></h1>
 <p>从一句话的灵感，到结构化剧本与镜头规划。你的 AI 视频导演工作台，从这里开始。</p>
 <div class="idea-box"><textarea id="quickIdea" placeholder="例如：一只迷路的机器人，在雨夜的城市寻找最后一家咖啡馆……" maxlength="3000">${esc(state.idea)}</textarea>
 <div class="idea-actions"><span class="tiny-label">${icon('wand')} 先建立创作项目，再生成演示剧本</span><button class="primary-btn" data-action="quick-create">开始创作 ${icon('chevron')}</button></div></div>
 </section>
 <div class="section-head"><h2>选择你的创作方向</h2><span class="subtle">灵感不设限</span></div>
 <div class="genre-list">${['动画短片','短剧 / 故事','广告 / 品牌','电商视频','社交媒体','音乐 MV'].map(g=>`<button class="genre ${state.genre===g?'active':''}" data-action="genre" data-id="${esc(g)}">${esc(g)}</button>`).join('')}</div>
 <div class="section-head"><h2>继续你的创作 <span class="count">${state.projects.length} 个项目</span></h2><button class="ghost-btn" data-action="new">${icon('plus',14)} 新项目</button></div>
 <div class="project-grid">${state.projects.length?state.projects.map(projectCard).join(''):`<div class="empty-state">${icon('folder')}<h3>还没有项目</h3><p>点击「开始创作」创建第一个视频项目。</p></div>`}</div>
 <div class="welcome-strip"><div><strong>✦ &nbsp; 原型当前支持真实的数据编辑与保存</strong><p>剧本草案与分镜样例由规则模板创建，并非 AI 视频生成。下一阶段将接入 LangGraph。</p></div><button class="secondary-btn" data-action="about">查看当前能力 ${icon('chevron')}</button></div>
 ${footer()}</div>`}
function footer(){return `<footer class="footer"><span>© 2026 FrameForge Studio · 独立学习项目</span><span><b>LOCAL FIRST</b> &nbsp; / &nbsp; P1 · Workflow Foundation</span></footer>`}
function progress(){const p=state.project,idx=stageIdx[p.status]||0;const names=[['创意输入','创作 Brief'],['剧本设计','Script Review'],['智能分镜','Storyboard'],['视频生成','Model Integration']];return `<div class="stage-rail">${names.map(([name,desc],i)=>`<div class="stage-box ${i<idx?'done':i===idx?'current':''}"><div class="stage-dot">${i<idx?icon('check',15):i+1}</div><div><strong>${name}</strong><small>${i===idx?'当前阶段':i<idx?'已完成':desc}</small></div></div>`).join('')}</div>`}
const defaults={brief:[35,300],script:[290,95],art:[290,380],storyboard:[545,235],render:[800,235]};
const nodeData={
 brief:['创意 Brief','Creative Brief','你的项目主题与创作设定','spark','green'],
 script:['剧本编排','Script Agent','故事结构、人物、对白与叙事节奏','type',''],
 art:['角色 / 风格','Art Director','角色设定与风格资产（P2）','image','orange'],
 storyboard:['分镜规划','Storyboard Agent','镜头、时长、运动和生成提示词','layout','blue'],
 render:['视频生成','Video Pipeline','模型调用、音效和最终合成（P3/P4）','film','']
};
function nodeStatus(node){const s=state.project.status;
 if(node==='brief')return ['已保存','done'];
 if(node==='script')return s==='draft'?['等待开始','pending']:['已创建','done'];
 if(node==='art')return ['下一阶段','locked'];
 if(node==='storyboard')return s==='draft'||s==='script_review'?['等待剧本','locked']:['已有 '+state.project.shots.length+' 个镜头',s==='storyboard_review'?'pending':'done'];
 return s==='ready_for_generation'?['等待接入模型','pending']:['尚未解锁','locked'];
}
function xy(n){return state.positions[n]||defaults[n]}
function edge(from,to,locked=false){const [x,y]=xy(from),[x2,y2]=xy(to), sx=x+234,sy=y+77,ex=x2,ey=y2+77, mid=(ex-sx)*.5;return `<path class="${locked?'locked':''}" d="M ${sx} ${sy} C ${sx+mid} ${sy}, ${ex-mid} ${ey}, ${ex} ${ey}"/>`}
function edges(){return `<svg class="edge-layer" viewBox="0 0 1430 750" aria-hidden="true">${edge('brief','script')}${edge('brief','art',true)}${edge('script','storyboard')}${edge('art','storyboard',true)}${edge('storyboard','render',true)}</svg>`}
function graphNode(n){let [title,type,desc,ic,col]=nodeData[n];const [x,y]=xy(n),[label,status]=nodeStatus(n);return `<div class="graph-node ${state.selected===n?'selected':''} ${status==='locked'?'locked':''}" style="left:${x}px;top:${y}px" data-node="${n}" tabindex="0" role="button" aria-label="查看${title}节点">
 <div class="node-head"><div class="node-icon ${col}">${icon(ic,17)}</div><div><div class="node-title">${title}</div><div class="node-type">${type}</div></div></div><div class="node-desc">${desc}</div>
 <div class="node-foot"><span><span class="tag-dot ${status}"></span>${esc(label)}</span>${icon('more',15)}</div></div>`}
function canvas(){return `<div class="canvas-window" id="canvasWindow"><div class="canvas-graph" id="graph" style="transform:translate(${state.tx}px,${state.ty}px) scale(${state.zoom})">${edges()}${Object.keys(defaults).map(graphNode).join('')}</div>
 <div class="canvas-tools"><button title="缩小" data-action="zoom-out">−</button><span class="zoom-num">${Math.round(state.zoom*100)}%</span><button title="放大" data-action="zoom-in">+</button><button title="重置画布" data-action="reset-view">${icon('grid',15)}</button></div><div class="canvas-watermark">DRAG TO ARRANGE · CANVAS V0.1</div></div>
 <div class="flow-hint">${icon('info')} 节点可以拖拽，点击可查看详情。当前流程为可操作的工程原型；视频渲染尚未接入。</div>`}
function scriptEditor(){const p=state.project,content=state.draftScript??p.script;return `<div class="editor-wrap">
 <div class="editor-header"><div><h2>剧本工作区</h2><p>修改内容后点击保存。修改剧本将重置下游分镜审批，避免使用过期素材。</p></div><button class="secondary-btn" data-action="save-script">${icon('check')} 保存剧本</button></div>
 <textarea id="scriptEditor" class="script-textarea" placeholder="在这里编写你的剧本。也可以返回画布，使用规则模板生成演示草案。">${esc(content)}</textarea>
 <div class="small-note">${icon('info',13)} 由创意简报生成的草案只是演示模板，不是大模型输出。</div></div>`}
function storyboard(){const p=state.project;return `<div class="editor-wrap"><div class="editor-header"><div><h2>分镜工作区</h2><p>镜头信息会保存到本地数据库，支持逐条编辑和重新审批。</p></div><button class="secondary-btn" data-action="add-shot" ${stageIdx[p.status]<2?'disabled':''}>${icon('plus')} 添加镜头</button></div>
 ${p.shots.length?`<div class="shot-grid">${p.shots.map((shot,i)=>`<article class="shot-card"><div class="shot-art"><span class="scene-placeholder">${['◈','✧','◇','◎'][i%4]}</span><span class="scene-num">SHOT ${String(i+1).padStart(2,'0')}</span><span class="scene-caption">示意占位 · 非生成画面</span></div><div class="shot-data"><strong>${esc(shot.title)}</strong><p>${esc(short(shot.description,86))}</p><div class="meta-tags"><span>${shot.duration_sec}s</span><span>${esc(shot.camera||'未指定')}</span></div><button class="ghost-btn" data-action="edit-shot" data-id="${esc(shot.id)}">${icon('edit',13)} 编辑分镜</button></div></article>`).join('')}</div>`:
 `<div class="empty-state">${icon('layout')}<h3>分镜尚未创建</h3><p>请先编辑并确认剧本，系统会创建四个可编辑的演示镜头。</p></div>`}
 </div>`}
function assets(){const p=state.project;return `<div class="body"><div class="eyebrow">PROJECT ASSETS</div><h1 class="page-title">项目素材库</h1><p class="subtle">本地保存的图片、视频和音频参考素材。暂不支持跨项目复用与云存储。</p>
 ${p?`<div class="library-toolbar"><span class="subtle">${esc(p.title)} · ${p.assets.length} 个素材</span><label class="primary-btn" for="assetFile">${icon('plus')} 上传素材</label><input id="assetFile" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,audio/mpeg,audio/wav" hidden /></div>
 ${p.assets.length?`<div class="asset-grid">${p.assets.map(a=>`<article class="asset-card"><div class="asset-preview">${a.media_type.startsWith('image/')?`<img src="${esc(a.url)}" alt="${esc(a.filename)}"/>`:a.media_type.startsWith('video/')?`<video src="${esc(a.url)}" muted controls></video>`:icon('film',35)}</div><div class="asset-caption"><strong>${esc(a.filename)}</strong><span>${esc(a.media_type)} · ${(a.size_bytes/1024).toFixed(1)} KB</span></div></article>`).join('')}</div>`:`<div class="empty-state">${icon('folder')}<h3>暂时没有素材</h3><p>上传参考图、样片或音频，为后续多 Agent 制作做准备。</p></div>`}`:
 `<div class="empty-state">${icon('folder')}<h3>请先打开项目</h3><p>每个项目拥有独立的素材空间。</p><button class="primary-btn" data-action="new">新建项目</button></div>`}
 ${footer()}</div>`}
function workflowActions(){const s=state.project.status;
 if(s==='draft')return `<button class="primary-btn" data-action="demo-script">${icon('spark')} 创建演示剧本</button><button class="secondary-btn" data-action="tab" data-id="script">${icon('edit')} 手写剧本</button>`;
 if(s==='script_review')return `<button class="primary-btn" data-action="approve-script">${icon('check')} 确认剧本，生成分镜</button><button class="secondary-btn" data-action="tab" data-id="script">${icon('edit')} 编辑剧本</button>`;
 if(s==='storyboard_review')return `<button class="primary-btn" data-action="approve-board">${icon('check')} 确认分镜</button><button class="secondary-btn" data-action="tab" data-id="storyboard">${icon('layout')} 编辑镜头</button>`;
 return `<button class="secondary-btn" disabled>${icon('lock')} 下一阶段：接入视频模型</button><button class="secondary-btn" data-action="tab" data-id="storyboard">查看已确认分镜</button>`;
}
function inspector(){const p=state.project;const selected=nodeData[state.selected]||nodeData.script;const events=p.events.slice(0,4);
 return `<aside class="work-card inspector"><div class="inspector-head"><div class="director">✦</div><div><strong>创作导演台</strong><span>流程状态与人工审批</span></div><span class="online" title="本地服务运行中"></span></div>
 <div class="inspector-scroll"><div class="agent-msg"><div class="msg-label">${icon('spark',13)} 工作流向导</div>
 ${p.status==='draft'?`创意简报已保存。你可以<span style="color:#e7d8ff">手写剧本</span>，或从固定模板创建一个用于测试的剧本草案。`:
 p.status==='script_review'?`剧本草案已经准备好。请逐段检查故事、角色与对白，确认后才进入分镜阶段。`:
 p.status==='storyboard_review'?`当前有 <strong>${p.shots.length}</strong> 个镜头，建议检查运镜、时长与生成提示词，然后人工确认。`:
 `创意、剧本和分镜审批已经完成。下一阶段将接入实际的图像/视频生成任务，当前尚不能导出成片。`}</div>
 <div class="inspector-title">当前选中 · ${esc(selected[0])}</div><div class="detail-row"><span>节点类型</span><strong>${esc(selected[1])}</strong></div><div class="detail-row"><span>项目阶段</span><strong>${esc(stages[p.status])}</strong></div><div class="detail-row"><span>剧本版本</span><strong>Rev ${p.revision}</strong></div><div class="detail-row"><span>分镜数量</span><strong>${p.shots.length}</strong></div>
 <div class="inspector-actions">${workflowActions()}</div>
 <div class="inspector-title" style="margin-top:23px">最近活动</div>${events.length?events.map(e=>`<div class="detail-row"><span style="max-width:100%;line-height:1.55">${esc(short(e.message,72))}</span></div>`).join(''):'<p class="subtle">暂无活动记录</p>'}
 </div><div class="inspector-footer"><div class="mini-composer"><textarea id="noteInput" placeholder="写下创意备注（当前仅保存，不触发 AI）…" maxlength="3000">${esc(state.notesDraft)}</textarea><button title="保存备注" data-action="save-note">${icon('send')}</button></div><div class="small-note">不调用真实模型 · 审批操作需手动触发</div></div></aside>`}
function timeline(){const shots=state.project.shots;const total=shots.reduce((n,s)=>n+s.duration_sec,0);return `<div class="timeline"><div class="timeline-header"><span>镜头时间线 <span class="muted">· 结构预览</span></span><span class="muted">${shots.length} SHOTS · ${total}s · 非视频素材</span></div>${shots.length?`<div class="timeline-shots">${shots.map((s,i)=>`<div class="timeline-segment" title="${esc(s.title)}"><span>SHOT ${String(i+1).padStart(2,'0')}</span><small>${s.duration_sec}s</small></div>`).join('')}</div>`:`<div class="timeline-empty">确认剧本后，这里会展示镜头时间线。</div>`}</div>`}
function studio(){const p=state.project;return `<div class="studio-body"><div class="studio-head"><div><div class="eyebrow">CREATIVE WORKSPACE / ${esc(p.genre)}</div><h1>${esc(p.title)}</h1><div class="head-sub"><span>${icon('clock',13)} ${esc(p.updated_at.slice(0,10))}</span><span class="sep">•</span><span>${esc(p.aspect_ratio)}</span><span class="sep">•</span><span>${esc(p.visual_style)}</span></div></div><button class="secondary-btn" data-action="edit-project">${icon('sliders')} 修改设定</button></div>
 ${progress()}<div class="workspace-layout"><section class="work-card"><div class="work-tabs"><div class="tab-list">${[['canvas','layers','流程画布'],['script','type','剧本编辑'],['storyboard','layout','分镜脚本']].map(([k,ic,label])=>`<button class="tab ${state.tab===k?'active':''}" data-action="tab" data-id="${k}">${icon(ic)} ${label}</button>`).join('')}</div><span class="tab-end"><strong>●</strong> 自动保存项目状态</span></div>
 ${state.tab==='canvas'?canvas():state.tab==='script'?scriptEditor():storyboard()}</section>${inspector()}</div>${timeline()}${footer()}</div>`}
function modal(){if(!state.modal)return '';const p=state.project;const edit=state.modal==='edit-shot';const isProject=state.modal==='new'||state.modal==='edit-project';const item=edit?p?.shots.find(s=>s.id===state.shotId):null;
 return `<div class="modal-screen" id="modalScreen"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="modalTitle"><div class="modal-head"><h2 id="modalTitle">${state.modal==='new'?'创建一个新故事':state.modal==='edit-project'?'修改项目设定':edit?'编辑分镜':'添加分镜'}</h2><button class="close-btn" data-action="close" aria-label="关闭">${icon('close')}</button></div><form id="modalForm">
 ${isProject?`<div class="form-row"><label for="fTitle">项目名称 *</label><input id="fTitle" name="title" required maxlength="90" value="${esc(state.modal==='new'?'':p.title)}" placeholder="例如：雨夜的最后一盏灯" /></div>
 <div class="form-row"><label for="fConcept">创作想法 / Brief *</label><textarea id="fConcept" name="concept" required minlength="3" maxlength="3000" placeholder="描述你想讲的故事…">${esc(state.modal==='new'?state.idea:p.concept)}</textarea></div>
 <div class="form-two"><div class="form-row"><label>内容类型</label><select name="genre">${['动画短片','短剧 / 故事','广告 / 品牌','电商视频','社交媒体','音乐 MV'].map(g=>`<option value="${esc(g)}" ${(state.modal==='new'?state.genre:p.genre)===g?'selected':''}>${esc(g)}</option>`).join('')}</select></div>
 <div class="form-row"><label>画面比例</label><select name="aspect_ratio">${['16:9','9:16','1:1','4:3'].map(v=>`<option value="${v}" ${(state.modal==='new'?'16:9':p.aspect_ratio)===v?'selected':''}>${v}</option>`).join('')}</select></div></div>
 <div class="form-row"><label>视觉风格</label><input name="visual_style" maxlength="80" value="${esc(state.modal==='new'?'电影质感 3D':p.visual_style)}"/></div>
 ${state.modal==='edit-project'?'<p class="small-note">注意：修改创作想法、类型、风格或比例会清空现有剧本和分镜，以防错误复用。</p>':''}`:
 `<div class="form-row"><label>镜头名称 *</label><input name="title" required maxlength="120" value="${esc(item?.title||'')}" placeholder="如：镜头五 · 重逢"/></div>
 <div class="form-row"><label>画面描述</label><textarea name="description" maxlength="2000">${esc(item?.description||'')}</textarea></div>
 <div class="form-row"><label>视频模型 Prompt</label><textarea name="prompt" maxlength="6000">${esc(item?.prompt||'')}</textarea></div>
 <div class="form-two"><div class="form-row"><label>摄影机运动</label><input name="camera" maxlength="100" value="${esc(item?.camera||'固定机位')}"/></div><div class="form-row"><label>镜头时长（秒）</label><input type="number" min="1" max="30" name="duration_sec" value="${item?.duration_sec||5}"/></div></div>`}
 <div class="modal-actions"><button type="button" class="secondary-btn" data-action="close">取消</button><button type="submit" class="primary-btn">${icon('check')} ${state.modal==='new'?'创建项目':'保存修改'}</button></div></form></div></div>`}
function render(){app.innerHTML=`<div class="app-shell">${sidebar()}<main class="main">${topbar()}${state.error?`<div class="error-bar"><span>${esc(state.error)}</span><button class="ghost-btn" data-action="clear-error">关闭</button></div>`:''}${state.view==='home'?home():state.view==='library'?assets():state.project?studio():home()}</main></div>${modal()}`}
async function performAction(action,id){switch(action){
 case 'nav': if(id==='home'){state.view='home';render()} else if(id==='library'){state.view='library';render()} else if(state.project){state.view='studio';render()}else if(state.projects[0])await openProject(state.projects[0].id);else {state.modal='new';render()}break;
 case 'new': state.modal='new';render();break;
 case 'open': await openProject(id);break;
 case 'genre': state.idea=document.getElementById('quickIdea')?.value||state.idea;state.genre=id;render();break;
 case 'quick-create':state.idea=document.getElementById('quickIdea')?.value?.trim()||'';if(state.idea.length<3){toast('请先输入至少三个字的创意');break}state.modal='new';render();const input=document.getElementById('fTitle');if(input)input.value=short(state.idea.replace(/[。！？].*/,''),25);break;
 case 'close':state.modal=null;render();break;
 case 'clear-error':state.error='';render();break;
 case 'tab':state.tab=id;render();break;
 case 'edit-project':state.modal='edit-project';render();break;
 case 'demo-script':await updateProject(await req(`/projects/${state.project.id}/script/demo`,{method:'POST'}));toast('规则模板剧本已创建，请人工检查');break;
 case 'approve-script':await updateProject(await req(`/projects/${state.project.id}/script/approve`,{method:'POST'}));state.tab='storyboard';render();toast('剧本已确认，4 个演示分镜已创建');break;
 case 'approve-board':await updateProject(await req(`/projects/${state.project.id}/storyboard/approve`,{method:'POST'}));toast('分镜已确认。等待下一阶段接入视频模型');break;
 case 'save-script':{const script=document.getElementById('scriptEditor')?.value||'';await updateProject(await req(`/projects/${state.project.id}/script`,{method:'PUT',body:{script}}));state.draftScript=null;toast('剧本已保存，下游分镜审批已重置');break}
 case 'add-shot':state.modal='add-shot';render();break;
 case 'edit-shot':state.modal='edit-shot';state.shotId=id;render();break;
 case 'save-note':{const text=document.getElementById('noteInput')?.value?.trim()||'';if(!text){toast('请填写备注内容');break}await updateProject(await req(`/projects/${state.project.id}/notes`,{method:'POST',body:{text}}));state.notesDraft='';toast('创意备注已保存（未调用 AI）');break}
 case 'zoom-out':state.zoom=Math.max(.4,Math.round((state.zoom-.1)*100)/100);updateTransform();break;
 case 'zoom-in':state.zoom=Math.min(1.3,Math.round((state.zoom+.1)*100)/100);updateTransform();break;
 case 'reset-view':state.zoom=.70;state.tx=5;state.ty=8;updateTransform();break;
 case 'about':alert('FrameForge Studio V0.1\n\n已实现：项目管理、结构化剧本、人工审批、可拖拽流程画布、分镜增删改、素材上传、创意备注、SQLite 持久化。\n\n未实现：LLM、LangGraph、真正的视频生成、剪辑与 MP4 导出。剧本和分镜的自动内容目前仅是演示模板。\n\n本项目使用原创界面和品牌，不是 OiiOii 官方产品。');break;
 }}
function updateTransform(){const graph=document.getElementById('graph');if(graph)graph.style.transform=`translate(${state.tx}px,${state.ty}px) scale(${state.zoom})`;const zoom=document.querySelector('.zoom-num');if(zoom)zoom.textContent=Math.round(state.zoom*100)+'%'}
async function onForm(form){const data=Object.fromEntries(new FormData(form).entries());let result;
 if(state.modal==='new') {result=await req('/projects',{method:'POST',body:data});await refreshProjects();state.modal=null;state.idea='';await openProject(result.id);toast('项目已创建，开始编写剧本');}
 else if(state.modal==='edit-project') {result=await req(`/projects/${state.project.id}`,{method:'PATCH',body:data});state.modal=null;await updateProject(result);toast('项目设定已更新');}
 else if(state.modal==='add-shot') {data.duration_sec=Number(data.duration_sec);result=await req(`/projects/${state.project.id}/shots`,{method:'POST',body:data});state.modal=null;await updateProject(result);toast('镜头已添加');}
 else if(state.modal==='edit-shot') {data.duration_sec=Number(data.duration_sec);result=await req(`/projects/${state.project.id}/shots/${state.shotId}`,{method:'PATCH',body:data});state.modal=null;await updateProject(result);toast('分镜已保存');}
}
app.addEventListener('click',e=>{const el=e.target.closest('[data-action]');if(!el)return;e.preventDefault();safe(()=>performAction(el.dataset.action,el.dataset.id))});
app.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.classList.contains('project-card')){e.preventDefault();safe(()=>openProject(e.target.dataset.id))}if(e.key==='Escape'&&state.modal){state.modal=null;render()}});
app.addEventListener('submit',e=>{if(e.target.id!=='modalForm')return;e.preventDefault();safe(()=>onForm(e.target))});
app.addEventListener('input',e=>{if(e.target.id==='scriptEditor')state.draftScript=e.target.value;if(e.target.id==='quickIdea')state.idea=e.target.value;if(e.target.id==='noteInput')state.notesDraft=e.target.value});
app.addEventListener('change',e=>{if(e.target.id==='assetFile'){const file=e.target.files?.[0];if(!file)return;safe(async()=>{const fd=new FormData();fd.append('file',file);const result=await req(`/projects/${state.project.id}/assets`,{method:'POST',body:fd});await updateProject(result);toast('素材上传成功')})}});
// Canvas node drag + blank-space pan. Offsets are stored in localStorage, not the DB.
app.addEventListener('pointerdown',e=>{
 const win=e.target.closest('#canvasWindow');if(!win||e.target.closest('.canvas-tools'))return;
 const node=e.target.closest('.graph-node');const name=node?.dataset.node;
 state.dragging={name,startX:e.clientX,startY:e.clientY,from:name?[...xy(name)]:[state.tx,state.ty],moved:false};
 win.setPointerCapture(e.pointerId);
});
app.addEventListener('pointermove',e=>{
 const d=state.dragging;if(!d)return;const dx=e.clientX-d.startX,dy=e.clientY-d.startY;
 if(Math.abs(dx)+Math.abs(dy)>3)d.moved=true;
 if(d.name){state.positions[d.name]=[Math.round(d.from[0]+dx/state.zoom),Math.round(d.from[1]+dy/state.zoom)];const el=document.querySelector(`.graph-node[data-node="${d.name}"]`);if(el){el.style.left=state.positions[d.name][0]+'px';el.style.top=state.positions[d.name][1]+'px';}const svg=document.querySelector('.edge-layer');if(svg)svg.outerHTML=edges();}
 else{state.tx=d.from[0]+dx;state.ty=d.from[1]+dy;updateTransform()}
});
app.addEventListener('pointerup',e=>{const d=state.dragging;if(!d)return;state.dragging=null;try{document.getElementById('canvasWindow')?.releasePointerCapture(e.pointerId)}catch{}if(d.name){if(d.moved){localStorage.setItem('frameforge:positions:'+state.project.id,JSON.stringify(state.positions))}else{state.selected=d.name;render()}}});
(async()=>{await safe(async()=>{await refreshProjects();render()})})();
