import { useEffect, useRef, useState } from 'react';
import { api, HttpError, type GenerationTask } from '../../api/client';
import type { ProviderCapability } from '../../types';
import { AssistantPanel } from '../../components/AssistantPanel';
import { useStudioStore } from '../../state/store';
import { canStartNewSession, readQuickSession, referenceError, referenceMode, saveQuickSession, taskStatus, terminalTask, type QuickSession } from './session';
import './quick.css';

const busyGuard = '正在处理本次创作，请等待回执后再切换页面。';

export function QuickCreation({ providers, onBusy }: {providers: ProviderCapability[]; onBusy?: (busy:boolean)=>void}) {
  const [session, setSession] = useState<QuickSession | null>(readQuickSession);
  const current = useRef(session); current.current = session;
  const [idea, setIdea] = useState(session?.concept ?? '');
  const [duration, setDuration] = useState(session?.duration ?? 4);
  const [resolution, setResolution] = useState(session?.resolution ?? '768p');
  const [ratio, setRatio] = useState(session?.ratio ?? '16:9');
  const [mode, setMode] = useState('auto');
  const [files, setFiles] = useState<File[]>([]);
  const [review, setReview] = useState(false), [paid, setPaid] = useState(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [task, setTask] = useState<GenerationTask | null>(null), [tick, setTick] = useState(Date.now());
  const lock = useRef(false), alive = useRef(true);
  const model = providers.find(p => p.name === 'minimax-h3');
  const available = !!model?.enabled;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    const prevent = (event:BeforeUnloadEvent) => { if(lock.current) {event.preventDefault();event.returnValue='';} };
    window.addEventListener('beforeunload',prevent);
    return () => {
      window.removeEventListener('beforeunload',prevent);
      if(useStudioStore.getState().navigationGuard===busyGuard) useStudioStore.getState().setNavigationGuard('');
    };
  },[]);
  const persist = (next: QuickSession | null) => {
    try { saveQuickSession(next); }
    catch { throw new Error('浏览器无法保存恢复记录，已停止操作。请允许本地存储后重试。'); }
    current.current = next;
    if (alive.current) setSession(next);
  };
  const act = async (action: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true; setBusy(true); onBusy?.(true); setError('');
    useStudioStore.getState().setNavigationGuard(busyGuard);
    try { await action(); }
    catch(e) { if (alive.current) setError(e instanceof Error ? e.message : String(e)); }
    finally {
      lock.current = false;
      if(useStudioStore.getState().navigationGuard===busyGuard) useStudioStore.getState().setNavigationGuard('');
      if (alive.current) {setBusy(false);onBusy?.(false);}
    }
  };
  const acceptTask = (s: QuickSession, result: GenerationTask) => {
    if (current.current?.requestId !== s.requestId) return;
    persist({...s, phase:'task', taskId:result.id});
    if (alive.current) { setTask(result); setPaid(false); }
  };
  const recover = async () => {
    const s = current.current;
    if (!s) return;
    if (s.taskId && s.projectId) {
      acceptTask(s, await api.generationTask(s.projectId, s.taskId)); return;
    }
    if (s.phase === 'submitting' && s.projectId && s.quote) {
      try { acceptTask(s, await api.videoOrderReceipt(s.projectId, s.quote.quote_id)); }
      catch(e) {
        if (e instanceof HttpError && e.httpStatus === 404)
          throw new Error('尚未查到原订单。不会自动重新生成，请稍后再次查询原任务。');
        throw e;
      }
      return;
    }
    if (!s.projectId) {
      const project = await api.quickProjectReceipt(s.requestId);
      persist({...s, projectId:project.id, shotId:project.shots[0]?.id,
        phase:s.expectedFiles ? 'uploading' : 'prepared',
        parameters:s.expectedFiles ? undefined : parametersFor({...s, shotId:project.shots[0]?.id})});
    }
  };
  useEffect(() => { if (current.current) void act(recover); }, []);
  useEffect(() => {
    if (!session?.quote) return;
    const timer = window.setInterval(() => setTick(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [session?.quote?.quote_id]);
  useEffect(() => {
    if (!task || terminalTask(task) || !session?.projectId) return;
    const pid = session.projectId, id = task.id, requestId = session.requestId;
    let pending = false, active = true;
    const timer = window.setInterval(async () => {
      if (pending) return; pending = true;
      try {
        const result = await api.refreshGenerationTask(pid,id);
        if (active && current.current?.requestId === requestId) setTask(result);
      } catch(e) { if (active) setError(String(e)); }
      finally { pending = false; }
    }, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [task?.id, task?.status, session?.projectId]);

  const prepare = async () => {
    const invalid = referenceError(mode,files);
    if (invalid) throw new Error(invalid);
    if (!available || idea.trim().length < 10) throw new Error('请填写至少10个字的画面描述，并选择可用的视频模型');
    // This click reviews exactly the displayed single-shot content. It does not authorize inference.
    let s: QuickSession = current.current ?? {
      version:1, requestId:crypto.randomUUID(), concept:idea.trim(), duration, resolution, ratio,
      mode:referenceMode(mode,files), phase:'preparing', references:[], expectedFiles:files.length,
    };
    if (s.phase !== 'preparing') throw new Error('请先处理已有创作记录');
    persist(s);
    const project = await api.quickProject({title:s.concept.slice(0,25), concept:s.concept,
      duration_sec:s.duration,aspect_ratio:s.ratio,confirm_content:true,request_id:s.requestId});
    s = {...s,projectId:project.id,shotId:project.shots[0]?.id,phase:'uploading'}; persist(s);
    for (const file of files) {
      const before = await api.getProject(project.id);
      const ids = new Set(before.assets.map(a => a.id));
      const after = await api.uploadAsset(project.id,file);
      const asset = after.assets.find(a => !ids.has(a.id) && a.filename === file.name);
      if (!asset) throw new Error('素材已上传但未能识别回执，已停止生成。请在工作台核对素材。');
      s = {...s,references:[...s.references,{id:asset.id,filename:asset.filename,media_type:asset.media_type,url:asset.url}]}; persist(s);
    }
    if (s.references.length !== s.expectedFiles) throw new Error('参考素材未全部上传，已停止生成');
    s = {...s,phase:'prepared',parameters:parametersFor(s)}; persist(s);
    await useStudioStore.getState().loadProjects();
    await quote(s);
  };
  const quote = async (s: QuickSession) => {
    if (!s.projectId || !s.parameters || s.references.length !== s.expectedFiles) throw new Error('创作内容或参考素材尚未准备完成');
    setPaid(false);
    const fresh = {...s,phase:'prepared' as const,quote:undefined,expiresAt:undefined}; persist(fresh);
    const price = await api.quoteVideo(s.projectId,s.parameters);
    if (current.current?.requestId !== s.requestId) return;
    persist({...fresh,phase:'quoted',quote:price,expiresAt:Date.now()+price.expires_in_seconds*1000});
    setTick(Date.now());
  };
  const submit = async () => {
    const s = current.current;
    if (!s?.projectId || !s.quote || !s.parameters || !paid || Date.now() >= (s.expiresAt ?? 0)) return;
    const pending = {...s,phase:'submitting' as const}; persist(pending); setPaid(false);
    try { acceptTask(pending, await api.generateRealVideo(s.projectId,s.parameters,s.quote)); }
    catch(e) {
      // Look up the original quote's durable order before allowing a new quote.
      try { acceptTask(pending,await api.videoOrderReceipt(s.projectId,s.quote.quote_id)); return; }
      catch(check) {
        if (e instanceof HttpError && e.httpStatus >= 400 && e.httpStatus < 500 && check instanceof HttpError && check.httpStatus === 404)
          persist({...s,phase:'prepared',quote:undefined,expiresAt:undefined});
      }
      throw e;
    }
  };
  const reset = () => { if(current.current && !canStartNewSession(current.current,task)) throw new Error('原订单状态尚未核实，请先查询或恢复原任务。'); persist(null); setTask(null); setReview(false); setPaid(false); setFiles([]); setError(''); };
  const open = () => { if (session?.projectId) void useStudioStore.getState().openProject(session.projectId,'video'); };
  const validQuote = !!session?.quote && tick < (session.expiresAt ?? 0);
  return <section className="quick-creation" aria-label="即刻造梦" data-testid="quick-creation">
    {!session ? <>
      <label className="quick-idea-label">描述你想看到的画面<textarea aria-label="创作想法" value={idea} maxLength={3000} rows={4} disabled={busy} onChange={e => {setIdea(e.target.value);setReview(false);}} placeholder="清晨的湖边，一只蓝色小机器人迎着金色阳光挥手，镜头缓慢前推……"/></label>
      <details className="quick-references"><summary>智能生成创意 · 可选</summary><AssistantPanel purpose="idea" input={idea} onAdopt={value => {if (!lock.current) {setIdea(value);setReview(false);}}}/></details>
      <div className="quick-options">
        <label>视频模型<select aria-label="快速视频模型" value="minimax-h3" disabled={busy || !available} onChange={()=>{}}><option value="minimax-h3">MiniMax H3{available ? '' : ' · 暂不可用'}</option></select></label>
        <label>清晰度<select aria-label="快速视频清晰度" value={resolution} disabled={busy} onChange={e=>{setResolution(e.target.value);setReview(false);}}>{(model?.resolutions ?? ['768p','2k']).map(r=><option key={r} value={r}>{r.toUpperCase()}</option>)}</select></label>
        <label>画面比例<select aria-label="快速视频比例" value={ratio} disabled={busy} onChange={e=>{setRatio(e.target.value);setReview(false);}}>{(model?.aspect_ratios ?? ['16:9','9:16','1:1','4:3']).filter(r=>['16:9','9:16','1:1','4:3'].includes(r)).map(r=><option key={r}>{r}</option>)}</select></label>
        <label>时长<select aria-label="快速视频时长" value={duration} disabled={busy} onChange={e=>{setDuration(Number(e.target.value));setReview(false);}}>{Array.from({length:12},(_,i)=>i+4).map(n=><option key={n} value={n}>{n} 秒</option>)}</select></label>
      </div>
      <details className="quick-references"><summary>参考素材与生成方式 · {files.length ? `${files.length} 个素材` : '可选'}</summary>
        <label>生成方式<select aria-label="快速视频生成方式" value={mode} disabled={busy} onChange={e=>{setMode(e.target.value);setReview(false);}}><option value="auto">自动 · 有素材时参考生成</option><option value="text-to-video">文生视频</option><option value="first-frame">首帧图片</option><option value="first-last">首尾帧图片</option><option value="reference">多模态参考</option></select></label>
        <input aria-label="快速视频参考素材" type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,audio/mpeg,audio/wav" disabled={busy} onChange={e=>{setFiles([...files,...Array.from(e.target.files??[])]);e.target.value='';setReview(false);}}/>
        <div className="quick-file-list">{files.map((f,i)=><button key={`${f.name}-${i}`} type="button" disabled={busy} onClick={()=>{setFiles(files.filter((_,n)=>n!==i));setReview(false);}}>{i+1}. {f.name} ×</button>)}</div>
        <small>最多9张图片、3段视频、3段音频；每个≤15 MB。素材会自动选入本次生成，费用确认后才传给模型。</small>
      </details>
      {review && <div className="quick-review" role="region" aria-label="创作内容确认"><strong>确认本次单镜头内容</strong><p>{idea}</p><p>{duration} 秒 · {ratio} · {resolution.toUpperCase()} · {files.length} 个参考素材</p><small>以这段画面描述作为剧本和分镜，不额外替你编写或批准隐藏内容。</small><button className="primary-btn" disabled={busy} onClick={()=>void act(prepare)}>确认内容并估价</button></div>}
      {!review && <button className="primary-btn quick-dream" disabled={busy || !available || idea.trim().length<10} onClick={()=>{const reason=referenceError(mode,files);setError(reason??'');if(!reason)setReview(true);}}>即刻造梦</button>}
      {!available && <p role="status">视频模型暂不可用，可以先编辑内容或进入专业工作台。</p>}
    </> : <>
      <div className="quick-session-summary"><strong>本次创作</strong><p>{session.concept}</p><small>{session.duration} 秒 · {session.ratio} · {session.resolution.toUpperCase()} · MiniMax H3</small></div>
      {!!session.references.length && <div className="quick-reference-previews">{session.references.map(r=><div key={r.id}>{r.media_type.startsWith('image/')&&<img src={r.url} alt={r.filename}/>}<span>{r.filename}</span></div>)}</div>}
      {session.phase==='preparing' && <><p role="status">正在准备创作内容。响应丢失后可以查询原项目，不会重复新建。</p><button disabled={busy} onClick={()=>void act(recover)}>查询原项目</button><button disabled={busy} onClick={()=>void act(prepare)}>重试准备原项目</button></>}
      {session.phase==='uploading' && <p role="status">参考素材已接收 {session.references.length}/{session.expectedFiles}。未完成前不会生成；刷新后请在专业工作台核对素材。</p>}
      {session.phase==='prepared' && <button className="secondary-btn" disabled={busy || !available} onClick={()=>void act(()=>quote(session))}>重新获取估价</button>}
      {session.phase==='quoted' && session.quote && <div className="real-video-quote"><strong>预计 ¥{session.quote.estimated_rmb.toFixed(3)}</strong><p>本次报价上界 ¥{session.quote.maximum_rmb.toFixed(3)}；{validQuote ? '报价有效，请确认后生成。':'报价已过期，请重新获取。'}</p><label className="paid-confirm"><input aria-label="确认本次视频费用" type="checkbox" checked={paid} disabled={busy || !validQuote} onChange={e=>setPaid(e.target.checked)}/>确认以上内容、参考素材传输及本次费用</label><button className="primary-btn" disabled={busy || !paid || !validQuote} onClick={()=>void act(submit)}>确认并生成视频</button>{!validQuote&&<button disabled={busy} onClick={()=>void act(()=>quote(session))}>重新获取估价</button>}</div>}
      {session.phase==='submitting' && <div role="status"><p>正在核对原订单，勿重复创建。页面关闭不代表远端生成已取消。</p><button disabled={busy} onClick={()=>void act(recover)}>查询原任务</button></div>}
      {session.phase==='task' && <div className="quick-result" data-testid="quick-result"><h3>{task ? taskStatus[task.status]??task.status : '正在读取原任务…'}</h3>{task && !terminalTask(task)&&<p role="status">正在生成，可离开页面后回来查看。此处不会自动再下一单。</p>}{task?.errors?.map((e,i)=><p role="alert" key={i}>{e.message}</p>)}{task?.status==='completed' && task.result?.artifact_url && <><video controls playsInline preload="metadata" src={task.result.artifact_url}/><a className="primary-btn" href={task.result.artifact_url} download>下载视频</a></>}<button disabled={busy} onClick={()=>void act(recover)}>刷新原任务</button>{task?.can_retry && <button disabled={busy} onClick={()=>void act(async()=>acceptTask(session,await api.retryGenerationTask(session.projectId!,task.id)))}>恢复原任务</button>}</div>}
      <div className="quick-session-actions"><button className="secondary-btn" disabled={busy || !session.projectId} onClick={open}>进入专业工作台</button>{canStartNewSession(session,task) && <button className="ghost-btn" disabled={busy} onClick={()=>void act(async()=>reset())}>开始新的创作（保留已有项目）</button>}</div>
    </>}
    {busy && <p role="status">正在处理，请稍候…</p>}{error&&<p role="alert" className="task-error">{error}</p>}
  </section>;
}

function parametersFor(s: QuickSession): Record<string,unknown> {
  return {prompt:s.concept, ...(s.shotId ? {shot_id:s.shotId} : {}),duration_sec:s.duration,resolution:s.resolution,aspect_ratio:s.ratio,mode:s.mode,
    image_asset_ids:s.references.filter(r=>r.media_type.startsWith('image/')).map(r=>r.id),
    video_asset_ids:s.references.filter(r=>r.media_type.startsWith('video/')).map(r=>r.id),
    audio_asset_ids:s.references.filter(r=>r.media_type.startsWith('audio/')).map(r=>r.id)};
}
