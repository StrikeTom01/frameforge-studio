import { TaskErrors } from './TaskErrors';
import { useEffect, useRef, useState } from 'react';
import { api, type GenerationTask } from '../api/client';
import { ImageTaskResult } from '../features/design/ImageTaskResult';
import { imageApi, type ImageModel } from '../features/design/image-api';
import { useStudioStore } from '../state/store';
import { readSkyMotion, writeSkyMotion, type SkyMotion } from '../state/skyMotion';
import type { GenerationSettings, ProviderCapability } from '../types';

const statuses: Record<string, string> = { draft: '创意草稿', script_review: '剧本待审核', design_review: '设定待审核', storyboard_review: '分镜待审核', ready_for_generation: '可以生成样片' };

export function ProjectList() {
  const { projects, openProject, setModal } = useStudioStore();
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('all');
  const filtered = projects.filter(p => `${p.title} ${p.concept}`.toLowerCase().includes(query.toLowerCase()) && (status === 'all' || p.status === status));
  return <div className="body workspace-page"><div className="section-head"><div><span className="eyebrow">YOUR PROJECTS</span><h1>我的项目</h1></div><button className="primary-btn" onClick={() => setModal({ kind: 'project', mode: 'new' })}>新建项目</button></div><div className="workspace-filters"><input aria-label="搜索项目" placeholder="搜索项目名称或内容" value={query} onChange={e => setQuery(e.target.value)}/><select aria-label="项目状态" value={status} onChange={e => setStatus(e.target.value)}><option value="all">全部状态</option>{Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select><span>{filtered.length} 个项目</span></div><div className="workspace-projects">{filtered.map(p => <button className="workspace-project" key={p.id} onClick={() => void openProject(p.id)}><span className="eyebrow">{statuses[p.status]}</span><h2>{p.title}</h2><p>{p.concept}</p><small>{p.aspect_ratio} · {p.shot_count} 个镜头 · Rev {p.revision}</small><span className="workspace-project-open">进入工作台 ↗</span></button>)}</div>{!filtered.length && <div className="empty-state">没有符合条件的项目。</div>}</div>;
}

export function TaskCenter() {
  const { projects, openProject, setError } = useStudioStore();
  const [projectId, setProjectId] = useState('all');
  const [tasks, setTasks] = useState<GenerationTask[]>([]);
  const [busy, setBusy] = useState(false);
  const loadSequence = useRef(0);
  const currentFilter = useRef({projects,projectId});
  currentFilter.current = {projects,projectId};
  const load = async () => {
    const sequence = ++loadSequence.current;
    const filter = currentFilter.current;
    setBusy(true);
    try { const results = await Promise.all(filter.projects.filter(p => filter.projectId === 'all' || p.id === filter.projectId).map(p => api.listGenerationTasks(p.id))); if(sequence===loadSequence.current)setTasks(results.flatMap(r => r.tasks).sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))); }
    catch (e) { if(sequence===loadSequence.current)setError(String(e)); }
    finally { if(sequence===loadSequence.current)setBusy(false); }
  };
  useEffect(() => { void load(); return()=>{loadSequence.current++;}; }, [projectId, projects]);
  const update = async (task: GenerationTask, retry: boolean) => { setBusy(true); try { await (retry ? api.retryGenerationTask(task.project_id!, task.id) : api.refreshGenerationTask(task.project_id!, task.id)); await load(); } catch (e) { setError(String(e)); } finally { setBusy(false); } };
  return <div className="body workspace-page"><span className="eyebrow">RENDERS & HISTORY</span><h1>生成任务与成果</h1><p className="subtle">模型生成任务与本地样片分别标记；已提交任务由后端持续查询。</p><div className="workspace-filters"><select aria-label="筛选任务项目" value={projectId} onChange={e => setProjectId(e.target.value)}><option value="all">全部项目</option>{projects.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}</select><button className="secondary-btn" disabled={busy} onClick={() => void load()}>{busy ? '读取中…' : '刷新任务'}</button><span>{tasks.length} 条任务</span></div><div className="task-result-grid">{tasks.map(task => <article className="work-card task-result" key={task.id}><div className="section-head"><strong>{projects.find(p => p.id === task.project_id)?.title}</strong><span>{task.status === 'dry_run' ? '本地样片完成' : task.status === 'reconciliation_required' ? '待核对原订单' : task.status}</span></div>{task.kind==='image'?<ImageTaskResult task={task}/>:task.result?.artifact_url ? <video controls playsInline preload="auto" poster={task.result.poster_url} src={task.result.artifact_url}/> : <div className="empty-state">{task.status.includes('failed') ? '任务失败，查看下方错误' : '暂无可播放文件'}</div>}<p>{task.result?.label || task.provider} · 第 {task.attempt} 次执行</p><small>{task.created_at}</small><TaskErrors status={task.status} errors={task.errors}/><div className="editor-actions"><button className="secondary-btn" onClick={() => void openProject(task.project_id!,task.kind==='image'?'design':'video')}>打开项目</button>{task.result?.artifact_url && <a className="primary-btn" download href={task.result.artifact_url}>下载视频</a>}{['running', 'submitted'].includes(task.status) && <button disabled={busy} className="secondary-btn" onClick={() => void update(task, false)}>查询状态</button>}{task.can_retry && <button disabled={busy} className="secondary-btn" onClick={() => void update(task, true)}>{task.mode === 'real' ? '恢复原订单' : '重试'}</button>}</div></article>)}</div>{!busy && !tasks.length && <div className="empty-state">还没有生成任务。请打开项目，完成内容审核后开始视频创作。</div>}</div>;
}

export function CapabilityCenter() {
  const [providers, setProviders] = useState<ProviderCapability[]>([]);
  const [imageModels,setImageModels]=useState<ImageModel[]>([]);
  useEffect(()=>{void imageApi.models().then(r=>setImageModels(r.models)).catch(()=>{});},[]);
  const { setError } = useStudioStore();
  useEffect(() => { void api.capabilities().then(r => setProviders(r.providers)).catch(e => setError(String(e))); }, []);
  return <div className="body workspace-page"><span className="eyebrow">CONNECTED CAPABILITIES</span><h1>创作能力</h1><p className="subtle">选择适合项目的创作能力。模型暂不可用时，仍可继续编辑项目。</p><div className="workspace-projects">{providers.map(p => <article className="work-card capability-card" key={p.name}><span className="eyebrow">{p.enabled ? '可使用' : '暂不可用'}</span><h2>{p.name}</h2><p>{p.description}</p><p>{p.external ? '外部服务 · 按供应商计费' : '本地运行 · 不产生模型费用'}</p>{p.resolutions && <small>{p.duration_range?.join('–')} 秒 · {p.resolutions.join(' / ')}</small>}</article>)}{imageModels.map(m=><article className="work-card capability-card" key={m.id}><span className="eyebrow">{m.enabled?'可生成候选':'暂不可用'}</span><h2>{m.name}</h2><p>{m.unavailable_reason??'在角色、场景和风格页生成图片候选；人工采用后创建新版本。'}</p><small>{m.resolutions.join(' / ')} · {m.aspectRatios.join(' / ')}</small><p>参考图与版本可固定；生成内容的一致性需要人工检查。</p></article>)}</div><div className="work-card capability-card"><h2>当前可用</h2><p>项目保存与恢复、剧本导入与编辑、规则工作流审批、分镜编辑、素材归档、本地 MP4 测试样片、任务记录与下载。</p><h2>尚未接通</h2><p>H3 视频生成已连接平台后端，在项目中选择 H3 视频生成，添加参考素材、估价并确认提交。图像生成能力由上方后端目录显示；配音生成与自动剪辑尚未完成。</p></div></div>;
}

export function SkyMotionControl() {
  const [value, setValue] = useState(readSkyMotion);
  return <select className="sky-motion-control" aria-label="星空动效" value={value} onChange={e => { const next=e.target.value as SkyMotion; setValue(next); if(!writeSkyMotion(next))useStudioStore.getState().setToast('浏览器存储不可用，动效设置仅在本次打开期间生效。'); }}><option value="system">星空：跟随系统</option><option value="on">星空：开启跟随</option><option value="off">星空：静态</option></select>;
}

export function GenerationPreferences() {
  const { project, syncProject, setError, setToast } = useStudioStore();
  const [settings, setSettings] = useState<GenerationSettings>(project?.generation_settings ?? { duration_sec: 5, resolution: '360P' });
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (project) setSettings(project.generation_settings); }, [project?.id, project?.generation_settings.duration_sec, project?.generation_settings.resolution]);
  const save = async () => { if (!project) return; setBusy(true); try { await api.saveSettings(project.id, settings); await syncProject(await api.getProject(project.id)); setToast('样片参数已保存'); } catch (e) { setError(String(e)); } finally { setBusy(false); } };
  return <div className="generation-preferences"><div className="inspector-title">本地样片参数</div><label>总时长<select aria-label="样片时长" value={settings.duration_sec} onChange={e => setSettings({ ...settings, duration_sec: Number(e.target.value) })}>{[1, 2, 3, 4, 5, 6, 7, 8].map(n => <option key={n} value={n}>{n} 秒</option>)}</select></label><label>清晰度<select aria-label="样片清晰度" value={settings.resolution} onChange={e => setSettings({ ...settings, resolution: e.target.value as GenerationSettings['resolution'] })}>{['360P', '480P', '720P'].map(v => <option key={v}>{v}</option>)}</select></label><button className="secondary-btn" disabled={busy} onClick={() => void save()}>{busy ? '保存中…' : '保存样片参数'}</button></div>;
}

export function DesignReview() {
  const { project, run, setError } = useStudioStore();
  const [designs, setDesigns] = useState<Awaited<ReturnType<typeof api.designs>> | null>(null);
  useEffect(() => { if (project) { setDesigns(null); void api.designs(project.id).then(setDesigns).catch(e => setError(String(e))); } }, [project?.id, run?.state.pending_approval?.target_version_id]);
  const ids = [...(run?.state.character_version_ids ?? []), ...(run?.state.scene_version_ids ?? [])];
  return <details className="design-review" open><summary>查看当前版本角色与场景</summary>{designs ? [...designs.characters, ...designs.scenes].filter(item => ids.includes(item.id)).map(item => <div key={item.id}><strong>{item.name}</strong><p>{Object.entries(item.data).filter(([k]) => k !== 'name').map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join(' · ')}</p></div>) : <p>读取设定中…</p>}</details>;
}
