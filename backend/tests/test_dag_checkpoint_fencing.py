"""Two real executors: late native saver writes must stay in the old lease thread."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time


DRIVER=r'''
import asyncio,json,os,sys
from pathlib import Path
from uuid import uuid4
root=Path(os.environ['FRAMEFORGE_DATA']);stage=sys.argv[1]
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p2.repository import connect
from backend.app.workflows.checkpoints import LeaseSqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
client=TestClient(app)
if stage=='old':
    p=client.post('/api/quick-projects',json={'concept':'Frozen source for lease fencing','duration_sec':4,'confirm_content':True,'request_id':str(uuid4())}).json()
    base=f'/api/projects/{p["id"]}/canvases/custom'
    nodes=[{'id':i,'type':kind,'config':{},'type_version':1,'position':{'x':0,'y':0}} for i,kind in [('a','brief'),('b','script')]]
    edge={'id':'ab','source':'a','source_port':'brief','target':'b','target_port':'brief','order':0}
    assert client.put(base+'/definition',json={'expected_revision':0,'nodes':nodes,'edges':[edge]}).status_code==200
    original=AsyncSqliteSaver.aput;delayed=False
    async def late(self,config,checkpoint,metadata,new_versions):
        global delayed
        if not delayed and 'a' in checkpoint.get('channel_values',{}).get('outputs',{}):
            delayed=True
            (root/'old-waiting.json').write_text(json.dumps({'pid':p['id'],'rid':self.run_id,'old_thread':config['configurable']['thread_id'],'script':p['script']}),encoding='utf8')
            for _ in range(1500):
                if (root/'release-old').exists():break
                await asyncio.sleep(.02)
            else:raise AssertionError('New executor never released the old saver')
            # A real late write containing deliberately wrong checkpoint state.
            checkpoint={**checkpoint,'channel_values':{**checkpoint['channel_values'],'outputs':{'poison':{'status':'succeeded'}}}}
        return await original(self,config,checkpoint,metadata,new_versions)
    AsyncSqliteSaver.aput=late
    body={'definition_revision':1,'mode':'real'}
    c=client.post(base+'/compile',json=body).json()
    try:client.post(base+'/runs',json={**body,'command_id':str(uuid4()),'expected_input_digest':c['input_digest']})
    except Exception:pass # Lease loss is the expected terminal result of this old executor.
    assert delayed
    (root/'old-finished').write_text('done')
else:
    s=json.loads((root/'old-waiting.json').read_text());base=f'/api/projects/{s["pid"]}/canvases/custom';rid=s['rid']
    if stage=='new':
        r=client.post(base+f'/runs/{rid}/resume',json={'command_id':str(uuid4())});assert r.status_code==202,r.text
    run=client.get(base+f'/runs/{rid}').json();assert run['status']=='succeeded',run
    assert client.get(base+f'/runs/{rid}/nodes/b').json()['outputs']['script']['value']['content']==s['script']
    with connect() as db:r=db.execute('SELECT checkpoint_thread,checkpoint_id FROM dag_runs WHERE id=?',(rid,)).fetchone();thread,checkpoint_id=r
    assert thread!=s['old_thread']
    async def inspect():
        async with AsyncSqliteSaver.from_conn_string(str(root/'langgraph.sqlite3')) as saver:
            current=await saver.aget_tuple({'configurable':{'thread_id':thread,'checkpoint_id':checkpoint_id}})
            assert set(current.checkpoint['channel_values']['outputs'])=={'a','b'}
            if stage=='inspect':
                old=await saver.aget_tuple({'configurable':{'thread_id':s['old_thread']}})
                assert 'poison' in old.checkpoint['channel_values']['outputs']
    asyncio.run(inspect())
    (root/(stage+'-verified')).write_text(thread)
'''


def test_late_saver_from_old_process_cannot_pollute_new_lease_checkpoint(tmp_path):
    root=Path(__file__).resolve().parents[2]
    allowed={'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','APPDATA','LOCALAPPDATA'}
    env={k:v for k,v in os.environ.items() if k.upper() in allowed}
    env.update(FRAMEFORGE_DATA=str(tmp_path),FRAMEFORGE_CONFIG_FILE=str(tmp_path/'absent.env'),
               FRAMEFORGE_MINIMAX_API_KEY='',PYTHONPATH=str(root),PYTHONIOENCODING='utf8')
    script=tmp_path/'lease_driver.py';script.write_text(DRIVER,encoding='utf8')
    args=[sys.executable,'-B',str(script)]
    old=subprocess.Popen([*args,'old'],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                         text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        deadline=time.monotonic()+20
        while not (tmp_path/'old-waiting.json').exists() and old.poll() is None and time.monotonic()<deadline:time.sleep(.02)
        assert (tmp_path/'old-waiting.json').exists(),old.communicate(timeout=1)
        state=json.loads((tmp_path/'old-waiting.json').read_text())
        with sqlite3.connect(tmp_path/'studio.sqlite3') as db:
            db.execute("UPDATE dag_runs SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",(state['rid'],))
        new=subprocess.run([*args,'new'],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',timeout=25)
        assert new.returncode==0,new.stdout+new.stderr
        (tmp_path/'release-old').write_text('release')
        stdout,stderr=old.communicate(timeout=20);assert old.returncode==0,stdout+stderr
        final=subprocess.run([*args,'inspect'],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',timeout=20)
        assert final.returncode==0,final.stdout+final.stderr
        assert (tmp_path/'new-verified').read_text()==(tmp_path/'inspect-verified').read_text()
    finally:
        if old.poll() is None:old.kill();old.communicate(timeout=5)
