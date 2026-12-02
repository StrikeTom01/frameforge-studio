"""Offline contract regressions; all data lives in conftest's disposable directory."""
import json
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.app.main import app as main_app, MEDIA_DIR
from backend.app.p2.repository import connect, now


@pytest.fixture
def setup():
    from backend.app.production.api import router
    from backend.app.production.repository import init_schema
    init_schema()
    api = FastAPI(); api.include_router(router, prefix='/api')
    client = TestClient(api)
    p = TestClient(main_app).post('/api/quick-projects', json={'concept':'旅人走过晨光照亮的木桥', 'duration_sec':4, 'confirm_content':True,'request_id':str(uuid4())}).json()
    sid = p['shots'][0]['id']
    with connect() as db:
        vid = db.execute('SELECT id FROM shot_versions WHERE project_id=? AND shot_id=? ORDER BY version DESC LIMIT 1',(p['id'],sid)).fetchone()['id']
    return client, p, sid, vid


def task(p, sid, vid, status='completed', kind='video'):
    tid, aid = str(uuid4()), str(uuid4())
    url = '/media/'+aid+'.mp4'; (MEDIA_DIR / (aid+'.mp4')).write_bytes(b'offline-fixture-video')
    with connect() as db:
        db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?)',(aid,p['id'],'test.mp4','video/mp4',url,21,now()))
        db.execute('''INSERT INTO generation_tasks(id,project_id,shot_version_id,kind,mode,provider,idempotency_key,status,parameters_json,result_json,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(tid,p['id'],vid,kind,'real','fake',tid,status,json.dumps({'shot_id':sid,'project_revision':p['revision']}),json.dumps({'artifact_url':url}),now(),now()))
    return tid, aid


def adopt(c,p,sid,vid,tid,aid,previous=None):
    return c.post(f'/api/projects/{p["id"]}/shots/{sid}/adoptions',json={'task_id':tid,'asset_id':aid,'expected_revision':p['revision'],'expected_shot_version_id':vid,'expected_adoption_id':previous})


def test_adoption_append_cas_and_current_projection(setup):
    c,p,s,v=setup; t,a=task(p,s,v)
    first=adopt(c,p,s,v,t,a); assert first.status_code==200,first.text
    assert first.json()['valid']
    assert adopt(c,p,s,v,t,a).json()['id']==first.json()['id']
    t2,a2=task(p,s,v)
    assert adopt(c,p,s,v,t2,a2).status_code==409
    second=adopt(c,p,s,v,t2,a2,first.json()['id']); assert second.status_code==200,second.text
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM production_adoptions WHERE project_id=?',(p['id'],)).fetchone()[0]==2
    shot=c.get(f'/api/projects/{p["id"]}/production/adoptions').json()['shots'][0]
    assert shot['adoption']['task_id']==t2 and len(shot['candidates'])==2


@pytest.mark.parametrize('change', ['revision','approval','content','asset','version','binding'])
def test_upstream_changes_invalidate_without_erasing(setup,change):
    c,p,s,v=setup; t,a=task(p,s,v); assert adopt(c,p,s,v,t,a).status_code==200
    with connect() as db:
        if change=='revision': db.execute('UPDATE projects SET revision=revision+1 WHERE id=?',(p['id'],))
        if change=='approval': db.execute('DELETE FROM approvals WHERE project_id=?',(p['id'],))
        if change=='content': db.execute("UPDATE shots SET prompt='changed' WHERE id=?",(s,))
        if change=='asset': (MEDIA_DIR/(a+'.mp4')).write_bytes(b'changed bytes')
        if change=='version':
            row=dict(db.execute('SELECT * FROM shot_versions WHERE id=?',(v,)).fetchone()); row['id']=str(uuid4());row['version']+=1
            db.execute('INSERT INTO shot_versions VALUES(?,?,?,?,?,?,?,?)',tuple(row.values()))
        if change=='binding':
            manifest={'shot':{},'character_refs':[],'scene_ref':None,'style_ref':None,'references':[]}
            db.execute('INSERT INTO visual_bindings VALUES(?,?,?,?,?,?,?,?)',(str(uuid4()),p['id'],s,1,p['revision'],json.dumps(manifest),'changed',now()))
    result=c.get(f'/api/projects/{p["id"]}/production/adoptions').json()['shots'][0]['adoption']
    assert result and not result['valid'] and result['invalid_reasons']


@pytest.mark.parametrize('bad',['other-shot','other-project','pending','old-revision','old-version','wrong-asset'])
def test_reject_ineligible_candidate(setup,bad):
    c,p,s,v=setup; t,a=task(p,s,v)
    with connect() as db:
        if bad=='other-shot': db.execute('UPDATE generation_tasks SET parameters_json=? WHERE id=?',(json.dumps({'shot_id':'wrong','project_revision':p['revision']}),t))
        if bad=='other-project': t='not-in-project'
        if bad=='pending': db.execute("UPDATE generation_tasks SET status='running' WHERE id=?",(t,))
        if bad=='old-revision': db.execute('UPDATE generation_tasks SET parameters_json=? WHERE id=?',(json.dumps({'shot_id':s,'project_revision':0}),t))
        if bad=='old-version': db.execute("UPDATE generation_tasks SET shot_version_id=NULL WHERE id=?",(t,))
        if bad=='wrong-asset': a=str(uuid4())
    assert adopt(c,p,s,v,t,a).status_code in {404,409}


def test_multiple_shots_share_current_board_approval_but_never_candidates(setup):
    c,p,s,v=setup
    main=TestClient(main_app)
    added=main.post(f'/api/projects/{p["id"]}/shots',json={'title':'第二镜头','description':'桥下流水','prompt':'桥下流水','camera':'俯拍','duration_sec':5})
    assert added.status_code==201,added.text
    p=main.post(f'/api/projects/{p["id"]}/storyboard/approve').json()
    with connect() as db:
        versions={row['shot_id']:row['id'] for row in db.execute('SELECT * FROM shot_versions WHERE project_id=? AND project_revision=?',(p['id'],p['revision']))}
    sid2=next(shot['id'] for shot in p['shots'] if shot['id']!=s)
    t,a=task(p,sid2,versions[sid2])
    assert adopt(c,p,s,versions[s],t,a).status_code==409
    assert adopt(c,p,sid2,versions[sid2],t,a).status_code==200
    shots=c.get(f'/api/projects/{p["id"]}/production').json()['shots']
    assert next(shot for shot in shots if shot['shot_id']==s)['candidates']==[]
    assert next(shot for shot in shots if shot['shot_id']==sid2)['adoption']['valid']


def test_image_candidates_show_real_task_output_without_becoming_film(setup):
    c,p,s,v=setup; t,a=task(p,s,v,kind='image')
    with connect() as db:
        db.execute("UPDATE assets SET media_type='image/png' WHERE id=?",(a,))
        db.execute('UPDATE generation_tasks SET result_json=? WHERE id=?',(json.dumps({'outputs':[{'asset_id':a,'state':'available'}]}),t))
    candidate=c.get(f'/api/projects/{p["id"]}/production').json()['shots'][0]['candidates'][0]
    assert candidate['assets'][0]['id']==a and candidate['kind']=='image' and not candidate['eligible']
    assert adopt(c,p,s,v,t,a).status_code==409


def test_simultaneous_adoption_has_exactly_one_winner(setup):
    from concurrent.futures import ThreadPoolExecutor
    c,p,s,v=setup; pairs=[task(p,s,v),task(p,s,v)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda pair:adopt(c,p,s,v,*pair).status_code,pairs))
    assert sorted(results)==[200,409]
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM production_adoptions WHERE project_id=?',(p['id'],)).fetchone()[0]==1


def test_existing_foreign_project_task_is_not_adoptable(setup):
    c,p,s,v=setup
    other=TestClient(main_app).post('/api/quick-projects',json={'concept':'另一个独立项目的场景描述','duration_sec':4,'confirm_content':True,'request_id':str(uuid4())}).json()
    sid=other['shots'][0]['id']
    with connect() as db:
        vid=db.execute('SELECT id FROM shot_versions WHERE project_id=? AND shot_id=?',(other['id'],sid)).fetchone()['id']
    t,a=task(other,sid,vid)
    assert adopt(c,p,s,v,t,a).status_code==404


@pytest.mark.parametrize('headers',[
    {'origin':'https://untrusted.invalid'},
    {'host':'untrusted.invalid'},
    {'sec-fetch-site':'cross-site'},
])
def test_adoption_rejects_nonlocal_request_before_mutation(setup,headers):
    c,p,s,v=setup;t,a=task(p,s,v)
    response=c.post(f'/api/projects/{p["id"]}/shots/{s}/adoptions',headers=headers,json={
        'task_id':t,'asset_id':a,'expected_revision':p['revision'],
        'expected_shot_version_id':v,'expected_adoption_id':None})
    assert response.status_code==403,response.text
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM production_adoptions WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_adoption_rejects_remote_client(setup):
    _,p,s,v=setup;t,a=task(p,s,v)
    from backend.app.production.api import router
    api=FastAPI();api.include_router(router,prefix='/api')
    client=TestClient(api,client=('203.0.113.9',50000))
    assert adopt(client,p,s,v,t,a).status_code==403
