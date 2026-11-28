"""E17: genuine interpreter death, durable fake gateway, no external credentials/network."""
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
import httpx

root = Path(os.environ['FRAMEFORGE_DATA'])
stage, window = sys.argv[1:]
def forbidden(*args, **kwargs):
    raise AssertionError('External network forbidden in process durability probe')
async def forbidden_async(*args, **kwargs):
    forbidden()
socket.getaddrinfo = forbidden
socket.create_connection = forbidden
httpx.HTTPTransport.handle_request = forbidden
httpx.AsyncHTTPTransport.handle_async_request = forbidden_async
for method in ('connect', 'connect_ex'):
    original = getattr(socket.socket, method)
    def guarded(sock, address, _original=original):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in {'127.0.0.1','::1'}:
            forbidden()
        return _original(sock, address)
    setattr(socket.socket, method, guarded)

def write_json(path, value):
    with path.open('w', encoding='utf-8') as f:
        json.dump(value, f); f.flush(); os.fsync(f.fileno())
def record(event, **values):
    with (root/'calls.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps({'event':event, **values})+'\n'); f.flush(); os.fsync(f.fileno())

from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p3 import api, service
from backend.app.p3.connection import quotes
assert os.environ['FRAMEFORGE_MINIMAX_API_KEY'] == 'isolated-process-fixture'
assert not quotes  # New interpreter, no process-local price approval survives.

class FakeProvider:
    name = 'minimax-h3'
    async def estimate(self, parameters):
        record('estimate', execution=bool(parameters.get('_order')))
        if stage == 'crash' and window == 'preflight' and parameters.get('_order'):
            os._exit(73)
        return {'estimated_rmb':1,'maximum_rmb':2,'currency':'CNY'}
    async def submit(self, kind, parameters, key, attempt):
        # Deliberately not idempotent: safety cannot assume undocumented upstream deduplication.
        remote = json.loads((root/'remote.json').read_text()) if (root/'remote.json').exists() else []
        job = {'id':'fake-job-'+str(len(remote)+1), 'key':key}
        remote.append(job); write_json(root/'remote.json', remote)
        record('submit', key=key, attempt=attempt, job_id=job['id'])
        if stage == 'crash' and window == 'accepted_no_receipt':
            os._exit(73)
        return {'status':'submitted','provider_job_id':job['id'],'request_id':'fake-receipt'}
    async def status(self, job_id):
        remote = json.loads((root/'remote.json').read_text())
        assert any(job['id']==job_id for job in remote)
        record('status', job_id=job_id)
        return {'status':'running','provider_job_id':job_id}

fake = FakeProvider()
api.MiniMaxVideoProvider = lambda: fake
service.provider_for = lambda mode: fake
client = TestClient(app)

if stage == 'crash':
    from uuid import uuid4
    p = client.post('/api/quick-projects', json={'concept':'Synthetic morning lake with mist and distant mountains',
        'confirm_content':True,'duration_sec':4,'request_id':str(uuid4())})
    assert p.status_code==201,p.text
    pid=p.json()['id'];write_json(root/'project.json',{'id':pid})
    parameters={'prompt':'Synthetic morning lake','duration_sec':4,'resolution':'768p','mode':'text-to-video'}
    q=client.post(f'/api/projects/{pid}/generation-quote',json={'parameters':parameters})
    assert q.status_code==200,q.text
    if window=='queued':
        async def before_execute(*args):os._exit(73)
        service.GenerationTaskService._execute=before_execute
    if window=='receipt_persisted':
        original_record=service.GenerationTaskService._record_status
        async def after_receipt(self,*args):
            result=await original_record(self,*args)
            os._exit(73)
        service.GenerationTaskService._record_status=after_receipt
    client.post(f'/api/projects/{pid}/generation-tasks',json={'kind':'video','mode':'real','parameters':parameters,
        'quote_id':q.json()['quote_id'],'confirm_paid':True,'max_cost_rmb':2})
    raise AssertionError('Crash injection did not terminate the process')
else:
    pid=json.loads((root/'project.json').read_text())['id']
    tasks=client.get(f'/api/projects/{pid}/generation-tasks').json()['tasks']
    assert len(tasks)==1,tasks
    first=tasks[0];tid=first['id']
    record('after_startup',task_id=tid)
    responses=[]
    endpoint='refresh' if window=='receipt_persisted' else 'retry'
    result=client.post(f'/api/projects/{pid}/generation-tasks/{tid}/{endpoint}')
    responses.append({'status':result.status_code,'body':result.json()})
    if window=='accepted_no_receipt':
        result=client.post(f'/api/projects/{pid}/generation-tasks/{tid}/retry')
        responses.append({'status':result.status_code,'body':result.json()})
    elif result.status_code==200:
        result=client.post(f'/api/projects/{pid}/generation-tasks/{tid}/refresh')
        responses.append({'status':result.status_code,'body':result.json()})
    write_json(root/'result.json',{'startup':first,'responses':responses,
        'final':client.get(f'/api/projects/{pid}/generation-tasks/{tid}').json()})
'''


@pytest.mark.parametrize('window', ['queued', 'preflight', 'accepted_no_receipt', 'receipt_persisted'])
def test_real_process_exit_and_restart_preserve_one_order(tmp_path, window):
    # Inherit OS runtime essentials only, never user's provider/config environment.
    allowed = {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','APPDATA','LOCALAPPDATA'}
    env = {k:v for k,v in os.environ.items() if k.upper() in allowed}
    env.update(FRAMEFORGE_DATA=str(tmp_path), FRAMEFORGE_CONFIG_FILE=str(tmp_path/'absent.env'),
               FRAMEFORGE_MINIMAX_API_KEY='isolated-process-fixture', PYTHONIOENCODING='utf-8')
    root = Path(__file__).resolve().parents[2]
    script = tmp_path/'crash_driver.py'
    script.write_text(DRIVER, encoding='utf-8')
    env['PYTHONPATH'] = str(root)
    def run(stage):
        return subprocess.run([sys.executable,'-B',str(script),stage,window],cwd=root,env=env,
                              capture_output=True,text=True,encoding='utf-8',timeout=35)
    killed = run('crash')
    assert killed.returncode == 73, killed.stderr + killed.stdout
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        db.row_factory = sqlite3.Row
        before = dict(db.execute('SELECT * FROM generation_tasks').fetchone())
        assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 1
    assert before['status'] == {'queued':'queued','preflight':'running','accepted_no_receipt':'running','receipt_persisted':'submitted'}[window]
    assert bool(before['provider_job_id']) == (window=='receipt_persisted')
    recovered = run('recover')
    assert recovered.returncode == 0, recovered.stderr + recovered.stdout
    result = json.loads((tmp_path/'result.json').read_text())
    startup, final = result['startup'], result['final']
    calls = [json.loads(line) for line in (tmp_path/'calls.jsonl').read_text().splitlines()]
    restart_index = next(i for i,event in enumerate(calls) if event['event']=='after_startup')
    submissions = [call for call in calls if call['event']=='submit']
    assert len(submissions) == 1, f'Duplicate remote acceptance: {submissions}'
    assert submissions[0]['key'] == before['idempotency_key']
    remote = json.loads((tmp_path/'remote.json').read_text())
    assert len(remote) == 1
    assert startup['id'] == final['id'] == before['id']
    assert startup['idempotency_key'] == final['idempotency_key'] == before['idempotency_key']
    assert startup['lease_until'] is None
    assert not any(k.startswith('_') for k in final['parameters'])
    if window == 'accepted_no_receipt':
        assert startup['status'] == final['status'] == 'reconciliation_required'
        assert final['provider_job_id'] is None and final['can_retry'] is False
        assert [r['status'] for r in result['responses']] == [409,409]
        assert not any(e['event'] in {'submit','status'} for e in calls[restart_index+1:])
    else:
        assert result['responses'][0]['status'] == 200
        assert final['provider_job_id'] == remote[0]['id']
        assert all(e['job_id']==remote[0]['id'] for e in calls if e['event']=='status')
        if window == 'receipt_persisted':
            assert startup['status']=='submitted'
            assert not any(e['event']=='submit' for e in calls[restart_index+1:])
        else:
            assert startup['status']=='retryable_failed'
            assert not any(e['event']=='submit' for e in calls[:restart_index])
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0] == 1
        assert db.execute('SELECT status FROM usage_ledger').fetchone()[0] == final['status']
