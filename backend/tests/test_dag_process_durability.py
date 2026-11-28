"""Actual interpreter exits at native checkpoint / P3 handoff boundaries, never paid."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


DRIVER=r'''
import json,os,socket,sys
from pathlib import Path
import httpx
root=Path(os.environ['FRAMEFORGE_DATA']);stage,window=sys.argv[1:]
def deny(*a,**k): raise AssertionError('Network is forbidden in DAG crash tests')
async def adeny(*a,**k): deny()
socket.getaddrinfo=deny;socket.create_connection=deny
httpx.HTTPTransport.handle_request=deny;httpx.AsyncHTTPTransport.handle_async_request=adeny
for method in ('connect','connect_ex'):
    original=getattr(socket.socket,method)
    def guard(sock,address,_old=original):
        if sock.family in (socket.AF_INET,socket.AF_INET6) and address[0] not in {'127.0.0.1','::1'}: deny()
        return _old(sock,address)
    setattr(socket.socket,method,guard)
def record(event,**values):
    with (root/'events.jsonl').open('a',encoding='utf8') as f:
        f.write(json.dumps({'event':event,**values})+'\n');f.flush();os.fsync(f.fileno())
def save(value):
    with (root/'state.json').open('w',encoding='utf8') as f:
        json.dump(value,f);f.flush();os.fsync(f.fileno())
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.workflows import runner, execution_repository as repo
from backend.app.p2.repository import connect
from backend.app.p3 import api as p3api,service as p3service
from backend.app.p3.connection import quotes
from uuid import uuid4
client=TestClient(app)
class Fake:
    name='minimax-h3'
    async def estimate(self,parameters):return {'estimated_rmb':1,'maximum_rmb':2,'currency':'CNY'}
    async def submit(self,kind,parameters,key,attempt):
        record('submit',key=key)
        if stage=='crash' and window=='remote_accepted':os._exit(73)
        return {'status':'submitted','provider_job_id':'fake-remote-job','result':{}}
    async def status(self,job_id):record('poll',job_id=job_id);return {'status':'running','provider_job_id':job_id}
fake=Fake();p3api.MiniMaxVideoProvider=lambda:fake;p3service.provider_for=lambda *a,**k:fake
original_save=repo.save_node
def saved(rid,token,data,receipt=False):
    original_save(rid,token,data,receipt)
    if receipt:record('receipt',node_id=data['node_id'])
    if stage=='crash' and window=='after_receipt' and receipt and data['node_id']=='a':os._exit(73)
repo.save_node=saved
original_node=runner.execute_node
async def execute(pid,rid,token,snapshot,nid,completed):
    if stage=='crash' and window=='checkpoint' and nid=='b':os._exit(73)
    return await original_node(pid,rid,token,snapshot,nid,completed)
runner.execute_node=execute
def node(i,t,config=None):return {'id':i,'type':t,'type_version':1,'config':config or {},'position':{'x':0,'y':0}}
def edge(i,s,t,sp,tp):return {'id':i,'source':s,'target':t,'source_port':sp,'target_port':tp,'order':0}
if stage=='crash':
    p=client.post('/api/quick-projects',json={'concept':'Synthetic original frozen story','duration_sec':4,'confirm_content':True,'request_id':str(uuid4())}).json()
    pid=p['id'];base=f'/api/projects/{pid}/canvases/custom'
    video=window not in {'after_receipt','checkpoint'}
    nodes=[node('s','shot',{'shot_id':p['shots'][0]['id']}),node('v','video')] if video else [node('a','brief'),node('b','script')]
    edges=[edge('sv','s','v','shot','shot')] if video else [edge('ab','a','b','brief','brief')]
    r=client.put(base+'/definition',json={'expected_revision':0,'nodes':nodes,'edges':edges,'schema_version':1});assert r.status_code==200,r.text
    body={'definition_revision':1,'mode':'real'}
    c=client.post(base+'/compile',json=body).json();assert c['valid'],c
    request={**body,'command_id':str(uuid4()),'expected_input_digest':c['input_digest']}
    # Persist run identity before background execution starts, also for source-node crashes.
    original_create=repo.create_run
    def create(pid,body,parent=None):
        response,created=original_create(pid,body,parent)
        save({'pid':pid,'rid':response['id'],'command_id':body.command_id,'original_script':p['script']})
        return response,created
    repo.create_run=create
    r=client.post(base+'/runs',json=request);assert r.status_code==202,r.text
    rid=r.json()['id']
    if video:
        d=client.get(base+f'/runs/{rid}/nodes/v').json();assert d['reason_code']=='QUOTE_REQUIRED',d
        q=client.post(f'/api/projects/{pid}/generation-quote',json={'parameters':d['quote_parameters']});assert q.status_code==200,q.text
        if window=='before_p3':
            async def die(*a,**k):os._exit(73)
            p3service.GenerationTaskService.create=die
        if window=='p3_committed':
            async def die(*a,**k):os._exit(73)
            p3service.GenerationTaskService._execute=die
        if window=='task_receipt':
            old=p3service.GenerationTaskService._record_status
            async def die(self,*a,**k):
                result=await old(self,*a,**k);os._exit(73)
            p3service.GenerationTaskService._record_status=die
        r=client.post(base+f'/runs/{rid}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
            'v':{'quote_id':q.json()['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}})
        raise AssertionError(r.text)
    raise AssertionError('Expected actual process exit')
else:
    assert not quotes
    state=json.loads((root/'state.json').read_text());pid=state['pid'];rid=state['rid'];base=f'/api/projects/{pid}/canvases/custom'
    before=client.get(base+f'/runs/{rid}/snapshot').json()
    if window in {'after_receipt','checkpoint'}:
        with connect() as db:
            db.execute("UPDATE projects SET concept='Changed while offline',script='NEW SCRIPT',revision=revision+1 WHERE id=?",(pid,))
        r=client.put(base+'/definition',json={'expected_revision':1,'nodes':[node('replacement','brief')],'edges':[],'schema_version':1})
        assert r.status_code==200,r.text
    r=client.post(base+f'/runs/{rid}/resume',json={'command_id':str(uuid4())});assert r.status_code==202,r.text
    current=client.get(base+f'/runs/{rid}').json()
    assert client.get(base+f'/runs/{rid}/snapshot').json()==before
    assert client.get(base+'/requests/'+state['command_id']).json()['id']==rid
    if window in {'after_receipt','checkpoint'}:
        assert current['status']=='succeeded',current
        assert client.get(base+f'/runs/{rid}/nodes/b').json()['outputs']['script']['value']['content']==state['original_script']
    else:
        expected={'before_p3':'reconciliation_required','p3_committed':'waiting_review','remote_accepted':'reconciliation_required','task_receipt':'waiting_task'}
        assert current['status']==expected[window],current
    (root/'result.json').write_text(json.dumps(current),encoding='utf8')
'''


@pytest.mark.parametrize('window',['after_receipt','checkpoint','before_p3','p3_committed','remote_accepted','task_receipt'])
def test_process_exit_preserves_snapshot_checkpoint_and_original_order(tmp_path,window):
    allowed={'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','APPDATA','LOCALAPPDATA'}
    env={k:v for k,v in os.environ.items() if k.upper() in allowed}
    root=Path(__file__).resolve().parents[2]
    env.update(FRAMEFORGE_DATA=str(tmp_path),FRAMEFORGE_CONFIG_FILE=str(tmp_path/'absent.env'),
               FRAMEFORGE_MINIMAX_API_KEY='isolated-dag-fixture',PYTHONPATH=str(root),PYTHONIOENCODING='utf-8')
    script=tmp_path/'driver.py';script.write_text(DRIVER,encoding='utf8')
    def invoke(stage):
        return subprocess.run([sys.executable,'-B',str(script),stage,window],cwd=root,env=env,
                              capture_output=True,text=True,encoding='utf8',timeout=30)
    killed=invoke('crash');assert killed.returncode==73,killed.stdout+killed.stderr
    state=json.loads((tmp_path/'state.json').read_text())
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        db.execute("UPDATE dag_runs SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",(state['rid'],))
        before=db.execute('SELECT COUNT(*) FROM generation_tasks').fetchone()[0]
    restored=invoke('recover');assert restored.returncode==0,restored.stdout+restored.stderr
    events=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text().splitlines()]
    assert sum(e['event']=='submit' for e in events)==(1 if window in {'remote_accepted','task_receipt'} else 0)
    if window in {'after_receipt','checkpoint'}:
        assert sum(e['event']=='receipt' and e['node_id']=='a' for e in events)==1
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks').fetchone()[0]==before
        assert db.execute('SELECT COUNT(*) FROM dag_runs').fetchone()[0]==1
    assert (tmp_path/'langgraph.sqlite3').exists()
