import { useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import { useStudioStore } from '../../state/store';
import { visualApi, type VisualCatalog, type VisualReference, type ShotBinding, type VisualKind } from './api';
import './design.css';

export function ShotBindingEditor({shotId}:{shotId:string}){
 const {project,syncProject,setTab}=useStudioStore();const pid=project!.id;
 const [catalog,setCatalog]=useState<VisualCatalog|null>(null),[saved,setSaved]=useState<ShotBinding|null>(null),[roles,setRoles]=useState<VisualReference[]>([]),[scene,setScene]=useState<VisualReference|null>(null),[style,setStyle]=useState<VisualReference|null>(null);
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 const alive=useRef(true);
 const refKey=(r:VisualReference|null|undefined)=>r?[r.entity_id,r.version_id,r.view,r.purpose]:null;
 const dirty=!!saved&&JSON.stringify([roles.map(refKey),refKey(scene),refKey(style)])!==JSON.stringify([saved.character_refs.map(refKey),refKey(saved.scene_ref),refKey(saved.style_ref)]);
 useEffect(()=>{useStudioStore.getState().setNavigationGuard(dirty?'镜头引用有未保存修改，请先保存或放弃修改。':busy?'镜头引用正在保存，请稍候。':'');return()=>useStudioStore.getState().setNavigationGuard('');},[dirty,busy]);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
 useEffect(()=>{let live=true;void Promise.all([visualApi.list(pid),visualApi.binding(pid,shotId)]).then(([c,b])=>{if(!live)return;setCatalog(c);setSaved(b);setRoles(b.character_refs);setScene(b.scene_ref??null);setStyle(b.style_ref??null);}).catch(e=>live&&setError(String(e)));return()=>{live=false;};},[pid,shotId]);
 const options=(kind:VisualKind)=>catalog?.entities.filter(e=>e.kind===kind).flatMap(e=>e.versions.filter(v=>v.approved&&(kind!=='style'||!!v.slots.reference)).map(v=>({entity:e,version:v})))??[];
 function ref(vid:string,kind:VisualKind):VisualReference|null{const option=options(kind).find(o=>o.version.id===vid);if(!option)return null;return {entity_id:option.entity.id,version_id:vid,view:kind==='character'?'front':kind==='scene'?'main':'reference',purpose:'reference'};}
 const asset=(r:VisualReference)=>catalog?.entities.find(e=>e.id===r.entity_id)?.versions.find(v=>v.id===r.version_id)?.slot_assets[r.view];
 async function save(){if(busy||!catalog||!saved)return;setBusy(true);setError('');setMessage('');try{const b=await visualApi.bind(pid,shotId,{expected_revision:project!.revision,expected_binding_version:saved?.version??0,character_refs:roles,scene_ref:scene,style_ref:style,request_id:crypto.randomUUID()});if(!alive.current||useStudioStore.getState().project?.id!==pid)return;setSaved(b);await syncProject(await api.getProject(pid));if(alive.current)setMessage('镜头引用已保存。请重新确认分镜后生成视频。');}catch(e){if(alive.current)setError(String(e));}finally{if(alive.current)setBusy(false);}}
 const select=(kind:VisualKind,value:string,change:(v:VisualReference|null)=>void,label:string)=><label>{label}<select aria-label={label} disabled={busy} value={value} onChange={e=>change(ref(e.target.value,kind))}><option value="">不绑定{kind==='scene'?'场景':'风格'}</option>{options(kind).map(o=><option key={o.version.id} value={o.version.id}>{o.entity.name} · V{o.version.version} · {o.version.variant_key}</option>)}</select></label>;
 return <section className="shot-binding-editor" data-testid={`shot-binding-${shotId}`}><h3>角色与场景引用</h3><p className="small-note">只选用已锁定的版本。保存后需重新审核分镜；参考顺序为人物、场景、风格。</p>{error&&<p role="alert" className="task-error">{error}</p>}{message&&<p role="status">{message}</p>}{saved?.stale&&<p role="alert">镜头内容或参考文件已变化，请核对后重新保存绑定。</p>}
 {roles.map((r,i)=><div className="binding-role-row" key={i}><label>人物 {i+1}<select aria-label={`人物 ${i+1}`} disabled={busy} value={r.version_id} onChange={e=>{const next=ref(e.target.value,'character');if(next)setRoles(a=>a.map((x,j)=>j===i?next:x));}}>{options('character').map(o=><option key={o.version.id} value={o.version.id}>{o.entity.name} · V{o.version.version} · {o.version.variant_key}</option>)}</select></label><label>参考视角<select aria-label={`人物 ${i+1} 参考视角`} value={r.view} disabled={busy} onChange={e=>setRoles(a=>a.map((x,j)=>j===i?{...x,view:e.target.value}:x))}>{Object.keys(catalog?.entities.find(e=>e.id===r.entity_id)?.versions.find(v=>v.id===r.version_id)?.slots??{}).filter(k=>k!=='sheet').map(k=><option key={k} value={k}>{{front:'正面',side_left:'左侧面',side_right:'右侧面',back:'背面',portrait:'脸部特写'}[k]??k}</option>)}</select></label><button disabled={busy} className="ghost-btn" onClick={()=>setRoles(a=>a.filter((_,j)=>j!==i))}>移除人物 {i+1}</button></div>)}
 <button className="secondary-btn" disabled={busy||!options('character').length} onClick={()=>{const first=options('character').find(o=>!roles.some(r=>r.entity_id===o.entity.id));if(first)setRoles([...roles,ref(first.version.id,'character')!]);else setError('所有已锁定人物均已加入。');}}>添加人物引用</button>
 {select('scene',scene?.version_id??'',setScene,'镜头场景')}{select('style',style?.version_id??'',setStyle,'镜头风格')}
 <div className="binding-previews">{[...roles,...(scene?[scene]:[]),...(style?[style]:[])].map((r,i)=>{const a=asset(r);return a?<figure key={`${r.entity_id}-${i}`}><img src={a.url} alt={`参考 ${i+1}`}/><figcaption>参考 {i+1}</figcaption></figure>:null;})}</div>
 <button className="primary-btn" disabled={busy||!catalog||!saved} onClick={()=>void save()}>{busy?'正在保存…':'保存镜头引用'}</button>{dirty&&<button className="ghost-btn" disabled={busy} onClick={()=>{setRoles(saved!.character_refs);setScene(saved!.scene_ref??null);setStyle(saved!.style_ref??null);}}>放弃镜头引用修改</button>}<button className="ghost-btn" onClick={()=>setTab('design')}>管理角色与场景</button>
 </section>;
}
