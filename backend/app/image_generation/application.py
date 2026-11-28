"""Image admission/adoption transactions; execution is exclusively P3 service."""
import json
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from .domain import MODEL_ID
from .provider import H3ImageProvider
from . import policy
from ..p2.repository import connect, ident, now, json_dump, json_load
from ..p3.connection import credential_id
from ..p3.ningke import credential
from ..p3.providers import ProviderError
from ..p3.repository import task_payload, stable_key
from ..visual_assets import application as visual
from ..visual_assets.domain import VersionCreate
from ..visual_assets.images import inspect_image


async def quote(pid, body):
    if not credential(): raise HTTPException(422,'CAPABILITY_UNAVAILABLE：后端图片服务尚未配置')
    cred=credential_id()
    with connect() as db:
        snap=policy.snapshot(db,pid,body.expected_project_revision,body.input.model_dump(mode='json',exclude_none=True))
    provider=H3ImageProvider(); provider._key_override=credential()
    try: price=await provider.estimate(snap['input'])
    except ProviderError as error: raise HTTPException(422,str(error)) from error
    qid=ident(); expires=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()
    dg=visual.digest(snap)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if cred!=credential_id() or policy.snapshot(db,pid,body.expected_project_revision,snap['input'])!=snap:
            raise HTTPException(409,'估价期间输入或连接已变化')
        db.execute('INSERT INTO image_quotes VALUES(?,?,?,?,?,?,?,NULL)',(qid,pid,json_dump(snap),dg,cred,json_dump(price),expires))
    return dict(quote_id=qid,input_digest=dg,capability_revision=snap['input']['capability_revision'],
        project_revision=snap['project_revision'],expires_at=expires,effective_input=snap['input'],references=snap['references'],
        reference_transfer_required=bool(snap['references']),adjustments=[],**{k:v for k,v in price.items() if k!='currency'})


async def submit(pid, body):
    from ..p3.service import GenerationTaskService
    request=body.model_dump(mode='json'); dg=visual.digest(request); rid=str(body.request_id)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        visual.must_project(db,pid)
        receipt=db.execute('SELECT * FROM image_commands WHERE project_id=? AND request_id=?',(pid,rid)).fetchone()
        if receipt:
            if receipt['request_digest']!=dg: raise HTTPException(409,'REQUEST_CONFLICT：请求编号对应其它内容')
            return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?',(receipt['task_id'],)).fetchone()),False
        q=db.execute('SELECT * FROM image_quotes WHERE id=? AND project_id=?',(body.quote_id,pid)).fetchone()
        if q is None: raise HTTPException(409,'QUOTE_EXPIRED：报价不存在，请重新估价')
        snap=json_load(q['snapshot_json'],{})
        if not body.confirm_paid or body.expected_input_digest!=q['input_digest'] or (snap['references'] and not body.confirm_reference_transfer):
            raise HTTPException(409,'请确认报价、参考传输及完整输入')
        # A confirmed quote is one order even when two browser requests have different UUIDs.
        if q['consumed_task_id']:
            tid=q['consumed_task_id']
            db.execute('INSERT INTO image_commands VALUES(?,?,?,?)',(pid,rid,dg,tid))
            return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?',(tid,)).fetchone()),False
        if datetime.fromisoformat(q['expires_at'])<=datetime.now(timezone.utc): raise HTTPException(409,'QUOTE_EXPIRED：请重新估价')
        if not credential() or q['credential_id']!=credential_id(): raise HTTPException(409,'图片服务连接已变化')
        if policy.snapshot(db,pid,snap['project_revision'],snap['input'])!=snap: raise HTTPException(409,'INPUT_CHANGED：输入已变化')
        tid=ident(); price=json_load(q['price_json'],{})
        parameters={**snap['input'],'project_revision':snap['project_revision'],'_project_id':pid,'_credential_id':q['credential_id'],
                    '_image_snapshot':snap,'_price':price,'_order':q['id'],'_client_request_id':rid}
        key=stable_key(pid,'image',None,'real',{'quote_id':q['id']})
        stamp=now()
        pending=dict(id=tid+':0',ordinal=0,state='pending',asset_id=None,preview_url=None,sha256=None,media_type=None,
            width=None,height=None,original_available=False,adopted_version_ids=[],error=None)
        db.execute('''INSERT INTO generation_tasks(id,project_id,kind,mode,provider,idempotency_key,status,parameters_json,
            created_at,updated_at,submission_phase,result_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (tid,pid,'image','real',MODEL_ID,key,'queued',json_dump(parameters),stamp,stamp,'not_started',
             json_dump({'outputs':[pending],'actual_cost_rmb':None})))
        db.execute('''INSERT INTO usage_ledger(id,project_id,task_id,provider,status,created_at,estimated_cost_rmb)
            VALUES(?,?,?,?,?,?,?)''',(ident(),pid,tid,MODEL_ID,'queued',stamp,price['estimated_rmb']))
        db.execute('INSERT INTO image_commands VALUES(?,?,?,?)',(pid,rid,dg,tid))
        db.execute('UPDATE image_quotes SET consumed_task_id=? WHERE id=?',(tid,q['id']))
    # Same durable executor, no image-specific queue or retry loop.
    return await GenerationTaskService()._execute(tid,H3ImageProvider()),True


def by_request(pid, request_id):
    with connect() as db:
        row=db.execute('SELECT t.* FROM generation_tasks t JOIN image_commands c ON c.task_id=t.id WHERE c.project_id=? AND c.request_id=?',(pid,str(request_id))).fetchone()
        if row is None: raise HTTPException(404,'原请求尚未找到，请保留原请求编号')
        return task_payload(row)


def record_result(db, row, result):
    """Called inside the common recorder transaction, after external download."""
    old=json_load(row['result_json'],{})
    new=result.get('result') or {}
    artifact=new.get('_image_artifact')
    if artifact:
        existing=db.execute('SELECT * FROM image_outputs WHERE task_id=? AND ordinal=0',(row['id'],)).fetchone()
        if existing:
            output=json_load(existing['payload_json'],{})
            if output['sha256']!=artifact['sha256']: raise HTTPException(409,'原订单工件内容发生变化')
        else:
            aid=ident(); oid=row['id']+':0'
            db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?)',(aid,row['project_id'],artifact['filename'],artifact['media_type'],artifact['url'],artifact['byte_size'],now()))
            info=inspect_image(db,row['project_id'],aid,register=True)
            if info['sha256']!=artifact['sha256']: raise HTTPException(409,'下载文件内容发生变化')
            output=dict(id=oid,ordinal=0,state='available',asset_id=aid,preview_url=artifact['url'],sha256=info['sha256'],
                media_type=info['media_type'],width=info['width'],height=info['height'],original_available=artifact['original_available'],
                adopted_version_ids=[],error=None)
            db.execute('INSERT INTO image_outputs VALUES(?,?,?,?,?)',(oid,row['id'],0,aid,json_dump(output)))
        result['result']={'outputs':[output],'actual_cost_rmb':new.get('actual_cost_rmb')}
    else:
        result['result']={'outputs':old.get('outputs',[]),'actual_cost_rmb':old.get('actual_cost_rmb')}
        if result.get('status')=='completed' and not result['result']['outputs']:
            raise HTTPException(409,'没有本地图片资产，不能标记完成')
    return result


def adopt(pid, tid, body):
    request={'operation':'adopt_image','task_id':tid,**body.model_dump(mode='json')}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        visual.must_project(db,pid)
        previous=visual.receipt(db,pid,body.request_id,request)
        if previous is not None: return previous
        row=db.execute("SELECT * FROM generation_tasks WHERE id=? AND project_id=? AND kind='image'",(tid,pid)).fetchone()
        output=db.execute('SELECT * FROM image_outputs WHERE id=? AND task_id=?',(body.output_id,tid)).fetchone()
        if row is None or output is None or row['status']!='completed': raise HTTPException(409,'图片尚未完成或不属于当前项目任务')
        parameters=json_load(row['parameters_json'],{}); original=parameters.get('target')
        target=body.target.model_dump(mode='json',exclude_none=True)
        if original and any(original.get(k)!=target.get(k) for k in ('entity_id','kind','slot','variant_key')):
            raise HTTPException(409,'候选只能采用到原目标实体和槽位')
        base=policy.target_manifest(db,pid,target)
        slots={**(base['slots'] if base else {}),target['slot']:output['asset_id']}
        version=visual.create_version_in_transaction(db,pid,target['entity_id'],VersionCreate(
            expected_version=target['expected_entity_version'],slots=slots,
            description=base['description'] if base else '',attributes=base['attributes'] if base else {},
            style_version_id=base['style_version_id'] if base else None,
            variant_key=base['variant_key'] if base else target.get('variant_key','default')))
        visual.save_receipt(db,pid,body.request_id,request,version)
        item=json_load(output['payload_json'],{}); item['adopted_version_ids'].append(version['id'])
        db.execute('UPDATE image_outputs SET payload_json=? WHERE id=?',(json_dump(item),output['id']))
        result=json_load(row['result_json'],{}); result['outputs']=[item]
        db.execute('UPDATE generation_tasks SET result_json=? WHERE id=?',(json_dump(result),tid))
        return version
