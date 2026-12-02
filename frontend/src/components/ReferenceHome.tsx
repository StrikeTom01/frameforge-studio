import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStudioStore } from '../state/store';
import type { GenerationSettings, ProviderCapability } from '../types';
import { QuickCreation } from '../features/quick/QuickCreation';
import { AssistantPanel } from './AssistantPanel';
import { Icon } from './Icon';

export function ReferenceHome({ onNew }: { onNew: () => void }) {
  const { projects, project, openProject, setModal, setView, setError } = useStudioStore();
  const [creationMode, setCreationMode] = useState<'quick' | 'script'>('quick');
  const [busy, setBusy] = useState(false);
  const [idea, setIdea] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [providers, setProviders] = useState<ProviderCapability[]>([]);
  const [query, setQuery] = useState('');
  const [vendor, setVendor] = useState('all');
  const [paramsOpen, setParamsOpen] = useState(false);
  const [settings, setSettings] = useState<GenerationSettings>({ duration_sec: 5, resolution: '360P' });
  const [ratio, setRatio] = useState('16:9');
  useEffect(() => { void api.capabilities().then(r => setProviders(r.providers)).catch(e => setError(String(e))); }, []);
  const create = () => {
    if (idea.trim().length < 3) { setError('请填写至少 3 个字的创作想法'); return; }
    setModal({ kind: 'project', mode: 'new', idea: idea.trim(), pendingFiles: files, settings, ratio });
  };
  const addFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(event.target.files ?? []); event.target.value = '';
    if (files.length + selected.length > 30) { setError('每次创建最多加入 30 个参考文件'); return; }
    if (selected.some(f => f.size > 15 * 1024 * 1024)) { setError('单个素材不能超过 15 MB'); return; }
    setFiles(current => [...current, ...selected]);
  };
  const importScript = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]; event.target.value = ''; if (!file) return;
    if (file.size > 4 * 1024 * 1024) { setError('剧本文件不能超过 4 MB'); return; }
    setModal({ kind: 'project', mode: 'new', idea: `导入剧本：${file.name}`, importedFilename: file.name, scriptFile: file, pendingFiles: files, settings, ratio });
  };
  const available = providers.find(p => p.name === "minimax-h3" && p.enabled);
  return <div className="reference-home">
    <aside className="reference-rail">
      <div className="rail-brand"><span className="brand-mark">F</span><span><strong>frameforge</strong><small>你的创作工作台</small></span></div>
      <div className="rail-presets"><button className="active" onClick={() => setView('home')}>✦ 新的创作</button><button onClick={() => setView('projects')}>▣ 项目管理</button><button onClick={() => setView('tasks')}>◷ 生成记录</button><button onClick={() => setView('library')}>▤ 项目素材</button></div>
      <div className="nav-label">实际已接入的能力</div>
      <div className="rail-search"><select aria-label="筛选模型来源" value={vendor} onChange={e => setVendor(e.target.value)}><option value="all">全部来源</option><option value="local">本地</option><option value="external">外部</option></select><input aria-label="搜索能力" placeholder="搜索能力" value={query} onChange={e => setQuery(e.target.value)}/></div>
      <div className="reference-models">{providers.filter(p => (vendor === 'all' || p.external === (vendor === 'external')) && `${p.name} ${p.description}`.toLowerCase().includes(query.toLowerCase())).map(p => <button key={p.name} className={`reference-model ${p.enabled && !p.external ? 'selected' : ''}`} onClick={() => { if (project || projects[0]) void openProject(project?.id ?? projects[0].id, p.external ? 'video' : 'canvas'); else onNew(); }}><span className="reference-model-logo agent">✦</span><span><strong>{p.external ? p.name : '本地分镜预演'}</strong><small>{p.description}</small><em>{p.enabled ? '可用' : '暂不可用'} · {p.external ? '外部' : '本地'}</em></span></button>)}</div>
      <div className="small-note">{providers.some(p => p.external && p.enabled) ? '视频创作服务已开放，进入项目后选择分镜和参考素材开始生成。' : '视频模型暂不可用，剧本、分镜、素材编辑和本地预演仍可使用。'}</div>
      <div className="reference-user"><span className="avatar">F</span><span><strong>Local Creator</strong><small>{projects.length} 个本地项目</small></span></div>
    </aside>
    <main className="reference-stage">
      <div className="reference-stage-top"><span className="eyebrow">YOUR CREATIVE WORKSPACE</span><div><button onClick={() => setView('projects')}>全部项目</button><button onClick={() => setView('tasks')}>任务记录</button><button onClick={() => setView('capabilities')}>创作能力</button></div></div>
      <div className="reference-hero"><div className="reference-logo agent">✦</div><h1>让想法，成为作品。</h1><p>创意 · 剧本 · 分镜 · 素材 · 视频</p><div className="reference-description">一句话开始创作，默认参数即可出发；也可进入专业工作台，逐镜编辑和审核。</div></div>
      <div className="reference-dock">
        <div className="dock-tabs"><button className={creationMode === 'quick' ? 'active' : ''} disabled={busy} onClick={() => setCreationMode('quick')}>✦ 即刻造梦</button><button className={creationMode === 'script' ? 'active' : ''} disabled={busy} onClick={() => setCreationMode('script')}>剧本项目</button><span className="dock-model">{available ? 'MiniMax H3 可用' : '项目编辑可用'}</span><span className="dock-warning">人工审核后生成</span></div>
        {creationMode === 'quick' ? <QuickCreation providers={providers} onBusy={setBusy}/> : <>
        <div className="reference-prompt"><div className="reference-uploads"><label htmlFor="reference-files"><Icon name="folder"/><span>加入参考素材<small>PNG / JPG / WEBP / MP4 / MP3 / WAV · ≤15 MB</small></span><input id="reference-files" multiple type="file" accept="image/png,image/jpeg,image/webp,video/mp4,audio/mpeg,audio/wav" hidden onChange={addFile}/></label></div><textarea aria-label="创作想法" disabled={busy} value={idea} onChange={e => setIdea(e.target.value)} placeholder="描述你想讲述的故事、角色与画面……" maxLength={3000}/><div className="prompt-actions"><button aria-label="清空创意" onClick={() => setIdea('')}>⌫</button></div></div>
        <AssistantPanel purpose="idea" input={idea} onAdopt={setIdea}/>{files.length > 0 && <div className="workspace-file-list">{files.map((f, i) => <button key={`${f.name}-${i}`} onClick={() => setFiles(items => items.filter((_, n) => i !== n))} title="移除此文件">{f.name} ×</button>)}</div>}
        {creationMode === 'script' && paramsOpen && <div className="reference-params"><strong>本地样片参数 · 创建后保存到项目</strong><div><span>总时长</span><section>{[2, 3, 5, 8].map(s => <button className={settings.duration_sec === s ? 'active' : ''} key={s} onClick={() => setSettings({ ...settings, duration_sec: s })}>{s}s</button>)}</section></div><div><span>画幅</span><section>{['16:9', '9:16', '1:1', '4:3'].map(r => <button className={ratio === r ? 'active' : ''} key={r} onClick={() => setRatio(r)}>{r}</button>)}</section></div><div><span>清晰度</span><section>{(['360P', '480P', '720P'] as const).map(r => <button key={r} className={settings.resolution === r ? 'active' : ''} onClick={() => setSettings({ ...settings, resolution: r })}>{r}</button>)}</section></div></div>}
        </>}
        <div className="reference-controls">{creationMode === 'script' && <button onClick={() => setParamsOpen(v => !v)} aria-expanded={paramsOpen}>样片参数 {settings.duration_sec}s · {ratio} · {settings.resolution}⌄</button>}<label htmlFor="reference-script"><Icon name="type" size={13}/> 导入剧本<input id="reference-script" type="file" accept=".txt,.md,.fountain,.fdx,.json" hidden onChange={importScript}/></label>{creationMode === 'script' && <button className="reference-generate" onClick={create}>创建并进入工作台 <Icon name="chevron" size={14}/></button>}</div>
      </div>
      <div className="reference-entry-row"><button onClick={() => projects[0] ? void openProject(projects[0].id) : onNew()}>继续上次项目 <small>{projects[0]?.title || '创建第一个项目'}</small> ↗</button><button onClick={() => setView('projects')}>我的项目 <small>搜索、打开与继续编辑</small> ↗</button><button onClick={() => setView('tasks')}>查看成果 <small>视频预览与下载</small> ↗</button></div>
      <div className="reference-footer">LOCAL FIRST · HUMAN APPROVAL · 首页参考素材自动选入本次生成 · 专业制作逐步审核</div>
    </main>
  </div>;
}
