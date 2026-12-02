import { useEffect, useRef, useState } from 'react';
import { exportApi, type AdoptedState, type ExportClip, type ExportDocument, type ExportJob, type ExportSource, type ExportVersion } from './api';
import './exports.css';
import { useStudioStore } from '../../state/store';

export interface ExportWorkspaceProps { projectId?: string | null }
const empty = (): ExportDocument => ({ clips: [], music: null, aspect_ratio: '16:9' });
const labels: Record<ExportJob['status'], string> = { queued: '排队中', running: '正在导出', interrupted: '中断，等待手动恢复', failed: '导出失败', succeeded: '导出成功' };

/** Project key ensures pending responses and unsaved edits never cross projects. */
export function ExportWorkspace({ projectId }: ExportWorkspaceProps) {
  return projectId ? <ProjectExports key={projectId} projectId={projectId} /> : <section className="export-workspace">请先选择项目。</section>;
}

function ProjectExports({ projectId }: { projectId: string }) {
  const [sources, setSources] = useState<ExportSource[]>([]);
  const [versions, setVersions] = useState<ExportVersion[]>([]);
  const [jobs, setJobs] = useState<ExportJob[]>([]);
  const [adopted, setAdopted] = useState<AdoptedState | null>(null);
  const [head, setHead] = useState(0);
  const [selected, setSelected] = useState(0);
  const [draft, setDraft] = useState<ExportDocument>(empty);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const dragIndex = useRef<number | null>(null);
  const mounted = useRef(true);
  const pendingKey = `frameforge:export-request:${projectId}`;

  useEffect(() => {
    useStudioStore.getState().setNavigationGuard(dirty ? '剪辑时间线有未保存修改，请先保存或放弃修改。' : busy ? '剪辑工作区正在处理，请稍候。' : '');
    return () => useStudioStore.getState().setNavigationGuard('');
  }, [dirty, busy]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  useEffect(() => {
    mounted.current = true;
    Promise.all([exportApi.sources(projectId), exportApi.versions(projectId), exportApi.jobs(projectId), exportApi.adopted(projectId)])
      .then(([s, v, j, a]) => {
        if (!mounted.current) return;
        setSources(s.sources); setVersions(v.versions); setHead(v.head_version); setJobs(j.jobs); setAdopted(a);
        if (v.versions[0]) { setDraft(v.versions[0]); setSelected(v.versions[0].version); }
      }).catch(e => { if (mounted.current) setError(String(e.message ?? e)); })
      .finally(() => { if (mounted.current) setBusy(false); });
    return () => { mounted.current = false; };
  }, [projectId]);

  useEffect(() => {
    if (!jobs.some(j => j.status === 'queued' || j.status === 'running')) return;
    let active = true, polling = false;
    const timer = window.setInterval(async () => {
      if (polling) return;
      polling = true;
      try { const result = await exportApi.jobs(projectId); if (active) setJobs(result.jobs); }
      catch (e) { if (active) setError(`状态刷新失败：${(e as Error).message}`); }
      finally { polling = false; }
    }, 1200);
    return () => { active = false; window.clearInterval(timer); };
  }, [projectId, jobs.some(j => j.status === 'queued' || j.status === 'running')]);

  function edit(value: ExportDocument) { setDraft(value); setDirty(true); setNotice(''); }
  function changeClip(index: number, patch: Partial<ExportClip>) {
    edit({ ...draft, clips: draft.clips.map((clip, i) => i === index ? { ...clip, ...patch } : clip) });
  }
  function move(from: number, to: number) {
    if (to < 0 || to >= draft.clips.length || from === to) return;
    const clips = [...draft.clips]; const [clip] = clips.splice(from, 1); clips.splice(to, 0, clip);
    edit({ ...draft, clips });
  }
  async function action(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try { await work(); } catch (e) { if (mounted.current) setError((e as Error).message); }
    finally { if (mounted.current) setBusy(false); }
  }
  function documentOnly(): ExportDocument { return { clips: draft.clips, music: draft.music, aspect_ratio: draft.aspect_ratio }; }
  const total = draft.clips.reduce((sum, clip) => sum + Math.max(1, Math.round((clip.out_sec - clip.in_sec) * 30)) / 30, 0);
  const invalid = !draft.clips.length || total > 1800 || draft.clips.some(c => {
    const source = sources.find(s => s.asset_id === c.asset_id);
    return !source?.available || !Number.isFinite(c.in_sec) || !Number.isFinite(c.out_sec) || c.in_sec < 0 || c.out_sec - c.in_sec < 1 / 30 || c.out_sec > (source.duration ?? 0);
  });

  return <section className="export-workspace" data-testid="export-workspace" aria-label="本地剪辑导出">
    <header><div><h2>本地剪辑导出</h2><p>选择已有视频，调整顺序与入出点，保存后导出 MP4。不会调用付费生成服务。</p></div>
      <button disabled={busy} onClick={() => void action(async () => {
        const [s, v, j, a] = await Promise.all([exportApi.sources(projectId), exportApi.versions(projectId), exportApi.jobs(projectId), exportApi.adopted(projectId)]);
        setSources(s.sources); setVersions(v.versions); setHead(v.head_version); setJobs(j.jobs); setAdopted(a); setNotice('已刷新列表，当前编辑内容保留。');
      })}>刷新素材与状态</button></header>
    {error && <p role="alert" className="export-error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {adopted?.available && <div className="export-source"><strong>优先使用每镜头已明确采用的视频</strong>
      <button disabled={busy || !adopted.ready} onClick={() => {
        if (dirty && !window.confirm('从逐镜采用创建版本将替换当前未保存的编辑，是否继续？')) return;
        void action(async () => {
          const version = await exportApi.fromAdoptions(projectId, head, draft.aspect_ratio);
          setVersions(v => [version, ...v]); setHead(version.version); setSelected(version.version); setDraft(version); setDirty(false); setNotice(`已按镜头顺序保存 V${version.version}，可继续裁切。`);
        });
      }}>从逐镜采用创建版本</button>
      {adopted.blockers.map((reason, i) => <small key={i}>{reason}</small>)}
    </div>}
    <div className="export-layout">
      <aside><h3>本项目视频</h3>{sources.filter(s => s.kind === 'video').length === 0 && <p>尚无视频，请先上传视频或完成视频任务。</p>}
        {sources.filter(s => s.kind === 'video').map(source => <div className="export-source" key={source.asset_id}>
          <strong>{source.filename}</strong><span>{source.task_ids.length ? '手动选择已完成任务（非镜头采用）' : '手动选择素材（非镜头采用）'} · {source.duration?.toFixed(2) ?? '—'} 秒</span>
          {!source.available && <small>{source.error}</small>}
          <button disabled={busy || !source.available} onClick={() => edit({ ...draft, clips: [...draft.clips, { asset_id: source.asset_id, in_sec: 0, out_sec: source.duration!, volume: 1 }] })}>添加 {source.filename}</button>
        </div>)}
      </aside>
      <main><div className="export-toolbar">
        <label>时间线版本<select aria-label="时间线版本" disabled={busy} value={selected} onChange={e => {
          const v = versions.find(v => v.version === Number(e.target.value));
          if (dirty && !window.confirm('切换版本将丢弃当前未保存的修改，是否继续？')) return;
          if (v) { setSelected(v.version); setDraft(v); setDirty(false); setError(''); setNotice(`已载入 V${v.version}`); }
        }}><option value={0} disabled>未保存</option>{versions.map(v => <option key={v.version} value={v.version}>V{v.version}</option>)}</select></label>
        <label>画幅<select aria-label="导出画幅" value={draft.aspect_ratio} disabled={busy} onChange={e => edit({ ...draft, aspect_ratio: e.target.value as ExportDocument['aspect_ratio'] })}><option>16:9</option><option>9:16</option><option>1:1</option></select></label>
        <span>{total.toFixed(2)} 秒 · {dirty ? '未保存修改' : selected ? `已保存 V${selected}` : '新时间线'}</span>
      </div>
      {versions.find(v => v.version === selected)?.source_mode === 'adoption_snapshot' && <p className="export-hint" role="note">历史采用快照：不代表当前镜头采用仍然有效。此版本固定使用保存时的素材；上游变化不会更新它。当前有效性请查看上方逐镜采用状态。</p>}
      <ol className="export-timeline" aria-label="剪辑时间线">{draft.clips.map((clip, index) => {
        const source = sources.find(s => s.asset_id === clip.asset_id);
        return <li key={`${clip.asset_id}-${index}`} draggable={!busy} onDragStart={e => { dragIndex.current = index; e.dataTransfer.setData('text/plain', String(index)); e.dataTransfer.effectAllowed = 'move'; }}
          onDragEnd={() => { dragIndex.current = null; }} onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); if (!busy && dragIndex.current !== null) move(dragIndex.current, index); dragIndex.current = null; }}>
          <strong>↕ {index + 1}. {source?.filename ?? '素材缺失'}</strong>
          <div className="export-clip-controls">
            <label>入点（秒）<input aria-label={`片段${index + 1}入点`} type="number" min={0} max={source?.duration} step={0.01} value={clip.in_sec} disabled={busy} onChange={e => changeClip(index, { in_sec: Number(e.target.value) })} /></label>
            <label>出点（秒）<input aria-label={`片段${index + 1}出点`} type="number" min={0} max={source?.duration} step={0.01} value={clip.out_sec} disabled={busy} onChange={e => changeClip(index, { out_sec: Number(e.target.value) })} /></label>
            <label>原声音量<input aria-label={`片段${index + 1}音量`} type="number" min={0} max={2} step={0.1} value={clip.volume} disabled={busy} onChange={e => changeClip(index, { volume: Number(e.target.value) })} /></label>
            <button aria-label={`上移片段${index + 1}`} disabled={busy || index === 0} onClick={() => move(index, index - 1)}>上移</button>
            <button aria-label={`下移片段${index + 1}`} disabled={busy || index === draft.clips.length - 1} onClick={() => move(index, index + 1)}>下移</button>
            <button aria-label={`移除片段${index + 1}`} disabled={busy} onClick={() => edit({ ...draft, clips: draft.clips.filter((_, i) => i !== index) })}>移除</button>
          </div>
        </li>;
      })}</ol>
      {!draft.clips.length && <p>从左侧添加视频。可拖动排序，也可使用上移、下移按钮。</p>}
      <div className="export-toolbar"><label>项目配乐<select aria-label="项目配乐" disabled={busy} value={draft.music?.asset_id ?? ''} onChange={e => edit({ ...draft, music: e.target.value ? { asset_id: e.target.value, volume: 0.25 } : null })}><option value="">无配乐</option>{sources.filter(s => s.kind === 'audio').map(s => <option key={s.asset_id} value={s.asset_id} disabled={!s.available}>{s.filename}{!s.available ? '（不可用）' : ''}</option>)}</select></label>
        {draft.music && <label>配乐音量<input aria-label="配乐音量" type="number" min={0} max={2} step={0.05} disabled={busy} value={draft.music.volume} onChange={e => edit({ ...draft, music: { ...draft.music!, volume: Number(e.target.value) } })} /></label>}
      </div><p className="export-hint">输出 H.264 / AAC，30 fps；片段时长就近对齐到帧。短配乐循环至片尾，无声视频补静音。每次导出固定使用所选已保存版本。</p>
      <div className="export-toolbar"><button disabled={busy || invalid || (!dirty && selected > 0)} onClick={() => void action(async () => {
        const version = await exportApi.save(projectId, head, documentOnly());
        setVersions(v => [version, ...v]); setHead(version.version); setSelected(version.version); setDraft(version); setDirty(false); setNotice(`已保存 V${version.version}`);
      })}>保存时间线</button>
      {dirty && <button disabled={busy} onClick={() => { const saved = versions.find(v => v.version === selected); setDraft(saved ?? empty()); setDirty(false); setError(''); setNotice('已放弃未保存修改。'); }}>放弃修改</button>}
      <button disabled={busy || dirty || !selected} onClick={() => void action(async () => {
        let receipt: { version: number; requestId: string } | null = null;
        try { receipt = JSON.parse(localStorage.getItem(pendingKey) ?? 'null'); } catch { /* replace invalid local receipt */ }
        if (!receipt || receipt.version !== selected) receipt = { version: selected, requestId: crypto.randomUUID() };
        localStorage.setItem(pendingKey, JSON.stringify(receipt));
        const job = await exportApi.create(projectId, selected, receipt.requestId);
        setJobs(previous => [job, ...previous.filter(j => j.id !== job.id)]);
        localStorage.removeItem(pendingKey); setNotice(`V${selected} 已进入本地导出队列`);
      })}>导出 MP4</button></div>
      {invalid && draft.clips.length > 0 && <p role="status">请检查素材与入出点：出点不得超过源时长，每段至少一帧，总时长不超过30分钟。</p>}
      </main>
    </div>
    <section aria-label="导出任务"><h3>导出任务</h3>{jobs.length === 0 && <p>尚无导出记录。</p>}{jobs.map(job => <article className="export-job" key={job.id} data-testid="export-job">
      <strong>V{job.version} · {labels[job.status]}</strong><span>第 {job.attempt}/3 次</span><progress aria-label={`V${job.version}导出进度`} value={job.progress} max={100} /><span>{job.progress}%</span>
      {job.error && <p role="alert">{job.error}</p>}
      {job.can_retry && <button disabled={busy} onClick={() => void action(async () => { const next = await exportApi.retry(projectId, job); setJobs(items => items.map(j => j.id === next.id ? next : j)); })}>{job.status === 'interrupted' ? '恢复导出' : '重试导出'}</button>}
      {job.status === 'succeeded' && <a href={exportApi.download(projectId, job)} download>下载 MP4</a>}
    </article>)}</section>
  </section>;
}

export default ExportWorkspace;
