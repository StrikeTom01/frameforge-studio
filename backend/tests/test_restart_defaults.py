"""Independent restart/default regressions; fake providers and disposable DB only.

Fault injection stops execution after the order/ledger commit, or reconstructs
the persisted state at receipt loss. Startup invokes the production recovery
entry point with volatile quote/lock state discarded. No OS process is killed.
Hard gates: no automatic paid resubmit, stable idempotency, public serialization,
and every committed interrupted order has an explicit recovery path. Unknown
acceptance is reconciliation_required, not permission to invoke submit again.
Actual OS-death windows are covered by test_p3_process_durability.py.

2026-11-20 focused result: 6 passed / 2 failed, exit 1, 1.86s.
Both failures: persisted queued order excluded from startup/manual recovery.
Replay uses cleared volatile quote state to model restart; provider never runs.
"""
import asyncio
import datetime as dt
import json

import pytest

from backend.app.p3 import connection, service
from backend.app.p3.repository import connect
from backend.tests.test_real_workflow import approved_project, client, fake_gateway, order
from backend.tests.test_reference_security import gateway, quote_order


def reset_volatile_state(monkeypatch):
    monkeypatch.setattr(connection, 'quotes', {})
    monkeypatch.setattr(service, '_refresh_locks', {})
    monkeypatch.delenv('FRAMEFORGE_TASK_RECOVERY_AGE_SECONDS', raising=False)


@pytest.mark.parametrize('overrides,expected', [
    ({}, {'duration': '4', 'resolution': '768p', 'mode': 'text-to-video', 'aspect_ratio': '3:4'}),
    ({'resolution': '2k'}, {'duration': '4', 'resolution': '2k', 'mode': 'text-to-video', 'aspect_ratio': '3:4'}),
    ({'duration_sec': 12, 'resolution': '2k', 'aspect_ratio': '9:16'},
     {'duration': '12', 'resolution': '2k', 'mode': 'text-to-video', 'aspect_ratio': '9:16'}),
])
def test_real_defaults_and_overrides_match_quote_despite_saved_preview_settings(gateway, overrides, expected):
    pid = approved_project()
    with connect() as db:
        db.execute("UPDATE projects SET aspect_ratio='3:4' WHERE id=?", (pid,))
    settings = client.put(f'/api/projects/{pid}/generation-settings', json={'duration_sec': 1, 'resolution': '360P'})
    assert settings.status_code == 200, settings.text
    body = quote_order(pid, {'prompt': 'Server defaults remain stable', **overrides})
    # Changing local preview preferences does not change an approved real order.
    settings = client.put(f'/api/projects/{pid}/generation-settings', json={'duration_sec': 8, 'resolution': '720P'})
    assert settings.status_code == 200, settings.text
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert created.status_code == 201, created.text
    assert created.json()['status'] == 'submitted'
    assert [request.url.path for request in gateway] == ['/v1/pricing-estimate', '/v1/pricing-estimate', '/v1/media/generate']
    assert [json.loads(request.content)['params'] for request in gateway] == [expected] * 3


@pytest.mark.parametrize('has_remote_id', [False, True])
@pytest.mark.parametrize('timestamp_age', ['recent', 'old'])
def test_startup_recovery_reloads_public_state_without_resubmitting(fake_gateway, monkeypatch, has_remote_id, timestamp_age):
    pid = approved_project()
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=order(pid))
    assert created.status_code == 201, created.text
    task = created.json()
    original_key = next(call[1] for call in fake_gateway if call[0] == 'submit')
    previous_timestamp = ('2000-01-01T00:00:00+00:00' if timestamp_age == 'old' else
                          (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)).isoformat(timespec='seconds'))
    # A future lease from the dead single-process predecessor is also orphaned.
    lease_until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)).isoformat(timespec='seconds')
    with connect() as db:
        # Reconstruct a process exit before the remote acceptance receipt was
        # persisted, or while polling a job whose ID was already persisted.
        db.execute('UPDATE generation_tasks SET status=?,provider_job_id=?,lease_until=?,updated_at=? WHERE id=?',
                   ('running', 'qa-boundary-remote' if has_remote_id else None,
                    lease_until, previous_timestamp, task['id']))
        db.execute("UPDATE usage_ledger SET status='running' WHERE task_id=?", (task['id'],))
    reset_volatile_state(monkeypatch)
    fake_gateway.clear()
    service.recover_stale_tasks()
    assert fake_gateway == [], 'Startup recovery must never create a paid submission'
    response = client.get(f'/api/projects/{pid}/generation-tasks/{task["id"]}')
    assert response.status_code == 200, response.text
    restored = response.json()
    assert restored['status'] == ('submitted' if has_remote_id else 'reconciliation_required')
    assert restored['idempotency_key'] == original_key
    assert restored['lease_until'] is None
    assert restored['attempt'] == 1
    assert 'parameters_json' not in restored
    assert all(not key.startswith('_') for key in restored['parameters'])
    if not has_remote_id:
        assert restored['updated_at'] != previous_timestamp
        assert restored['errors'][-1]['code'] == 'RECONCILIATION_REQUIRED'
        assert restored['can_retry'] is False
        with connect() as db:
            assert db.execute('SELECT status FROM usage_ledger WHERE task_id=?', (task['id'],)).fetchone()[0] == 'reconciliation_required'
    endpoint = 'refresh' if has_remote_id else 'retry'
    resumed = client.post(f'/api/projects/{pid}/generation-tasks/{task["id"]}/{endpoint}')
    if has_remote_id:
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()['provider_job_id'] == 'qa-boundary-remote'
        assert fake_gateway == [('status', 'qa-boundary-remote')]
    else:
        assert resumed.status_code == 409, resumed.text
        assert fake_gateway == [], 'Unknown acceptance must not call submit, even with the same key'
        assert client.get(f'/api/projects/{pid}/generation-tasks/{task["id"]}').json()['idempotency_key'] == original_key


def test_recovery_without_remote_id_returns_updated_errors_lease_and_timestamp(fake_gateway):
    pid = approved_project()
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=order(pid))
    task_id = created.json()['id']
    with connect() as db:
        db.execute("UPDATE generation_tasks SET status='running',provider_job_id=NULL,lease_until=?,updated_at=? WHERE id=?",
                   ('2000-01-01T00:10:00+00:00', '2000-01-01T00:00:00+00:00', task_id))
    fake_gateway.clear()
    response = client.post(f'/api/projects/{pid}/generation-tasks/recover')
    assert response.status_code == 200, response.text
    restored = response.json()['tasks'][0]
    assert restored['status'] == 'reconciliation_required'
    assert restored['lease_until'] is None
    assert restored['errors'][-1]['code'] == 'RECONCILIATION_REQUIRED'
    assert restored['can_retry'] is False
    assert restored['updated_at'] != '2000-01-01T00:00:00+00:00'
    assert restored == client.get(f'/api/projects/{pid}/generation-tasks/{task_id}').json()
    assert 'parameters_json' not in restored
    assert all(not key.startswith('_') for key in restored['parameters'])
    assert fake_gateway == []


@pytest.mark.parametrize('recovery', ['startup', 'manual'])
@pytest.mark.parametrize('timestamp_age', ['recent', 'old'])
def test_committed_queued_order_survives_crash_before_execute(fake_gateway, monkeypatch, recovery, timestamp_age):
    pid = approved_project()
    body = order(pid)

    class SimulatedProcessExit(BaseException):
        pass

    async def crash_before_execute(self, task_id, provider):
        with connect() as db:
            row = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
            assert row['status'] == 'queued' and row['attempt'] == 0
            assert db.execute('SELECT COUNT(*) FROM usage_ledger WHERE task_id=?', (task_id,)).fetchone()[0] == 1
        raise SimulatedProcessExit()

    from backend.app.p3.domain import GenerationTaskCreate
    with monkeypatch.context() as fault:
        fault.setattr(service.GenerationTaskService, '_execute', crash_before_execute)
        with pytest.raises(SimulatedProcessExit):
            asyncio.run(service.GenerationTaskService().create(pid, GenerationTaskCreate(**body)))

    with connect() as db:
        row = db.execute('SELECT * FROM generation_tasks WHERE project_id=?', (pid,)).fetchone()
        task_id, original_key = row['id'], row['idempotency_key']
        if timestamp_age == 'old':
            db.execute('UPDATE generation_tasks SET updated_at=? WHERE id=?', ('2000-01-01T00:00:00+00:00', task_id))
        else:
            # Keep the actual creation timestamp: no aging/waiting workaround.
            age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(row['updated_at'])
            assert dt.timedelta(0) <= age < dt.timedelta(seconds=300)
    reset_volatile_state(monkeypatch)
    fake_gateway.clear()
    if recovery == 'startup':
        service.recover_stale_tasks()
    else:
        response = client.post(f'/api/projects/{pid}/generation-tasks/recover')
        assert response.status_code == 200, response.text
    assert fake_gateway == [], 'Recovery must await explicit retry rather than silently submit'
    restored = client.get(f'/api/projects/{pid}/generation-tasks/{task_id}').json()
    resumed = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/retry')
    assert restored['status'] == 'retryable_failed', (
        f'Committed order stranded as {restored["status"]}; explicit retry returned '
        f'{resumed.status_code}: {resumed.text}')
    assert restored['attempt'] == 0
    assert restored['lease_until'] is None
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()['status'] == 'submitted'
    submissions = [call for call in fake_gateway if call[0] == 'submit']
    assert submissions == [('submit', original_key, 1)]


@pytest.mark.parametrize('attempt', [0, 1])
def test_legacy_orders_without_phase_evidence_fail_closed_after_an_attempt(fake_gateway, monkeypatch, attempt):
    pid = approved_project()
    task = client.post(f'/api/projects/{pid}/generation-tasks', json=order(pid)).json()
    # 'legacy' is the additive migration default, not evidence of non-submission.
    with connect() as db:
        db.execute("UPDATE generation_tasks SET submission_phase='legacy',status=?,attempt=?,provider_job_id=NULL WHERE id=?",
                   ('queued' if attempt == 0 else 'retryable_failed', attempt, task['id']))
    reset_volatile_state(monkeypatch)
    fake_gateway.clear()
    service.recover_stale_tasks()
    result = client.get(f'/api/projects/{pid}/generation-tasks/{task["id"]}').json()
    assert result['status'] == ('retryable_failed' if attempt == 0 else 'reconciliation_required')
    assert result['can_retry'] is (attempt == 0)
    assert result['idempotency_key'] == task['idempotency_key']
    assert fake_gateway == []
    if attempt:
        assert client.post(f'/api/projects/{pid}/generation-tasks/{task["id"]}/retry').status_code == 409
        assert fake_gateway == []
