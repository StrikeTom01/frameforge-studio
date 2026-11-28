import { useEffect, useRef, useState } from 'react';
import { api, HttpError } from '../api/client';
import type { AssistDraft, AssistModel, AssistPurpose, AssistRequest, Project, ShotInput } from '../types';

type Pending = { body: AssistRequest; origin: string };
const stepNames: Record<AssistPurpose, string> = { idea: '创意', script: '剧本', character: '角色设定', scene: '场景设定', storyboard: '分镜脚本', prompt: '提示词' };
/** Generation, review and apply are separate user actions. Pending requests are never auto-resubmitted. */
export function AssistantPanel({ purpose, input, context = '', project, onAdopt, onApplied, adoptionScope }: {
  purpose: AssistPurpose; input: string; context?: string; project?: Project | null;
  onAdopt?: (content: string) => void; onApplied?: (project: Project) => void | Promise<void>;
  adoptionScope?: string;
}) {
  const [models, setModels] = useState<AssistModel[]>([]), [modelId, setModelId] = useState('');
  const [catalogError, setCatalogError] = useState(''), [error, setError] = useState('');
  const [instruction, setInstruction] = useState('');
  const [history, setHistory] = useState<AssistDraft[]>([]), [draft, setDraft] = useState<AssistDraft | null>(null);
  const [preview, setPreview] = useState(''), [busy, setBusy] = useState(false), [applying, setApplying] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null), [snapshot, setSnapshot] = useState('');
  const stepName = stepNames[purpose];
  const source = input.trim() || instruction.trim();
  const signature = JSON.stringify([project?.id, project?.revision, purpose, input, context, instruction, ...(adoptionScope ? [adoptionScope] : [])]);
  const current = useRef(signature); current.current = signature;
  const mounted = useRef(true), inFlight = useRef(false), checking = useRef(false), epoch = useRef(0);
  const model = models.find(m => m.id === modelId), local = purpose === 'idea' || purpose === 'prompt' || !!adoptionScope;
  const scope = `${project?.id || 'home'}:${purpose}${adoptionScope ? ':' + adoptionScope : ''}`, pendingKey = `frameforge:assist:pending:${scope}`;
  const loadModels = async (refresh = false) => {
    const token = epoch.current; setCatalogError('');
    try {
      const r = await api.assistModels(refresh); if (!mounted.current || token !== epoch.current) return;
      const supported = r.models.filter(m => m.purposes.includes(purpose)); setModels(supported);
      setModelId(id => supported.some(m => m.id === id && m.enabled) ? id : supported.find(m => m.id === r.default_model_id && m.enabled)?.id || supported.find(m => m.enabled)?.id || ''); setCatalogError(r.catalog_error || '');
    } catch (e) { if (mounted.current && token === epoch.current) setCatalogError(String(e)); }
  };
  const loadHistory = async () => {
    const token = epoch.current;
    try { const r = await api.assistDrafts(project?.id, purpose); if (mounted.current && token === epoch.current) setHistory(r.drafts); }
    catch (e) { if (mounted.current && token === epoch.current) setError(String(e)); }
  };
  const remember = (value: Pending | null) => {
    setPending(value);
    try { if (value) localStorage.setItem(pendingKey, JSON.stringify(value)); else localStorage.removeItem(pendingKey); }
    catch { setError('浏览器无法保存请求记录，请在离开页面前查询任务状态。'); }
  };
  const display = (next: AssistDraft, origin: string) => { setDraft(next); setPreview(next.content || (next.data?.shots ? JSON.stringify({shots: next.data.shots}, null, 2) : '')); setSnapshot(origin); };
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; epoch.current++; }; }, []);
  useEffect(() => {
    epoch.current++; setDraft(null); setPreview(''); setError(''); setHistory([]); setBusy(false); inFlight.current = false; checking.current = false;
    try {
      const saved = JSON.parse(localStorage.getItem(pendingKey) || 'null') as Pending | null;
      const valid = saved?.body?.request_id && saved.body.purpose === purpose && (saved.body.project_id || 'home') === (project?.id || 'home');
      setPending(valid ? saved : null);
      if (valid && saved) { setInstruction(saved.body.instruction || ''); setModelId(saved.body.model_id); }
    }
    catch { setPending(null); }
    void loadModels(); void loadHistory();
  }, [scope]);
  const send = async (operation: Pending) => {
    if (inFlight.current) return;
    const token = epoch.current;
    inFlight.current = true; setBusy(true); setError(''); setDraft(null); remember(operation); setSnapshot(operation.origin);
    try {
      const next = await api.assistCreate(operation.body);
      if (mounted.current && token === epoch.current) { display(next, operation.origin); if (next.status !== 'running') remember(null); void loadHistory(); }
    } catch (e) {
      if (mounted.current && token === epoch.current) {
        if (e instanceof HttpError && e.httpStatus >= 400 && e.httpStatus < 500 && e.httpStatus !== 408) { remember(null); setError(String(e)); }
        else setError(`${String(e)}。结果尚未确认。请查询或重试原请求，不会自动再次生成。`);
      }
    } finally { if (token === epoch.current) { inFlight.current = false; setBusy(false); } }
  };
  const generate = () => {
    if (pending || approvalMissing || !model?.enabled || !source || source.length > 40000) return;
    // Saved project/script/production notes are injected by the server, not duplicated into the 4000-character instruction.
    void send({ origin: signature, body: { model_id: modelId, purpose, input: source, instruction, project_id: project?.id, request_id: crypto.randomUUID(), confirm_usage: true } });
  };
  const recover = async () => {
    if (checking.current) return;
    const id = pending?.body.request_id || draft?.request_id; if (!id) return;
    checking.current = true; const token = epoch.current; setError('');
    try {
      const next = await api.assistByRequest(id);
      if (!mounted.current || token !== epoch.current) return;
      display(next, pending?.origin || snapshot || signature); if (next.status !== 'running') remember(null); void loadHistory();
    } catch (e) { if (mounted.current && token === epoch.current) setError(e instanceof HttpError && e.httpStatus === 404 ? '暂未查到原请求。可稍后查询，或明确点击重试原请求；将沿用原内容与编号。' : String(e)); }
    finally { if (token === epoch.current) checking.current = false; }
  };
  useEffect(() => { if (!pending && draft?.status !== 'running') return; const t = window.setInterval(() => { void recover(); }, 4000); return () => window.clearInterval(t); }, [draft?.id, draft?.status, pending, scope]);
  const stale = !!draft && snapshot !== signature;
  const revisionConflict = !local && !!draft && draft.project_revision !== project?.revision;
  const approvalMissing = purpose === 'storyboard' && !['storyboard_review', 'ready_for_generation'].includes(project?.status || '');
  const apply = async () => {
    if (!draft || stale || revisionConflict || approvalMissing || applying) return;
    if (local) { onAdopt?.(preview); setDraft(null); return; }
    if (!project) return;
    setApplying(true); setError(''); const token = epoch.current;
    try { const updated = await api.assistApply(draft.id, project.revision, preview); if (mounted.current && token === epoch.current) { await onApplied?.(updated); setDraft(null); void loadHistory(); } }
    catch (e) { if (mounted.current) setError(String(e)); }
    finally { if (mounted.current) setApplying(false); }
  };
  return <section className="assistant-panel" data-testid={`generation-${purpose}`} aria-label={`${stepName}智能生成`}>
    <div className="assistant-heading"><strong>✦ {stepName}智能生成</strong><span>生成本步骤所需的{stepName}</span></div>
    <label className="generation-requirements">{stepName}生成要求<textarea aria-label="生成要求" rows={2} maxLength={4000} value={instruction} onChange={e => setInstruction(e.target.value)} placeholder={`描述你想要的${stepName}；也可以直接根据上方已有内容生成。`}/></label>
    <div className="assistant-controls"><label>文本模型<select aria-label="生成模型" value={modelId} onChange={e => setModelId(e.target.value)}><option value="" disabled>选择可用模型</option>{models.map(m => <option key={m.id} value={m.id} disabled={!m.enabled}>{m.name}{m.enabled ? '' : ' · 暂不可用'}</option>)}</select></label><button type="button" className="secondary-btn" disabled={busy || applying || approvalMissing || !!pending || !model?.enabled || !source || source.length > 40000} onClick={generate}>{busy ? '正在生成…' : '智能生成'}</button>{model && <small className="assist-billing">{model.external ? '点击即授权本次文本调用 · 按 tokens 计费' : '本地 Mock · 免费 · 非 AI'}</small>}<button type="button" className="ghost-btn" onClick={() => void loadModels(true)}>刷新模型</button></div>
    {approvalMissing && <p role="status">请先在制作控制台确认剧本，再生成分镜；生成内容不会自动获得审批。</p>}
    {catalogError && <p role="status">模型目录：{catalogError}</p>}{!models.some(m => m.enabled) && <p className="small-note">暂无可用模型，你仍可手动编辑。</p>}
    {model && <p className="small-note">{model.external ? '外部模型 · 可能计费' : '本地规则示例 · Mock，非 AI'} · {typeof model.billing === 'string' ? model.billing : JSON.stringify(model.billing)}</p>}
    {input.length > 40000 && <p role="alert">单次输入最多 40000 字，请拆分内容后再生成。</p>}
    {pending && <div role="status"><small>原请求：{pending.body.request_id}</small><button type="button" className="ghost-btn" onClick={() => void recover()}>查询原请求状态</button><button type="button" disabled={busy} className="ghost-btn" onClick={() => void send(pending)}>重试原请求（相同内容与编号）</button></div>}
    {error && <p className="task-error" role="alert">{error}</p>}
    {draft && <div className="assistant-preview"><strong>草稿预览 · {draft.status} · {draft.model_id}</strong>{draft.error && <p role="alert">{draft.error}</p>}{draft.status === 'completed' && <>{purpose === 'storyboard' ? <ShotDraftEditor content={preview} onChange={setPreview}/> : <textarea aria-label="生成结果预览" rows={6} maxLength={40000} value={preview} onChange={e => setPreview(e.target.value)}/>}{!local && <p className="small-note">采用会保存新版本并重置下游审批。请先核对内容。</p>}{approvalMissing && <p role="status">请先批准剧本，再根据已批准版本重新生成分镜。</p>}{(stale || revisionConflict) && <p role="status">输入或项目版本已变化，此草稿不能直接覆盖当前内容。可复制预览内容，或根据新输入重新生成。</p>}<button type="button" className="primary-btn" disabled={stale || revisionConflict || approvalMissing || applying || !preview.trim() || !!draft.applied_at} onClick={() => void apply()}>{draft.applied_at ? '已采用' : applying ? '正在保存…' : local ? '采用到当前输入' : '采用并保存新版本'}</button></>}</div>}
    <details className="assistant-history"><summary>生成历史 · {history.length}</summary><button type="button" className="ghost-btn" onClick={() => void loadHistory()}>刷新历史</button>{history.map(d => <button type="button" key={d.id} onClick={() => display(d, signature)}><span>{d.created_at} · {d.model_id} · {d.status}{d.applied_at ? ' · 已采用' : ''}</span><small>{d.content?.slice(0, 90) || '查看草稿'}</small></button>)}</details>
  </section>;
}
function ShotDraftEditor({content, onChange}: {content: string; onChange: (text: string) => void}) {
  let shots: ShotInput[];
  try { shots = JSON.parse(content).shots; if (!Array.isArray(shots)) throw new Error(); }
  catch { return <textarea aria-label="分镜草稿内容" value={content} onChange={e => onChange(e.target.value)}/>; }
  const edit = (index: number, values: Partial<ShotInput>) => onChange(JSON.stringify({shots: shots.map((shot,i) => i === index ? {...shot,...values} : shot)}, null, 2));
  return <div className="assistant-shot-drafts">{shots.map((shot,i) => <fieldset key={i}><legend>镜头 {i+1}</legend><label>名称<input value={shot.title} maxLength={120} onChange={e => edit(i,{title:e.target.value})}/></label><label>画面描述<textarea value={shot.description || ''} maxLength={2000} onChange={e => edit(i,{description:e.target.value})}/></label><label>提示词<textarea value={shot.prompt || ''} maxLength={6000} onChange={e => edit(i,{prompt:e.target.value})}/></label><label>运镜<input value={shot.camera || ''} maxLength={100} onChange={e => edit(i,{camera:e.target.value})}/></label><label>时长<input type="number" min={1} max={30} value={shot.duration_sec || 4} onChange={e => edit(i,{duration_sec:Number(e.target.value)})}/></label></fieldset>)}</div>;
}
