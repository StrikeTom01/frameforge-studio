import { useEffect, useState } from 'react';
import { api, type GenerationTask } from '../api/client';
import { useStudioStore } from '../state/store';
import { DesignReview, GenerationPreferences } from './WorkspacePages';

const stages: Record<string, string> = { draft: '创意草稿', script_review: '剧本待审核', design_review: '设定待审核', storyboard_review: '分镜待审核', ready_for_generation: '可以生成样片' };
const targets: Record<string, string> = { script: '剧本', design: '角色与场景', storyboard: '分镜' };

export function WorkflowInspector() {
  const { project, run, setRun, syncProject, setError, setToast, setTab, setView, draftScript } = useStudioStore();
  const [busy, setBusy] = useState(false);
  const [task, setTask] = useState<GenerationTask | null>(null);
  const [note, setNote] = useState('');
  useEffect(() => {
    let active = true;
    setTask(null);
    if (project) void api.listGenerationTasks(project.id).then(r => { if(active) setTask(r.tasks.find(t=>(t.kind??'video')==='video') ?? null); }).catch(e => { if(active) setError(String(e)); });
    return () => { active = false; };
  }, [project?.id]);
  useEffect(() => {
    if (!project || !task || !['submitted', 'running'].includes(task.status)) return;
    const timer = window.setInterval(() => { void api.refreshGenerationTask(project.id, task.id).then(setTask).catch(e => setError(String(e))); }, 4000);
    return () => window.clearInterval(timer);
  }, [project?.id, task?.id, task?.status]);
  if (!project) return null;
  const currentProject = () => useStudioStore.getState().project?.id === project.id;
  const act = (action: () => Promise<void>) => {
    if (busy) return; setBusy(true);
    void action().catch(e => { if(currentProject()) setError(String(e)); }).finally(() => setBusy(false));
  };
  const refresh = async () => syncProject(await api.getProject(project.id));
  const start = async () => { const next = await api.createRun(project.id); if(!currentProject())return; setRun(next); await refresh(); if(!currentProject())return; setTab('script'); setToast('规则剧本已创建，等待你审核'); };
  const approve = async (decision: 'approved' | 'rejected') => {
    if (!run) return;
    const result = await api.approveRun(project.id, run, decision); if(!currentProject())return; setRun(result.run); await refresh(); if(!currentProject())return;
    setToast(decision === 'approved' ? '已批准；点击继续流程进入下一环节' : '已退回；点击继续流程重新生成规则草案');
  };
  const resume = async () => {
    if (!run) return; const next = await api.resumeRun(project.id, run.id); if(!currentProject())return; setRun(next); await refresh(); if(!currentProject())return;
    if (next.state.pending_approval?.target_type === 'storyboard') setTab('storyboard');
    setToast(next.status === 'succeeded' ? '全部审批已完成，可以生成样片' : '已到达下一人工审批环节');
  };
  const generate = async () => {
    const next = await api.createGenerationTask(project.id, { prompt: project.concept, shots: project.shots.map(s => ({ title: s.title, description: s.description, prompt: s.prompt, duration_sec: s.duration_sec })) });
    if(!currentProject())return;
    setTask(next); await refresh();
    if(!currentProject())return;
    if (next.status.includes('failed')) throw new Error(next.errors.at(-1)?.message || '样片生成失败');
    setToast('本地样片已生成并保存到素材库');
  };
  const pending = run?.state.pending_approval;
  const dirty = draftScript !== null && draftScript !== project.script;
  return <aside className="work-card inspector"><div className="inspector-head"><div className="director">✦</div><div><strong>制作控制台</strong><span>每一步都有结果</span></div></div><div className="inspector-scroll"><div className="agent-msg"><strong>{stages[project.status]}</strong><p>{run?.status === 'queued' ? '当前版本已处理，点击继续流程推进到下一环节。' : pending ? `请检查${targets[pending.target_type]}内容，然后批准或退回。` : project.status === 'ready_for_generation' ? '审核已完成。可按已保存参数生成本地测试样片。' : '编写或导入自己的剧本，也可以用规则模板跑通制作流程。'}</p><small>规则草案与本地样片均非 AI 生成。</small></div>
      <div className="detail-row"><span>当前版本</span><strong>Rev {project.revision}</strong></div><div className="detail-row"><span>分镜</span><strong>{project.shots.length} 个</strong></div>
      {pending?.target_type === 'design' && <DesignReview/>}
      {(run?.status === 'failed' || run?.status === 'running') && <div className="task-error" role="status"><p>{run.status === 'failed' ? '此运行未完成。恢复会沿用原运行与已保存结果；未知的外部调用不会自动再次提交。' : '此运行正在执行。若执行器已退出，可在租约到期后恢复；正在执行时服务端会拒绝重复运行。'}</p><button className="secondary-btn" disabled={busy} onClick={() => act(resume)}>恢复原运行</button></div>}
      {run?.status === 'failed' && run.errors?.length > 0 && <p role="alert" className="task-error">{run.errors.at(-1)?.message}</p>}
      <fieldset disabled={busy || run?.status === 'failed' || run?.status === 'running'} className="workflow-actions-fieldset"><div className="inspector-actions">
        {dirty ? <p className="task-error">剧本有未保存修改。请先保存，再审核或生成。</p> : run?.status === 'waiting_approval' ? <><button className="secondary-btn" onClick={() => setTab(pending?.target_type === 'storyboard' ? 'storyboard' : 'script')}>查看{targets[pending?.target_type ?? 'script']}</button><button className="primary-btn" onClick={() => act(() => approve('approved'))}>批准当前{targets[pending?.target_type ?? 'script']}版本</button><button className="secondary-btn" onClick={() => act(() => approve('rejected'))}>退回重生成</button></> : run?.status === 'queued' ? <button className="primary-btn" onClick={() => act(resume)}>继续流程</button> : project.status === 'draft' ? <><button className="primary-btn" onClick={() => act(start)}>创建规则剧本</button><button className="secondary-btn" onClick={() => setTab('script')}>手写 / 导入剧本</button></> : project.status === 'script_review' ? <><button className="secondary-btn" onClick={() => setTab('script')}>查看剧本</button><button className="primary-btn" onClick={() => act(async () => { await syncProject(await api.approveScript(project.id)); setTab('storyboard'); setToast('剧本已确认，规则分镜已创建'); })}>确认剧本并创建分镜</button></> : project.status === 'storyboard_review' ? <><button className="secondary-btn" onClick={() => setTab('storyboard')}>检查分镜</button><button className="primary-btn" onClick={() => act(async () => { await syncProject(await api.approveStoryboard(project.id)); setToast('分镜已确认，可以生成本地样片'); })}>确认当前分镜</button></> : project.status === 'ready_for_generation' ? <><button className="primary-btn" onClick={() => act(generate)}>生成本地测试样片</button><button className="secondary-btn" onClick={() => setView('tasks')}>查看全部生成结果</button></> : <button className="secondary-btn" onClick={() => act(start)}>重新启动规则流程</button>}
      </div></fieldset>{busy && <p role="status" className="small-note">正在处理，请稍候…</p>}
      {task && <div className="generation-task-card"><div className="inspector-title">最近生成 · {task.status === 'dry_run' ? '样片完成' : task.status}</div>{task.result?.artifact_url && <div className="generated-preview"><video controls playsInline preload="auto" poster={task.result.poster_url} src={task.result.artifact_url}/><small>{task.result.duration_sec}s · {task.result.label}</small><a className="ghost-btn" href={task.result.artifact_url} download>下载样片</a></div>}{task.errors?.length > 0 && <p className="task-error">{task.errors.at(-1)?.message}</p>}<button className="secondary-btn" onClick={() => setView('tasks')}>打开任务记录</button></div>}
      <button className="primary-btn" onClick={() => setTab('video')}>进入视频创作</button>
      <GenerationPreferences/>
      <div className="inspector-title activity-title">最近活动</div>{project.events.slice(0, 5).map(e => <div className="detail-row" key={e.id}><span className="activity-message">{e.message}</span></div>)}
    </div><div className="inspector-footer"><div className="mini-composer"><textarea aria-label="项目备注" value={note} onChange={e => setNote(e.target.value)} placeholder="写下制作备注…" maxLength={3000}/><button aria-label="保存备注" disabled={busy || !note.trim()} onClick={() => act(async () => { await syncProject(await api.addNote(project.id, note.trim())); setNote(''); setToast('备注已保存'); })}>↑</button></div></div></aside>;
}
