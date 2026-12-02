import { ProductionSelection } from '../features/production/ProductionPanel';
import {taskShotId} from '../features/production/model';
import { useEffect, useState } from 'react';
import { api, type GenerationTask } from '../api/client';
import { useStudioStore } from '../state/store';
import { sortVideoVersions } from '../state/videoDraft';
import { VideoComposer } from './VideoComposer';

const activeStatuses = ['submitted', 'running', 'pending', 'processing'];
const statusNames: Record<string, string> = { completed: '已完成', submitted: '已提交', running: '生成中', queued: '排队中', pending: '排队中', processing: '生成中', failed: '失败', retryable_failed: '可恢复', needs_review: '待处理', reconciliation_required: '待核对原订单' };
export function VideoWorkspace() {
  const { project, productionShotId, syncProject, setError, setView } = useStudioStore();
  const [tasks, setTasks] = useState<GenerationTask[]>([]), [selected, setSelected] = useState('');
  const [reuse, setReuse] = useState<GenerationTask | null>(null), [loading, setLoading] = useState(true);
  const [recovering, setRecovering] = useState(false);
  const upsert = (task: GenerationTask) => { setTasks(items => sortVideoVersions([task, ...items.filter(t => t.id !== task.id)])); setSelected(task.id); };
  useEffect(() => {
    let active = true; setTasks([]); setSelected(''); setLoading(true);
    if (project) void api.listGenerationTasks(project.id).then(r => { if (active) { const videos = sortVideoVersions(r.tasks.filter(t => t.mode === 'real' && (t.kind??'video') === 'video')); setTasks(videos); setSelected(videos[0]?.id || ''); } }).catch(e => { if (active) setError(String(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [project?.id]);
  const pendingIds = tasks.filter(t => activeStatuses.includes(t.status)).map(t => t.id).sort().join(',');
  useEffect(() => {
    if (!project || !pendingIds) return;
    let active = true, pending = false;
    const timer = window.setInterval(async () => {
      if (pending) return; pending = true;
      try {
        for (const id of pendingIds.split(',')) {
          if (!active) break;
          const updated = await api.refreshGenerationTask(project.id, id);
          if (active) { setTasks(items => items.map(t => t.id === id ? updated : t)); if (updated.status === 'completed') { const fresh = await api.getProject(project.id); if (active && useStudioStore.getState().project?.id === project.id) await syncProject(fresh); } }
        }
      } catch (e) { if (active) setError(String(e)); }
      finally { pending = false; }
    }, 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [project?.id, pendingIds]);
  const visibleTasks = productionShotId ? tasks.filter(t=>taskShotId(t)===productionShotId) : tasks;
  const task = visibleTasks.find(t => t.id === selected) ?? visibleTasks[0];
  const referenceAsset = project?.assets.find(a => a.media_type.startsWith('video/') && a.url === task?.result?.artifact_url);
  return <><ProductionSelection/><div className="video-workspace"><VideoComposer onTask={upsert} reuse={reuse}/><section className="real-video-output"><span className="eyebrow">VIDEO VERSIONS</span><h2>作品与版本</h2><p className="small-note">每次生成独立保存。载入原参数只更新编辑区，不会自动生成。</p>
    <div className="video-version-list" aria-label="视频版本列表">{visibleTasks.map((t, i) => <button type="button" key={t.id} className={t.id === task?.id ? 'selected' : ''} onClick={() => setSelected(t.id)}><strong>版本 {visibleTasks.length - i} · {statusNames[t.status] || t.status}</strong><small>{t.created_at || t.id}</small><span>{String(t.parameters?.prompt || '视频任务').slice(0, 90)}</span></button>)}</div>
    {loading ? <p role="status">正在加载版本…</p> : task ? <><p>{statusNames[task.status] || task.status}</p><small>任务号：{task.provider_job_id || task.id}</small>{task.result?.artifact_url && <><video key={task.id} controls playsInline preload="metadata" src={task.result.artifact_url}/><a className="primary-btn" href={task.result.artifact_url} download>下载视频</a></>}
      <button type="button" className="secondary-btn" disabled={!task.parameters} onClick={() => setReuse({...task})}>载入原参数再创作</button>
      {referenceAsset && <button type="button" className="secondary-btn" onClick={() => setReuse({...task, parameters: {...task.parameters, mode: 'reference', images: [], videos: [], audios: [], image_asset_ids: [], image_refs: [], video_asset_ids: [referenceAsset.id], audio_asset_ids: [], audio_refs: []}})}>用作参考</button>}
      {referenceAsset && <p className="small-note">参考视频的时长、尺寸与大小会在估价前校验，不符合模型限制时会说明原因。</p>}
      {(task.errors || []).slice(-3).map((error, i) => <p className="task-error" key={i}>{error.message}</p>)}
      {task.status === 'reconciliation_required' && <p role="status" className="task-error">上次提交的受理结果尚未确认，平台已停止重复提交。请保留任务号核对原订单；不要用新订单代替查询。</p>}
      {task.can_retry && <button type="button" disabled={recovering} className="secondary-btn" onClick={() => { if (!project || recovering) return; setRecovering(true); void api.retryGenerationTask(project.id, task.id).then(updated => { if (useStudioStore.getState().project?.id === project.id) upsert(updated); }).catch(e => setError(String(e))).finally(() => setRecovering(false)); }}>恢复原订单</button>}
    </> : <div className="empty-state"><strong>从一个镜头开始</strong><p>选择分镜或写提示词，完成审核、估价并确认后提交。这里保存任务状态与成片版本。</p></div>}<button className="secondary-btn" onClick={() => setView('tasks')}>查看全部任务</button></section></div></>;
}
