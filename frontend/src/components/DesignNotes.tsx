import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStudioStore } from '../state/store';
import { AssistantPanel } from './AssistantPanel';
import type { CreativeDocument, Project } from '../types';

export function DesignNotes() {
  const { project, syncProject, setToast } = useStudioStore();
  const [documents, setDocuments] = useState<CreativeDocument[]>([]), [error, setError] = useState('');
  // Keep the last snapshot during same-project refreshes: clearing it would remount both editors and lose sibling drafts.
  useEffect(() => { let active = true; setError(''); if (project) void api.creativeDocuments(project.id).then(r => { if (active) setDocuments(r.documents); }).catch(e => { if (active) setError(String(e)); }); return () => { active = false; }; }, [project?.id, project?.revision]);
  if (!project) return null;
  const applied = async (updated: Project) => { if (useStudioStore.getState().project?.id !== updated.id) return; await syncProject(updated); setToast('制作设定已保存，请重新审核受影响的分镜'); };
  return <section className="design-notes"><h3>角色与场景 · 制作笔记</h3><p className="small-note">已保存的制作设定会用于后续剧本与分镜生成。采用新设定会重置已有分镜审批。</p>{error && <p role="alert">{error}</p>}{(['character', 'scene'] as const).map(purpose => { const doc = documents.filter(d => d.purpose === purpose).sort((a,b) => b.version-a.version)[0]; return <DesignNote key={`${project.id}:${purpose}:${doc?.version || 0}`} project={project} purpose={purpose} content={doc?.content || ''} version={doc?.version} onApplied={applied}/>; })}</section>;
}
function DesignNote({project, purpose, content, version, onApplied}: {project: Project; purpose: 'character' | 'scene'; content: string; version?: number; onApplied: (p: Project) => Promise<void>}) {
  const [notes, setNotes] = useState(content);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const save = async () => { if (busy || !notes.trim()) return; setBusy(true); setError(''); try { const updated = await api.saveCreativeDocument(project.id, purpose, notes, project.revision); await onApplied(updated); } catch (e) { setError(String(e)); } finally { setBusy(false); } };
  const label = purpose === 'character' ? '角色设定' : '场景设定';
  return <details><summary>{label}{version ? ` · V${version}` : ' · 未保存'}</summary><label>{label}输入<textarea aria-label={label + '输入'} rows={4} maxLength={40000} disabled={busy} value={notes} onChange={e => setNotes(e.target.value)} placeholder={'描述你的' + label}/></label><button type="button" className="secondary-btn" disabled={busy || !notes.trim() || notes === content} onClick={() => void save()}>{busy ? '正在保存…' : '保存' + label}</button>{error && <p role="alert" className="task-error">{error}</p>}<AssistantPanel purpose={purpose} project={project} input={notes || project.concept} context={project.script} onApplied={onApplied}/></details>;
}
