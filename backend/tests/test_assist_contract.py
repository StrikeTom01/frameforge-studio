"""Independent offline QA. Only synthetic credentials, temporary DATA and fake gateway."""
import asyncio
from copy import deepcopy
import json
import os
import re
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.assist import catalog, service
from backend.app.assist.domain import DraftCreate
from backend.app.p2.repository import connect
from backend.app.p3.ningke import NingkeVideoProvider
from backend.app.p3.providers import ProviderError


client = TestClient(app)
MODEL = 'qa-chat-model'
SECRET = 'qa-synthetic-assist-secret'
TEXT = '清晨山间湖泊上薄雾流动，金色阳光穿过树梢，镜头缓慢前推。'
BOARD = {'shots': [{'title': '晨雾', 'description': TEXT, 'prompt': TEXT, 'camera': '前推', 'duration_sec': 4}]}


@pytest.fixture(autouse=True)
def isolated_assist(monkeypatch, offline_boundary):
    for key in tuple(os.environ):
        if key.startswith(('FRAMEFORGE_LLM_', 'FRAMEFORGE_ASSIST_')):
            monkeypatch.delenv(key)
    catalog._cache.clear()
    monkeypatch.setattr(catalog, '_lock', asyncio.Lock())
    yield
    catalog._cache.clear()


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', SECRET)
    state = {'calls': [], 'models': [{'name': MODEL, 'display_name': 'QA model', 'type': 'chat',
             'api_format': 'openai', 'api_endpoint': '/v1/chat/completions'}],
             'reply': {'choices': [{'finish_reason': 'stop', 'message': {'content': TEXT}}]},
             'error': None}

    async def request(self, method, path, payload=None):
        state['calls'].append((method, path, deepcopy(payload)))
        if method == 'GET':
            assert path == '/v1/skills/models?type=chat'
            return {'models': state['models']}, None
        assert (method, path) == ('POST', '/v1/chat/completions')
        if state['error']:
            raise state['error']
        return deepcopy(state['reply']), None

    monkeypatch.setattr(NingkeVideoProvider, '_request', request)
    return state


def body(pid=None, purpose='script', model=MODEL, **changes):
    return {'model_id': model, 'purpose': purpose, 'input': TEXT, 'instruction': '保持镜头简洁',
            'project_id': pid, 'request_id': str(uuid4()), 'confirm_usage': True, **changes}


def project(approved=False):
    result = client.post('/api/projects', json={'title': 'Independent assist QA', 'concept': TEXT})
    assert result.status_code == 201, result.text
    pid = result.json()['id']
    if approved:
        assert client.put(f'/api/projects/{pid}/script', json={'script': TEXT}).status_code == 200
        assert client.post(f'/api/projects/{pid}/script/approve').status_code == 200
        assert client.post(f'/api/projects/{pid}/storyboard/approve').status_code == 200
    return client.get(f'/api/projects/{pid}').json()


def snapshot(pid):
    with connect() as db:
        return {table: [dict(row) for row in db.execute(f'SELECT * FROM {table} WHERE project_id=? ORDER BY rowid', (pid,))]
                for table in ('shots', 'script_versions', 'design_versions', 'scene_versions', 'character_versions',
                              'shot_versions', 'approvals', 'events', 'creative_documents', 'generation_tasks', 'usage_ledger')}


def draft(payload):
    result = client.post('/api/assist/drafts', json=payload)
    assert result.status_code in (200, 201), result.text
    return result.json()


def calls(gateway):
    return [x for x in gateway['calls'] if x[0] == 'POST']


def apply(item, revision, **extras):
    return client.post(f'/api/assist/drafts/{item["id"]}/apply', json={'expected_revision': revision, **extras})


def test_no_credentials_only_explicit_mock():
    response = client.get('/api/assist/models')
    assert response.status_code == 200
    assert [m['id'] for m in response.json()['models']] == ['local-mock']
    assert 'Mock' in response.text
    unknown = client.post('/api/assist/drafts', json=body())
    assert unknown.status_code == 409
    item = draft(body(model='local-mock', confirm_usage=False))
    assert item['status'] == 'completed' and 'Mock' in item['content']


def test_dynamic_catalog_filter_cache_rotation_and_refresh(gateway, monkeypatch):
    valid = gateway['models'][0]
    gateway['models'] += [dict(valid), {**valid, 'name': 'video', 'type': 'video'},
                          {**valid, 'name': 'wrong-endpoint', 'api_endpoint': 'https://evil.invalid/chat'},
                          {**valid, 'name': 'unsupported', 'api_format': 'unknown'}, None]
    first = client.get('/api/assist/models').json()
    assert [m['id'] for m in first['models']] == [MODEL, 'local-mock']
    assert first['default_model_id'] == MODEL
    assert 'tokens' in first['models'][0]['billing']
    assert SECRET not in json.dumps(first) and 'api_endpoint' not in json.dumps(first)
    client.get('/api/assist/models')
    assert len(gateway['calls']) == 1
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-rotated-server-key')
    client.get('/api/assist/models')
    assert len(gateway['calls']) == 2
    gateway['models'] = []
    refreshed = client.get('/api/assist/models?refresh=true').json()
    assert [m['id'] for m in refreshed['models']] == ['local-mock']
    assert client.post('/api/assist/drafts', json=body()).status_code == 409
    assert not calls(gateway)


def test_catalog_every_enabled_model_is_selectable(gateway):
    valid = gateway['models'][0]
    gateway['models'] += [{**valid, 'name': name} for name in ('vendor/model', 'bad name', '../unsafe')]
    offered = client.get('/api/assist/models').json()['models']
    assert all(re.fullmatch(r'[a-zA-Z0-9._-]{1,128}', m['id']) for m in offered if m['enabled']), offered


def test_remote_catalog_cannot_impersonate_local_mock(gateway):
    gateway['models'].append({**gateway['models'][0], 'name': 'local-mock', 'display_name': 'Paid pretend mock'})
    models = client.get('/api/assist/models').json()['models']
    mock = [x for x in models if x['id'] == 'local-mock']
    assert len(mock) == 1 and mock[0]['external'] is False and 'Mock' in mock[0]['name']
    assert draft(body(model='local-mock', confirm_usage=False))['status'] == 'completed'
    assert not calls(gateway)


@pytest.mark.parametrize('purpose', ['idea', 'prompt', 'script', 'character', 'scene', 'storyboard'])
def test_generation_persists_without_touching_project_or_history(gateway, purpose):
    p = project(approved=True)
    before = snapshot(p['id'])
    if purpose == 'storyboard':
        gateway['reply']['choices'][0]['message']['content'] = json.dumps(BOARD)
    item = draft(body(p['id'], purpose))
    assert item['status'] == 'completed'
    assert item['project_revision'] == p['revision']
    assert client.get(f'/api/projects/{p["id"]}').json() == p
    assert snapshot(p['id']) == before
    assert client.get(f'/api/assist/drafts/{item["id"]}').json() == item
    listing = client.get('/api/assist/drafts', params={'project_id': p['id'], 'purpose': purpose}).json()['drafts']
    assert [i['id'] for i in listing] == [item['id']]
    wire = calls(gateway)[0][2]
    assert wire['model'] == MODEL and wire['stream'] is False
    assert wire['messages'][0]['role'] == 'system'
    context = json.loads(wire['messages'][1]['content'])
    assert context['project_context']['script'] == p['script']
    assert context['input'] == TEXT
    assert SECRET not in json.dumps(item)


def test_confirm_usage_and_unknown_model_never_call_paid_generation(gateway):
    assert client.post('/api/assist/drafts', json=body(confirm_usage=False)).status_code == 409
    assert client.post('/api/assist/drafts', json=body(model='not-advertised')).status_code == 409
    assert not calls(gateway)


@pytest.mark.parametrize('change', [{'api_key': 'client-secret'}, {'url': 'https://evil.invalid'},
    {'base_url': 'https://evil.invalid'}, {'model_id': 'https://evil.invalid'}, {'purpose': 'execute'},
    {'input': ' \n '}, {'input': 'x' * 40001}, {'instruction': 'x' * 4001},
    {'request_id': 'short'}, {'request_id': '../invalid/request'}, {'request_id': 'x' * 129}])
def test_invalid_input_rejected_before_model_call(gateway, change):
    response = client.post('/api/assist/drafts', json=body(**change))
    assert response.status_code == 422
    assert not gateway['calls']


@pytest.mark.parametrize('headers', [{'Origin': 'https://evil.invalid'}, {'Origin': 'null'},
    {'Host': 'evil.invalid'}, {'Sec-Fetch-Site': 'cross-site'}, {'Origin': 'http://testserver:9000'}])
@pytest.mark.parametrize('operation', ['create', 'apply'])
def test_write_local_guard_no_side_effects(gateway, headers, operation):
    p = project()
    item = draft(body(p['id'], model='local-mock'))
    before = snapshot(p['id'])
    path = '/api/assist/drafts' if operation == 'create' else f'/api/assist/drafts/{item["id"]}/apply'
    data = body(p['id']) if operation == 'create' else {'expected_revision': p['revision']}
    result = client.post(path, json=data, headers=headers)
    assert result.status_code == 403
    assert not gateway['calls']
    assert snapshot(p['id']) == before


def test_remote_peer_cannot_spoof_local_origin(gateway):
    remote = TestClient(app, client=('198.51.100.7', 1234))
    assert remote.post('/api/assist/drafts', json=body(), headers={'Origin': 'http://testserver'}).status_code == 403
    assert not gateway['calls']


def test_idempotency_conflicts_and_replay_do_not_bill_again(gateway):
    p = project()
    data = body(p['id'])
    first = draft(data)
    assert draft(data) == first
    for change in ({'input': TEXT + '夜晚'}, {'purpose': 'prompt'}, {'project_id': project()['id']}, {'model_id': 'local-mock'}):
        assert client.post('/api/assist/drafts', json={**data, **change}).status_code == 409
    assert len(calls(gateway)) == 1


@pytest.mark.parametrize('output', [None, '', '   ', 'x' * 40001, {'bad': 'object'}], ids=['null', 'empty', 'blank', 'too-long', 'object'])
def test_invalid_text_failed_persisted_no_retry_no_project_mutation(gateway, output):
    p = project(approved=True)
    before = snapshot(p['id'])
    gateway['reply']['choices'][0]['message']['content'] = output
    data = body(p['id'])
    item = draft(data)
    assert item['status'] == 'failed' and item['error'] and not item['content']
    assert draft(data)['status'] == 'failed'
    assert len(calls(gateway)) == 1
    assert apply(item, p['revision']).status_code == 409
    assert snapshot(p['id']) == before


@pytest.mark.parametrize('reason', ['length', 'content_filter', 'tool_calls'])
def test_incomplete_chat_responses_never_completed(gateway, reason):
    gateway['reply']['choices'][0]['finish_reason'] = reason
    assert draft(body())['status'] == 'failed'


@pytest.mark.parametrize('output', ['not JSON', '{"shots":[]}', '{"shots":[{"title":"x"}]}',
    json.dumps({'shots': [{**BOARD['shots'][0], 'duration_sec': 31}]}),
    json.dumps({'shots': BOARD['shots'], 'execute': 'delete'})])
def test_bad_storyboard_structure_fails_before_apply(gateway, output):
    p = project(approved=True)
    before = snapshot(p['id'])
    gateway['reply']['choices'][0]['message']['content'] = output
    item = draft(body(p['id'], purpose='storyboard'))
    assert item['status'] == 'failed'
    assert item['data'] == {'failure_code': 'INVALID_ASSIST_OUTPUT'}
    assert not item['content'] and item['error']
    assert apply(item, p['revision']).status_code == 409
    assert snapshot(p['id']) == before
    assert client.get('/api/projects/' + p['id']).json() == p


@pytest.mark.parametrize('error', [ProviderError('failure ' + SECRET), RuntimeError('internal ' + SECRET)])
def test_errors_persist_without_secrets_or_automatic_retry(gateway, error):
    gateway['error'] = error
    data = body()
    item = draft(data)
    assert item['status'] == 'failed' and SECRET not in json.dumps(item)
    assert draft(data)['id'] == item['id']
    assert len(calls(gateway)) == 1


def test_model_echo_of_server_secret_is_not_saved(gateway):
    gateway['reply']['choices'][0]['message']['content'] = 'sensitive ' + SECRET
    item = draft(body())
    assert item['status'] == 'failed' and SECRET not in json.dumps(item)


@pytest.mark.parametrize('purpose', ['idea', 'prompt'])
def test_input_helpers_cannot_apply_to_project(gateway, purpose):
    p = project()
    item = draft(body(p['id'], purpose))
    assert apply(item, p['revision']).status_code == 422
    assert client.get(f'/api/projects/{p["id"]}').json() == p


@pytest.mark.parametrize('mutation', ['script', 'shot', 'brief', 'other-draft'])
def test_stale_draft_cannot_overwrite_upstream_or_downstream_changes(gateway, mutation):
    p = project(approved=True)
    item = draft(body(p['id']))
    if mutation == 'script':
        changed = client.put(f'/api/projects/{p["id"]}/script', json={'script': TEXT + '这是用户手动的新版本。'})
    elif mutation == 'shot':
        changed = client.patch(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}', json={'camera': '用户环绕镜头'})
    elif mutation == 'brief':
        changed = client.patch(f'/api/projects/{p["id"]}', json={'concept': TEXT + '改变故事。'})
    else:
        other = draft(body(p['id'], 'character'))
        changed = apply(other, p['revision'])
    assert changed.status_code == 200, changed.text
    current = changed.json()
    before = snapshot(p['id'])
    assert apply(item, p['revision']).status_code == 409
    assert apply(item, current['revision']).status_code == 409
    assert snapshot(p['id']) == before
    assert client.get(f'/api/projects/{p["id"]}').json() == current
    assert client.get(f'/api/assist/drafts/{item["id"]}').json()['content'] == item['content']


def test_apply_script_preserves_history_clears_shots_and_is_idempotent(gateway):
    p = project(approved=True)
    original_versions = snapshot(p['id'])['script_versions']
    item = draft(body(p['id']))
    manual = TEXT + '用户审阅后补充的对白。'
    result = apply(item, p['revision'], content=manual)
    assert result.status_code == 200, result.text
    updated = result.json()
    assert updated['script'] == manual and updated['status'] == 'script_review'
    assert updated['shots'] == [] and updated['revision'] == p['revision'] + 1
    history = snapshot(p['id'])
    assert all(v in history['script_versions'] for v in original_versions)
    assert apply(item, p['revision'], content=manual).status_code == 200
    assert snapshot(p['id']) == history
    assert apply(item, p['revision'], content=manual + 'different').status_code == 409
    assert len(calls(gateway)) == 1


@pytest.mark.parametrize('purpose', ['character', 'scene'])
def test_design_documents_versioned_only_on_apply_and_invalidate_review(gateway, purpose):
    p = project(approved=True)
    item = draft(body(p['id'], purpose))
    assert client.get(f'/api/projects/{p["id"]}/creative-documents').json()['documents'] == []
    changed = apply(item, p['revision']).json()
    assert changed['status'] == 'storyboard_review' and changed['revision'] == p['revision'] + 1
    assert changed['shots'] == p['shots']
    documents = client.get(f'/api/projects/{p["id"]}/creative-documents').json()['documents']
    assert len(documents) == 1 and documents[0]['version'] == 1 and documents[0]['source_draft_id'] == item['id']
    second = draft(body(p['id'], purpose))
    apply(second, changed['revision'])
    versions = snapshot(p['id'])['creative_documents']
    assert [x['version'] for x in versions] == [1, 2]
    assert client.get(f'/api/projects/{p["id"]}/creative-documents').json()['documents'][0]['version'] == 2


def test_storyboard_requires_script_approval_and_replaces_only_on_apply(gateway):
    gateway['reply']['choices'][0]['message']['content'] = '```json\n' + json.dumps(BOARD) + '\n```'
    unapproved = project()
    item = draft(body(unapproved['id'], 'storyboard'))
    assert apply(item, unapproved['revision']).status_code == 409
    p = project(approved=True)
    item = draft(body(p['id'], 'storyboard'))
    assert item['data'] == BOARD
    result = apply(item, p['revision'])
    assert result.status_code == 200, result.text
    updated = result.json()
    assert len(updated['shots']) == 1 and updated['shots'][0]['prompt'] == TEXT
    assert updated['shots'][0]['id'] not in {x['id'] for x in p['shots']}
    assert updated['status'] == 'storyboard_review' and updated['script'] == p['script']


def test_pending_duplicate_returns_running_and_cancellation_stays_interrupted(gateway, monkeypatch):
    data = body()
    reached = asyncio.Event()
    release = asyncio.Event()
    count = []

    async def pending(*args):
        count.append(1)
        reached.set()
        await release.wait()
        return TEXT, {}

    monkeypatch.setattr(service, 'generate', pending)

    async def scenario():
        task = asyncio.create_task(service.create_draft(DraftCreate(**data)))
        await asyncio.wait_for(reached.wait(), 3)
        duplicate = await service.create_draft(DraftCreate(**data))
        assert duplicate['status'] == 'running'
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        replay = await service.create_draft(DraftCreate(**data))
        assert replay['id'] == duplicate['id'] and replay['status'] == 'interrupted'
        assert replay['error']
    asyncio.run(scenario())
    assert len(count) == 1


def test_startup_marks_abandoned_run_interrupted_without_resubmission(gateway):
    data = body()
    item = draft(data)
    with connect() as db:
        db.execute("UPDATE assistant_drafts SET status='running',content='' WHERE id=?", (item['id'],))
    service.init_schema()
    restarted = draft(data)
    assert restarted['status'] == 'interrupted' and restarted['error']
    assert len(calls(gateway)) == 1


@pytest.mark.parametrize('failure', [401, 429, 500, 'timeout', 'invalid-json'])
def test_transport_errors_are_terminal_drafts_with_no_retries(monkeypatch, failure):
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', SECRET)
    recorded = []

    def handle(request):
        assert request.url.host == 'ningke.token6688.com'
        assert request.headers['Authorization'] == 'Bearer ' + SECRET
        recorded.append(request)
        if request.method == 'GET':
            return httpx.Response(200, json={'models': [{'name': MODEL, 'type': 'chat', 'api_format': 'openai', 'api_endpoint': '/v1/chat/completions'}]})
        if failure == 'timeout':
            raise httpx.ReadTimeout('synthetic timeout ' + SECRET, request=request)
        if failure == 'invalid-json':
            return httpx.Response(200, text='not JSON ' + SECRET)
        return httpx.Response(failure, json={'message': 'upstream ' + SECRET})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(handle)))
    data = body()
    item = draft(data)
    assert item['status'] == 'failed' and SECRET not in json.dumps(item)
    draft(data)
    assert len([x for x in recorded if x.method == 'POST']) == 1


def test_missing_projects_and_drafts_return_404(gateway):
    assert client.post('/api/assist/drafts', json=body('missing-project')).status_code == 404
    assert client.get('/api/assist/drafts?project_id=missing-project').status_code == 404
    assert client.get('/api/assist/drafts/missing-draft').status_code == 404
    assert client.get('/api/projects/missing-project/creative-documents').status_code == 404
    assert not gateway['calls']


def test_inflight_credential_rotation_cannot_leak_original_secret(gateway, monkeypatch):
    original = NingkeVideoProvider._request

    async def rotate_during_request(self, method, path, payload=None):
        if method == 'POST':
            assert self._key_override == SECRET
            monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-new-key-after-request-started')
            return {'choices': [{'message': {'content': 'echoed credential: ' + SECRET}, 'finish_reason': 'stop'}]}, None
        return await original(self, method, path, payload)

    monkeypatch.setattr(NingkeVideoProvider, '_request', rotate_during_request)
    item = draft(body())
    assert SECRET not in json.dumps(item), 'Original in-flight credential was stored and returned after key rotation'
    assert item['status'] == 'failed'


def test_concurrent_requests_racing_before_insert_have_one_model_call(gateway, monkeypatch):
    data = body()
    arrived = 0
    gate = asyncio.Event()
    count = []

    async def selection(model_id):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            gate.set()
        await asyncio.wait_for(gate.wait(), 3)
        return {'external': True}

    async def generate(*args):
        count.append(1)
        await asyncio.sleep(0)
        return TEXT, {}

    monkeypatch.setattr(service, 'select_model', selection)
    monkeypatch.setattr(service, 'generate', generate)

    async def run():
        return await asyncio.gather(*(service.create_draft(DraftCreate(**data)) for _ in range(2)))

    results = asyncio.run(run())
    assert len(count) == 1
    assert results[0]['id'] == results[1]['id']
    assert service.get_draft(results[0]['id'])['status'] == 'completed'


def test_generation_inflight_project_edit_preserved_and_blocks_apply(gateway, monkeypatch):
    p = project(approved=True)
    original = NingkeVideoProvider._request

    async def change_during_request(self, method, path, payload=None):
        if method == 'POST':
            with connect() as db:
                db.execute('UPDATE projects SET script=?,revision=revision+1 WHERE id=?', (TEXT + '并发人工改稿', p['id']))
        return await original(self, method, path, payload)

    monkeypatch.setattr(NingkeVideoProvider, '_request', change_during_request)
    item = draft(body(p['id']))
    updated = client.get(f'/api/projects/{p["id"]}').json()
    assert updated['script'].endswith('并发人工改稿')
    assert item['project_revision'] == p['revision']
    assert apply(item, updated['revision']).status_code == 409


def test_catalog_failure_clears_stale_models_without_auto_mock(gateway, monkeypatch):
    assert client.get('/api/assist/models').json()['default_model_id'] == MODEL
    async def failed(*args, **kwargs):
        raise ProviderError('offline catalog failure')
    monkeypatch.setattr(NingkeVideoProvider, '_request', failed)
    listing = client.get('/api/assist/models?refresh=true').json()
    assert listing['default_model_id'] == 'local-mock' and len(listing['models']) == 1
    assert listing['catalog_error']
    assert client.post('/api/assist/drafts', json=body()).status_code == 409
    assert not calls(gateway)


def test_editing_storyboard_draft_cannot_inject_invalid_shots(gateway):
    p = project(approved=True)
    gateway['reply']['choices'][0]['message']['content'] = json.dumps(BOARD)
    item = draft(body(p['id'], 'storyboard'))
    before = snapshot(p['id'])
    assert apply(item, p['revision'], content='{"shots":[]}').status_code == 422
    assert snapshot(p['id']) == before
    assert not client.get(f'/api/assist/drafts/{item["id"]}').json()['applied_at']


def test_draft_listing_is_project_and_purpose_scoped(gateway):
    first, second = project(), project()
    one = draft(body(first['id'], 'script'))
    draft(body(first['id'], 'prompt'))
    draft(body(second['id'], 'script'))
    unattached = draft(body())
    listing = client.get('/api/assist/drafts', params={'project_id': first['id'], 'purpose': 'script'}).json()['drafts']
    assert [x['id'] for x in listing] == [one['id']]
    global_items = client.get('/api/assist/drafts').json()['drafts']
    assert all(x['project_id'] is None for x in global_items)
    assert unattached['id'] in {x['id'] for x in global_items}
    assert apply(unattached, 1).status_code == 409


@pytest.mark.parametrize('status', ['running', 'completed', 'failed', 'interrupted'])
def test_request_lookup_recovers_original_without_generation(gateway, status):
    data = body()
    item = draft(data)
    with connect() as db:
        db.execute('UPDATE assistant_drafts SET status=? WHERE id=?', (status, item['id']))
    before_calls = deepcopy(gateway['calls'])
    recovered = client.get(f'/api/assist/requests/{data["request_id"]}')
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()['id'] == item['id'] and recovered.json()['status'] == status
    assert 'request_hash' not in recovered.json()
    assert gateway['calls'] == before_calls
    assert client.get('/api/assist/requests/' + str(uuid4())).status_code == 404
    assert gateway['calls'] == before_calls


def test_request_lookup_requires_local_caller(gateway):
    data = body()
    draft(data)
    path = f'/api/assist/requests/{data["request_id"]}'
    before_calls = deepcopy(gateway['calls'])
    assert client.get(path, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert TestClient(app, client=('198.51.100.2', 80)).get(path).status_code == 403
    assert gateway['calls'] == before_calls


@pytest.mark.parametrize('purpose', ['character', 'scene'])
def test_manual_documents_version_noop_stale_and_no_model_calls(gateway, purpose):
    p = project(approved=True)
    path = f'/api/projects/{p["id"]}/creative-documents/{purpose}'
    result = client.put(path, json={'content': '  用户亲自编写的制作设定。  ', 'expected_revision': p['revision']})
    assert result.status_code == 200, result.text
    updated = result.json()
    assert updated['revision'] == p['revision'] + 1 and updated['status'] == 'storyboard_review'
    assert updated['script'] == p['script'] and updated['shots'] == p['shots']
    versions = snapshot(p['id'])['creative_documents']
    assert len(versions) == 1 and versions[0]['content'] == '用户亲自编写的制作设定。'
    assert versions[0]['source_draft_id'] is None and versions[0]['project_revision'] == updated['revision']
    before = snapshot(p['id'])
    noop = client.put(path, json={'content': '用户亲自编写的制作设定。', 'expected_revision': updated['revision']})
    assert noop.status_code == 200 and noop.json() == updated
    assert snapshot(p['id']) == before
    assert client.put(path, json={'content': '旧客户端修改', 'expected_revision': p['revision']}).status_code == 409
    assert snapshot(p['id']) == before
    second = client.put(path, json={'content': '用户第二版制作设定。', 'expected_revision': updated['revision']})
    assert second.status_code == 200, second.text
    versions = snapshot(p['id'])['creative_documents']
    assert [x['version'] for x in versions] == [1, 2]
    assert versions[0]['content'] == '用户亲自编写的制作设定。'
    assert not gateway['calls'], 'Manual editing must never require model credentials or usage'


@pytest.mark.parametrize('change', [{'content': ''}, {'content': ' \n '}, {'content': 'x' * 40001},
    {'expected_revision': 0}, {'api_key': 'client-key'}, {'url': 'https://evil.invalid'}],
    ids=['empty', 'blank', 'too-long', 'invalid-revision', 'key', 'url'])
def test_manual_document_validation_no_writes(gateway, change):
    p = project()
    before = snapshot(p['id'])
    response = client.put(f'/api/projects/{p["id"]}/creative-documents/character',
                          json={'content': TEXT, 'expected_revision': p['revision'], **change})
    assert response.status_code == 422, response.text
    assert snapshot(p['id']) == before and not gateway['calls']


@pytest.mark.parametrize('purpose', ['script', 'prompt', 'storyboard', 'unknown'])
def test_manual_document_rejects_other_purposes(gateway, purpose):
    p = project()
    before = snapshot(p['id'])
    result = client.put(f'/api/projects/{p["id"]}/creative-documents/{purpose}',
                        json={'content': TEXT, 'expected_revision': p['revision']})
    assert result.status_code == 422
    assert snapshot(p['id']) == before and not gateway['calls']


@pytest.mark.parametrize('headers', [{'Origin': 'https://evil.invalid'}, {'Sec-Fetch-Site': 'cross-site'}, {'Host': 'evil.invalid'}])
def test_manual_document_local_guard(gateway, headers):
    p = project()
    before = snapshot(p['id'])
    result = client.put(f'/api/projects/{p["id"]}/creative-documents/scene',
                        json={'content': TEXT, 'expected_revision': p['revision']}, headers=headers)
    assert result.status_code == 403
    assert snapshot(p['id']) == before and not gateway['calls']


def test_manual_documents_feed_only_latest_context_and_stale_old_draft(gateway):
    p = project()
    old = draft(body(p['id'], 'script'))
    path = f'/api/projects/{p["id"]}/creative-documents/character'
    first = client.put(path, json={'content': 'OLD CHARACTER VERSION', 'expected_revision': p['revision']}).json()
    second = client.put(path, json={'content': 'NEW CHARACTER VERSION', 'expected_revision': first['revision']}).json()
    assert apply(old, second['revision']).status_code == 409
    draft(body(p['id'], 'script'))
    context = json.loads(calls(gateway)[-1][2]['messages'][1]['content'])['project_context']
    assert context['production_notes'] == [{'purpose': 'character', 'content': 'NEW CHARACTER VERSION'}]
    assert client.put('/api/projects/missing-project/creative-documents/scene',
                      json={'content': TEXT, 'expected_revision': 1}).status_code == 404
