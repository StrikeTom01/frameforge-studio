import {useEffect,useState} from 'react';
import {productionApi,type Production,type ProductionShot} from './api';
import {useStudioStore} from '../../state/store';
import './production.css';

export function useProduction() {
  const project=useStudioStore(s=>s.project);
  const [data,setData]=useState<Production|null>(null),[error,setError]=useState(''),[refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let active=true,loading=false;setData(null);setError('');
    if(!project)return;
    const read=async()=>{if(loading)return;loading=true;try{const next=await productionApi.read(project.id);if(active){setData(next);setError('');}}catch(e){if(active)setError(String(e));}finally{loading=false;}};
    void read();const timer=window.setInterval(read,5000);
    return()=>{active=false;window.clearInterval(timer);};
  },[project?.id,project?.revision,refresh]);
  return {data,error,reload:()=>setRefresh(x=>x+1)};
}
const names:Record<string,string>={completed:'已完成',submitted:'已提交',running:'生成中',queued:'排队中',pending:'排队中',failed:'失败',retryable_failed:'可恢复',reconciliation_required:'待核对原订单',dry_run:'本地样片'};
export function ShotResults({shot,reload}:{shot:ProductionShot|undefined;reload:()=>void}) {
  const {project,setError,setToast,setTab}=useStudioStore();const [busy,setBusy]=useState(false);
  if(!shot)return <p role="status">正在读取此镜头的真实产出…</p>;
  return <section className="production-results" aria-label="镜头候选与采用版本">
    {shot.adoption && <p role="status" className={shot.adoption.valid?'production-valid':'task-error'}>{shot.adoption.valid?'已采用当前成片':'已采用版本失效'} · {shot.adoption.invalid_reasons.join('；')}</p>}
    {!shot.candidates.length && <p>此镜头尚无生成结果。进入视频制作，审核后可生成候选。</p>}
    {shot.candidates.map((candidate,index)=><article className="production-candidate" key={candidate.task_id}>
      <strong>候选 {shot.candidates.length-index} · {names[candidate.status]||candidate.status}{candidate.mode!=='real'?' · 本地测试':''}</strong>
      {candidate.assets.map(asset=><div key={asset.id}>{asset.media_type.startsWith('video/')?<video controls playsInline preload="metadata" src={asset.url} aria-label="镜头候选视频"/>:asset.media_type.startsWith('image/')?<img src={asset.url} alt="镜头候选图片"/>:null}
        {candidate.kind==='video' && <button type="button" className="secondary-btn" disabled={busy||!candidate.eligible||shot.adoption?.task_id===candidate.task_id&&shot.adoption?.asset_id===asset.id&&shot.adoption.valid} onClick={()=>{
          if(!project||!shot.current_shot_version_id)return;setBusy(true);
          void productionApi.adopt(project.id,shot.shot_id,{task_id:candidate.task_id,asset_id:asset.id,expected_revision:project.revision,expected_shot_version_id:shot.current_shot_version_id,expected_adoption_id:shot.adoption?.id??null}).then(()=>{if(useStudioStore.getState().project?.id===project.id){setToast('已明确采用此版本，旧采用记录完整保留');reload();}}).catch(e=>setError(String(e))).finally(()=>setBusy(false));
        }}>{shot.adoption?.task_id===candidate.task_id&&shot.adoption.valid?'当前采用':'采用此完成版本'}</button>}
      </div>)}
      {!candidate.assets.length&&<p>尚无可预览文件，请在任务中心查看进度或失败原因。</p>}
      {!candidate.eligible&&<p className="small-note">{candidate.invalid_reasons.join('；')}</p>}
    </article>)}
    {!!shot.reference_assets.length&&<details><summary>已绑定参考图（非生成结果）</summary><div className="production-references">{shot.reference_assets.map(a=><img key={a.id} src={a.url} alt={a.filename}/>)}</div></details>}
    {!!shot.blockers.length&&<p className="task-error">{shot.blockers.join('；')} <button className="ghost-btn" onClick={()=>setTab('storyboard')}>前往分镜审核</button></p>}
  </section>;
}
export function ProductionSelection() {
  const {project,productionShotId,selectProductionShot}=useStudioStore();const {data,error,reload}=useProduction();
  if(!project)return null;
  return <section className="production-selection"><label>逐镜制作<select value={productionShotId} onChange={e=>selectProductionShot(e.target.value)}><option value="">选择要制作的镜头</option>{project.shots.map((s,i)=><option value={s.id} key={s.id}>{i+1}. {s.title}</option>)}</select></label>{error&&<p role="alert">{error}<button onClick={reload}>重试读取</button></p>}{productionShotId&&<ShotResults shot={data?.shots.find(s=>s.shot_id===productionShotId)} reload={reload}/>}</section>;
}
export function ProductionGuidance() {
  const {project,draftScript,setTab}=useStudioStore();if(!project)return null;
  const dirty=draftScript!==null&&draftScript!==project.script;
  const stage=dirty||['draft','script_review'].includes(project.status)?'script':project.status==='design_review'?'design':project.status==='storyboard_review'?'storyboard':'video';
  const message=dirty?'剧本有未保存修改：请先保存，再审核新版本。':{script:'下一步：编写或导入剧本，保存后人工审核。',design:'下一步：完善角色与场景，确认当前设计版本。',storyboard:'下一步：核对镜头内容和精确视觉绑定，人工审核当前分镜。',video:'下一步：选择镜头制作视频，完成后明确采用版本。上游修改会使旧采用失效。'}[stage];
  return <div className="production-guidance" role="status">{message}<button className="ghost-btn" onClick={()=>setTab(stage)}>前往下一步</button></div>;
}
