"""Real SQLite admission races and fake-only quote -> submit reference contracts."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import sqlite3
from uuid import uuid4

import pytest

from backend.tests.test_visual_assets import client, project, character, approve, bind_body, entity, version, image
from backend.app.main import DB
from backend.app.p3 import api, service
from backend.app.p3.ningke import normalize
from backend.app.p3.references import wire_references
from backend.app.visual_assets import application as visual
from backend.app.visual_assets.domain import BindingSave


PRICE = {'estimated_rmb': 1, 'maximum_rmb': 2, 'currency': 'CNY'}


def assert_writer_unlocked():
    # A separate writer must be able to acquire a lock at every simulated external call.
    with sqlite3.connect(DB, timeout=0.1) as db:
        db.execute('BEGIN IMMEDIATE')
        db.rollback()


class FakeProvider:
    name = 'minimax-h3'

    def __init__(self):
        self.estimates = []
        self.submissions = []
        self.before_estimate = None

    async def estimate(self, parameters):
        assert_writer_unlocked()
        if self.before_estimate:
            callback, self.before_estimate = self.before_estimate, None
            callback()
        payload = normalize(parameters)
        payload['params'] = wire_references(parameters, payload['params'], estimate=True)
        self.estimates.append(deepcopy(payload))
        return PRICE.copy()

    async def submit(self, kind, parameters, key, attempt):
        assert_writer_unlocked()
        payload = normalize(parameters)
        payload['params'] = wire_references(parameters, payload['params'])
        self.submissions.append({'kind': kind, 'parameters': deepcopy(parameters), 'payload': payload, 'key': key, 'attempt': attempt})
        return {'status': 'submitted', 'provider_job_id': 'offline-' + str(uuid4())}


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'offline-atomicity-fixture')
    fake = FakeProvider()
    monkeypatch.setattr(api, 'MiniMaxVideoProvider', lambda: fake)
    original = service.provider_for
    monkeypatch.setattr(service, 'provider_for', lambda mode: fake if mode == 'real' else original(mode))
    return fake


def bound_project(mode='reference'):
    p = project(); pid = p['id']; sid = p['shots'][0]['id']
    e, v = character(pid)
    assert approve(pid, v).status_code == 200
    body = bind_body(p, e, v)
    body['character_refs'] = [
        {'entity_id': e['id'], 'version_id': v['id'], 'view': 'back', 'purpose': 'last_frame' if mode == 'first-last' else 'reference'},
        {'entity_id': e['id'], 'version_id': v['id'], 'view': 'front', 'purpose': 'first_frame' if mode == 'first-last' else 'reference'},
    ]
    if mode == 'reference':
        scene = entity(pid, 'scene', '湖岸')
        sv = version(pid, scene, {'main': image(pid, 'yellow')['id']})
        assert approve(pid, sv).status_code == 200
        body['scene_ref'] = {'entity_id': scene['id'], 'version_id': sv['id'], 'view': 'main', 'purpose': 'reference'}
    r = client.put(f'/api/projects/{pid}/shots/{sid}/visual-bindings', json=body)
    assert r.status_code == 200, r.text
    binding = r.json()
    r = client.post(f'/api/projects/{pid}/storyboard/approve')
    assert r.status_code == 200, r.text
    p = r.json()
    refs = binding['references']
    if mode == 'first-last':
        refs = sorted(refs, key=lambda ref: ref['purpose'] != 'first_frame')
    parameters = {'prompt': p['shots'][0]['prompt'], 'duration_sec': 4, 'resolution': '768p', 'mode': mode,
                  'shot_id': sid, 'binding_digest': binding['digest'], 'image_asset_ids': [ref['asset_id'] for ref in refs]}
    return p, binding, parameters, refs


def quote_order(p, parameters):
    r = client.post(f'/api/projects/{p["id"]}/generation-quote', json={'parameters': parameters})
    assert r.status_code == 200, r.text
    return {'kind': 'video', 'mode': 'real', 'parameters': parameters, 'confirm_paid': True,
            'quote_id': r.json()['quote_id'], 'max_cost_rmb': 2}


def replace_binding(p, binding):
    return visual.save_bindings(p['id'], binding['shot_id'], BindingSave(
        expected_revision=p['revision'], expected_binding_version=binding['version'],
        character_refs=[{**binding['character_refs'][0], 'view': 'side_left', 'purpose': 'reference'}]))


def test_binding_change_between_approval_read_and_enqueue_cannot_admit_stale_task(gateway, monkeypatch):
    p, binding, params, _ = bound_project()
    order = quote_order(p, params)
    outcomes = []
    original_prepare = service.prepare_references

    @contextmanager
    def competing_connection():
        db = sqlite3.connect(DB, timeout=0.1)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    monkeypatch.setattr(visual, 'connect', competing_connection)

    def competing_edit():
        try:
            replace_binding(p, binding)
            outcomes.append('committed')
        except sqlite3.OperationalError as error:
            assert 'locked' in str(error)
            outcomes.append('serialized')

    def intercept(project_id, parameters):
        result = original_prepare(project_id, parameters)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(competing_edit).result(timeout=3)
        return result

    monkeypatch.setattr(service, 'prepare_references', intercept)
    r = client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    current = client.get(f'/api/projects/{p["id"]}').json()
    tasks = client.get(f'/api/projects/{p["id"]}/generation-tasks').json()['tasks']
    assert outcomes in (['committed'], ['serialized'])
    if outcomes == ['committed']:
        assert r.status_code == 409, f'Stale admission: {r.status_code}, current revision {current["revision"]}, {r.text}'
        assert not tasks and not gateway.submissions
    else:
        assert r.status_code == 201, r.text
        assert tasks[0]['parameters']['project_revision'] == current['revision']
        # Once admission commits the competing edit may proceed normally.
        replace_binding(p, binding)


@pytest.mark.parametrize('mode', ['reference', 'first-last'])
def test_bound_images_quote_submit_preserve_order_hash_and_idempotency(gateway, mode):
    p, binding, params, refs = bound_project(mode)
    order = quote_order(p, params)
    r = client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    assert r.status_code == 201 and r.json()['status'] == 'submitted', r.text
    task = r.json()
    captured = gateway.submissions[0]
    expected = [f'asset://{ref["asset_id"]}/{ref["sha256"]}' for ref in refs]
    assert captured['parameters']['images'] == task['parameters']['images'] == expected
    frozen = captured['parameters']['_visual_binding']
    assert frozen['digest'] == binding['digest']
    assert [ref['asset_id'] for ref in frozen['references']] == [ref['asset_id'] for ref in refs]
    wire = captured['payload']['params']
    images = wire['images'] + ([wire['end_image_url']] if mode == 'first-last' else [])
    assert [hashlib.sha256(base64.b64decode(value.split(',', 1)[1])).hexdigest() for value in images] == [ref['sha256'] for ref in refs]
    assert len(gateway.estimates) == 2
    assert 'data:' not in str(gateway.estimates)
    replay = client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    assert replay.status_code == 200 and replay.json()['id'] == task['id']
    assert len(gateway.submissions) == 1
    with sqlite3.connect(DB) as db:
        assert db.execute('SELECT COUNT(*) FROM usage_ledger WHERE task_id=?', (task['id'],)).fetchone()[0] == 1


@pytest.mark.parametrize('when', ['before_claim', 'during_estimate'])
def test_revoked_binding_before_external_submit_never_calls_submit(gateway, monkeypatch, when):
    p, binding, params, _ = bound_project()
    order = quote_order(p, params)
    if when == 'before_claim':
        execute = service.GenerationTaskService._execute
        async def intercept(self, task_id, provider):
            replace_binding(p, binding)
            return await execute(self, task_id, provider)
        monkeypatch.setattr(service.GenerationTaskService, '_execute', intercept)
    else:
        gateway.before_estimate = lambda: replace_binding(p, binding)
    r = client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    assert not gateway.submissions, 'Changed binding was sent to external submit'
    assert r.status_code in (201, 409), r.text
    tasks = client.get(f'/api/projects/{p["id"]}/generation-tasks').json()['tasks']
    assert len(tasks) == 1 and tasks[0]['status'] == 'failed'
    assert tasks[0]['errors'][-1]['code'] == 'APPROVAL_CHANGED'


def test_admission_uses_same_transaction_for_binding_resolution(gateway, monkeypatch):
    p, _, params, _ = bound_project()
    order = quote_order(p, params)
    calls = []
    original = visual.resolve_shot_bindings_in_transaction
    def inspect(db, *args, **kwargs):
        calls.append(db.in_transaction)
        return original(db, *args, **kwargs)
    monkeypatch.setattr(visual, 'resolve_shot_bindings_in_transaction', inspect)
    r = client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    assert r.status_code == 201, r.text
    assert calls and all(calls), 'Binding resolution opened a separate autocommit reader'
