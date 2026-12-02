"""C13/C14 executable contracts. All application data and providers are offline fixtures."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import io
import json
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.main import app
from backend.app.p2.repository import connect

client = TestClient(app)


def project(ready=False):
    if ready:
        r=client.post('/api/quick-projects',json={'concept':'Offline lake and bridge film','duration_sec':4,
                                               'confirm_content':True,'request_id':str(uuid4())})
    else:
        r=client.post('/api/projects',json={'title':'DAG run fixture','concept':'Frozen original concept'})
    assert r.status_code==201,r.text
    return r.json()


def url(p): return f'/api/projects/{p["id"]}/canvases/custom'


def node(nid,kind='brief',**config):
    return {'id':nid,'type':kind,'type_version':1,'config':config,'position':{'x':0,'y':0}}


def edge(eid,src,dst,sp,tp,order=0):
    return {'id':eid,'source':src,'target':dst,'source_port':sp,'target_port':tp,'order':order}


def save(p,nodes,edges=(),rev=0):
    r=client.put(url(p)+'/definition',json={'expected_revision':rev,'schema_version':1,'nodes':nodes,'edges':list(edges)})
    assert r.status_code==200,r.text
    return r.json()


def compile_body(rev=1,targets=None,mode='real'):
    return {'definition_revision':rev,'mode':mode,**({'targets':targets} if targets is not None else {})}


def compile_graph(p,**kwargs):
    r=client.post(url(p)+'/compile',json=compile_body(**kwargs))
    assert r.status_code==200,r.text
    return r.json()


def start(p,**kwargs):
    c=compile_graph(p,**kwargs); assert c['valid'],c
    body={**compile_body(**kwargs),'command_id':str(uuid4()),'expected_input_digest':c['input_digest']}
    r=client.post(url(p)+'/runs',json=body)
    assert r.status_code==202,r.text
    return client.get(url(p)+'/runs/'+r.json()['id']).json(),body


def detail(p,run,nid):
    r=client.get(url(p)+f'/runs/{run["id"]}/nodes/{nid}')
    assert r.status_code==200,r.text
    return r.json()


def bind_empty(p):
    sid=p['shots'][0]['id']
    r=client.put(f'/api/projects/{p["id"]}/shots/{sid}/visual-bindings',json={
        'expected_revision':p['revision'],'expected_binding_version':0,'character_refs':[],'scene_ref':None,'style_ref':None})
    assert r.status_code==200,r.text
    r=client.post(f'/api/projects/{p["id"]}/storyboard/approve')
    assert r.status_code==200,r.text
    return client.get(f'/api/projects/{p["id"]}').json()


def video_graph(p):
    return [node('s','shot',shot_id=p['shots'][0]['id']),node('v','video'),node('out','output')],[
        edge('sv','s','v','shot','shot'),edge('vo','v','out','video','video')]


def test_compile_closure_ignores_unrelated_incomplete_draft_and_is_read_only():
    p=project(); save(p,[node('a'),node('draft','video')])
    before=client.get(f'/api/projects/{p["id"]}').json()
    c=compile_graph(p,targets=['a'])
    assert c['valid'] and c['target_closure']==['a'] and len(c['input_digest'])==64
    assert not compile_graph(p)['valid']
    assert not compile_graph(p,targets=[])['valid']
    assert client.get(url(p)+'/runs').json()['runs']==[]
    assert client.get(f'/api/projects/{p["id"]}').json()==before


def test_run_has_frozen_source_outputs_and_same_type_nodes_have_distinct_receipts():
    p=project();save(p,[node('a'),node('b')]); run,_=start(p)
    assert run['status']=='succeeded',run
    assert {n['node_id'] for n in run['nodes']}=={'a','b'}
    for nid in ('a','b'):
        d=detail(p,run,nid)
        assert d['outputs']['brief']['value']['concept']=='Frozen original concept'
        assert d['task_id'] is None and d['reused_from'] is None
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM dag_node_receipts WHERE run_id=?',(run['id'],)).fetchone()[0]==2
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_create_receipt_precedes_new_definition_and_input_checks():
    p=project();save(p,[node('a')]);run,body=start(p)
    save(p,[node('b')],rev=1)
    assert client.patch(f'/api/projects/{p["id"]}',json={'concept':'Changed after first response was lost'}).status_code==200
    r=client.post(url(p)+'/runs',json=body)
    assert r.status_code==200 and r.json()['id']==run['id'],r.text
    found=client.get(url(p)+'/requests/'+body['command_id'])
    assert found.status_code==200 and found.json()['id']==run['id']
    assert client.post(url(p)+'/runs',json={**body,'targets':['a']}).status_code==409
    assert len(client.get(url(p)+'/runs').json()['runs'])==1


def test_command_and_execution_history_are_project_scoped():
    p=project();foreign=project();save(p,[node('a')]);run,body=start(p)
    for suffix in [f'/runs/{run["id"]}',f'/runs/{run["id"]}/snapshot',f'/runs/{run["id"]}/nodes/a',f'/requests/{body["command_id"]}']:
        assert client.get(url(foreign)+suffix).status_code==404
    assert client.post(url(foreign)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())}).status_code==404


def test_parallel_same_command_creates_one_run_and_one_snapshot():
    p=project();save(p,[node('a')]);c=compile_graph(p)
    body={**compile_body(),'command_id':str(uuid4()),'expected_input_digest':c['input_digest']}
    def call(_):return client.post(url(p)+'/runs',json=body)
    with ThreadPoolExecutor(max_workers=2) as pool: responses=list(pool.map(call,range(2)))
    assert sorted(r.status_code for r in responses)==[200,202]
    assert len({r.json()['id'] for r in responses})==1
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM dag_snapshots WHERE project_id=?',(p['id'],)).fetchone()[0]==1


def test_compile_digest_detects_edit_but_layout_is_irrelevant():
    p=project();save(p,[node('a')]);c=compile_graph(p)
    client.patch(url(p)+'/layout',json={'expected_revision':0,'positions':{'a':{'x':50,'y':80}}})
    assert compile_graph(p)['input_digest']==c['input_digest']
    assert client.patch(f'/api/projects/{p["id"]}',json={'concept':'Changed while reviewing execution preview'}).status_code==200
    r=client.post(url(p)+'/runs',json={**compile_body(),'command_id':str(uuid4()),'expected_input_digest':c['input_digest']})
    assert r.status_code==409 and r.json()['detail']['code']=='INPUT_CHANGED'


def test_snapshot_and_run_outputs_do_not_follow_later_project_edits():
    p=project();save(p,[node('a')]);run,_=start(p)
    snapshot=client.get(url(p)+f'/runs/{run["id"]}/snapshot').json()
    assert client.patch(f'/api/projects/{p["id"]}',json={'concept':'Completely different concept'}).status_code==200
    save(p,[node('b')],rev=1)
    assert client.get(url(p)+f'/runs/{run["id"]}/snapshot').json()==snapshot
    assert detail(p,run,'a')['outputs']['brief']['value']['concept']=='Frozen original concept'
    with connect() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE dag_snapshots SET snapshot_json='{}' WHERE id=?",(run['snapshot_id'],))


@pytest.mark.parametrize('with_binding',[False,True])
def test_video_without_quote_waits_and_never_calls_p3(monkeypatch,with_binding):
    from backend.app.p3.service import GenerationTaskService
    async def forbidden(*args,**kwargs): pytest.fail('No quote must mean zero P3 create calls')
    monkeypatch.setattr(GenerationTaskService,'create',forbidden)
    p=project(True)
    if with_binding:p=bind_empty(p)
    nodes,edges=video_graph(p);save(p,nodes,edges)
    run,_=start(p,targets=['out'])
    assert run['status']=='waiting_review',run
    d=detail(p,run,'v'); assert d['reason_code']=='QUOTE_REQUIRED'
    assert d['review_action']=='quote' and d['quote_parameters']['shot_id']==p['shots'][0]['id']


def test_unapproved_project_cannot_bypass_gate_by_deleting_source_nodes(monkeypatch):
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges)
    assert client.patch(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}',json={'title':'User changed shot; approval is invalid'}).status_code==200
    run,_=start(p,targets=['v'])
    assert run['status']=='waiting_review'
    assert detail(p,run,'v')['reason_code'] in {'APPROVAL_REQUIRED','BINDING_ADOPTION_REQUIRED'}
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_shot_candidate_can_be_adopted_once_then_new_run_reuses_binding():
    p=project(True);visual=visual_version(p,'scene');nodes,edges=video_graph(p)
    nodes.append(node('scene','scene',version_id=visual['id']))
    edges.append(edge('scenes','scene','s','scene','scene'));save(p,nodes,edges)
    run,_=start(p,targets=['s']);candidate=detail(p,run,'s')['outputs']['shot']['value']
    assert candidate['requires_adoption']
    r=client.put(f'/api/projects/{p["id"]}/shots/{candidate["shot_id"]}/visual-bindings',json={
        **candidate['adoption_request'],'request_id':str(uuid4())})
    assert r.status_code==200,r.text
    assert client.post(f'/api/projects/{p["id"]}/storyboard/approve').status_code==200
    newer,_=start(p,targets=['s'])
    adopted=detail(p,newer,'s')['outputs']['shot']['value']
    assert not adopted['requires_adoption'] and adopted['binding_id']==r.json()['id']


def visual_version(p,kind='scene',approve=True,size=64):
    e=client.post(f'/api/projects/{p["id"]}/visual-assets/entities',json={'kind':kind,'name':'Shared display name'}).json()
    slots={}
    for view in (['front','side_left','back'] if kind=='character' else ['main'] if kind=='scene' else ['reference']):
        stream=io.BytesIO();Image.new('RGB',(size,size),{'front':'red','side_left':'green','back':'blue'}.get(view,'yellow')).save(stream,'PNG')
        r=client.post(f'/api/projects/{p["id"]}/assets',files={'file':('fixture.png',stream.getvalue(),'image/png')})
        assert r.status_code==201,r.text
        with connect() as db:slots[view]=db.execute('SELECT id FROM assets WHERE project_id=? ORDER BY rowid DESC LIMIT 1',(p['id'],)).fetchone()[0]
    r=client.post(f'/api/projects/{p["id"]}/visual-assets/entities/{e["id"]}/versions',json={'expected_version':0,'slots':slots,'description':'fixture'})
    assert r.status_code==201,r.text
    v=r.json()
    if approve:
        r=client.post(f'/api/projects/{p["id"]}/visual-assets/versions/{v["id"]}/approve',json={'expected_digest':v['digest'],'confirm':True,'request_id':str(uuid4())})
        assert r.status_code==200,r.text
    return v


def test_legacy_approved_text_shot_does_not_require_empty_binding_adoption():
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p)
    shot=detail(p,run,'s')['outputs']['shot']['value']
    assert not shot['requires_adoption'] and shot['binding_id'] is None
    video=detail(p,run,'v')
    assert video['reason_code']=='QUOTE_REQUIRED'
    assert not video['quote_parameters'].get('binding_digest')
    with connect() as db:assert db.execute('SELECT COUNT(*) FROM visual_bindings WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_removing_existing_nonempty_binding_requires_explicit_adoption_to_clear():
    p=project(True);v=visual_version(p);nodes,edges=video_graph(p)
    nodes.append(node('scene','scene',version_id=v['id']));edges.append(edge('scenes','scene','s','scene','scene'))
    save(p,nodes,edges);run,_=start(p,targets=['s']);candidate=detail(p,run,'s')['outputs']['shot']['value']
    assert client.put(f'/api/projects/{p["id"]}/shots/{candidate["shot_id"]}/visual-bindings',json=candidate['adoption_request']).status_code==200
    client.post(f'/api/projects/{p["id"]}/storyboard/approve')
    nodes,edges=video_graph(p);save(p,nodes,edges,rev=1);newer,_=start(p,rev=2)
    assert detail(p,newer,'s')['outputs']['shot']['value']['requires_adoption']
    assert detail(p,newer,'v')['reason_code']=='BINDING_ADOPTION_REQUIRED'


def test_rerun_reuses_unchanged_upstream_but_not_forced_node():
    p=project(True);save(p,[node('a'),node('b','script')],[edge('ab','a','b','brief','brief')])
    run,_=start(p,targets=['b']);c=compile_graph(p,targets=['b'])
    body={**compile_body(targets=['b']),'command_id':str(uuid4()),'expected_input_digest':c['input_digest'],'rerun_nodes':['b']}
    r=client.post(url(p)+f'/runs/{run["id"]}/rerun',json=body)
    assert r.status_code==202,r.text
    newer=client.get(url(p)+'/runs/'+r.json()['id']).json()
    assert newer['id']!=run['id'] and newer['status']=='succeeded'
    assert detail(p,newer,'a')['reused_from']=={'run_id':run['id'],'node_id':'a'}
    assert detail(p,newer,'b')['reused_from'] is None
    assert client.get(url(p)+f'/requests/{body["command_id"]}').json()['id']==newer['id']
    assert client.get(url(p)+f'/runs/{run["id"]}/compare/{newer["id"]}').status_code==200


def test_changed_edge_changes_routed_inputs_and_target_closure():
    p=project(True);nodes=[node('a'),node('b'),node('script','script')]
    save(p,nodes,[edge('as','a','script','brief','brief')]);first,_=start(p,targets=['script'])
    save(p,nodes,[edge('bs','b','script','brief','brief')],rev=1);second,_=start(p,rev=2,targets=['script'])
    assert first['target_closure']==['a','script'] and second['target_closure']==['b','script']
    assert detail(p,first,'script')['input_digest']!=detail(p,second,'script')['input_digest']


def test_pause_and_resume_waiting_run_are_idempotent_and_never_submit_without_quote():
    p=bind_empty(project(True));nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p)
    body={'command_id':str(uuid4())}
    for _ in range(2):
        r=client.post(url(p)+f'/runs/{run["id"]}/pause',json=body)
        assert r.status_code in (200,202),r.text
    assert client.get(url(p)+f'/runs/{run["id"]}').json()['status']=='paused'
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    assert r.status_code in (200,202),r.text
    assert client.get(url(p)+f'/runs/{run["id"]}').json()['status']=='waiting_review'


@pytest.mark.parametrize('value',['omitted',None,2])
def test_video_authorization_cost_limit_is_optional(value):
    from backend.app.workflows.execution_domain import ResumeRequest
    authorization={'quote_id':'fixture-quote','confirm_paid':True}
    if value!='omitted': authorization['max_cost_rmb']=value
    parsed=ResumeRequest.model_validate({'command_id':str(uuid4()),'video_authorizations':{'v':authorization}})
    assert parsed.video_authorizations['v'].max_cost_rmb==(2 if value==2 else None)


def test_registry_visual_choices_have_defaults_and_invalid_purpose_is_rejected():
    p=project();r=client.get(url(p).rsplit('/',1)[0]+'/registry').json()
    for kind,default in [('character','front'),('scene','main'),('style','reference')]:
        fields={f['key']:f for f in next(t for t in r['types'] if t['type']==kind)['config_fields']}
        assert fields['view']['type']=='choice' and fields['view']['default']==default
        assert fields['purpose']['default']=='reference'
    bad={'schema_version':1,'nodes':[node('c','character',purpose='execute')],'edges':[]}
    assert not client.post(url(p)+'/validate',json=bad).json()['structural_valid']


@pytest.mark.parametrize('intent_status,expected', [('prepared',202),('creating',409)])
def test_only_proven_unsubmitted_intent_can_replace_expired_quote(intent_status,expected):
    p=bind_empty(project(True));nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p)
    d=detail(p,run,'v')
    with connect() as db:
        db.execute('''INSERT INTO dag_video_intents(id,project_id,run_id,node_id,input_digest,quote_id,status,created_at)
                      VALUES(?,?,?,?,?,?,?,?)''',('intent-'+str(uuid4()),p['id'],run['id'],'v',d['input_digest'],'expired-quote',intent_status,'offline'))
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':'replacement-quote','confirm_paid':True}}})
    assert r.status_code==expected,r.text
    with connect() as db:
        intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=?',(run['id'],)).fetchone()
        assert intent['quote_id']==('replacement-quote' if expected==202 else 'expired-quote')
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_real_dry_run_video_is_delivered_and_output_consumes_same_artifact():
    from backend.app.p2.repository import DATA_DIR
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p,mode='dry_run')
    assert run['status']=='succeeded',run
    video=detail(p,run,'v');output=detail(p,run,'out')
    assert video['outputs']['video']==output['outputs']['video']
    value=output['outputs']['video']['value']
    assert value['available'] and value['mode']=='dry_run' and value['source']=='local_test_video'
    path=DATA_DIR/'media'/value['artifact_url'].removeprefix('/media/')
    assert b'ftyp' in path.read_bytes()[:32]
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==1
        task=db.execute('SELECT * FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()
        parameters=json.loads(task['parameters_json'])
        assert parameters['shot_id']==p['shots'][0]['id']
        assert parameters['_source_shot']=={'shot_id':p['shots'][0]['id'],
            'shot_version_id':task['shot_version_id'],'project_revision':p['revision']}


def test_same_named_visual_identities_order_views_and_actual_edge_removal():
    p=project(True);a=visual_version(p,'character');b=visual_version(p,'character');scene=visual_version(p)
    nodes=[node('a','character',version_id=a['id']),node('b','character',version_id=b['id'],view='side_left'),
           node('scene','scene',version_id=scene['id']),node('shot','shot',shot_id=p['shots'][0]['id'])]
    edges=[edge('as','a','shot','character','characters',1),edge('bs','b','shot','character','characters',0),
           edge('scene-shot','scene','shot','scene','scene')]
    save(p,nodes,edges);run,_=start(p,targets=['shot']);shot=detail(p,run,'shot')['outputs']['shot']['value']
    assert [r['version_id'] for r in shot['character_refs']]==[b['id'],a['id']]
    assert [r['view'] for r in shot['character_refs']]==['side_left','front']
    assert shot['character_refs'][0]['entity_id']!=shot['character_refs'][1]['entity_id']
    save(p,nodes,edges[1:],rev=1);newer,_=start(p,rev=2,targets=['shot'])
    assert 'a' not in newer['target_closure']
    changed=detail(p,newer,'shot')['outputs']['shot']['value']
    assert [r['version_id'] for r in changed['character_refs']]==[b['id']]
    assert changed['candidate_digest']!=shot['candidate_digest']


def test_selected_missing_view_cannot_silently_fallback():
    p=project(True);scene=visual_version(p)
    save(p,[node('scene','scene',version_id=scene['id'],view='alternate')])
    c=compile_graph(p)
    assert not c['valid'] and c['errors'][0]['code']=='MISSING_VIEW'


def test_binding_candidate_uses_original_cas_after_other_editor_changes():
    p=project(True);scene=visual_version(p);nodes,edges=video_graph(p)
    nodes.append(node('scene','scene',version_id=scene['id']));edges.append(edge('ss','scene','s','scene','scene'))
    save(p,nodes,edges);run,_=start(p,targets=['s']);candidate=detail(p,run,'s')['outputs']['shot']['value']
    sid=candidate['shot_id']
    assert client.patch(f'/api/projects/{p["id"]}/shots/{sid}',json={'title':'Changed while candidate was open'}).status_code==200
    assert client.put(f'/api/projects/{p["id"]}/shots/{sid}/visual-bindings',json=candidate['adoption_request']).status_code==409


def test_native_and_join_waits_for_all_typed_predecessors():
    p=project(True);scene=visual_version(p);char=visual_version(p,'character')
    nodes=[node('a'),node('script','script'),node('board','storyboard'),node('scene','scene',version_id=scene['id']),
           node('char','character',version_id=char['id']),node('shot','shot',shot_id=p['shots'][0]['id'])]
    edges=[edge('ab','a','script','brief','brief'),edge('bc','script','board','script','script'),
           edge('cs','board','shot','storyboard','storyboard'),edge('ss','scene','shot','scene','scene'),edge('chs','char','shot','character','characters')]
    save(p,nodes,edges);run,_=start(p,targets=['shot']);d=detail(p,run,'shot')
    assert run['status']=='succeeded',run
    assert set(d['inputs'])=={'storyboard','scene','characters'}
    with connect() as db:assert db.execute('SELECT COUNT(*) FROM dag_node_receipts WHERE run_id=? AND node_id=?',(run['id'],'shot')).fetchone()[0]==1


def fake_video_gateway(monkeypatch):
    from backend.app.p3 import api as p3api, service as p3service
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY','offline-dag-fixture')
    class Fake:
        name='minimax-h3'
        calls=[]
        async def estimate(self,parameters):return {'estimated_rmb':1,'maximum_rmb':2,'currency':'CNY'}
        async def submit(self,kind,parameters,key,attempt):
            self.calls.append({'key':key,'parameters':deepcopy(parameters)})
            return {'status':'submitted','provider_job_id':'fake-job-'+str(len(self.calls)),'result':{}}
        async def status(self,job_id):return {'status':'running','provider_job_id':job_id}
    fake=Fake()
    monkeypatch.setattr(p3api,'MiniMaxVideoProvider',lambda:fake)
    monkeypatch.setattr(p3service,'provider_for',lambda *args,**kwargs:fake)
    return fake


def quote_node(p,run,nid):
    d=detail(p,run,nid)
    r=client.post(f'/api/projects/{p["id"]}/generation-quote',json={'parameters':d['quote_parameters']})
    assert r.status_code==200,r.text
    return r.json()


def test_same_resume_command_and_existing_task_are_not_resubmitted(monkeypatch):
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    body={'command_id':str(uuid4()),'video_authorizations':{'v':{'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}}
    first=client.post(url(p)+f'/runs/{run["id"]}/resume',json=body);assert first.status_code==202,first.text
    assert client.post(url(p)+f'/runs/{run["id"]}/resume',json=body).status_code==200
    d=detail(p,run,'v');assert d['status']=='waiting_task' and d['task_id'] and len(fake.calls)==1
    source=detail(p,run,'s')['outputs']['shot']['value']
    assert fake.calls[0]['parameters']['_source_shot']=={
        'shot_id':source['shot_id'],'shot_version_id':source['shot_version_id'],'project_revision':p['revision']}
    # Lose both quote cache and current project approval; attached order is still tracked, never recreated.
    from backend.app.p3.connection import quotes
    quotes.clear()
    client.patch(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}',json={'title':'changed after submit'})
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    assert r.status_code==202 and detail(p,run,'v')['task_id']==d['task_id'] and len(fake.calls)==1


@pytest.mark.parametrize('with_binding',[False,True])
def test_legacy_accepted_order_keeps_original_receipt_after_source_upgrade(monkeypatch,with_binding):
    fake=fake_video_gateway(monkeypatch)
    p=project(True)
    if with_binding:p=bind_empty(p)
    nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}})
    assert r.status_code==202,r.text
    tid=detail(p,run,'v')['task_id'];assert tid
    # Model a pre-source-freezing persisted receipt, preserving all original
    # mode/version/project/normalized-input/binding evidence.
    with connect() as db:
        intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=?',(run['id'],)).fetchone()
        request=json.loads(intent['request_json']);request.pop('source_shot')
        if not with_binding:request['parameters'].pop('shot_id')
        db.execute('UPDATE dag_video_intents SET request_json=? WHERE id=?',(json.dumps(request),intent['id']))
        values=json.loads(db.execute('SELECT parameters_json FROM generation_tasks WHERE id=?',(tid,)).fetchone()[0])
        values.pop('_source_shot');values.pop('shot_id')
        db.execute('UPDATE generation_tasks SET parameters_json=? WHERE id=?',(json.dumps(values),tid))
    from backend.app.p3.connection import quotes
    quotes.clear()
    assert client.patch(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}',json={'title':'edited after accepted legacy order'}).status_code==200
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    d=detail(p,run,'v')
    assert r.status_code==202 and d['status']=='waiting_task' and d['task_id']==tid
    assert len(fake.calls)==1


def test_null_cost_limit_forwarded_without_invented_cap(monkeypatch):
    # The adapter must preserve the user's omitted cap even if downstream P3 refuses it.
    from backend.app.p3.service import GenerationTaskService
    from fastapi import HTTPException
    fake_video_gateway(monkeypatch);captured=[]
    async def reject(self,pid,body):
        captured.append(body.max_cost_rmb)
        raise HTTPException(409,'Fixture rejection; no order')
    monkeypatch.setattr(GenerationTaskService,'create',reject)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':q['quote_id'],'confirm_paid':True}}})
    assert r.status_code==202 and captured==[None]


def test_prepared_requote_submits_exactly_once_and_attaches_new_task(monkeypatch):
    from backend.app.p3.service import GenerationTaskService
    from fastapi import HTTPException
    fake=fake_video_gateway(monkeypatch);original=GenerationTaskService.create;reject=[True]
    async def once(self,pid,body):
        if reject.pop() if reject else False: raise HTTPException(409,'Expired before create')
        return await original(self,pid,body)
    monkeypatch.setattr(GenerationTaskService,'create',once)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p)
    for _ in range(2):
        q=quote_node(p,run,'v')
        r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
            'v':{'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}})
        assert r.status_code==202,r.text
    d=detail(p,run,'v');assert d['status']=='waiting_task' and len(fake.calls)==1
    with connect() as db:
        intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=?',(run['id'],)).fetchone()
        assert intent['task_id']==d['task_id'] and intent['quote_id']==q['quote_id']


def test_paid_resume_rejects_nonlocal_caller(monkeypatch):
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p)
    foreign_client=TestClient(app,client=('198.51.100.1',4567))
    r=foreign_client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':'untrusted','confirm_paid':True}}})
    assert r.status_code==403


@pytest.mark.parametrize('change',['prompt','duration_sec','project_revision','shot_version_id','mode','binding','shot_id','source_shot','missing_source'])
def test_task_recovery_rejects_same_project_order_with_wrong_frozen_input(monkeypatch,change):
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}})
    assert r.status_code==202,r.text
    tid=detail(p,run,'v')['task_id'];assert tid
    with connect() as db:
        if change in {'shot_version_id','mode'}:
            db.execute(f'UPDATE generation_tasks SET {change}=? WHERE id=?',('other-shot-version' if change=='shot_version_id' else 'dry_run',tid))
        else:
            values=json.loads(db.execute('SELECT parameters_json FROM generation_tasks WHERE id=?',(tid,)).fetchone()[0])
            if change=='binding':values['_visual_binding']={'shot_id':'another-shot'}
            elif change=='shot_id':values['shot_id']='another-shot'
            elif change=='source_shot':values['_source_shot']={**values['_source_shot'],'shot_version_id':'another-version'}
            elif change=='missing_source':values.pop('_source_shot')
            else:values[change]={'prompt':'Different shot prompt','duration_sec':15,'project_revision':999}[change]
            db.execute('UPDATE generation_tasks SET parameters_json=? WHERE id=?',(json.dumps(values),tid))
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    assert r.status_code==202,r.text
    d=detail(p,run,'v')
    assert d['status']=='failed' and d['reason_code']=='ORDER_INPUT_MISMATCH' and not d['outputs']
    assert len(fake.calls)==1


def test_one_quote_cannot_alias_two_distinct_video_node_intents(monkeypatch):
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);nodes.append(node('v2','video'));edges.append(edge('sv2','s','v2','shot','shot'))
    save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    authorization={'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{'v':authorization,'v2':authorization}})
    assert r.status_code==409 and not fake.calls


@pytest.mark.parametrize('limit',['omitted',None])
def test_cost_confirmation_without_user_cap_reaches_p3_end_to_end(monkeypatch,limit):
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    authorization={'quote_id':q['quote_id'],'confirm_paid':True}
    if limit is None:authorization['max_cost_rmb']=None
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{'v':authorization}})
    assert r.status_code==202,r.text
    d=detail(p,run,'v')
    assert d['status']=='waiting_task' and d['task_id'] and len(fake.calls)==1,d


@pytest.mark.parametrize('case',['unconfirmed','expired','small_limit','missing_quote','wrong_parameters','wrong_project'])
def test_existing_p3_quote_gates_remain_required_without_extra_cap(monkeypatch,case):
    from backend.app.p3.connection import quotes
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    body={'kind':'video','mode':'real','parameters':detail(p,run,'v')['quote_parameters'],
          'quote_id':q['quote_id'],'confirm_paid':True}
    if case=='unconfirmed':body['confirm_paid']=False
    elif case=='expired':quotes[q['quote_id']]['expires_at']=0
    elif case=='small_limit':body['max_cost_rmb']=0.1
    elif case=='missing_quote':body.pop('quote_id')
    elif case=='wrong_parameters':body['parameters']={**body['parameters'],'prompt':'Changed quote parameters'}
    else:
        p=project(True)
        # Reach the quote's project gate with a valid source in the target
        # project; a foreign shot is independently rejected earlier with 404.
        body['parameters']['shot_id']=p['shots'][0]['id']
    r=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=body)
    assert r.status_code==409,r.text
    assert not fake.calls


def test_pause_between_nodes_stops_next_node_and_resumes_frozen_script(monkeypatch):
    from backend.app.workflows import runner
    original=runner.execute_node;paused=[]
    async def stop(pid,rid,token,snapshot,nid,completed):
        data=await original(pid,rid,token,snapshot,nid,completed)
        if nid=='a' and not paused:
            paused.append(True)
            r=client.post(f'/api/projects/{pid}/canvases/custom/runs/{rid}/pause',json={'command_id':str(uuid4())})
            assert r.status_code==202,r.text
        return data
    monkeypatch.setattr(runner,'execute_node',stop)
    p=project(True);save(p,[node('a'),node('b','script')],[edge('ab','a','b','brief','brief')]);run,_=start(p)
    assert run['status']=='paused' and detail(p,run,'b')['status']=='paused'
    assert client.put(f'/api/projects/{p["id"]}/script',json={'script':'New user script after pause'}).status_code==200
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())});assert r.status_code==202,r.text
    assert detail(p,run,'b')['outputs']['script']['value']['content']==p['script']


def test_live_app_worker_recovers_queued_run_without_get_side_effects():
    import time
    from backend.app.workflows.execution_domain import StartRequest
    from backend.app.workflows.execution_repository import create_run
    p=project();save(p,[node('a')]);c=compile_graph(p)
    run,_=create_run(p['id'],StartRequest.model_validate({**compile_body(),'command_id':str(uuid4()),'expected_input_digest':c['input_digest']}))
    for _ in range(2):assert client.get(url(p)+f'/runs/{run["id"]}').json()['status']=='queued'
    with TestClient(app) as live:
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            r=live.get(url(p)+f'/runs/{run["id"]}').json()
            if r['status']=='succeeded':break
            time.sleep(.05)
        assert r['status']=='succeeded',r


def test_concurrent_resume_commands_create_only_one_external_intent(monkeypatch):
    fake=fake_video_gateway(monkeypatch)
    p=project(True);nodes,edges=video_graph(p);save(p,nodes,edges);run,_=start(p);q=quote_node(p,run,'v')
    def resume(_):
        return client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
            'v':{'quote_id':q['quote_id'],'confirm_paid':True,'max_cost_rmb':2}}})
    with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(resume,range(2)))
    assert all(r.status_code in (202,409) for r in responses)
    assert len(fake.calls)==1
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==1


def test_run_updated_at_changes_for_same_second_status_transition(monkeypatch):
    from datetime import datetime, timezone
    from backend.app.p2 import repository as p2repo
    class FixedClock:
        @staticmethod
        def now(*args):return datetime(2026,11,21,12,0,0,tzinfo=timezone.utc)
    monkeypatch.setattr(p2repo,'datetime',FixedClock)
    p=project();save(p,[node('a')]);c=compile_graph(p)
    created=client.post(url(p)+'/runs',json={**compile_body(),'command_id':str(uuid4()),'expected_input_digest':c['input_digest']})
    assert created.status_code==202,created.text
    final=client.get(url(p)+'/runs/'+created.json()['id']).json()
    assert created.json()['status']=='queued' and final['status']=='succeeded'
    assert created.json()['updated_at']!=final['updated_at']


@pytest.mark.parametrize('case',['tail-first','head-first','reference-order'])
def test_accepted_video_recovers_with_exact_transport_reference_order(monkeypatch,case):
    from backend.app.p3.connection import quotes
    fake=fake_video_gateway(monkeypatch)
    p=project(True);visual=visual_version(p,'character',size=256);nodes,edges=video_graph(p)
    first_last=case!='reference-order'
    nodes.extend([
        node('tail','character',version_id=visual['id'],view='back',purpose='last_frame' if first_last else 'reference'),
        node('head','character',version_id=visual['id'],view='front',purpose='first_frame' if first_last else 'reference'),
    ])
    tail_first=case!='head-first'
    edges.extend([edge('tail-shot','tail','s','character','characters',0 if tail_first else 1),
                  edge('head-shot','head','s','character','characters',1 if tail_first else 0)])
    save(p,nodes,edges);preview,_=start(p,targets=['s'])
    candidate=detail(p,preview,'s')['outputs']['shot']['value']
    original_views=['back','front'] if tail_first else ['front','back']
    assert [ref['view'] for ref in candidate['references']]==original_views
    r=client.put(f'/api/projects/{p["id"]}/shots/{candidate["shot_id"]}/visual-bindings',json=candidate['adoption_request'])
    assert r.status_code==200,r.text
    assert client.post(f'/api/projects/{p["id"]}/storyboard/approve').status_code==200
    run,_=start(p);q=quote_node(p,run,'v')
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4()),'video_authorizations':{
        'v':{'quote_id':q['quote_id'],'confirm_paid':True}}})
    assert r.status_code==202,r.text
    accepted=detail(p,run,'v')
    assert accepted['status']=='waiting_task',accepted
    tid=accepted['task_id'];assert tid and len(fake.calls)==1
    transport_views=['front','back'] if first_last else original_views
    with connect() as db:
        intent=db.execute('SELECT * FROM dag_video_intents WHERE run_id=?',(run['id'],)).fetchone()
        frozen=json.loads(intent['request_json'])
        task=json.loads(db.execute('SELECT parameters_json FROM generation_tasks WHERE id=?',(tid,)).fetchone()[0])
        assert [ref['view'] for ref in frozen['binding']['references']]==transport_views
        assert [ref['view'] for ref in task['_visual_binding']['references']]==transport_views
        # Recover an accepted P3 order even if the runner's task attachment was lost.
        db.execute("UPDATE dag_video_intents SET task_id=NULL,status='creating' WHERE id=?",(intent['id'],))
    quotes.clear()
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    assert r.status_code==202,r.text
    recovered=detail(p,run,'v')
    assert recovered['status']=='waiting_task' and recovered['task_id']==tid and len(fake.calls)==1
    assert [ref['view'] for ref in detail(p,run,'s')['outputs']['shot']['value']['references']]==original_views
    # Matching remains order-sensitive: a genuinely changed task binding must fail.
    task['_visual_binding']['references'].reverse()
    with connect() as db:
        db.execute('UPDATE generation_tasks SET parameters_json=? WHERE id=?',(json.dumps(task),tid))
    r=client.post(url(p)+f'/runs/{run["id"]}/resume',json={'command_id':str(uuid4())})
    assert r.status_code==202,r.text
    rejected=detail(p,run,'v')
    assert rejected['status']=='failed' and rejected['reason_code']=='ORDER_INPUT_MISMATCH'
    assert len(fake.calls)==1 and not rejected['outputs']
