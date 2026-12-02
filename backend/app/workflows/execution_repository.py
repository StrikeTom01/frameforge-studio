"""Transactional DAG commands, immutable snapshots, fenced node receipts."""
import json
from datetime import datetime, timedelta, timezone

from ..p2.repository import connect, ident
from .compiler import compile_in_transaction
from .definition_repository import require_project
from .execution_domain import canonical, digest, empty_node, fail, timestamp as now


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS dag_snapshots (
          id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          input_digest TEXT NOT NULL,snapshot_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dag_runs (
          id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          snapshot_id TEXT NOT NULL REFERENCES dag_snapshots(id),status TEXT NOT NULL,
          parent_run_id TEXT,rerun_nodes_json TEXT NOT NULL DEFAULT '[]',pause_requested INTEGER NOT NULL DEFAULT 0,
          authorizations_json TEXT NOT NULL DEFAULT '{}',execution_token TEXT,lease_until TEXT,
          errors_json TEXT NOT NULL DEFAULT '[]',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS dag_runs_project ON dag_runs(project_id,created_at,id);
        CREATE TABLE IF NOT EXISTS dag_nodes (
          run_id TEXT NOT NULL REFERENCES dag_runs(id) ON DELETE CASCADE,node_id TEXT NOT NULL,data_json TEXT NOT NULL,
          PRIMARY KEY(run_id,node_id));
        CREATE TABLE IF NOT EXISTS dag_commands (
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,command_id TEXT NOT NULL,
          operation TEXT NOT NULL,request_digest TEXT NOT NULL,run_id TEXT NOT NULL REFERENCES dag_runs(id) ON DELETE CASCADE,
          created_at TEXT NOT NULL,PRIMARY KEY(project_id,command_id));
        CREATE TABLE IF NOT EXISTS dag_node_receipts (
          run_id TEXT NOT NULL REFERENCES dag_runs(id) ON DELETE CASCADE,node_id TEXT NOT NULL,input_digest TEXT NOT NULL,
          response_json TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(run_id,node_id,input_digest));
        CREATE TABLE IF NOT EXISTS dag_video_intents (
          id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          run_id TEXT NOT NULL REFERENCES dag_runs(id) ON DELETE CASCADE,node_id TEXT NOT NULL,input_digest TEXT NOT NULL,
          quote_id TEXT,task_id TEXT,status TEXT NOT NULL,created_at TEXT NOT NULL,
          UNIQUE(run_id,node_id),UNIQUE(project_id,quote_id));
        CREATE TRIGGER IF NOT EXISTS dag_snapshot_immutable BEFORE UPDATE ON dag_snapshots
          BEGIN SELECT RAISE(ABORT,'Execution snapshots are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS dag_snapshot_no_delete BEFORE DELETE ON dag_snapshots
          WHEN EXISTS(SELECT 1 FROM projects WHERE id=OLD.project_id)
          BEGIN SELECT RAISE(ABORT,'Execution snapshots cannot be deleted'); END;
        CREATE TRIGGER IF NOT EXISTS dag_receipt_immutable BEFORE UPDATE ON dag_node_receipts
          BEGIN SELECT RAISE(ABORT,'Node receipts are immutable'); END;
        ''')
        for table,columns in {
            'dag_runs': [('checkpoint_thread','TEXT'),('checkpoint_id','TEXT')],
            'dag_video_intents':[('attempt_token','TEXT'),('request_json','TEXT')],
        }.items():
            present={r['name'] for r in db.execute(f'PRAGMA table_info({table})')}
            for column,kind in columns:
                if column not in present:db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {kind}')


def must_run(db,pid,rid):
    r=db.execute('SELECT * FROM dag_runs WHERE id=? AND project_id=?',(rid,pid)).fetchone()
    if r is None: fail(404,'RUN_NOT_FOUND','运行不存在')
    return r


def snapshot_for(db,run):
    return json.loads(db.execute('SELECT snapshot_json FROM dag_snapshots WHERE id=?',(run['snapshot_id'],)).fetchone()[0])


def payload(db,run):
    s=snapshot_for(db,run)
    nodes={r['node_id']:json.loads(r['data_json']) for r in db.execute('SELECT * FROM dag_nodes WHERE run_id=?',(run['id'],))}
    return {'id':run['id'],'project_id':run['project_id'],'snapshot_id':run['snapshot_id'],
            'snapshot_digest':db.execute('SELECT input_digest FROM dag_snapshots WHERE id=?',(run['snapshot_id'],)).fetchone()[0],
            'definition_revision':s['definition_revision'],'status':run['status'],'mode':s['mode'],'targets':s['targets'],
            'target_closure':s['target_closure'],'nodes':[nodes[n] for n in s['topological_order']],
            'errors':json.loads(run['errors_json']),'created_at':run['created_at'],'updated_at':run['updated_at'],
            'can_pause':run['status'] in {'queued','running','waiting_review','waiting_task'},
            'can_resume':run['status'] in {'paused','waiting_review','waiting_task','reconciliation_required','failed'},
            'can_rerun':run['status'] not in {'queued','running','pausing'}}


def get_run(pid,rid):
    with connect() as db: return payload(db,must_run(db,pid,rid))


def get_snapshot(pid,rid):
    with connect() as db:
        r=must_run(db,pid,rid)
        return {'id':r['snapshot_id'],**snapshot_for(db,r)}


def get_node(pid,rid,nid):
    with connect() as db:
        must_run(db,pid,rid)
        r=db.execute('SELECT data_json FROM dag_nodes WHERE run_id=? AND node_id=?',(rid,nid)).fetchone()
        if r is None: fail(404,'NODE_NOT_FOUND','节点不在此次运行目标闭包中')
        return json.loads(r[0])


def list_runs(pid,cursor=None,limit=20):
    with connect() as db:
        require_project(db,pid)
        after=None
        if cursor:
            after=must_run(db,pid,cursor)
        where='AND (created_at < ? OR (created_at = ? AND id < ?))' if after else ''
        params=(pid,after['created_at'],after['created_at'],after['id'],limit+1) if after else (pid,limit+1)
        rows=db.execute(f'SELECT * FROM dag_runs WHERE project_id=? {where} ORDER BY created_at DESC,id DESC LIMIT ?',params).fetchall()
        return {'runs':[payload(db,r) for r in rows[:limit]],'next_cursor':rows[limit-1]['id'] if len(rows)>limit else None}


def by_command(pid,cid):
    with connect() as db:
        require_project(db,pid)
        r=db.execute('SELECT run_id FROM dag_commands WHERE project_id=? AND command_id=?',(pid,cid)).fetchone()
        if r is None: fail(404,'COMMAND_NOT_FOUND','命令尚未提交或不存在')
        return payload(db,must_run(db,pid,r['run_id']))


def replay(db,pid,body,operation):
    fingerprint=digest({'operation':operation,'body':body.model_dump()})
    old=db.execute('SELECT * FROM dag_commands WHERE project_id=? AND command_id=?',(pid,body.command_id)).fetchone()
    if old:
        if old['request_digest']!=fingerprint: fail(409,'COMMAND_CONFLICT','同一命令编号对应另一份请求')
        return payload(db,must_run(db,pid,old['run_id'])),fingerprint
    return None,fingerprint


def record_command(db,pid,body,operation,fingerprint,rid):
    db.execute('INSERT INTO dag_commands VALUES(?,?,?,?,?,?)',(pid,body.command_id,operation,fingerprint,rid,now()))


def intent_task(db,pid,intent):
    from ..p3.repository import stable_key
    key=stable_key(pid,'video',None,'real',{'quote_id':intent['quote_id']}) if intent['quote_id'] else intent['id']
    if intent['task_id']:
        task=db.execute('SELECT * FROM generation_tasks WHERE id=?',(intent['task_id'],)).fetchone()
        if task is None or task['project_id']!=pid or task['kind']!='video' or task['idempotency_key']!=key:
            fail(409,'ORDER_OWNERSHIP_MISMATCH','原任务归属或意图不匹配，必须核对原订单')
    else:
        task=db.execute('SELECT * FROM generation_tasks WHERE project_id=? AND idempotency_key=?',(pid,key)).fetchone()
    if task:
        request=json.loads(intent['request_json']) if intent['request_json'] else None
        if request is None: fail(409,'ORDER_INPUT_MISMATCH','原意图缺少冻结请求证据，不能采用该任务')
        actual=json.loads(task['parameters_json']);parameters=request['parameters']
        matching=(task['mode']==request['mode'] and task['kind']=='video'
                  and task['shot_version_id']==request['shot_version_id']
                  and actual.get('project_revision')==request['project_revision'])
        # New intents freeze provenance separately because provider normalization
        # intentionally excludes shot identity. Historical receipts retain their
        # original version/binding checks; never resolve them against newer content.
        if 'source_shot' in request:
            source=request['source_shot']
            matching=(matching and isinstance(source,dict)
                      and source=={'shot_id':parameters.get('shot_id'),
                                   'shot_version_id':request['shot_version_id'],
                                   'project_revision':request['project_revision']}
                      and actual.get('shot_id')==source.get('shot_id')
                      and actual.get('_source_shot')==source)
        if request['mode']=='real':
            from ..p3.ningke import normalize
            try: matching=matching and normalize(actual)==request['normalized']
            except Exception: matching=False
            matching=matching and actual.get('_order')==intent['quote_id'] and actual.get('_project_id')==pid
            binding=actual.get('_visual_binding')
            if request['binding'] is None: matching=matching and not binding
            else:
                expected=request['binding']
                keys=('entity_id','version_id','view','purpose','asset_id','sha256')
                matching=matching and bool(binding and all(binding.get(k)==expected[k] for k in ('id','digest','shot_id'))
                    and [{k:r.get(k) for k in keys} for r in binding.get('references',[])]==expected['references'])
        else:
            matching=matching and all(actual.get(k)==v for k,v in parameters.items())
        if not matching: fail(409,'ORDER_INPUT_MISMATCH','任务参数与节点冻结输入不一致，禁止采用或重复提交')
    return task


def create_run(pid,body,parent=None):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        require_project(db,pid)
        operation='start' if parent is None else 'rerun:'+parent
        old,fingerprint=replay(db,pid,body,operation)
        if old: return old,False
        if parent: must_run(db,pid,parent)
        checked,snapshot=compile_in_transaction(db,pid,body)
        if not checked['valid']: fail(422,'INVALID_GRAPH','目标闭包尚未准备好',checked['errors'])
        if checked['input_digest']!=body.expected_input_digest: fail(409,'INPUT_CHANGED','输入已变化，请重新预检')
        forced=list(getattr(body,'rerun_nodes',[]))
        if len(forced)!=len(set(forced)) or set(forced)-set(snapshot['target_closure']):
            fail(422,'INVALID_RERUN_TARGET','重跑节点必须属于此次目标闭包且不能重复')
        rid=ident();sid=ident();stamp=now()
        db.execute('INSERT INTO dag_snapshots VALUES(?,?,?,?,?)',(sid,pid,checked['input_digest'],canonical(snapshot),stamp))
        db.execute('INSERT INTO dag_runs(id,project_id,snapshot_id,status,parent_run_id,rerun_nodes_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                   (rid,pid,sid,'queued',parent,canonical(forced),stamp,stamp))
        for node in snapshot['nodes']:
            db.execute('INSERT INTO dag_nodes VALUES(?,?,?)',(rid,node['id'],canonical(empty_node(node))))
        record_command(db,pid,body,operation,fingerprint,rid)
        return payload(db,must_run(db,pid,rid)),True


def control(pid,rid,body,operation):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        run=must_run(db,pid,rid)
        old,fingerprint=replay(db,pid,body,operation+':'+rid)
        if old: return old,False
        auths=getattr(body,'video_authorizations',{})
        if run['status']=='succeeded':
            if auths: fail(409,'RUN_FINISHED','已完成运行不能创建新的生成意图，请明确重跑')
        elif operation=='pause':
            status='pausing' if run['execution_token'] else 'paused'
            db.execute('UPDATE dag_runs SET pause_requested=1,status=?,updated_at=? WHERE id=?',(status,now(),rid))
        else:
            if run['execution_token'] and run['lease_until'] and run['lease_until']>now():
                fail(409,'RUN_BUSY','原执行器仍持有运行，请等待状态更新')
            s=snapshot_for(db,run);videos={n['id'] for n in s['nodes'] if n['type']=='video'}
            if set(auths)-videos: fail(422,'UNKNOWN_VIDEO_NODE','费用确认包含不属于此次运行的视频节点')
            saved=json.loads(run['authorizations_json'])
            for nid,authorization in auths.items():
                intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=? AND node_id=?',(rid,nid)).fetchone()
                if intent and intent['quote_id'] and intent['quote_id']!=authorization.quote_id:
                    if intent['status']!='prepared' or intent_task(db,pid,intent) is not None:
                        fail(409,'ORDER_ALREADY_BOUND','原意图已提交或状态未确认，请核对原任务，不能更换报价')
                # A quote is one order, never an implicit shared intent for two nodes/runs.
                used=db.execute('SELECT run_id,node_id FROM dag_video_intents WHERE project_id=? AND quote_id=?',(pid,authorization.quote_id)).fetchone()
                if used and (used['run_id'],used['node_id'])!=(rid,nid): fail(409,'QUOTE_ALREADY_BOUND','报价已用于另一个节点意图')
                if intent and intent['quote_id']!=authorization.quote_id:
                    db.execute('UPDATE dag_video_intents SET quote_id=? WHERE id=?',(authorization.quote_id,intent['id']))
                saved[nid]=authorization.model_dump(exclude_none=True)
            if len({a['quote_id'] for a in saved.values()})!=len(saved): fail(409,'QUOTE_ALREADY_BOUND','不同节点不能共用同一报价意图')
            db.execute("UPDATE dag_runs SET pause_requested=0,status='queued',authorizations_json=?,execution_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       (canonical(saved),now(),rid))
        record_command(db,pid,body,operation+':'+rid,fingerprint,rid)
        return payload(db,must_run(db,pid,rid)),True


def claim(pid,rid):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        r=must_run(db,pid,rid)
        if r['pause_requested'] or r['status'] in {'succeeded','failed','paused','reconciliation_required','waiting_review'}: return None
        if r['execution_token'] and r['lease_until'] and r['lease_until']>now(): return None
        token=ident();until=(datetime.now(timezone.utc)+timedelta(seconds=90)).isoformat(timespec='seconds')
        db.execute("UPDATE dag_runs SET status='running',execution_token=?,lease_until=?,updated_at=? WHERE id=?",(token,until,now(),rid))
        return token,snapshot_for(db,r),(r['checkpoint_thread'],r['checkpoint_id'])


def publish_checkpoint(rid,token,thread_id,checkpoint_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');assert_owner(db,rid,token)
        db.execute('UPDATE dag_runs SET checkpoint_thread=?,checkpoint_id=? WHERE id=?',(thread_id,checkpoint_id,rid))


def assert_owner(db,rid,token):
    r=db.execute('SELECT * FROM dag_runs WHERE id=?',(rid,)).fetchone()
    if r is None or r['execution_token']!=token: fail(409,'LEASE_LOST','运行已由其他执行器接管')
    return r


def save_node(rid,token,data,receipt=False):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');assert_owner(db,rid,token)
        if receipt:
            db.execute('INSERT OR IGNORE INTO dag_node_receipts VALUES(?,?,?,?,?)',
                       (rid,data['node_id'],data['input_digest'],canonical(data),now()))
        db.execute('UPDATE dag_nodes SET data_json=? WHERE run_id=? AND node_id=?',(canonical(data),rid,data['node_id']))
        db.execute('UPDATE dag_runs SET updated_at=? WHERE id=?',(now(),rid))


def compare(pid,left,right):
    a=get_run(pid,left);b=get_run(pid,right)
    aa={n['node_id']:n for n in a['nodes']};bb={n['node_id']:n for n in b['nodes']};changes=[]
    for nid in sorted(set(aa)|set(bb)):
        x=aa.get(nid,{});y=bb.get(nid,{})
        ic=x.get('input_digest')!=y.get('input_digest');oc=x.get('outputs')!=y.get('outputs')
        changes.append({'node_id':nid,'change':'added' if not x else 'removed' if not y else 'changed' if ic or oc else 'unchanged',
                        'input_changed':ic,'output_changed':oc})
    return {'nodes':changes}
