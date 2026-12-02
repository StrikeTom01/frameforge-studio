import { useProduction, ShotResults, ProductionGuidance } from './features/production/ProductionPanel';
import { useEffect, useState } from 'react';
import { CanvasWorkspace, NodeInspector } from './features/canvas/CanvasWorkspace';
import { DesignWorkspace } from './features/design/DesignWorkspace';
import { ExportWorkspace } from './features/exports/ExportWorkspace';
import { ShotBindingEditor } from './features/design/ShotBindingEditor';
import { api } from './api/client';
import { Icon } from './components/Icon';
import { AssistantPanel } from './components/AssistantPanel';
import { DesignNotes } from './components/DesignNotes';
import { VideoWorkspace } from './components/VideoWorkspace';
import { ReferenceHome } from './components/ReferenceHome';
import { ProjectList, TaskCenter, CapabilityCenter, SkyMotionControl } from './components/WorkspacePages';
import { WorkflowInspector as Inspector } from './components/WorkflowInspector';
import { ThemeControl } from './components/ThemeControl';
import { useAppearance } from './state/appearance';
import { AntigravityParticles } from './components/AntigravityParticles';
import { useStudioStore } from './state/store';
import type { Project, ProjectStatus, ShotInput, StudioTab } from './types';

const stages: Record<ProjectStatus, string> = { draft: '创意规划', script_review: '待审核剧本', design_review: '待审核角色/场景', storyboard_review: '待审核分镜', ready_for_generation: '准备生成' };
const stageIndex: Record<ProjectStatus, number> = { draft: 0, script_review: 1, design_review: 2, storyboard_review: 3, ready_for_generation: 4 };
const text = (value: unknown, max = 80) => { const s = String(value ?? ''); return s.length > max ? `${s.slice(0, max)}…` : s; };

function safeAction(action: () => Promise<void>, setError: (value: string) => void) { void action().catch((error) => setError(error instanceof Error ? error.message : String(error))); }

function Sidebar() {
  const { view, projects, project, setView, setModal, openProject } = useStudioStore();
  return <aside className="sidebar">
    <div className="nav-label">工作空间</div>
    {[['home', 'home', '创作首页'], ['projects', 'folder', '全部项目'], ['studio', 'layers', '创作工作台'], ['tasks', 'film', '生成记录'], ['library', 'folder', '项目素材'], ['capabilities', 'sliders', '创作能力']].map(([key, icon, label]) => <button className={`side-link ${view === key ? 'active' : ''}`} key={key} onClick={() => setView(key as typeof view)}><Icon name={icon}/><span>{label}</span>{view === key && <span className="arrow">›</span>}</button>)}
    <button className="side-link" onClick={() => { setView('home'); setModal({ kind: 'project', mode: 'new' }); }}><Icon name="plus"/><span>新建项目</span></button>
    <hr/><div className="nav-label">最近的项目</div>
    {projects.slice(0, 4).map((item) => <button className="project-shortcut" key={item.id} onClick={() => safeAction(() => openProject(item.id), useStudioStore.getState().setError)}>{text(item.title, 20)}</button>)}
    <div className="side-bottom"><div className="icon-gem"><Icon name="spark" size={21}/></div><div className="small-title">从灵感，到好故事。</div><p>编写剧本、整理角色场景、逐镜制作。每一步都由你掌握。</p></div>
    <div className="user-pill"><div className="avatar">F</div><div><strong>Local Creator</strong><small>专业创作空间</small></div></div>
    {project && <span className="sr-only">当前项目：{project.title}</span>}
  </aside>;
}

function Topbar({ onNew, appearance }: { onNew: () => void; appearance: ReturnType<typeof useAppearance> }) {
  const { view, setView } = useStudioStore();
  return <header className={`topbar ${view === 'home' ? 'home-topbar' : ''}`}><div className="top-brand"><span className="brand-mark">F</span><span>frameforge<small>CREATIVE WORKSPACE</small></span></div><nav className="global-nav" aria-label="主导航">{([['home', '首页'], ['studio', '创作工作台'], ['projects', '项目'], ['tasks', '任务'], ['library', '素材'], ['capabilities', '能力']] as const).map(([key, label]) => <button key={key} className={view === key ? 'active' : ''} onClick={() => setView(key)}>{label}</button>)}</nav><div className="top-actions"><ThemeControl value={appearance.choice} onChange={appearance.select}/>{appearance.theme === 'dark' && <SkyMotionControl/>}<span className="pill warn"><span className="dot"/>本地工作台</span><button className="primary-btn" onClick={onNew}><Icon name="plus"/> 新建项目</button></div></header>;
}

function Footer() { return <footer className="footer"><span>© 2026 FrameForge Studio</span><span><b>LOCAL FIRST</b> &nbsp; / &nbsp; FRAMEFORGE STUDIO</span></footer>; }

function HomeView({ onNew }: { onNew: () => void }) { return <ReferenceHome onNew={onNew}/>; }

function ScriptEditor() {
  const { project, draftScript, setDraftScript, syncProject, setToast, setError } = useStudioStore();
  if (!project) return null;
  const content = draftScript ?? project.script;
  const save = () => safeAction(async () => { const updated = await api.saveScript(project.id, content); if (useStudioStore.getState().project?.id !== project.id) return; await syncProject(updated); if (useStudioStore.getState().project?.id !== project.id) return; if (useStudioStore.getState().draftScript === draftScript) setDraftScript(null); setToast('剧本已保存，下游分镜审批已重置'); }, setError);
  const importFile = (event: React.ChangeEvent<HTMLInputElement>) => { const file = event.target.files?.[0]; if (!file) return; safeAction(async () => { const updated = await api.importScript(project.id, file); if (useStudioStore.getState().project?.id !== project.id) return; await syncProject(updated); if (useStudioStore.getState().project?.id !== project.id) return; if (useStudioStore.getState().draftScript === draftScript) setDraftScript(null); setToast(`已导入 ${file.name}，请人工审核后再生成分镜`); }, setError); event.target.value = ''; };
  return <div className="editor-wrap"><div className="editor-header"><div><div className="editor-kicker"><span className="status-dot"/> SCRIPT VERSION · REV {project.revision}</div><h2>剧本工作区</h2><p>可手写、导入剧本，也可在下方填写要求并选择模型智能生成剧本。保存或导入后，下游分镜会回到人工审核。</p></div><div className="editor-actions"><label className="secondary-btn" htmlFor="workspace-script-file"><Icon name="folder"/> 导入文件</label><input id="workspace-script-file" type="file" accept=".txt,.md,.fountain,.fdx,.json,text/plain,text/markdown,application/json" hidden onChange={importFile}/><button className="primary-btn" onClick={save}><Icon name="check"/> 保存剧本</button></div></div><div className="script-toolbar"><span><Icon name="info" size={13}/> 支持 UTF-8 文本格式 · 文件保存在本地数据库</span><span>人工审核后才能进入分镜</span></div><textarea aria-label="剧本内容" className="script-textarea" value={content} onChange={(event) => setDraftScript(event.target.value)} placeholder="直接输入剧本，或在下方填写创作要求并点击智能生成。"/><AssistantPanel key={project.id} purpose="script" project={project} input={content || project.concept} context={project.concept} onApplied={async updated => { if (useStudioStore.getState().project?.id !== updated.id) return; await syncProject(updated); if (useStudioStore.getState().project?.id !== updated.id) return; if (useStudioStore.getState().draftScript === draftScript) setDraftScript(null); setToast('剧本新版本已保存，请重新审核'); }}/><DesignNotes key={project.id}/><div className="small-note"><Icon name="info" size={13}/> 规则模板草案和 Mock 输出会明确标记，不会冒充真实模型输出。</div></div>;
}

function ShotModal({ shot, onClose }: { shot?: Project['shots'][number]; onClose: () => void }) {
  const { project, syncProject, setToast, setError } = useStudioStore();
  const [form, setForm] = useState<ShotInput>({ title: shot?.title ?? '', description: shot?.description ?? '', prompt: shot?.prompt ?? '', camera: shot?.camera ?? '固定机位', duration_sec: shot?.duration_sec ?? 5 });
  const submit = (event: React.FormEvent) => { event.preventDefault(); if (!project) return; safeAction(async () => { const updated = shot ? await api.updateShot(project.id, shot.id, form) : await api.createShot(project.id, form); if (useStudioStore.getState().project?.id !== project.id) return; await syncProject(updated); if (useStudioStore.getState().project?.id !== project.id) return; onClose(); setToast(shot ? '分镜已保存' : '分镜已添加'); }, setError); };
  return <div className="modal-screen"><div className="modal" role="dialog" aria-modal="true"><div className="modal-head"><h2>{shot ? '编辑分镜' : '添加分镜'}</h2><button className="close-btn" onClick={onClose} aria-label="关闭"><Icon name="close"/></button></div><form onSubmit={submit}><div className="form-row"><label>镜头名称 *</label><input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })}/></div><div className="form-row"><label>画面描述</label><textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })}/></div><div className="form-row"><label>生成提示词</label><textarea value={form.prompt} onChange={(e) => setForm({ ...form, prompt: e.target.value })}/></div><AssistantPanel purpose="prompt" project={project} input={[form.prompt || form.title, form.description && '画面描述：' + form.description, form.camera && '运镜：' + form.camera].filter(Boolean).join('\n')} context={[form.description, form.camera].filter(Boolean).join('；')} onAdopt={prompt => setForm(current => ({ ...current, prompt }))}/><div className="form-two"><div className="form-row"><label>运镜</label><input value={form.camera} onChange={(e) => setForm({ ...form, camera: e.target.value })}/></div><div className="form-row"><label>时长（秒）</label><input type="number" min={1} max={30} value={form.duration_sec} onChange={(e) => setForm({ ...form, duration_sec: Number(e.target.value) })}/></div></div><div className="modal-actions"><button type="button" className="secondary-btn" onClick={onClose}>取消</button><button type="submit" className="primary-btn"><Icon name="check"/> 保存</button></div></form></div></div>;
}

function ProjectModal({ mode, idea, genre, importedScript, importedFilename, pendingFiles, scriptFile, settings, ratio, onClose }: { mode: 'new' | 'edit'; idea?: string; genre?: string; importedScript?: string; importedFilename?: string; pendingFiles?: File[]; scriptFile?: File; settings?: import('./types').GenerationSettings; ratio?: string; onClose: () => void }) {
  const { project, syncProject, openProject, setToast, setError } = useStudioStore();
  const [form, setForm] = useState({ title: mode === 'new' ? text(idea, 25) : project?.title ?? '', concept: mode === 'new' ? idea ?? '' : project?.concept ?? '', genre: mode === 'new' ? genre ?? '动画短片' : project?.genre ?? '动画短片', visual_style: project?.visual_style ?? '电影质感 3D', aspect_ratio: mode === 'new' ? ratio ?? '16:9' : project?.aspect_ratio ?? '16:9' });
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const submit = (event: React.FormEvent) => {
    event.preventDefault(); if (busy) return;
    setBusy(true); setFailure('');
    void (async () => {
      if (mode === 'new') {
        const created = await api.createProject({ ...form, generation_settings: settings });
        // Open the created record even if a later upload fails, avoiding duplicate projects.
        let importError = '';
        try {
          if (scriptFile) await api.importScript(created.id, scriptFile);
          else if (importedScript) await api.saveScript(created.id, importedScript);
          for (const file of pendingFiles ?? []) await api.uploadAsset(created.id, file);
        } catch (error) { importError = `项目已创建，但部分导入失败：${String(error)}。可在素材库或剧本页重试。`; }
        await useStudioStore.getState().loadProjects();
        await openProject(created.id, 'script');
        if (importError) setError(importError);
      } else if (project) await syncProject(await api.updateProject(project.id, form));
      onClose(); setToast(mode === 'new' ? '项目已保存，可以开始编辑' : '项目设定已更新');
    })().catch(error => setFailure(String(error))).finally(() => setBusy(false));
  };
  return <div className="modal-screen"><div className="modal" role="dialog" aria-modal="true"><div className="modal-head"><div><h2>{mode === 'new' ? importedScript ? '从剧本开始创作' : '创建一个新故事' : '修改项目设定'}</h2>{importedScript && <div className="imported-badge"><Icon name="check" size={12}/> 已读取 {importedFilename}</div>}</div><button className="close-btn" onClick={onClose} aria-label="关闭"><Icon name="close"/></button></div><form onSubmit={submit}>{failure && <p role="alert" className="task-error">{failure}</p>}<div className="form-row"><label>项目名称 *</label><input aria-label="项目名称" required maxLength={90} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })}/></div><div className="form-row"><label>创作想法 / Brief *</label><textarea aria-label="创作简报" required minLength={3} maxLength={3000} value={form.concept} onChange={(e) => setForm({ ...form, concept: e.target.value })}/></div><div className="form-two"><div className="form-row"><label>内容类型</label><select value={form.genre} onChange={(e) => setForm({ ...form, genre: e.target.value })}>{['动画短片', '短剧 / 故事', '广告 / 品牌', '电商视频', '社交媒体', '音乐 MV'].map((item) => <option key={item}>{item}</option>)}</select></div><div className="form-row"><label>画面比例</label><select value={form.aspect_ratio} onChange={(e) => setForm({ ...form, aspect_ratio: e.target.value })}>{['16:9', '9:16', '1:1', '4:3'].map((item) => <option key={item}>{item}</option>)}</select></div></div><div className="form-row"><label>视觉风格</label><input maxLength={80} value={form.visual_style} onChange={(e) => setForm({ ...form, visual_style: e.target.value })}/></div>{mode === 'edit' && <p className="small-note">修改创作想法、类型、风格或比例会让当前剧本与分镜重新进入草稿阶段。</p>}{importedScript && <p className="import-note"><Icon name="info" size={13}/> 创建后文件内容会保存为剧本版本，状态为「待人工审核」。系统不会自动跳过审批。</p>}<div className="modal-actions"><button type="button" className="secondary-btn" onClick={onClose}>取消</button><button type="submit" disabled={busy} className="primary-btn"><Icon name="check"/> {busy ? '保存中…' : mode === 'new' ? '创建并进入工作台' : '保存修改'}</button></div></form></div></div>;
}

function StoryboardEditor() {
  const [bindingShot, setBindingShot] = useState('');
  const production = useProduction();
  const { project, syncProject, setToast, setError, setModal } = useStudioStore();
  if (!project) return null;
  const remove = (shotId: string) => safeAction(async () => { await syncProject(await api.deleteShot(project.id, shotId)); setToast('分镜已删除，需要重新确认'); }, setError);
  return <div className="editor-wrap"><div className="editor-header"><div><h2>分镜工作区</h2><p>镜头信息保存到本地数据库，支持逐条编辑和重新审批。</p></div><button className="secondary-btn" disabled={stageIndex[project.status] < 2} onClick={() => setModal({ kind: 'shot' })}><Icon name="plus"/> 添加镜头</button></div>{production.error && <p role="alert">{production.error}<button onClick={production.reload}>重试读取</button></p>}{project.shots.length ? <div className="shot-grid">{project.shots.map((shot, index) => <article className="shot-card" key={shot.id}><ShotResults shot={production.data?.shots.find(s => s.shot_id === shot.id)} reload={production.reload}/><div className="shot-data"><strong>{shot.title}</strong><p>{text(shot.description, 86)}</p><div className="meta-tags"><span>{shot.duration_sec}s</span><span>{shot.camera || '未指定'}</span></div><div className="shot-actions"><button className="primary-btn" onClick={() => useStudioStore.getState().selectProductionShot(shot.id)}>制作此镜头</button><button className="ghost-btn" onClick={() => { const guard = useStudioStore.getState().navigationGuard; if (guard) setError(guard); else setBindingShot(shot.id); }}>绑定角色与场景</button><button className="ghost-btn" onClick={() => setModal({ kind: 'shot', shotId: shot.id })}><Icon name="edit" size={13}/> 编辑分镜</button><button className="ghost-btn danger" onClick={() => remove(shot.id)}><Icon name="trash" size={13}/> 删除</button></div></div></article>)}</div> : <div className="empty-state"><Icon name="layout"/><h3>分镜尚未创建</h3><p>先确认剧本，再使用下方智能分镜或手动添加镜头。</p></div>}{bindingShot && <ShotBindingEditor key={`${project.id}:${bindingShot}`} shotId={bindingShot}/>}<AssistantPanel key={project.id} purpose="storyboard" project={project} input={project.script || project.concept} onApplied={async updated => { if (useStudioStore.getState().project?.id === updated.id) { await syncProject(updated); setToast('分镜已保存，等待人工审核'); } }}/></div>;
}

function AssetLibrary() {
  const { project, syncProject, setError, setToast } = useStudioStore();
  const upload = (event: React.ChangeEvent<HTMLInputElement>) => { const file = event.target.files?.[0]; if (!file || !project) return; safeAction(async () => { await syncProject(await api.uploadAsset(project.id, file)); setToast('素材上传成功'); }, setError); event.target.value = ''; };
  return <div className="body"><div className="eyebrow">PROJECT ASSETS</div><h1 className="page-title">项目素材库</h1><p className="subtle">本地保存的图片、视频和音频参考素材。暂不支持跨项目复用与云存储。</p>{project ? <><div className="library-toolbar"><span className="subtle">{project.title} · {project.assets.length} 个素材</span><label className="primary-btn" htmlFor="assetFile"><Icon name="plus"/> 上传素材</label><input id="assetFile" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,audio/mpeg,audio/wav" hidden onChange={upload}/></div>{project.assets.length ? <div className="asset-grid">{project.assets.map((asset) => <article className="asset-card" key={asset.id}><div className="asset-preview">{asset.media_type.startsWith('image/') ? <img src={asset.url} alt={asset.filename}/> : asset.media_type.startsWith('video/') ? <video src={asset.url} muted controls/> : <audio src={asset.url} controls/>}</div><div className="asset-caption"><strong>{asset.filename}</strong><span>{asset.media_type} · {(asset.size_bytes / 1024).toFixed(1)} KB</span></div></article>)}</div> : <div className="empty-state"><Icon name="folder"/><h3>暂时没有素材</h3><p>上传参考图、样片或音频，为后续多 Agent 制作做准备。</p></div>}</> : <div className="empty-state"><Icon name="folder"/><h3>请先打开项目</h3><p>每个项目拥有独立的素材空间。</p><ProjectList/></div>}<Footer/></div>;
}

function WorkspaceEntry({ onNew }: { onNew: () => void }) {
  return <div className="workspace-entry"><section className="workspace-welcome"><div><span className="eyebrow">FRAMEFORGE / PRODUCTION</span><h1>专业创作工作台</h1><p>从剧本到镜头，一步步创作。导入已有剧本，或在每一步选择模型智能生成。</p><div className="workspace-entry-stages"><span>剧本编辑</span><span>角色与场景</span><span>分镜脚本</span><span>视频制作</span></div></div><button className="primary-btn" onClick={onNew}><Icon name="plus"/> 开始新作品</button></section><ProjectList/></div>;
}

function Workspace() {
  const { project, tab, setTab, setModal, canvasMode } = useStudioStore();
  if (!project) return null;
  const steps = [
    { name: '创作设定', icon: 'sliders', note: '风格与画幅', action: () => setModal({ kind: 'project', mode: 'edit' }) },
    { name: '剧本设计', icon: 'type', note: '编写 / 导入 / 生成', action: () => setTab('script') },
    { name: '角色与场景', icon: 'image', note: '三视图、场景与风格', action: () => setTab('design') },
    { name: '智能分镜', icon: 'layout', note: `${project.shots.length} 个镜头`, action: () => setTab('storyboard') },
    { name: '视频制作', icon: 'film', note: project.status === 'ready_for_generation' ? '已具备生成条件' : '需先确认剧本与分镜', action: () => setTab('video') },
    { name: '剪辑导出', icon: 'film', note: '排序 / 裁切 / 配乐 / MP4', action: () => setTab('export') },
  ];
  return <div className="studio-body">
    <div className="studio-head"><div><div className="eyebrow">专业创作工作台 / {project.genre}</div><h1>{project.title}</h1><div className="head-sub"><span>{project.aspect_ratio}</span><span className="sep">·</span><span>{project.visual_style}</span><span className="project-state">{stages[project.status]}</span></div></div><button className="secondary-btn" onClick={() => setModal({ kind: 'project', mode: 'edit' })}><Icon name="sliders"/> 修改设定</button></div>
    <nav className="stage-rail" aria-label="制作步骤">{steps.map((step, i) => <button type="button" className={`stage-box ${tab === 'script' && i === 1 || tab === 'design' && i === 2 || tab === 'storyboard' && i === 3 || tab === 'video' && i === 4 || tab === 'export' && i === 5 ? 'current' : ''}`} key={step.name} onClick={step.action}><div className="stage-dot"><Icon name={step.icon} size={17}/></div><div><strong>{step.name}</strong><small>{step.note}</small></div></button>)}</nav>
    <ProductionGuidance/><div className={`workspace-layout ${tab === 'video' || tab === 'export' || tab === 'design' || (tab === 'canvas' && canvasMode === 'custom') ? 'video-layout' : ''}`}><section className="work-card"><div className="work-tabs"><div className="tab-list">{([['script', 'type', '剧本编辑'], ['design', 'image', '角色与场景'], ['storyboard', 'layout', '分镜脚本'], ['video', 'film', '视频创作'], ['export', 'film', '剪辑导出'], ['canvas', 'layers', '流程画布']] as const).map(([key, icon, label]) => <button className={`tab ${tab === key ? 'active' : ''}`} key={key} onClick={() => setTab(key as StudioTab)}><Icon name={icon}/>{label}</button>)}</div><span className="tab-end">项目 Rev {project.revision}</span></div>{tab === 'export' ? <ExportWorkspace projectId={project.id}/> : tab === 'canvas' ? <CanvasWorkspace key={project.id}/> : tab === 'design' ? <DesignWorkspace key={project.id}/> : tab === 'script' ? <ScriptEditor/> : tab === 'video' ? <VideoWorkspace key={project.id}/> : <StoryboardEditor/>}</section>{tab === 'canvas' ? <NodeInspector/> : tab !== 'video' && tab !== 'export' && tab !== 'design' && <Inspector/>}</div>
    <div className="timeline"><div className="timeline-header"><span>镜头序列 <span className="muted">· 结构预览</span></span><span className="muted">{project.shots.length} 个镜头 · {project.shots.reduce((total, shot) => total + shot.duration_sec, 0)}s</span></div>{project.shots.length ? <div className="timeline-shots">{project.shots.map((shot, index) => <div className="timeline-segment" key={shot.id} title={shot.title}><span>{String(index + 1).padStart(2, '0')} · {shot.title}</span><small>{shot.duration_sec}s</small></div>)}</div> : <div className="timeline-empty">完成分镜后，在这里查看镜头顺序与时长。</div>}</div><Footer/>
  </div>;
}

export default function App() {
  const store = useStudioStore();
  const appearance = useAppearance(store.view === 'home' ? 'home' : 'workspace');
  useEffect(() => { void store.initialize(); }, []);
  useEffect(() => { const timer = window.setTimeout(() => store.setToast(''), 3500); return () => window.clearTimeout(timer); }, [store.toast]);
  const openNew = () => store.setModal({ kind: 'project', mode: 'new' });
  const currentModal = store.modal;
  const closeModal = () => store.setModal(null);
  return <div className={`app-shell ${store.view === 'home' ? 'home-shell' : ''}`}>{appearance.theme === 'dark' && <AntigravityParticles config={{ parallax: 0.065, followSeconds: 0.75 }} />}<Sidebar/><main className="main"><Topbar onNew={openNew} appearance={appearance}/>{store.error && <div className="error-bar"><span>{store.error}</span><button className="ghost-btn" onClick={() => store.setError('')}>关闭</button></div>}{store.loading ? <div className="boot">✦ &nbsp; 正在打开 FrameForge Studio…</div> : store.view === 'home' ? <HomeView onNew={openNew}/> : store.view === 'projects' ? <ProjectList/> : store.view === 'tasks' ? <TaskCenter/> : store.view === 'capabilities' ? <CapabilityCenter/> : store.view === 'library' ? <AssetLibrary/> : store.project ? <Workspace/> : <WorkspaceEntry onNew={openNew}/>}</main>{store.toast && <div className="toast">{store.toast}</div>}{currentModal?.kind === 'project' && <ProjectModal mode={currentModal.mode ?? 'new'} idea={currentModal.idea} genre={currentModal.genre} importedScript={currentModal.importedScript} importedFilename={currentModal.importedFilename} pendingFiles={currentModal.pendingFiles} scriptFile={currentModal.scriptFile} settings={currentModal.settings} ratio={currentModal.ratio} onClose={closeModal}/>} {currentModal?.kind === 'shot' && <ShotModal key={`${store.project?.id}:${currentModal.shotId || "new"}`} shot={store.project?.shots.find((shot) => shot.id === currentModal.shotId)} onClose={closeModal}/>}</div>;
}
