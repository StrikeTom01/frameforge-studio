"""Independent single-shot content approval QA; no paid generation or external IO."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.assist import service
from backend.app.p2.repository import connect
from backend.app.p3.ningke import NingkeVideoProvider

client = TestClient(app)
CONCEPT = '清晨山间湖泊，薄雾与金色阳光，镜头缓慢前推，无人物、无文字。'


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail('Quick content confirmation must not contact any provider')
    monkeypatch.setattr(NingkeVideoProvider, '_request', forbidden)


def body(**extra):
    return {'concept': CONCEPT, 'duration_sec': 4, 'aspect_ratio': '16:9',
            'confirm_content': True, 'request_id': str(uuid4()), **extra}


def counts():
    with connect() as db:
        return {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                for table in ('projects', 'shots', 'script_versions', 'scene_versions', 'design_versions',
                              'shot_versions', 'approvals', 'events', 'quick_project_requests', 'generation_tasks', 'usage_ledger')}


@pytest.mark.parametrize('ratio', ['16:9', '9:16', '1:1', '4:3'])
@pytest.mark.parametrize('duration', [4, 15])
def test_quick_exact_one_shot_and_three_human_approvals_at_revision_one(ratio, duration):
    before = counts()
    data = body(aspect_ratio=ratio, duration_sec=duration)
    result = client.post('/api/quick-projects', json=data)
    assert result.status_code == 201, result.text
    p = result.json()
    assert p['status'] == 'ready_for_generation' and p['revision'] == 1
    assert p['script'] == CONCEPT and p['concept'] == CONCEPT
    assert p['aspect_ratio'] == ratio and len(p['shots']) == 1
    assert p['shots'][0]['duration_sec'] == duration and p['shots'][0]['prompt'] == CONCEPT
    assert p['shots'][0]['status'] == 'approved'
    with connect() as db:
        approvals = [dict(x) for x in db.execute('SELECT * FROM approvals WHERE project_id=?', (p['id'],))]
        assert len(approvals) == 3
        assert {a['target_type'] for a in approvals} == {'script', 'design', 'storyboard'}
        for approval in approvals:
            table = {'script': 'script_versions', 'design': 'design_versions', 'storyboard': 'shot_versions'}[approval['target_type']]
            version = db.execute(f'SELECT * FROM {table} WHERE id=?', (approval['target_version_id'],)).fetchone()
            assert version['project_id'] == p['id'] and version['project_revision'] == 1
            assert version['source_mode'] == 'human'
            assert approval['decision'] == 'approved' and approval['run_id'] is None
        shot_version = db.execute('SELECT data_json FROM shot_versions WHERE project_id=?', (p['id'],)).fetchone()[0]
        assert json.loads(shot_version)['prompt'] == CONCEPT
    after = counts()
    assert after['generation_tasks'] == before['generation_tasks']
    assert after['usage_ledger'] == before['usage_ledger']
    assert after['projects'] == before['projects'] + 1
    assert after['shots'] == before['shots'] + 1


@pytest.mark.parametrize('confirmation', [False, None])
def test_quick_requires_explicit_confirmation_without_any_write(confirmation):
    data = body(confirm_content=False)
    if confirmation is None:
        del data['confirm_content']
    before = counts()
    assert client.post('/api/quick-projects', json=data).status_code == 409
    assert counts() == before


@pytest.mark.parametrize('change', [{'concept': 'short'}, {'concept': ' ' * 20}, {'concept': 'x' * 3001},
    {'duration_sec': 3}, {'duration_sec': 16}, {'aspect_ratio': '2:1'}, {'api_key': 'client-key'},
    {'url': 'https://evil.invalid'}, {'request_id': '../../evil'}, {'confirm_paid': True}])
def test_quick_invalid_inputs_no_partial_write(change):
    before = counts()
    response = client.post('/api/quick-projects', json=body(**change))
    assert response.status_code == 422, response.text
    assert counts() == before


def test_quick_replay_and_payload_conflict():
    data = body()
    first = client.post('/api/quick-projects', json=data)
    assert first.status_code == 201, first.text
    before = counts()
    repeat = client.post('/api/quick-projects', json=data)
    assert repeat.status_code == 201 and repeat.json()['id'] == first.json()['id']
    assert counts() == before
    for change in ({'concept': CONCEPT + '夜晚'}, {'duration_sec': 9}, {'aspect_ratio': '9:16'}):
        assert client.post('/api/quick-projects', json={**data, **change}).status_code == 409
    assert counts() == before


def test_quick_concurrent_duplicate_creates_one_project():
    data = body()
    before = counts()
    def submit(_):
        with TestClient(app) as session:
            return session.post('/api/quick-projects', json=data)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(submit, range(4)))
    assert all(r.status_code == 201 for r in results), [r.text for r in results]
    assert len({r.json()['id'] for r in results}) == 1
    after = counts()
    assert after['projects'] == before['projects'] + 1
    assert after['approvals'] == before['approvals'] + 3


@pytest.mark.parametrize('headers', [{'Origin': 'https://evil.invalid'}, {'Origin': 'null'},
    {'Host': 'evil.invalid'}, {'Sec-Fetch-Site': 'cross-site'}])
def test_quick_local_guard(headers):
    before = counts()
    assert client.post('/api/quick-projects', json=body(), headers=headers).status_code == 403
    assert counts() == before


def test_quick_transaction_rolls_back_midway_failure(monkeypatch):
    original = service.ident
    ids = iter(['qa-rollback-project-' + str(uuid4()), 'qa-collision-shot', 'qa-duplicate-version',
                'qa-scene-' + str(uuid4()), 'qa-design-' + str(uuid4()), 'qa-shot-version-' + str(uuid4())])
    # Insert a synthetic collision in the isolated DB, then provoke failure after project INSERT.
    existing = client.post('/api/quick-projects', json=body()).json()
    with connect() as db:
        db.execute("UPDATE script_versions SET id='qa-duplicate-version' WHERE project_id=?", (existing['id'],))
    before = counts()
    monkeypatch.setattr(service, 'ident', lambda: next(ids, original()))
    with pytest.raises(sqlite3.IntegrityError):
        service.quick_project(service.QuickCreate(**body()))
    assert counts() == before


def test_quick_approval_does_not_authorize_paid_generation_or_change_standard_flow():
    p = client.post('/api/quick-projects', json=body()).json()
    blocked = client.post(f'/api/projects/{p["id"]}/generation-tasks', json={
        'kind': 'video', 'mode': 'real', 'parameters': {'prompt': CONCEPT, 'duration_sec': 4, 'resolution': '768p'}})
    assert blocked.status_code == 409
    assert client.get(f'/api/projects/{p["id"]}/generation-tasks').json()['tasks'] == []
    regular = client.post('/api/projects', json={'title': '标准审核流程', 'concept': CONCEPT}).json()
    assert regular['status'] == 'draft' and regular['shots'] == []
    assert client.post(f'/api/projects/{regular["id"]}/storyboard/approve').status_code == 409
