"""Real-mode orchestration with an in-process fake gateway. Zero external requests."""
import os
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.p3 import ningke
from backend.app.p3.providers import MiniMaxVideoProvider, ProviderError
from backend.app.p3.connection import quotes
from backend.app.p3.repository import connect

client = TestClient(app)


def setup_gateway(monkeypatch):
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'test-only-secret')
    async def estimate(self, parameters):
        ningke.normalize(parameters)
        return {'estimated_rmb': 1.0, 'maximum_rmb': 2.0, 'currency': 'CNY'}
    monkeypatch.setattr(MiniMaxVideoProvider, 'estimate', estimate)


def approved_project():
    pid = client.post('/api/projects', json={'title': '离线契约验收', 'concept': '雨中的小机器人'}).json()['id']
    client.post(f'/api/projects/{pid}/script/demo')
    client.post(f'/api/projects/{pid}/script/approve')
    client.post(f'/api/projects/{pid}/storyboard/approve')
    return pid


def order(pid):
    params = {'prompt': '雨中的小机器人', 'duration_sec': 4, 'resolution': '768p', 'mode': 'text-to-video'}
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 200, response.text
    return {'kind': 'video', 'mode': 'real', 'parameters': params, 'quote_id': response.json()['quote_id'], 'confirm_paid': True, 'max_cost_rmb': 2}


def test_quote_binds_project_revision_parameters_and_cost(monkeypatch):
    setup_gateway(monkeypatch)
    pid = approved_project()
    body = order(pid)
    for changes in [{'confirm_paid': False}, {'max_cost_rmb': 1}, {'parameters': {**body['parameters'], 'duration_sec': 8}}]:
        result = client.post(f'/api/projects/{pid}/generation-tasks', json={**body, **changes})
        assert result.status_code == 409, result.text
    quotes[body['quote_id']]['expires_at'] = 0
    assert client.post(f'/api/projects/{pid}/generation-tasks', json=body).status_code == 409
    assert client.get(f'/api/projects/{pid}/generation-tasks').json()['tasks'] == []


def test_real_submit_replay_recovery_and_asset_delivery(monkeypatch):
    setup_gateway(monkeypatch)
    calls = []
    async def submit(self, kind, parameters, key, attempt):
        calls.append(key)
        return {'status': 'submitted', 'provider_job_id': 'remote-test', 'request_id': 'req-test'}
    async def status(self, job):
        return {'status': 'completed', 'provider_job_id': job, 'result': {'artifact_url': '/media/generated/contract.mp4', 'artifact_filename': 'contract.mp4'}}
    monkeypatch.setattr(MiniMaxVideoProvider, 'submit', submit)
    monkeypatch.setattr(MiniMaxVideoProvider, 'status', status)
    pid = approved_project(); body = order(pid)
    first = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert first.status_code == 201, first.text
    task = first.json()
    assert task['status'] == 'submitted'
    assert client.post(f'/api/projects/{pid}/generation-tasks', json=body).json()['id'] == task['id']
    assert len(calls) == 1
    recovered = client.post(f'/api/projects/{pid}/generation-tasks/recover').json()
    assert recovered['tasks'][0]['status'] == 'submitted'
    delivered = client.post(f'/api/projects/{pid}/generation-tasks/{task["id"]}/refresh').json()
    assert delivered['status'] == 'completed'
    assert delivered['request_id'] == 'req-test'
    assert len(calls) == 1
    assert client.get(f'/api/projects/{pid}').json()['assets'][0]['filename'] == 'contract.mp4'
    with connect() as db:
        assert db.execute('SELECT actual_cost_usd FROM usage_ledger WHERE task_id=?', (task['id'],)).fetchone()[0] is None


def test_submit_timeout_reuses_order_and_price_increase_blocks(monkeypatch):
    setup_gateway(monkeypatch)
    calls = []
    async def submit(self, kind, parameters, key, attempt):
        calls.append(key)
        if attempt == 1:
            raise ProviderError('网络断开', transient=True)
        return {'status': 'submitted', 'provider_job_id': 'remote-test'}
    monkeypatch.setattr(MiniMaxVideoProvider, 'submit', submit)
    pid = approved_project(); body = order(pid)
    task = client.post(f'/api/projects/{pid}/generation-tasks', json=body).json()
    assert task['status'] == 'reconciliation_required'
    assert task['can_retry'] is False
    assert task['errors'][-1]['code'] == 'RECONCILIATION_REQUIRED'
    retried = client.post(f'/api/projects/{pid}/generation-tasks/{task["id"]}/retry')
    assert retried.status_code == 409, retried.text
    assert len(calls) == 1
    assert client.get(f'/api/projects/{pid}/generation-tasks/{task["id"]}').json()['idempotency_key'] == calls[0]
    body = order(pid)
    async def increased(self, parameters):
        return {'maximum_rmb': 3}
    monkeypatch.setattr(MiniMaxVideoProvider, 'estimate', increased)
    blocked = client.post(f'/api/projects/{pid}/generation-tasks', json=body).json()
    assert blocked['status'] == 'failed'
    assert len(calls) == 1


def test_proven_pre_submit_estimate_failure_can_retry_without_second_order(monkeypatch):
    setup_gateway(monkeypatch)
    pid = approved_project(); body = order(pid)
    calls = []; estimates = []
    async def estimate(self, parameters):
        estimates.append(parameters)
        if len(estimates) == 1:
            raise ProviderError('Estimate unavailable before submit', transient=True)
        return {'estimated_rmb': 1, 'maximum_rmb': 2, 'currency': 'CNY'}
    async def submit(self, kind, parameters, key, attempt):
        calls.append((key, attempt))
        return {'status': 'submitted', 'provider_job_id': 'only-order'}
    monkeypatch.setattr(MiniMaxVideoProvider, 'estimate', estimate)
    monkeypatch.setattr(MiniMaxVideoProvider, 'submit', submit)
    first = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert first.status_code == 201, first.text
    task = first.json()
    assert task['status'] == 'retryable_failed' and task['submission_phase'] == 'not_started'
    assert calls == []
    resumed = client.post(f'/api/projects/{pid}/generation-tasks/{task["id"]}/retry')
    assert resumed.status_code == 200 and resumed.json()['provider_job_id'] == 'only-order', resumed.text
    assert resumed.json()['id'] == task['id']
    assert calls == [(task['idempotency_key'], 2)] and len(estimates) == 2


@pytest.mark.parametrize('configured', [False, True])
@pytest.mark.parametrize('method,body', [
    ('GET', None), ('POST', None), ('POST', {}),
    ('POST', {'api_key': 'browser-key-must-never-be-used'}),
    ('POST', {'api_key': '{{REDACTED}}'}),
    ('POST', {'api_key': 123}),
])
def test_retired_connection_is_410_without_credential_input_or_side_effects(monkeypatch, configured, method, body):
    if configured:
        monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'server-only-qa-key')

    async def forbidden_connection(self):
        pytest.fail('Retired connection route must never validate browser credentials upstream')

    monkeypatch.setattr(MiniMaxVideoProvider, 'connection', forbidden_connection)
    environment = dict(os.environ)
    before = ningke.credential()
    response = client.request(method, '/api/providers/minimax/connection', **({'json': body} if body is not None else {}))
    assert response.status_code == 410, response.text
    assert dict(os.environ) == environment
    assert ningke.credential() == before
    for secret in ('server-only-qa-key', 'browser-key-must-never-be-used'):
        assert secret not in response.text
    assert 'https://' not in response.text


def test_credential_is_environment_only_and_tracks_rotation(monkeypatch):
    assert not hasattr(ningke, 'configure_key')
    assert not hasattr(ningke, '_session_key')
    assert ningke.credential() == ''
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', '  server-key-one  ')
    assert ningke.credential() == 'server-key-one'
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'server-key-two')
    assert ningke.credential() == 'server-key-two'
    monkeypatch.delenv('FRAMEFORGE_MINIMAX_API_KEY')
    assert ningke.credential() == ''


def test_openapi_has_no_browser_credential_input():
    document = client.get('/openapi.json').json()
    path = document['paths'].get('/api/providers/minimax/connection', {})
    assert all('requestBody' not in operation for operation in path.values())
    assert 'ConnectionInput' not in document.get('components', {}).get('schemas', {})


@pytest.mark.parametrize('configured', [False, True])
def test_capabilities_expose_business_models_without_urls_or_keys(monkeypatch, configured):
    if configured:
        monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-server-capability-secret')
    response = client.get('/api/providers/capabilities')
    assert response.status_code == 200, response.text
    providers = response.json()['providers']
    real = next(provider for provider in providers if provider['name'] == 'minimax-h3')
    assert real['enabled'] is configured
    assert real['output_kinds'] == ['video']
    assert real['duration_range'] == [4, 15]
    assert real['resolutions'] == ['768p', '2k']

    def inspect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                assert not any(word in key.lower() for word in ('url', 'key', 'secret', 'token', 'credential', 'endpoint'))
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, str):
            assert not any(word in value.lower() for word in ('http://', 'https://', 'ningke.token6688.com', 'qa-server-capability-secret'))

    inspect(response.json())


@pytest.fixture
def fake_gateway(monkeypatch):
    setup_gateway(monkeypatch)
    calls = []

    async def estimate(self, parameters):
        calls.append(('estimate', deepcopy(parameters)))
        ningke.normalize(parameters)
        return {'estimated_rmb': 1.0, 'maximum_rmb': 2.0, 'currency': 'CNY'}

    async def submit(self, kind, parameters, key, attempt):
        calls.append(('submit', key, attempt))
        return {'status': 'submitted', 'provider_job_id': 'qa-boundary-remote'}

    async def status(self, job):
        calls.append(('status', job))
        return {'status': 'running', 'provider_job_id': job}

    monkeypatch.setattr(MiniMaxVideoProvider, 'estimate', estimate)
    monkeypatch.setattr(MiniMaxVideoProvider, 'submit', submit)
    monkeypatch.setattr(MiniMaxVideoProvider, 'status', status)
    return calls


def persisted_orders(pid):
    with connect() as db:
        return {
            table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} WHERE project_id=? ORDER BY id', (pid,))]
            for table in ('generation_tasks', 'usage_ledger')
        }


@pytest.mark.parametrize('headers', [
    {'Origin': 'https://evil.example'},
    {'Origin': 'null'},
    {'Origin': 'http://testserver:9999'},
    {'Sec-Fetch-Site': 'cross-site'},
    {'Host': 'evil.example'},
], ids=['foreign-origin', 'opaque-origin', 'foreign-port', 'fetch-cross-site', 'foreign-host'])
@pytest.mark.parametrize('operation', ['quote', 'submit', 'retry', 'refresh', 'recover'])
def test_cross_site_real_operations_are_forbidden_without_side_effects(fake_gateway, operation, headers):
    pid = approved_project()
    body = order(pid)
    base = f'/api/projects/{pid}'
    if operation in {'retry', 'refresh', 'recover'}:
        created = client.post(f'{base}/generation-tasks', json=body)
        assert created.status_code == 201, created.text
        task_id = created.json()['id']
        with connect() as db:
            db.execute('UPDATE generation_tasks SET status=?,lease_until=? WHERE id=?',
                       ('retryable_failed' if operation == 'retry' else 'submitted', '2099-01-01T00:00:00+00:00', task_id))
        path = (f'{base}/generation-tasks/recover' if operation == 'recover'
                else f'{base}/generation-tasks/{task_id}/{operation}')
        payload = {}
    else:
        path = f'{base}/generation-quote' if operation == 'quote' else f'{base}/generation-tasks'
        payload = {'parameters': body['parameters']} if operation == 'quote' else body
    before_orders = persisted_orders(pid)
    before_quotes = deepcopy(quotes)
    fake_gateway.clear()

    response = client.post(path, json=payload, headers=headers)

    assert response.status_code == 403, response.text
    assert fake_gateway == [], 'Rejected cross-site operation reached the provider'
    assert persisted_orders(pid) == before_orders
    assert quotes == before_quotes


@pytest.mark.parametrize('method', ['GET', 'POST'])
@pytest.mark.parametrize('headers', [
    {'Origin': 'https://evil.example'}, {'Sec-Fetch-Site': 'cross-site'},
    {'Host': 'evil.example'}, {'Origin': 'null'},
])
def test_retired_connection_is_unconditionally_gone_for_every_origin(method, headers):
    response = client.request(method, '/api/providers/minimax/connection',
                              headers=headers)
    assert response.status_code == 410, response.text


@pytest.mark.parametrize('method', ['GET', 'POST'])
def test_retired_connection_is_gone_even_for_nonlocal_peers(method):
    remote = TestClient(app, client=('198.51.100.24', 12345))
    response = remote.request(method, '/api/providers/minimax/connection')
    assert response.status_code == 410, response.text


def test_local_origin_header_cannot_authorize_remote_paid_submit(fake_gateway):
    pid = approved_project()
    body = order(pid)
    before = persisted_orders(pid)
    fake_gateway.clear()
    remote = TestClient(app, client=('198.51.100.24', 12345))
    response = remote.post(f'/api/projects/{pid}/generation-tasks', json=body,
                           headers={'Origin': 'http://testserver'})
    assert response.status_code == 403, response.text
    assert fake_gateway == []
    assert persisted_orders(pid) == before


@pytest.mark.parametrize('boundary', ['project', 'revision', 'credential'])
def test_quote_cannot_cross_project_revision_or_server_credential(fake_gateway, monkeypatch, boundary):
    pid = approved_project()
    body = order(pid)
    if boundary == 'project':
        pid = approved_project()
    elif boundary == 'revision':
        project = client.get(f'/api/projects/{pid}').json()
        edit = client.patch(f'/api/projects/{pid}/shots/{project["shots"][0]["id"]}', json={'camera': 'Changed after quote'})
        assert edit.status_code == 200, edit.text
        approved = client.post(f'/api/projects/{pid}/storyboard/approve')
        assert approved.status_code == 200, approved.text
    else:
        monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'rotated-server-qa-key')
    before = persisted_orders(pid)
    fake_gateway.clear()
    response = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert response.status_code == 409, response.text
    assert fake_gateway == []
    assert persisted_orders(pid) == before


@pytest.mark.parametrize('operation', ['retry', 'refresh'])
@pytest.mark.parametrize('credential_state', ['removed', 'rotated'])
def test_existing_order_requires_original_server_credential(fake_gateway, monkeypatch, operation, credential_state):
    pid = approved_project()
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=order(pid))
    assert created.status_code == 201, created.text
    task_id = created.json()['id']
    if operation == 'retry':
        with connect() as db:
            db.execute("UPDATE generation_tasks SET status='retryable_failed' WHERE id=?", (task_id,))
    if credential_state == 'removed':
        monkeypatch.delenv('FRAMEFORGE_MINIMAX_API_KEY')
    else:
        monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'different-server-qa-key')
    before = persisted_orders(pid)
    fake_gateway.clear()
    path = f'/api/projects/{pid}/generation-tasks/{task_id}/{operation}'
    response = client.post(path)
    assert response.status_code == 409, response.text
    assert fake_gateway == []
    assert persisted_orders(pid) == before

    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'test-only-secret')
    resumed = client.post(path)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()['provider_job_id'] == 'qa-boundary-remote'
    assert resumed.json()['status'] == 'running'
    assert fake_gateway == [('status', 'qa-boundary-remote')], 'Existing remote order must only be polled'


def test_server_configuration_never_bypasses_manual_approval(fake_gateway):
    pid = client.post('/api/projects', json={'title': 'Needs approval', 'concept': 'No paid work before approval'}).json()['id']
    params = {'prompt': 'test approval boundary', 'duration_sec': 4, 'resolution': '768p', 'mode': 'text-to-video'}
    for endpoint, payload in [
        ('generation-quote', {'parameters': params}),
        ('generation-tasks', {'kind': 'video', 'mode': 'real', 'parameters': params,
                              'quote_id': 'not-approved', 'confirm_paid': True, 'max_cost_rmb': 2}),
    ]:
        response = client.post(f'/api/projects/{pid}/{endpoint}', json=payload)
        assert response.status_code == 409, response.text
    assert fake_gateway == []
    assert persisted_orders(pid) == {'generation_tasks': [], 'usage_ledger': []}
