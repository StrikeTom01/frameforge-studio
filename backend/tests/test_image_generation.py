"""C11 isolated API/MockTransport contracts; conftest fences storage before import."""
import io
import json
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p2.repository import connect, DATA_DIR

client = TestClient(app)


def project():
    r = client.post('/api/projects', json={'title': 'image C11', 'concept': '清晨山间湖泊，薄雾与金色阳光'})
    assert r.status_code == 201, r.text
    return r.json()


def image_input(**changes):
    from backend.app.image_generation.domain import CAPABILITY_REVISION
    return dict(model_id='minimax-h3-image', capability_revision=CAPABILITY_REVISION,
                mode='text-to-image', prompt='A geometric robot in sunlight', resolution='1K',
                aspect_ratio='1:1', count=1, references=[], **changes)


@pytest.fixture
def gateway(monkeypatch):
    from backend.app.image_generation.provider import H3ImageProvider
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'offline-test-only')
    calls = []
    state = {'unknown': False, 'result': False, 'bad_image': False}
    buf = io.BytesIO(); Image.new('RGB', (256, 256), 'cyan').save(buf, 'PNG')

    def handler(request):
        body = json.loads(request.content) if request.content and request.headers.get('content-type', '').startswith('application/json') else None
        calls.append((request.method, request.url.path, body))
        if request.url.path == '/v1/pricing-estimate':
            if state.get('on_estimate'): state['on_estimate']()
            return httpx.Response(200, json={'effective_total_rmb': .1, 'max_effective_total_rmb': .12, 'required_freeze_rmb': .12, 'billing_mode': 'fixed_amount'})
        if request.url.path == '/v1/files':
            if state.get('upload_rejected'):
                return httpx.Response(201,json={'url':'https://unsafe.test/reference.png'})
            if state.get('upload_failure'):
                raise httpx.ReadTimeout('Reference upload timed out before invoke')
            count=sum(path=='/v1/files' for _,path,_ in calls)
            return httpx.Response(201, json={'id': f'file-{count}', 'url': f'https://cdn.token6688.com/reference-{count}.png'})
        if request.url.path == '/api/v1/model-runtime/invoke':
            if state['unknown']:
                raise httpx.ReadTimeout('accepted but receipt lost')
            return httpx.Response(200, json={'task_id': 'image-job-1', 'status': 'pending'})
        if request.url.path.startswith('/v1/tasks/'):
            return httpx.Response(200, json=state.get('status_body',({'status': 'completed', 'is_final': True, 'output_url': 'https://cdn.token6688.com/out.png'} if state['result'] else {'status': 'processing', 'is_final': False})))
        if request.url.path == '/out.png':
            return httpx.Response(200, content=b'not image' if state['bad_image'] else state.get('bytes',buf.getvalue()), headers={'content-type': 'image/png'})
        raise AssertionError(str(request.url))

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(H3ImageProvider, '_client', lambda self, **kwargs: httpx.AsyncClient(transport=transport, **kwargs))
    monkeypatch.setattr(H3ImageProvider, '_public_url', staticmethod(lambda url: None))
    return calls, state


@pytest.mark.parametrize('phase,changed', [('not_started',False),('not_started',True),('dispatching',False),('accepted',False),('legacy',False)])
def test_failed_image_pre_dispatch_manual_retry_preserves_original_order(gateway,monkeypatch,phase,changed):
    from backend.app.image_generation.provider import H3ImageProvider
    from backend.app.p3.providers import ProviderError
    calls,state=gateway;p=project();asset=upload(p)
    inp=image_input();inp.update(mode='multi-reference',references=[{'purpose':'composition','source':{'type':'asset','asset_id':asset}}])
    def validate(url):
        if 'unsafe.test' in url: raise ProviderError('Unsafe upload',code='UNSAFE_ARTIFACT_URL')
    monkeypatch.setattr(H3ImageProvider,'_public_url',staticmethod(validate))
    state['upload_rejected']=True
    q=quote(p,inp);response,body=submit(p,q);task=response.json()
    assert task['status']=='failed' and task['submission_phase']=='not_started' and not task['provider_job_id']
    assert not invokes(calls)
    with connect() as db:
        original=dict(db.execute('SELECT * FROM generation_tasks WHERE id=?',(task['id'],)).fetchone())
        db.execute('UPDATE generation_tasks SET submission_phase=? WHERE id=?',(phase,task['id']))
        if changed: db.execute('UPDATE projects SET revision=revision+1 WHERE id=?',(p['id'],))
    current=client.get(f'/api/projects/{p["id"]}/generation-tasks').json()
    # Shared list API exposes the same manual-retry policy as the action.
    rows=current['tasks'] if isinstance(current,dict) else current
    assert next(t for t in rows if t['id']==task['id'])['can_retry'] is (phase=='not_started' and not changed)
    state['upload_rejected']=False
    result=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/retry')
    if phase!='not_started': assert result.status_code==409 and not invokes(calls)
    elif changed:
        assert result.status_code==200 and result.json()['status']=='failed' and not invokes(calls)
        assert result.json()['errors'][-1]['code']=='APPROVAL_CHANGED'
    else:
        assert result.status_code==200 and result.json()['id']==task['id'] and result.json()['status']=='submitted'
        assert len(invokes(calls))==1
        assert client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/retry').status_code==409
        assert client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks',json=body).json()['id']==task['id']
        assert len(invokes(calls))==1
    with connect() as db:
        after=db.execute('SELECT * FROM generation_tasks WHERE id=?',(task['id'],)).fetchone()
        for key in ('parameters_json','idempotency_key','request_id'): assert after[key]==original[key]
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==1


def quote(p, payload=None):
    r = client.post(f'/api/projects/{p["id"]}/visual-assets/image-quotes', json={'expected_project_revision': p['revision'], 'input': payload or image_input()})
    assert r.status_code == 200, r.text
    return r.json()


def submit(p, q, request_id=None):
    body = dict(request_id=request_id or str(uuid4()), quote_id=q['quote_id'], expected_input_digest=q['input_digest'], confirm_paid=True, confirm_reference_transfer=True)
    return client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json=body), body


def invokes(calls):
    return [c for c in calls if c[1].endswith('/invoke')]


def test_image_catalog_available_without_fake_live_claim():
    assert 'frameforge-offline-qa-' in str(DATA_DIR)
    r = client.get('/api/providers/image-models')
    assert r.status_code == 200
    m = r.json()['models'][0]
    assert m['id'] == 'minimax-h3-image' and not m['enabled']
    assert m['provenance']['verification'] != 'live_verified'


def test_unapproved_project_can_generate_once_and_replay_expired_quote(gateway):
    calls, _ = gateway; p = project(); q = quote(p)
    assert not invokes(calls)
    r, body = submit(p, q); assert r.status_code == 201, r.text
    task = r.json(); assert task['kind'] == 'image' and task['status'] == 'submitted'
    assert task['submission_phase'] == 'accepted'
    with connect() as db:
        db.execute("UPDATE image_quotes SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (q['quote_id'],))
    repeat = client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json=body)
    assert repeat.status_code == 200 and repeat.json()['id'] == task['id']
    assert client.get(f'/api/projects/{p["id"]}/visual-assets/image-requests/{body["request_id"]}').json()['id'] == task['id']
    assert len(invokes(calls)) == 1
    wire = invokes(calls)[0][2]
    assert wire['model_id'] == 'minimax-h3-image' and wire['operation'] == 'generate' and wire['modality'] == 'image'
    assert wire['params']['count'] == 1 and wire['params']['resolution'] == '1K'


def test_unknown_submission_never_reinvokes(gateway):
    calls, state = gateway; state['unknown'] = True
    p = project(); r, body = submit(p, quote(p)); task = r.json()
    assert task['status'] == 'reconciliation_required' and task['can_retry'] is False
    assert client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/retry').status_code == 409
    client.post(f'/api/projects/{p["id"]}/generation-tasks/recover')
    assert client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json=body).json()['id'] == task['id']
    assert len(invokes(calls)) == 1


def test_download_then_adopt_cas_creates_unapproved_version(gateway):
    calls, state = gateway; p = project()
    e = client.post(f'/api/projects/{p["id"]}/visual-assets/entities', json={'kind':'character','name':'robot'}).json()
    target = dict(entity_id=e['id'],kind='character',slot='front',base_version_id=None,expected_entity_version=0)
    r, _ = submit(p, quote(p, image_input(target=target))); task = r.json()
    state['result'] = True
    r = client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/refresh')
    assert r.status_code == 200, r.text
    task = r.json(); assert task['status'] == 'completed', task
    output = task['result']['outputs'][0]
    assert output['state'] == 'available' and output['asset_id'] and output['width'] == 256
    body = dict(request_id=str(uuid4()),output_id=output['id'],target=target)
    url = f'/api/projects/{p["id"]}/visual-assets/image-tasks/{task["id"]}/adopt'
    adopted = client.post(url, json=body); assert adopted.status_code == 200, adopted.text
    v = adopted.json(); assert not v['approved'] and v['slots']['front'] == output['asset_id']
    assert client.post(url, json=body).json()['id'] == v['id']
    assert client.post(url, json={**body, 'request_id':str(uuid4())}).status_code == 409
    assert len(invokes(calls)) == 1


@pytest.mark.parametrize('change', [{'count':2}, {'mode':'image-edit'}, {'resolution':'4K'}, {'model_id':'minimax-h3'}])
def test_unsupported_options_never_contact_gateway(gateway, change):
    calls, _ = gateway; p = project(); payload = image_input(); payload.update(change)
    r = client.post(f'/api/projects/{p["id"]}/visual-assets/image-quotes', json={'expected_project_revision':p['revision'],'input':payload})
    assert r.status_code == 422 and not calls


def upload(p, color='red'):
    stream=io.BytesIO(); Image.new('RGB',(256,256),color).save(stream,'PNG')
    r=client.post(f'/api/projects/{p["id"]}/assets',files={'file':('ref.png',stream.getvalue(),'image/png')})
    assert r.status_code==201,r.text
    with connect() as db:
        return db.execute('SELECT id FROM assets WHERE project_id=? ORDER BY rowid DESC',(p['id'],)).fetchone()['id']


def test_missing_credentials_and_cross_site_cannot_create_images():
    p=project()
    r=client.post(f'/api/projects/{p["id"]}/visual-assets/image-quotes',json={'expected_project_revision':p['revision'],'input':image_input()})
    assert r.status_code==422
    assert client.get('/api/providers/image-models',headers={'origin':'https://evil.example'}).status_code==403
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?',(p['id'],)).fetchone()[0]==0


def test_reference_upload_after_confirmation_and_ordered_runtime_mapping(gateway):
    calls,_=gateway;p=project();a=upload(p);b=upload(p,'blue')
    inp=image_input();inp.update(mode='multi-reference',references=[{'purpose':'composition','source':{'type':'asset','asset_id':x}} for x in [b,a]])
    q=quote(p,inp)
    assert [r['asset_id'] for r in q['references']]==[b,a]
    assert not any(path=='/v1/files' for _,path,_ in calls)
    body=dict(request_id=str(uuid4()),quote_id=q['quote_id'],expected_input_digest=q['input_digest'],confirm_paid=True,confirm_reference_transfer=False)
    url=f'/api/projects/{p["id"]}/visual-assets/image-tasks'
    assert client.post(url,json=body).status_code==409
    assert not invokes(calls)
    body['confirm_reference_transfer']=True
    r=client.post(url,json=body);assert r.status_code==201,r.text
    assert r.json()['status']=='submitted',r.text
    assert sum(path=='/v1/files' for _,path,_ in calls)==2
    assert invokes(calls)[0][2]['params']['images']==['https://cdn.token6688.com/reference-1.png','https://cdn.token6688.com/reference-2.png']
    assert '_image_urls' not in r.text and 'offline-test-only' not in r.text


@pytest.mark.parametrize('case',['cross_project','cross_identity','duplicate','small'])
def test_reference_isolation_and_validation(gateway,case):
    calls,_=gateway;p=project();asset=upload(project() if case=='cross_project' else p)
    inp=image_input();inp.update(mode='multi-reference',references=[{'purpose':'identity' if case=='cross_identity' else 'composition','source':{'type':'asset','asset_id':asset}}])
    if case=='cross_identity':
        def entity(): return client.post(f'/api/projects/{p["id"]}/visual-assets/entities',json={'kind':'character','name':'same name'}).json()
        a,b=entity(),entity()
        assert client.post(f'/api/projects/{p["id"]}/visual-assets/entities/{a["id"]}/versions',json={'expected_version':0,'slots':{'front':asset}}).status_code==201
        inp['target']=dict(entity_id=b['id'],kind='character',slot='front',base_version_id=None,expected_entity_version=0)
    elif case=='duplicate': inp['references']*=2
    elif case=='small':
        stream=io.BytesIO();Image.new('RGB',(32,32)).save(stream,'PNG')
        client.post(f'/api/projects/{p["id"]}/assets',files={'file':('small.png',stream.getvalue(),'image/png')})
        with connect() as db: inp['references'][0]['source']['asset_id']=db.execute('SELECT id FROM assets WHERE project_id=? ORDER BY rowid DESC',(p['id'],)).fetchone()[0]
    r=client.post(f'/api/projects/{p["id"]}/visual-assets/image-quotes',json={'expected_project_revision':p['revision'],'input':inp})
    assert r.status_code in {404,409,422},r.text
    assert not calls


def test_download_failure_retries_same_job_even_after_project_revision_changes(gateway):
    calls,state=gateway;p=project();r,_=submit(p,quote(p));task=r.json()
    state.update(result=True,bad_image=True)
    url=f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}'
    failed=client.post(url+'/refresh').json()
    assert failed['status']=='failed' and failed['can_retry']
    assert failed['result']['outputs'][0]['state']=='failed'
    with connect() as db:
        db.execute('UPDATE projects SET revision=revision+1 WHERE id=?',(p['id'],))
    state['bad_image']=False
    retry=client.post(url+'/retry');assert retry.status_code==200,retry.text
    assert retry.json()['status']=='completed'
    assert retry.json()['provider_job_id']==task['provider_job_id']
    again=client.post(url+'/refresh').json()
    assert again['result']['outputs'][0]['asset_id']==retry.json()['result']['outputs'][0]['asset_id']
    assert len(invokes(calls))==1


def test_quote_double_confirmation_distinct_uuid_and_request_conflict(gateway):
    calls,_=gateway;p=project();q=quote(p);r,body=submit(p,q)
    second,_=submit(p,q);assert second.status_code==200 and second.json()['id']==r.json()['id']
    changed=client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks',json={**body,'confirm_paid':False})
    assert changed.status_code==409 and len(invokes(calls))==1


def test_new_entity_version_after_quote_prevents_invocation(gateway):
    calls,_=gateway;p=project();e=client.post(f'/api/projects/{p["id"]}/visual-assets/entities',json={'kind':'character','name':'robot'}).json()
    target=dict(entity_id=e['id'],kind='character',slot='front',base_version_id=None,expected_entity_version=0)
    q=quote(p,image_input(target=target))
    assert client.post(f'/api/projects/{p["id"]}/visual-assets/entities/{e["id"]}/versions',json={'expected_version':0,'slots':{}}).status_code==201
    r,_=submit(p,q);assert r.status_code==409 and not invokes(calls)


def test_quote_and_submit_envelope_matches_saved_safe_fixture(gateway):
    from pathlib import Path
    fixture=json.loads((Path(__file__).resolve().parents[2]/'docs/canvas-plan-20261121/evidence/image-dry-run-fields.json').read_text(encoding='utf-8'))['request']
    calls,_=gateway;p=project();inp=image_input();inp['prompt']=fixture['params']['prompt']
    r,_=submit(p,quote(p,inp));assert r.json()['status']=='submitted'
    wire=invokes(calls)[0][2]
    assert {k:v for k,v in wire.items() if k!='client_request_id'}==fixture


def test_revision_change_during_preflight_blocks_before_dispatch(gateway):
    calls,state=gateway;p=project();q=quote(p)
    def mutate():
        with connect() as db: db.execute('UPDATE projects SET revision=revision+1 WHERE id=?',(p['id'],))
    state['on_estimate']=mutate
    r,_=submit(p,q);task=r.json()
    assert task['status']=='failed' and task['submission_phase']=='not_started'
    assert task['errors'][-1]['code']=='APPROVAL_CHANGED' and not invokes(calls)


@pytest.mark.parametrize('bad_url',['http://cdn.token6688.com/a','https://127.0.0.1/a','https://cdn.token6688.com.evil.com/a','https://user:secret@cdn.token6688.com/a','https://cdn.token6688.com:8443/a','file:///etc/passwd','https://cdn.token6688.com:invalid/a',None])
def test_image_download_rejects_untrusted_url_without_dns(bad_url):
    from backend.app.image_generation.provider import H3ImageProvider
    from backend.app.p3.providers import ProviderError
    with pytest.raises(ProviderError,match='HTTPS'):
        H3ImageProvider._public_url(bad_url)


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.1','169.254.169.254','::1'])
def test_image_cdn_dns_cannot_resolve_private(monkeypatch,address):
    import socket
    from backend.app.image_generation.provider import H3ImageProvider
    from backend.app.p3.providers import ProviderError
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,0,'',(address,443))])
    with pytest.raises(ProviderError,match='非公网'):
        H3ImageProvider._public_url('https://cdn.token6688.com/a')


@pytest.mark.parametrize('kind',['animated','too_small','too_large'])
def test_invalid_downloads_leave_no_asset(gateway,kind):
    calls,state=gateway;p=project();r,_=submit(p,quote(p));task=r.json()
    stream=io.BytesIO()
    if kind=='animated': Image.new('RGB',(32,32),'red').save(stream,'GIF',save_all=True,append_images=[Image.new('RGB',(32,32),'blue')])
    elif kind=='too_small': Image.new('RGB',(8,8)).save(stream,'PNG')
    else: stream.write(b'x'*(15*1024*1024+1))
    state.update(result=True,bytes=stream.getvalue())
    result=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/refresh').json()
    assert result['status']=='failed' and result['provider_job_id']==task['provider_job_id']
    assert result['result']['outputs'][0]['asset_id'] is None
    with connect() as db: assert db.execute('SELECT COUNT(*) FROM assets WHERE project_id=?',(p['id'],)).fetchone()[0]==0
    assert len(invokes(calls))==1


def test_adoption_preserves_other_slots_and_receipt_rolls_back_atomically(gateway,monkeypatch):
    from backend.app.visual_assets import application as visual
    calls,state=gateway;p=project()
    e=client.post(f'/api/projects/{p["id"]}/visual-assets/entities',json={'kind':'character','name':'robot'}).json()
    front=upload(p,'red');back=upload(p,'blue')
    v=client.post(f'/api/projects/{p["id"]}/visual-assets/entities/{e["id"]}/versions',json={'expected_version':0,'description':'keep these notes','slots':{'front':front,'back':back}}).json()
    target=dict(entity_id=e['id'],kind='character',slot='side_right',base_version_id=v['id'],expected_entity_version=1)
    r,_=submit(p,quote(p,image_input(target=target)));task=r.json();state['result']=True
    completed=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/refresh').json()
    url=f'/api/projects/{p["id"]}/visual-assets/image-tasks/{task["id"]}/adopt'
    body=dict(request_id=str(uuid4()),output_id=completed['result']['outputs'][0]['id'],target=target)
    original=visual.save_receipt
    def fail(*args,**kwargs): raise RuntimeError('injected receipt failure')
    monkeypatch.setattr(visual,'save_receipt',fail)
    with pytest.raises(RuntimeError,match='receipt failure'): client.post(url,json=body)
    with connect() as db:
        assert db.execute('SELECT latest_version FROM visual_entities WHERE id=?',(e['id'],)).fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM visual_versions WHERE entity_id=?',(e['id'],)).fetchone()[0]==1
    monkeypatch.setattr(visual,'save_receipt',original)
    adopted=client.post(url,json=body);assert adopted.status_code==200,adopted.text
    new=adopted.json();assert new['slots']['front']==front and new['slots']['back']==back
    assert new['description']==v['description'] and new['approved'] is False
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM approvals WHERE project_id=? AND target_type LIKE 'visual_%'",(p['id'],)).fetchone()[0]==0
    assert len(invokes(calls))==1


def test_generic_generation_endpoint_cannot_bypass_image_quote(gateway):
    calls,_=gateway;p=project()
    r=client.post(f'/api/projects/{p["id"]}/generation-tasks',json={'kind':'image','mode':'real','parameters':image_input(),'confirm_paid':True,'quote_id':'fake'})
    assert r.status_code==422 and not invokes(calls)


def test_changed_request_replayed_after_expiration_does_not_create_another_order(gateway):
    from concurrent.futures import ThreadPoolExecutor
    calls,_=gateway;p=project();q=quote(p)
    body=dict(request_id=str(uuid4()),quote_id=q['quote_id'],expected_input_digest=q['input_digest'],confirm_paid=True,confirm_reference_transfer=False)
    def send(): return client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks',json=body)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:send(),range(2)))
    assert sorted(r.status_code for r in responses)==[200,201]
    assert len({r.json()['id'] for r in responses})==1 and len(invokes(calls))==1


def test_remote_extra_outputs_cannot_be_silently_discarded(gateway):
    calls,state=gateway;p=project();r,_=submit(p,quote(p));task=r.json()
    state['status_body']={'status':'completed','is_final':True,'output_url':'https://cdn.token6688.com/out.png',
        'data':[{'url':'https://cdn.token6688.com/a.png'},{'url':'https://cdn.token6688.com/b.png'}]}
    result=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/refresh').json()
    assert result['status']=='failed' and result['errors'][-1]['code']=='IMAGE_RESULT_COUNT'
    assert not result['can_retry'] and result['result']['outputs'][0]['asset_id'] is None
    assert len(invokes(calls))==1


def test_reference_upload_timeout_is_safe_pre_dispatch_retry(gateway):
    calls,state=gateway;p=project();aid=upload(p)
    inp=image_input();inp.update(mode='multi-reference',references=[{'purpose':'composition','source':{'type':'asset','asset_id':aid}}])
    q=quote(p,inp);state['upload_failure']=True
    r,_=submit(p,q);task=r.json()
    assert task['status']=='retryable_failed' and task['submission_phase']=='not_started' and task['can_retry']
    assert not invokes(calls)
    state['upload_failure']=False
    restored=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/retry')
    assert restored.status_code==200,restored.text
    assert restored.json()['id']==task['id'] and restored.json()['status']=='submitted'
    assert len(invokes(calls))==1


def test_late_nonfinal_poll_cannot_downgrade_completed_image(gateway):
    import asyncio
    from backend.app.p3.service import GenerationTaskService
    calls,state=gateway;p=project();r,_=submit(p,quote(p));task=r.json();state['result']=True
    finished=client.post(f'/api/projects/{p["id"]}/generation-tasks/{task["id"]}/refresh').json()
    assert finished['status']=='completed'
    late=asyncio.run(GenerationTaskService()._record_status(task['id'],{'status':'submitted','provider_job_id':task['provider_job_id']}))
    assert late['status']=='completed' and late['result']['outputs']==finished['result']['outputs']
    assert len(invokes(calls))==1
