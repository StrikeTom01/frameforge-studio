import {shotDraft, taskShotId} from '../features/production/model';
import { useEffect, useRef, useState } from 'react';
import { api, type GenerationTask, type VideoQuote } from '../api/client';
import { useStudioStore } from '../state/store';
import { visualApi, type ShotBinding } from '../features/design/api';

import { AssistantPanel } from './AssistantPanel';
import { hasUnrestorableReferences, loadVideoDraft, saveVideoDraft, taskVideoDraft } from '../state/videoDraft';
/** User-facing composer. Provider configuration remains exclusively on the server. */
export function VideoComposer({ onTask, reuse }: { onTask: (task: GenerationTask) => void; reuse: GenerationTask | null }) {
  const { project, productionShotId, draftScript, setError, setToast, syncProject } = useStudioStore();
  const initial = useRef(project ? loadVideoDraft(project.id, project.concept, project.aspect_ratio) : null).current;
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const [ratio, setRatio] = useState(initial?.ratio || '16:9');
  const [storageWarning, setStorageWarning] = useState(false);
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [prompt, setPrompt] = useState(initial?.prompt ?? '');
  const [duration, setDuration] = useState(initial?.duration ?? 4);
  const [resolution, setResolution] = useState(initial?.resolution ?? '768p');
  const [mode, setMode] = useState(initial?.mode ?? 'text-to-video');
  const [images, setImages] = useState<string[]>(initial?.images || []);
  const [videos, setVideos] = useState<string[]>(initial?.videos || []);
  const [audios, setAudios] = useState<string[]>(initial?.audios || []);
  const [selectedShot, setSelectedShot] = useState(productionShotId || initial?.selectedShot || '');
  const [binding, setBinding] = useState<ShotBinding | null>(null), [bindingLoadedFor, setBindingLoadedFor] = useState('');
  const [bindingError, setBindingError] = useState('');
  useEffect(() => {
    const shot=project?.shots.find(s=>s.id===productionShotId);
    if(shot){const d=shotDraft(shot);setSelectedShot(d.selectedShot);setPrompt(d.prompt);setDuration(d.duration);}
  },[project?.id,project?.revision,productionShotId]);
  useEffect(() => {
    let live = true; setBinding(null); setBindingLoadedFor(''); setBindingError('');
    if (!project || !selectedShot) return;
    // A different shot must never inherit the previous shot's pinned media.
    setImages([]); setVideos([]); setAudios([]); setMode('text-to-video');
    void visualApi.binding(project.id, selectedShot).then(b => {
      if (!live) return;
      if (b.stale) { setBindingError('镜头引用已变化，请在分镜中核对并保存后再生成。'); return; }
      if (b.id) {
        const refs = b.references ?? [];
        const ordered = refs.some(r => r.purpose === 'first_frame') ? [...refs].sort((a,b) => Number(a.purpose !== 'first_frame')-Number(b.purpose !== 'first_frame')) : refs;
        setBinding(b); setImages(ordered.map(r => r.asset_id)); setVideos([]); setAudios([]);
        setMode(refs.every(r => r.purpose === 'reference') ? refs.length ? 'reference' : 'text-to-video' : refs.length === 1 ? 'first-frame' : 'first-last');
      }
      setBindingLoadedFor(selectedShot);
    }).catch(e => live && setBindingError(String(e)));
    return () => { live = false; };
  }, [project?.id, project?.revision, selectedShot]);
  const [quote, setQuote] = useState<VideoQuote | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [quoteDeadline, setQuoteDeadline] = useState(0);
  const [tick, setTick] = useState(Date.now());
  useEffect(() => { void api.capabilities().then(r => setConnected(r.providers.some(p => p.name === 'minimax-h3' && p.enabled))).catch(e => setError(String(e))); }, []);
  useEffect(() => { if (project) setStorageWarning(!saveVideoDraft(project.id, {prompt, duration, resolution, mode, images, videos, audios, selectedShot, ratio})); }, [project?.id, prompt, duration, resolution, mode, images, videos, audios, selectedShot, ratio]);
  useEffect(() => {
    if (!reuse || !project || (reuse.project_id && reuse.project_id !== project.id)) return;
    const d = taskVideoDraft(reuse, project.concept, project.aspect_ratio);
    const available = new Set(project.assets.map(a => a.id));
    setPrompt(d.prompt); setDuration(d.duration); setResolution(d.resolution); setMode(d.mode); setRatio(d.ratio); setSelectedShot(taskShotId(reuse));
    setImages(d.images.filter(id => available.has(id))); setVideos(d.videos.filter(id => available.has(id))); setAudios(d.audios.filter(id => available.has(id)));
    setQuote(null); setConfirmed(false);
    setToast(hasUnrestorableReferences(reuse) ? '参数已载入，但历史外部链接无法直接恢复为项目素材，请上传并重新选择参考。未提交生成。' : [...d.images, ...d.videos, ...d.audios].some(id => !available.has(id)) ? '参数已载入；部分历史素材已不存在，请重新选择。未提交生成。' : '原参数已载入，可修改后再生成；未创建新任务。');
  }, [reuse]);
  useEffect(() => { setQuote(null); setConfirmed(false); }, [prompt, duration, resolution, mode, images, videos, audios, project?.revision, project?.aspect_ratio, ratio, binding?.digest, selectedShot]);
  useEffect(() => { if (!quote) return; const t = window.setInterval(() => setTick(Date.now()), 1000); return () => window.clearInterval(t); }, [quote]);
  const parameterVersion = JSON.stringify([project?.id, project?.revision, prompt, duration, resolution, ratio, mode, images, videos, audios, binding?.digest, selectedShot]);
  const currentParameters = useRef(parameterVersion); currentParameters.current = parameterVersion;
  if (!project) return null;
  const ready = project.status === 'ready_for_generation' && (draftScript === null || draftScript === project.script) && (!selectedShot || bindingLoadedFor === selectedShot) && duration >= 4 && duration <= 15;
  const parameters = { prompt, duration_sec: duration, resolution, aspect_ratio: ratio, mode,
    image_asset_ids: mode === 'text-to-video' ? [] : images, video_asset_ids: mode === 'reference' ? videos : [],
    audio_asset_ids: mode === 'reference' ? audios : [], ...(selectedShot ? {shot_id:selectedShot} : {}), ...(binding?.id ? {binding_digest:binding.digest} : {}) };
  const act = async (fn: () => Promise<void>) => { if (busy) return; setBusy(true); try { await fn(); } catch (e) { setError(String(e)); } finally { setBusy(false); } };
  const upload = async (file: File, select: (id: string) => void) => {
    await act(async () => {
      const previousIds = new Set(project.assets.map(a => a.id));
      const updated = await api.uploadAsset(project.id, file);
      if (!alive.current || useStudioStore.getState().project?.id !== project.id) return;
      await syncProject(updated);
      const added = updated.assets.find(a => !previousIds.has(a.id) && a.filename === file.name);
      if (added) select(added.id);
      setToast('素材已上传并选中');
    });
  };
  return <section className="real-video-panel" aria-label="视频创作">
    <div className="real-video-title"><strong>视频创作</strong><span>提示词 → 视频</span></div>
    <p className="small-note">选择一个分镜，或直接编写画面描述。每次提交生成一段视频，结果进入项目素材库。</p>
    {!connected && <p className="model-unavailable" role="status">此模型暂不可用。你可以继续编辑剧本、分镜和参考素材，服务恢复后再生成。</p>}
    {storageWarning && <p role="status">浏览器存储不可用，当前参数仅保留到关闭页面。</p>}
    {(duration < 4 || duration > 15) && <p role="alert">已载入镜头原时长 {duration} 秒；当前模型支持 4–15 秒，请调整后再估价。</p>}
    {bindingError && <p role="alert" className="task-error">{bindingError}</p>}
    {binding?.id && <p role="status" className="design-message">已载入镜头引用 V{binding.version}：{binding.references?.length ?? 0} 张固定版本图片。生成前会再次核对文件和版本。<button className="ghost-btn" onClick={() => {setSelectedShot('');useStudioStore.getState().selectProductionShot('');}}>解除镜头绑定，手动编写</button></p>}
    <fieldset disabled={busy}>
      <label>视频模型<select aria-label="视频模型" value="minimax-h3" onChange={() => {}}><option value="minimax-h3">MiniMax H3{connected ? '' : ' · 暂不可用'}</option></select></label>
      <label>分镜内容<select aria-label="选择分镜" value={selectedShot} onChange={e => { setSelectedShot(e.target.value); useStudioStore.getState().selectProductionShot(e.target.value); const shot = project.shots.find(s => s.id === e.target.value); if (shot) { const d=shotDraft(shot);setPrompt(d.prompt);setDuration(d.duration);useStudioStore.getState().selectProductionShot(shot.id); } }}><option value="">手动编写 / 选择分镜</option>{project.shots.map((s, i) => <option key={s.id} value={s.id}>{i + 1}. {s.title}</option>)}</select></label>
      <label>视频提示词<textarea aria-label="视频提示词" rows={5} maxLength={20000} value={prompt} onChange={e => setPrompt(e.target.value)}/></label>
      <AssistantPanel purpose="prompt" project={project} input={prompt} context={project.shots.find(s => s.id === selectedShot)?.description || project.concept} onAdopt={setPrompt}/>
      <label>画面比例<select aria-label="视频画面比例" value={ratio} onChange={e => setRatio(e.target.value)}>{['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'].map(r => <option key={r}>{r}</option>)}</select></label>
      <div className="real-video-options"><label>时长<select aria-label="视频时长" value={duration} onChange={e => setDuration(Number(e.target.value))}>{[...new Set([duration,...Array.from({ length: 12 }, (_, i) => i + 4)])].sort((a,b)=>a-b).map(n => <option key={n} value={n}>{n} 秒</option>)}</select></label><label>分辨率<select value={resolution} onChange={e => setResolution(e.target.value)}><option value="768p">768P</option><option value="2k">2K</option></select></label></div>
      <label>生成方式<select disabled={!!binding?.id} value={mode} onChange={e => setMode(e.target.value)}><option value="text-to-video">文生视频</option><option value="first-frame">首帧图片</option><option value="first-last">首尾帧图片</option><option value="reference">多模态参考</option></select></label>
      {mode !== 'text-to-video' && <ReferencePicker kind="image" label={mode === 'first-last' ? '首帧和尾帧（按选择顺序）' : '参考图片'} ids={images} setIds={setImages} maximum={mode === 'first-last' ? 2 : mode === 'first-frame' ? 1 : 9} busy={busy || !!binding?.id} upload={upload}/>}
      {mode === 'reference' && <><ReferencePicker kind="video" label="参考视频" ids={videos} setIds={setVideos} maximum={3} busy={busy || !!binding?.id} upload={upload}/><ReferencePicker kind="audio" label="参考音频" ids={audios} setIds={setAudios} maximum={3} busy={busy || !!binding?.id} upload={upload}/><small>参考音视频的时长由平台自动检测，无需填写地址。</small></>}
      {!ready && <p className="small-note">保存修改并完成当前版本的人工审批后，可获取估价和提交。<button type="button" className="ghost-btn" onClick={() => useStudioStore.getState().setTab(project.status === "draft" || project.status === "script_review" ? "script" : "storyboard")}>前往编辑与审核</button></p>}
      <button className="secondary-btn" disabled={!connected || !ready || !prompt.trim()} onClick={() => void act(async () => { setQuote(null); setConfirmed(false); const requestedParameters = currentParameters.current; const price = await api.quoteVideo(project.id, parameters); if (!alive.current || requestedParameters !== currentParameters.current) return; setQuote(price); setQuoteDeadline(Date.now() + price.expires_in_seconds * 1000); setTick(Date.now()); })}>获取实时估价（不生成）</button>
      {quote && <div className="real-video-quote"><strong>预计 ¥{quote.estimated_rmb.toFixed(3)}</strong><p>本次冻结 / 备用渠道上界：¥{quote.maximum_rmb.toFixed(3)}。费用按实际生成结果结算。</p><p>{tick < quoteDeadline ? '估价有效期 5 分钟；修改参数后需重新估价。' : '估价已过期，请重新获取。'}</p><label className="paid-confirm"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我确认提交这段视频，并接受上述费用上界。</label><button className="primary-btn" disabled={!ready || !confirmed || tick >= quoteDeadline} onClick={() => void act(async () => { const result = await api.generateRealVideo(project.id, parameters, quote); if (!alive.current) return; onTask(result); setConfirmed(false); setQuote(null); if (result.status.includes('failed')) throw new Error(result.errors.at(-1)?.message || '提交失败'); setToast('视频任务已受理，可在任务中心继续查看'); })}>确认并生成视频</button></div>}
    </fieldset>
    {busy && <p role="status">正在处理，请稍候…</p>}
  </section>;
}

function ReferencePicker({ kind, label, ids, setIds, maximum, busy, upload }: {
  kind: 'image' | 'video' | 'audio'; label: string; ids: string[]; setIds: (ids: string[]) => void;
  maximum: number; busy: boolean; upload: (file: File, select: (id: string) => void) => Promise<void>;
}) {
  const assets = useStudioStore(s => s.project?.assets ?? []).filter(a => a.media_type.startsWith(kind + '/'));
  const accept = { image: 'image/png,image/jpeg,image/webp', video: 'video/mp4', audio: 'audio/mpeg,audio/wav' }[kind];
  return <div className="reference-picker"><strong>{label} · {ids.length}/{maximum}</strong>
    <div className="reference-picker-list">{assets.map(asset => <label key={asset.id} className="reference-choice"><input type="checkbox" checked={ids.includes(asset.id)} disabled={busy || (!ids.includes(asset.id) && ids.length >= maximum)} onChange={e => setIds(e.target.checked ? [...ids, asset.id] : ids.filter(id => id !== asset.id))}/>{kind === 'image' && <img src={asset.url} alt=""/>}<span>{asset.filename}{ids.includes(asset.id) && <small>已选 {ids.indexOf(asset.id) + 1}</small>}</span></label>)}</div>
    {!assets.length && <p className="small-note">项目中还没有这类素材，直接上传即可。</p>}
    <label>上传{label}<input aria-label={'上传' + label} type="file" accept={accept} disabled={busy || ids.length >= maximum} onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void upload(file, id => setIds([...ids, id])); }}/></label>
    <small>选择顺序即参考顺序；取消勾选可重新排序。单个文件不超过 15MB。</small>
  </div>;
}
