"""Real interpreter crashes around image invoke; MockTransport has no deduplication."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import pytest

DRIVER = r'''
import json, os, socket, sys
from pathlib import Path
from uuid import uuid4
import httpx
root=Path(os.environ['FRAMEFORGE_DATA']); stage,window=sys.argv[1:]
def deny(*a,**k): raise AssertionError('No real network in image crash test')
async def adeny(*a,**k): deny()
socket.getaddrinfo=deny;socket.create_connection=deny
httpx.HTTPTransport.handle_request=deny;httpx.AsyncHTTPTransport.handle_async_request=adeny
for method in ('connect','connect_ex'):
    original=getattr(socket.socket,method)
    def guarded(sock,address,_original=original):
        if sock.family in (socket.AF_INET,socket.AF_INET6) and address[0] not in {'127.0.0.1','::1'}: deny()
        return _original(sock,address)
    setattr(socket.socket,method,guarded)
def save(name,value):
    with (root/name).open('w',encoding='utf-8') as f:
        json.dump(value,f);f.flush();os.fsync(f.fileno())
def log(event,**values):
    with (root/'calls.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(dict(event=event,**values))+'\n');f.flush();os.fsync(f.fileno())
from backend.app.main import app
from backend.app.image_generation.provider import H3ImageProvider
from backend.app.image_generation.domain import CAPABILITY_REVISION
from backend.app.p3.service import GenerationTaskService
from backend.app.p2.repository import DATA_DIR
assert DATA_DIR.resolve()==root.resolve()
assert os.environ['FRAMEFORGE_MINIMAX_API_KEY']=='isolated-image-fixture'
from fastapi.testclient import TestClient
client=TestClient(app)
estimates=0
def handler(request):
    global estimates
    if request.url.path=='/v1/pricing-estimate':
        estimates+=1;log('estimate')
        if stage=='crash' and window=='preflight' and estimates==2: os._exit(73)
        return httpx.Response(200,json=dict(effective_total_rmb=.1,max_effective_total_rmb=.2,required_freeze_rmb=.2))
    if request.url.path.endswith('/invoke'):
        remote=json.loads((root/'remote.json').read_text()) if (root/'remote.json').exists() else []
        job='image-job-'+str(len(remote)+1);body=json.loads(request.content)
        remote.append(dict(id=job,key=body['client_request_id']));save('remote.json',remote)
        log('invoke',job=job,key=body['client_request_id'])
        if stage=='crash' and window=='accepted_no_receipt': os._exit(73)
        return httpx.Response(200,json={'task_id':job,'status':'pending'})
    if request.url.path.startswith('/v1/tasks/'):
        log('status',job=request.url.path.split('/')[-1])
        return httpx.Response(200,json={'status':'processing','is_final':False})
    raise AssertionError('Unexpected request')
transport=httpx.MockTransport(handler)
H3ImageProvider._client=lambda self,**kwargs:httpx.AsyncClient(transport=transport,**kwargs)
if stage=='crash':
    p=client.post('/api/projects',json={'title':'image crash','concept':'Synthetic geometric robot front view'}).json()
    pid=p['id'];save('project.json',p)
    inp=dict(model_id='minimax-h3-image',capability_revision=CAPABILITY_REVISION,mode='text-to-image',
        prompt='A geometric robot',resolution='1K',aspect_ratio='1:1',count=1,references=[])
    q=client.post(f'/api/projects/{pid}/visual-assets/image-quotes',json={'expected_project_revision':p['revision'],'input':inp})
    assert q.status_code==200,q.text
    if window=='queued':
        async def kill(*a,**k): os._exit(73)
        GenerationTaskService._execute=kill
    if window=='receipt_persisted':
        original=GenerationTaskService._record_status
        async def record(self,*a,**k):
            result=await original(self,*a,**k);os._exit(73)
        GenerationTaskService._record_status=record
    body=dict(request_id=str(uuid4()),quote_id=q.json()['quote_id'],expected_input_digest=q.json()['input_digest'],confirm_paid=True,confirm_reference_transfer=False)
    save('command.json',body)
    r=client.post(f'/api/projects/{pid}/visual-assets/image-tasks',json=body)
    raise AssertionError(r.text)
else:
    p=json.loads((root/'project.json').read_text());pid=p['id']
    body=json.loads((root/'command.json').read_text())
    first=client.get(f'/api/projects/{pid}/visual-assets/image-requests/{body["request_id"]}').json()
    log('restarted');tid=first['id']
    duplicate=client.post(f'/api/projects/{pid}/visual-assets/image-tasks',json=body)
    assert duplicate.status_code==200 and duplicate.json()['id']==tid
    endpoint='refresh' if window=='receipt_persisted' else 'retry'
    response=client.post(f'/api/projects/{pid}/generation-tasks/{tid}/{endpoint}')
    final=client.get(f'/api/projects/{pid}/generation-tasks/{tid}').json()
    save('result.json',dict(first=first,final=final,response_status=response.status_code))
'''


@pytest.mark.parametrize('window',['queued','preflight','accepted_no_receipt','receipt_persisted'])
def test_image_process_crash_never_creates_second_order(tmp_path,window):
    allowed={'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','APPDATA','LOCALAPPDATA'}
    env={k:v for k,v in os.environ.items() if k.upper() in allowed}
    root=Path(__file__).resolve().parents[2]
    env.update(FRAMEFORGE_DATA=str(tmp_path),FRAMEFORGE_CONFIG_FILE=str(tmp_path/'absent.env'),
        FRAMEFORGE_MINIMAX_API_KEY='isolated-image-fixture',PYTHONPATH=str(root),PYTHONIOENCODING='utf-8')
    script=tmp_path/'driver.py';script.write_text(DRIVER,encoding='utf-8')
    def run(stage):
        return subprocess.run([sys.executable,'-B',str(script),stage,window],cwd=root,env=env,capture_output=True,text=True,encoding='utf-8',timeout=30)
    killed=run('crash');assert killed.returncode==73,killed.stdout+killed.stderr
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        db.row_factory=sqlite3.Row;before=dict(db.execute('SELECT * FROM generation_tasks').fetchone())
    recovered=run('recover');assert recovered.returncode==0,recovered.stdout+recovered.stderr
    result=json.loads((tmp_path/'result.json').read_text())
    remote=json.loads((tmp_path/'remote.json').read_text());assert len(remote)==1
    calls=[json.loads(line) for line in (tmp_path/'calls.jsonl').read_text().splitlines()]
    assert len([c for c in calls if c['event']=='invoke'])==1
    assert result['first']['id']==result['final']['id']==before['id']
    assert result['first']['idempotency_key']==result['final']['idempotency_key']==before['idempotency_key']
    if window=='accepted_no_receipt':
        assert result['response_status']==409
        assert result['final']['status']=='reconciliation_required' and not result['final']['can_retry']
    else:
        assert result['response_status']==200
        assert result['final']['provider_job_id']==remote[0]['id']
    if window in {'accepted_no_receipt','receipt_persisted'}:
        after=calls[next(i for i,c in enumerate(calls) if c['event']=='restarted')+1:]
        assert not any(c['event']=='invoke' for c in after)
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]==1
