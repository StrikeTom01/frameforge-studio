"""Persisted typed DAG runner. Only the existing P3 service can submit a video."""
import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json

from fastapi import HTTPException
from langgraph.types import Command

from ..p2.repository import DATA_DIR, connect, ident
from .compiler import build_graph
from .execution_domain import canonical, digest, empty_node, fail, port_value, timestamp as now
from . import execution_repository as repo
from .checkpoints import LeaseSqliteSaver, seed_checkpoint


def wait_node(data,code,message,action='open_editor',status='waiting_review'):
    data.update(status=status,reason_code=code,message=message,review_action=action)
    return data


def _inputs(snapshot,nid,completed):
    inputs={};manifest=[]
    for e in snapshot['edges']:
        if e['target']!=nid: continue
        upstream=completed.get(e['source'],{})
        if upstream.get('status')!='succeeded':
            fail(422,'UPSTREAM_BLOCKED','上游节点没有可消费的成功输出')
        value=upstream.get('outputs',{}).get(e['source_port'])
        if value is None: fail(422,'MISSING_OUTPUT','上游节点缺少声明的输出端口')
        inputs.setdefault(e['target_port'],[]).append(value)
        manifest.append({'source':e['source'],'source_port':e['source_port'],'target_port':e['target_port'],
                         'order':e['order'],'edge_id':e['id'],'output_digest':value['digest']})
    return inputs,manifest


def shot_output(snapshot,node,inputs):
    source=snapshot['sources'][node['id']]; shot=source['shot'];binding=source['binding']
    if inputs.get('storyboard'):
        routed=next((s for s in inputs['storyboard'][0]['value']['shots'] if s['id']==shot['id']),None)
        if routed!=shot: fail(422,'SHOT_NOT_IN_STORYBOARD','所选镜头不属于连入的冻结分镜')
        shot=routed
    refs=[];characters=[];scene=None;style=None
    for port,kind in [('characters','character'),('scene','scene'),('style','style')]:
        for output in inputs.get(port,[]):
            v=output['value'];ref={k:v[k] for k in ('entity_id','version_id','view','purpose')}
            refs.append({**ref,'kind':kind,'version_digest':v['version_digest'],**v['asset']})
            if kind=='character': characters.append(ref)
            elif kind=='scene': scene=ref
            else: style=ref
    identities={};seen=set()
    for r in characters:
        if r['entity_id'] in identities and identities[r['entity_id']]!=r['version_id']:
            fail(422,'CONFLICTING_VERSIONS','同一角色不能混用两个固定版本')
        identities[r['entity_id']]=r['version_id']
        key=(r['entity_id'],r['view'],r['purpose'])
        if key in seen: fail(422,'DUPLICATE_REFERENCE','角色视图和用途重复')
        seen.add(key)
    for purpose in ('first_frame','last_frame'):
        if sum(r['purpose']==purpose for r in refs)>1: fail(422,'DUPLICATE_FRAME','首帧或尾帧只能有一个来源')
    m={'schema_version':1,'project_id':snapshot['project_id'],'shot_id':shot['id'],'shot':shot,
       'character_refs':characters,'scene_ref':scene,'style_ref':style,'references':refs}
    matched=bool(binding and not binding['stale'] and binding['digest']==digest(m))
    legacy_empty=binding is None and not refs
    return {**m,'candidate_digest':digest(m),'requires_adoption':not (matched or legacy_empty),
            'binding_id':binding['id'] if matched else None,'binding_digest':binding['digest'] if matched else None,
            'shot_version_id':source['shot_version_id'],
            'adoption_request':{'expected_revision':snapshot['project_revision'],
                                'expected_binding_version':binding['version'] if binding else 0,
                                'character_refs':characters,'scene_ref':scene,'style_ref':style}}


def _video_parameters(snapshot,node,candidate,inputs):
    refs=candidate['references'];purposes=[r['purpose'] for r in refs]
    if all(p=='reference' for p in purposes): mode='reference' if refs else 'text-to-video'
    elif purposes==['first_frame']: mode='first-frame'
    elif len(purposes)==2 and set(purposes)=={'first_frame','last_frame'}:
        mode='first-last';refs=sorted(refs,key=lambda r:r['purpose']!='first_frame')
    else: fail(422,'UNSUPPORTED_REFERENCE_PURPOSE','现有视频服务不支持此首尾帧与参考组合')
    ids=[r['asset_id'] for r in refs]
    explicit=[v['value']['asset_id'] for v in inputs.get('images',[])]
    if explicit and explicit!=ids: fail(409,'REFERENCE_MISMATCH','图片连线必须与已采用镜头绑定的图片及顺序一致')
    if len(ids)>9 or len(ids)!=len(set(ids)): fail(422,'INVALID_REFERENCES','图片最多9张，不能重复')
    shot=candidate['shot']
    duration=shot['duration_sec'];resolution=snapshot['video_options'].get(node['id'],{}).get('resolution')
    if snapshot['mode']=='real':
        if not 4<=duration<=15: fail(422,'INVALID_DURATION','真实视频时长须为4–15秒，请编辑镜头后新建运行')
        resolution=resolution or '768p'
    else:
        if not 1<=duration<=8: fail(422,'INVALID_DURATION','本地测试样片时长须为1–8秒')
        resolution=resolution or '360P'
    parameters={'prompt':shot['prompt'],'duration_sec':duration,'resolution':resolution,
                'aspect_ratio':snapshot['aspect_ratio'],'mode':mode,'image_asset_ids':ids,
                'shot_id':shot['id']}
    if candidate['binding_id']:
        parameters['binding_digest']=candidate['binding_digest']
    return parameters


def _approval_gate(db,snapshot,candidate):
    from ..visual_assets.application import resolve_shot_bindings_in_transaction
    p=db.execute('SELECT * FROM projects WHERE id=?',(snapshot['project_id'],)).fetchone()
    if p is None or p['revision']!=snapshot['project_revision']:
        return 'INPUT_CHANGED','项目内容已变化；请保留此快照并创建新运行','new_run'
    if candidate['requires_adoption']:
        return 'BINDING_ADOPTION_REQUIRED','镜头连线形成了新的引用候选，请明确采用后审批','adopt_binding'
    if p['status']!='ready_for_generation': return 'APPROVAL_REQUIRED','请先完成当前内容人工审批','approve'
    approved=db.execute("SELECT 1 FROM approvals a JOIN shot_versions v ON v.id=a.target_version_id WHERE a.project_id=? AND a.target_type='storyboard' AND a.decision='approved' AND v.project_revision=? LIMIT 1",
                        (p['id'],p['revision'])).fetchone()
    if approved is None: return 'APPROVAL_REQUIRED','缺少当前版本分镜审批','approve'
    if candidate['binding_id'] is None:
        from ..visual_assets.application import latest_binding, shot_content
        current=db.execute('SELECT * FROM shots WHERE project_id=? AND id=?',(p['id'],candidate['shot_id'])).fetchone()
        if (candidate['references'] or latest_binding(db,p['id'],candidate['shot_id']) is not None
                or current is None or shot_content(current)!=candidate['shot']):
            return 'BINDING_CHANGED','文本镜头或视觉绑定已变化，请创建新运行','new_run'
        return None
    try:
        resolved=resolve_shot_bindings_in_transaction(db,p['id'],candidate['shot_id'],candidate['binding_digest'])
    except HTTPException:
        return 'BINDING_CHANGED','镜头绑定或视觉审批已变化，请重新核对后创建运行','new_run'
    if resolved['id']!=candidate['binding_id']: return 'BINDING_CHANGED','镜头绑定版本已变化','new_run'
    return None


def _artifact(db,pid,task):
    """Only a project-owned locally delivered video can become a graph output."""
    raw=json.loads(task['result_json']);url=raw.get('artifact_url')
    if task['status'] not in {'completed','succeeded','dry_run'} or not isinstance(url,str) or not url.startswith('/media/'):
        return None
    asset=db.execute("SELECT * FROM assets WHERE project_id=? AND url=? AND media_type='video/mp4'",(pid,url)).fetchone()
    root=(DATA_DIR/'media').resolve();path=(root/url.removeprefix('/media/')).resolve()
    if not path.is_relative_to(root) or not asset or not path.is_file() or path.stat().st_size<=0 or path.stat().st_size!=asset['size_bytes']:
        return None
    return {'artifact_url':url,'asset_id':asset['id'],'media_type':asset['media_type'],
            'task_id':task['id'],'mode':task['mode'],'available':True,'source':'local_test_video' if task['mode']=='dry_run' else 'p3_video'}


async def _video(pid,rid,token,snapshot,node,data):
    from ..p3.repository import submission_uncertain
    from ..p3.service import GenerationTaskService
    from ..p3.domain import GenerationTaskCreate
    from ..p3.connection import quotes
    candidate=data['inputs']['shot'][0]['value']
    # Existing task recovery ALWAYS comes before quote expiry/current-content admission.
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');run=repo.assert_owner(db,rid,token)
        intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=? AND node_id=?',(rid,node['id'])).fetchone()
        task=None
        if intent:
            if intent['input_digest']!=data['input_digest']:
                fail(409,'ORDER_INPUT_MISMATCH','原意图不属于此冻结节点输入')
            task=repo.intent_task(db,pid,intent)
            if task:
                db.execute("UPDATE dag_video_intents SET task_id=?,status='attached' WHERE id=?",(task['id'],intent['id']))
        if task:
            data['task_id']=task['id']
            artifact=_artifact(db,pid,task)
            if artifact:
                data.update(status='succeeded',outputs={'video':port_value('VideoArtifact',artifact)})
                return data
            if task['status']=='reconciliation_required' or submission_uncertain(task) and not task['provider_job_id']:
                return wait_node(data,'RECONCILIATION_REQUIRED','原订单结果待核对，禁止重复提交','reconcile','reconciliation_required')
            if task['status'] in {'failed','retryable_failed','completed','succeeded','dry_run'}:
                return wait_node(data,'TASK_RECOVERY_REQUIRED','原任务失败或工件未就绪，请在视频步骤处理原任务','open_editor')
            return wait_node(data,'TASK_PENDING','原视频任务正在处理',None,'waiting_task')
        if intent and intent['status']!='prepared':
            return wait_node(data,'RECONCILIATION_REQUIRED','原任务创建状态未确认，请核对原意图','reconcile','reconciliation_required')
        if run['pause_requested']: return wait_node(data,'PAUSED','运行已暂停',None,'paused')
        gate=_approval_gate(db,snapshot,candidate)
        if gate: return wait_node(data,*gate)
        parameters=_video_parameters(snapshot,node,candidate,data['inputs'])
        data['quote_parameters']=parameters
        if intent and intent['attempt_token']==token:
            return wait_node(data,'TASK_ADMISSION_REJECTED','本次执行的创建请求已被拒绝，请核对报价或审批后再明确继续','quote' if snapshot['mode']=='real' else 'approve')
        authorization=json.loads(run['authorizations_json']).get(node['id'])
        if snapshot['mode']=='real':
            if not authorization: return wait_node(data,'QUOTE_REQUIRED','请获取此节点报价并确认本次费用','quote')
            quote=quotes.get(authorization['quote_id'])
            if not quote or quote['revision']!=snapshot['project_revision'] or quote['project_id']!=pid:
                return wait_node(data,'QUOTE_REQUIRED','原报价不可用，请重新获取并确认','quote')
        if intent is None:
            quote_id=authorization['quote_id'] if snapshot['mode']=='real' else None
            if quote_id and db.execute('SELECT 1 FROM dag_video_intents WHERE project_id=? AND quote_id=?',(pid,quote_id)).fetchone():
                fail(409,'QUOTE_ALREADY_BOUND','报价已绑定另一节点意图')
            intent_id='dag-'+ident()
            db.execute('''INSERT INTO dag_video_intents(id,project_id,run_id,node_id,input_digest,quote_id,task_id,status,created_at)
                          VALUES(?,?,?,?,?,?,NULL,'prepared',?)''',
                       (intent_id,pid,rid,node['id'],data['input_digest'],quote_id,now()))
        else: intent_id=intent['id']
        from ..p3.ningke import normalize
        frozen={'mode':snapshot['mode'],'project_revision':snapshot['project_revision'],
                'shot_version_id':candidate['shot_version_id'],'parameters':parameters,'binding':None,
                'source_shot':{'shot_id':candidate['shot_id'],'shot_version_id':candidate['shot_version_id'],
                               'project_revision':snapshot['project_revision']}}
        if snapshot['mode']=='real':
            by_asset={r['asset_id']:r for r in candidate['references']}
            images=[f'asset://{aid}/{by_asset[aid]["sha256"]}' for aid in parameters['image_asset_ids']]
            frozen['normalized']=normalize({**parameters,'images':images})
            if candidate['binding_id']:
                keys=('entity_id','version_id','view','purpose','asset_id','sha256')
                # P3 orders first/last-frame references for transport; keep the candidate's graph order intact.
                frozen['binding']={'id':candidate['binding_id'],'digest':candidate['binding_digest'],'shot_id':candidate['shot_id'],
                                   'references':[{k:by_asset[aid][k] for k in keys} for aid in parameters['image_asset_ids']]}
        db.execute("UPDATE dag_video_intents SET status='creating',attempt_token=?,request_json=? WHERE id=?",(token,canonical(frozen),intent_id))
    body=GenerationTaskCreate(kind='video',mode=snapshot['mode'],idempotency_key=intent_id,
                              shot_version_id=candidate['shot_version_id'],parameters=parameters,
                              **({k:v for k,v in authorization.items() if v is not None} if snapshot['mode']=='real' else {}))
    try:
        task,_=await GenerationTaskService().create(pid,body)
    except HTTPException as exc:
        # No new quote/order is invented. A P3 rejection remains reviewable.
        message=exc.detail if isinstance(exc.detail,str) else '任务未获准创建，请重新核对'
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');repo.assert_owner(db,rid,token)
            intent=db.execute('SELECT * FROM dag_video_intents WHERE id=?',(intent_id,)).fetchone()
            if repo.intent_task(db,pid,intent) is None:
                db.execute("UPDATE dag_video_intents SET status='prepared' WHERE id=?",(intent_id,))
        return wait_node(data,'TASK_ADMISSION_REJECTED',message,'quote' if snapshot['mode']=='real' else 'approve')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');repo.assert_owner(db,rid,token)
        db.execute("UPDATE dag_video_intents SET task_id=?,status='attached' WHERE id=?",(task['id'],intent_id))
    return await _video(pid,rid,token,snapshot,node,data)


async def execute_node(pid,rid,token,snapshot,nid,completed):
    node=next(n for n in snapshot['nodes'] if n['id']==nid);data=empty_node(node)
    with connect() as db:
        run=repo.assert_owner(db,rid,token)
        if run['pause_requested']:
            data=wait_node(data,'PAUSED','运行已暂停',None,'paused');repo.save_node(rid,token,data);return data
    try:
        inputs,manifest=_inputs(snapshot,nid,completed);data['inputs']=inputs
        source=snapshot['sources'][nid]
        fingerprint={'compiler':snapshot['compiler_version'],'node':node,'source':source,'incoming':manifest}
        if node['type'] in {'shot','video'}:
            fingerprint.update(project_revision=snapshot['project_revision'],mode=snapshot['mode'],video_options=snapshot['video_options'].get(nid,{}))
        data['input_digest']=digest(fingerprint)
        with connect() as db:
            row=db.execute('SELECT response_json FROM dag_node_receipts WHERE run_id=? AND node_id=? AND input_digest=?',
                           (rid,nid,data['input_digest'])).fetchone()
            if row:
                saved=json.loads(row[0]);repo.save_node(rid,token,saved);return saved
            run=repo.assert_owner(db,rid,token)
            parent=run['parent_run_id'];forced=json.loads(run['rerun_nodes_json'])
            if parent and nid not in forced:
                old=db.execute('SELECT response_json FROM dag_node_receipts WHERE run_id=? AND node_id=? AND input_digest=?',
                               (parent,nid,data['input_digest'])).fetchone()
                if old:
                    saved=json.loads(old[0])
                    # Recheck availability/approval for reused video outputs, never create tasks.
                    reusable=saved['status']=='succeeded'
                    if reusable and node['type']=='video':
                        candidate=inputs['shot'][0]['value'];gate=_approval_gate(db,snapshot,candidate)
                        task=db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?',(saved['task_id'],pid)).fetchone()
                        reusable=gate is None and task is not None and _artifact(db,pid,task) is not None
                    if reusable:
                        saved['reused_from']={'run_id':parent,'node_id':nid}
                        repo.save_node(rid,token,saved,receipt=True);return saved
                if node['type']=='video':
                    data=wait_node(data,'RERUN_CONFIRMATION_REQUIRED','该视频的输入已变化；请明确重跑此视频节点后确认新意图','new_run')
                    repo.save_node(rid,token,data);return data
        kind=node['type']
        if kind in {'brief','script','storyboard'}:
            dtype={'brief':'ProjectBrief','script':'ScriptVersion','storyboard':'StoryboardVersion'}[kind]
            data['outputs']={kind:port_value(dtype,source)}
        elif kind in {'character','scene','style'}:
            data['outputs']={kind:port_value(kind.title()+'Version',source)}
        elif kind=='image_asset':data['outputs']={'image':port_value('ImageAsset',source)}
        elif kind=='shot':
            candidate=shot_output(snapshot,node,inputs)
            data['outputs']={'shot':port_value('ShotVersion',candidate)}
            if candidate['requires_adoption']:
                data.update(review_action='adopt_binding',reason_code='BINDING_ADOPTION_REQUIRED',message='已形成镜头引用候选，尚未采用')
        elif kind=='video':
            data=await _video(pid,rid,token,snapshot,node,data)
            repo.save_node(rid,token,data,receipt=data['status']=='succeeded');return data
        elif kind=='output':
            value=inputs['video'][0]['value']
            if not value.get('available'): fail(422,'ARTIFACT_UNAVAILABLE','上游视频尚未可用')
            with connect() as db:
                task=db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?',(value.get('task_id'),pid)).fetchone()
                if task is None or _artifact(db,pid,task) is None: fail(422,'ARTIFACT_UNAVAILABLE','视频工件不再可用')
            data['outputs']={'video':inputs['video'][0]}
        data['status']='succeeded'
        repo.save_node(rid,token,data,receipt=True)
        return data
    except HTTPException as exc:
        d=exc.detail;code=d.get('code','NODE_FAILED') if isinstance(d,dict) else 'NODE_FAILED'
        if code=='LEASE_LOST': raise
        data.update(status='blocked' if code=='UPSTREAM_BLOCKED' else 'failed',reason_code=code,
                    message=d.get('message','节点失败') if isinstance(d,dict) else str(d))
        repo.save_node(rid,token,data)
        return data


async def advance(pid,rid):
    owned=repo.claim(pid,rid)
    if owned is None: return
    token,snapshot,seed=owned
    async def heartbeat():
        while True:
            await asyncio.sleep(20)
            with connect() as db:
                until=(datetime.now(timezone.utc)+timedelta(seconds=90)).isoformat(timespec='seconds')
                db.execute('UPDATE dag_runs SET lease_until=? WHERE id=? AND execution_token=?',(until,rid,token))
    beat=asyncio.create_task(heartbeat())
    try:
        async def execute(nid,outputs):return await execute_node(pid,rid,token,snapshot,nid,outputs)
        path=str(DATA_DIR/'langgraph.sqlite3')
        thread_id=f'dag:{pid}:{rid}:{token}'
        async with LeaseSqliteSaver.from_conn_string(path) as saver:
            saver.run_id=rid;saver.lease_token=token
            await saver.setup()
            await seed_checkpoint(path,*seed,thread_id)
            graph=build_graph(snapshot,execute,saver)
            config={'configurable':{'thread_id':thread_id},'recursion_limit':250}
            state=await graph.aget_state(config)
            interrupts=[i for task in state.tasks for i in task.interrupts]
            supplied=Command(resume={i.id:True for i in interrupts}) if interrupts else None if state.values else {'outputs':{}}
            await graph.ainvoke(supplied,config,durability='sync')
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');run=repo.assert_owner(db,rid,token)
            nodes=[json.loads(r[0]) for r in db.execute('SELECT data_json FROM dag_nodes WHERE run_id=?',(rid,))]
            statuses={n['status'] for n in nodes}
            if run['pause_requested']: status='paused'
            elif 'reconciliation_required' in statuses: status='reconciliation_required'
            elif 'waiting_review' in statuses: status='waiting_review'
            elif 'waiting_task' in statuses: status='waiting_task'
            elif statuses=={'succeeded'}: status='succeeded'
            elif statuses & {'failed','blocked'}: status='failed'
            else: status='queued'
            errors=[{'code':n['reason_code'],'node_id':n['node_id'],'port_id':None,'message':n['message'],'blocking':'execution'}
                    for n in nodes if n['status']=='failed']
            db.execute('UPDATE dag_runs SET status=?,errors_json=?,execution_token=NULL,lease_until=NULL,updated_at=? WHERE id=?',
                       (status,canonical(errors),now(),rid))
    except Exception as exc:
        with connect() as db:
            r=db.execute('SELECT execution_token FROM dag_runs WHERE id=?',(rid,)).fetchone()
            if r and r[0]==token:
                errors=[{'code':type(exc).__name__,'node_id':None,'port_id':None,'message':'执行器异常；已保存快照及回执，请恢复原运行','blocking':'execution'}]
                db.execute("UPDATE dag_runs SET status='failed',errors_json=?,execution_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",(canonical(errors),now(),rid))
        # Error details remain local for diagnosis; never return provider payloads/secrets.
        raise
    finally:
        beat.cancel()
        with suppress(asyncio.CancelledError):await beat


async def monitor():
    """Application-owned recovery; GET requests never drive execution or P3 polling."""
    while True:
        with connect() as db:
            db.execute("UPDATE dag_runs SET status='paused',execution_token=NULL,lease_until=NULL WHERE pause_requested=1 AND status IN ('running','pausing') AND lease_until<?",(now(),))
            rows=db.execute("SELECT id,project_id FROM dag_runs WHERE pause_requested=0 AND (status IN ('queued','waiting_task') OR (status IN ('running','pausing') AND lease_until<?)) ORDER BY created_at LIMIT 10",(now(),)).fetchall()
        for r in rows:
            try: await advance(r['project_id'],r['id'])
            except Exception: pass  # Persisted failure is visible in run detail; no blind re-submit.
        await asyncio.sleep(2)
