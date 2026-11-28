import asyncio
from pathlib import Path
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from backend.app.p2.graph import build_graph
from backend.app.p2.providers import MockProvider


def test_process_death_after_provider_receipt_recovers_without_a_second_call(tmp_path):
    import os
    import subprocess
    import sys
    import sqlite3
    import json
    # New interpreter, independent SQLite files, no real keys or user data.
    env={k:v for k,v in os.environ.items() if not k.startswith(('FRAMEFORGE_MINIMAX_', 'FRAMEFORGE_LLM_'))}
    env.update(FRAMEFORGE_DATA=str(tmp_path),FRAMEFORGE_CONFIG_FILE=str(tmp_path/'absent.env'))
    setup="""
import os,json
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p2.service import WorkflowService
from backend.app.p2.providers import MockProvider
root=Path(os.environ['FRAMEFORGE_DATA'])
original=MockProvider.generate_script
async def counted(self,brief):
    with (root/'calls.txt').open('a') as f:f.write('call\\n')
    return await original(self,brief)
MockProvider.generate_script=counted
client=TestClient(app)
"""
    first=setup+"""
pid=client.post('/api/projects',json={'title':'Process kill fixture','concept':'Synthetic scene'}).json()['id']
(root/'project.txt').write_text(pid)
WorkflowService._materialize=lambda *args:os._exit(73)
client.post(f'/api/projects/{pid}/runs',json={'mode':'mock'})
"""
    p=subprocess.run([sys.executable,'-c',first],env=env,capture_output=True,text=True,timeout=30)
    assert p.returncode==73,p.stderr
    pid=(tmp_path/'project.txt').read_text()
    with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
        rid,status=db.execute('SELECT id,status FROM workflow_runs WHERE project_id=?',(pid,)).fetchone()
        assert status=='running'
        # Advance the abandoned lease, without a 5 minute test sleep.
        db.execute("UPDATE workflow_runs SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?",(rid,))
    second=setup+f"""
response=client.post('/api/projects/{pid}/runs/{rid}/resume',json={{}})
assert response.status_code==200,response.text
assert response.json()['status']=='waiting_approval',response.text
(root/'result.json').write_text(json.dumps(response.json()))
"""
    p=subprocess.run([sys.executable,'-c',second],env=env,capture_output=True,text=True,timeout=30)
    assert p.returncode==0,p.stderr
    assert (tmp_path/'calls.txt').read_text().splitlines()==['call']
    assert (tmp_path/'langgraph.sqlite3').is_file()
    assert json.loads((tmp_path/'result.json').read_text())['id']==rid

def test_native_checkpoint_survives_graph_and_connection_recreation(tmp_path):
    async def run():
        path=str(tmp_path/'checkpoints.sqlite3')
        state={'project_id':'p','run_id':'r','project_revision':1,'brief':{'title':'fixture','concept':'test','visual_style':'ink'},'current_node':'script','completed_nodes':[],'errors':[]}
        config={'configurable':{'thread_id':'durable-run'}}
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            graph=build_graph(MockProvider(),lambda *args:None,checkpointer=saver)
            result=await graph.ainvoke(state,config)
            assert result['pending_approval']['target_type']=='script'
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            graph=build_graph(MockProvider(),lambda *args:None,checkpointer=saver)
            saved=await graph.aget_state(config)
            assert saved.values['script_result']==result['script_result']
    asyncio.run(run())


def test_rejecting_design_again_does_not_restore_a_rejected_checkpoint_version():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    c = TestClient(app)
    pid = c.post('/api/projects', json={'title':'Checkpoint rejection','concept':'A synthetic fixture'}).json()['id']
    run = c.post(f'/api/projects/{pid}/runs',json={'mode':'mock'}).json()
    def decide(run, decision):
        response=c.post(f'/api/projects/{pid}/approvals',json={'run_id':run['id'],**run['state']['pending_approval'],'decision':decision})
        assert response.status_code==200,response.text
        response=c.post(f'/api/projects/{pid}/runs/{run["id"]}/resume',json={})
        assert response.status_code==200,response.text
        return response.json()
    run=decide(run,'approved')
    versions=[]
    for _ in range(3):
        assert run['state']['pending_approval']['target_type']=='design'
        versions.append(run['state']['pending_approval']['target_version_id'])
        run=decide(run,'rejected')
    assert len(set(versions))==3,versions


def test_recovery_after_materialization_failure_reuses_saved_provider_receipt(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.p2.service import WorkflowService
    from backend.app.p2.repository import connect
    c=TestClient(app);calls=[]
    original_generate=MockProvider.generate_script
    async def counted(self,brief):
        calls.append(brief)
        return await original_generate(self,brief)
    monkeypatch.setattr(MockProvider,'generate_script',counted)
    original=WorkflowService._materialize
    def crash(*args):raise RuntimeError('Injected failure before materialization commit')
    monkeypatch.setattr(WorkflowService,'_materialize',crash)
    pid=c.post('/api/projects',json={'title':'Crash recovery','concept':'A synthetic fixture'}).json()['id']
    response=c.post(f'/api/projects/{pid}/runs',json={'mode':'mock'})
    assert response.status_code==502
    with connect() as db:
        row=db.execute('SELECT id,status FROM workflow_runs WHERE project_id=?',(pid,)).fetchone()
        assert row['status']=='failed'
        run_id=row['id']
    monkeypatch.setattr(WorkflowService,'_materialize',original)
    response=c.post(f'/api/projects/{pid}/runs/{run_id}/resume',json={})
    assert response.status_code==200,response.text
    assert response.json()['status']=='waiting_approval'
    assert len(calls)==1


def test_late_executor_cannot_overwrite_the_new_lease_owner(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.p2.repository import connect
    c=TestClient(app)
    pid=c.post('/api/projects',json={'title':'Lease takeover','concept':'Synthetic fixture'}).json()['id']
    original=MockProvider.generate_script
    async def taken_over(self,brief):
        with connect() as db:
            db.execute("UPDATE workflow_runs SET execution_token='new-owner' WHERE project_id=?",(pid,))
        return await original(self,brief)
    monkeypatch.setattr(MockProvider,'generate_script',taken_over)
    response=c.post(f'/api/projects/{pid}/runs',json={'mode':'mock'})
    assert response.status_code==409,response.text
    with connect() as db:
        row=db.execute('SELECT execution_token,status FROM workflow_runs WHERE project_id=?',(pid,)).fetchone()
        assert row['execution_token']=='new-owner' and row['status']=='running'
    assert c.get(f'/api/projects/{pid}').json()['script']==''

def test_completed_operation_is_reused_and_unknown_external_operation_is_not_retried():
    from backend.app.p2.operations import RecordedProvider, init_schema
    from uuid import uuid4
    from fastapi import HTTPException
    class Counting:
        mode='llm'
        calls=0
        async def generate_script(self,brief):self.calls+=1;return {'content':'test'}
    class Lost:
        mode='llm'
        calls=0
        async def generate_script(self,brief):self.calls+=1;raise TimeoutError('lost response')
    async def run():
        init_schema();raw=Counting();pid=str(uuid4());one=RecordedProvider(raw,pid,0)
        assert await one.generate_script({'x':1})=={'content':'test'}
        assert await RecordedProvider(raw,pid,0).generate_script({'x':1})=={'content':'test'}
        assert raw.calls==1
        lost=Lost();pid=str(uuid4())
        with pytest.raises(TimeoutError):await RecordedProvider(lost,pid,0).generate_script({'x':1})
        with pytest.raises(HTTPException) as e:await RecordedProvider(lost,pid,0).generate_script({'x':1})
        assert e.value.status_code==409 and lost.calls==1
    asyncio.run(run())
