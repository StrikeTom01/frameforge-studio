"""API smoke tests; run with: pytest backend/tests -q"""
import os
import sqlite3
from pathlib import Path
from fastapi.testclient import TestClient  # noqa: E402
from backend.app.main import DB, app  # noqa: E402

client = TestClient(app)


def test_health_and_seed():
    assert client.get('/api/health').json()['ai_video_enabled'] is False
    assert len(client.get('/api/projects').json()) == 1


def test_workspace_preferences_roundtrip_and_actual_provider_capabilities():
    created = client.post('/api/projects', json={
        'title': '参数持久化', 'concept': '测试保存的视频创作参数', 'aspect_ratio': '9:16',
        'generation_settings': {'duration_sec': 2, 'resolution': '360P'},
    })
    assert created.status_code == 201, created.text
    pid = created.json()['id']
    assert client.get(f'/api/projects/{pid}').json()['generation_settings']['duration_sec'] == 2
    updated = client.put(f'/api/projects/{pid}/generation-settings', json={'duration_sec': 3, 'resolution': '480P'})
    assert updated.status_code == 200, updated.text
    assert client.get(f'/api/projects/{pid}').json()['generation_settings']['resolution'] == '480P'
    assert client.put(f'/api/projects/{pid}/generation-settings', json={'duration_sec': 99, 'resolution': '360P'}).status_code == 422
    caps = client.get('/api/providers/capabilities').json()
    local = next(p for p in caps['providers'] if p['name'] == 'mock-dry-run')
    assert local['output_kinds'] == ['video']
    assert local['enabled'] is True and local['external'] is False


def test_workflow_runs_can_be_recovered_when_reopening_project():
    pid = client.post('/api/projects', json={'title': '恢复工作流', 'concept': '重新打开后恢复人工审核'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock'}).json()
    listing = client.get(f'/api/projects/{pid}/runs')
    assert listing.status_code == 200, listing.text
    assert listing.json()['runs'][0]['id'] == run['id']
    assert listing.json()['runs'][0]['state']['pending_approval']['target_type'] == 'script'
    assert client.get('/api/projects/missing-project/runs').status_code == 404


def test_workflow_outputs_reach_the_editable_project_and_stale_approval_is_blocked():
    pid = client.post('/api/projects', json={'title': '可编辑结果', 'concept': '星空下的工作室'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock'}).json()
    project = client.get(f'/api/projects/{pid}').json()
    assert project['status'] == 'script_review'
    assert 'Mock Provider' in project['script']
    for target in ('script', 'design'):
        pending = run['state']['pending_approval']
        assert pending['target_type'] == target
        assert client.post(f'/api/projects/{pid}/approvals', json={'run_id': run['id'], **pending, 'decision': 'approved'}).status_code == 200
        run = client.post(f'/api/projects/{pid}/runs/{run["id"]}/resume', json={}).json()
    project = client.get(f'/api/projects/{pid}').json()
    assert len(project['shots']) == 4
    pending = run['state']['pending_approval']
    client.patch(f'/api/projects/{pid}/shots/{project["shots"][0]["id"]}', json={'camera': '测试运镜修改'})
    assert client.post(f'/api/projects/{pid}/approvals', json={'run_id': run['id'], **pending, 'decision': 'approved'}).status_code == 409
    assert client.post(f'/api/projects/{pid}/runs/{run["id"]}/resume', json={}).status_code == 409


def test_saved_generation_parameters_control_the_actual_artifact():
    pid = client.post('/api/projects', json={'title': '样片参数', 'concept': '参数需要真正影响输出', 'aspect_ratio': '9:16', 'generation_settings': {'duration_sec': 2, 'resolution': '480P'}}).json()['id']
    client.post(f'/api/projects/{pid}/script/demo')
    client.post(f'/api/projects/{pid}/script/approve')
    client.post(f'/api/projects/{pid}/storyboard/approve')
    task = client.post(f'/api/projects/{pid}/generation-tasks', json={'kind': 'video', 'mode': 'dry_run', 'parameters': {'shots': [{'title': '参数测试', 'duration_sec': 30}]}}).json()
    assert task['status'] == 'dry_run', task
    assert task['result']['duration_sec'] == 2
    assert (task['result']['width'], task['result']['height']) == (480, 854)
    assert client.get(task['result']['poster_url']).status_code == 200
    assert client.get(f'/api/projects/{pid}').json()['assets'][0]['size_bytes'] > 0


def test_manual_approvals_keep_immutable_content_history():
    pid = client.post('/api/projects', json={'title': '人工版本', 'concept': '保留人工修改和审批历史'}).json()['id']
    first = '第一版用户剧本：主角走进工作室，开始绘制一幅星空。'
    second = '第二版用户剧本：主角离开工作室，在山顶观察真实的星空。'
    client.put(f'/api/projects/{pid}/script', json={'script': first})
    client.put(f'/api/projects/{pid}/script', json={'script': second})
    client.post(f'/api/projects/{pid}/script/approve')
    client.post(f'/api/projects/{pid}/storyboard/approve')
    versions = client.get(f'/api/projects/{pid}/versions').json()
    assert {first, second}.issubset({v['content'] for v in versions['script_versions']})
    manual = [a for a in versions['approvals'] if a['run_id'] is None]
    assert {a['target_type'] for a in manual} == {'script', 'storyboard'}
    assert all(a['target_version_id'] in {v['id'] for v in versions['script_versions'] + versions['shot_versions']} for a in manual)


def test_missing_legacy_projection_is_repaired_without_overwriting_user_edits():
    from backend.app.workspace import repair_workflow_projections
    pid = client.post('/api/projects', json={'title': '旧记录修复', 'concept': '旧工作流的剧本必须能打开'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock'}).json()
    with sqlite3.connect(DB) as db:
        db.execute("UPDATE projects SET script='',status='draft' WHERE id=?", (pid,))
    assert repair_workflow_projections() == 1
    assert client.get(f'/api/projects/{pid}').json()['script'] == run['state']['script_text']
    assert repair_workflow_projections() == 0
    edited = '用户的新剧本内容，不能被历史工作流的规则输出覆盖。'
    client.put(f'/api/projects/{pid}/script', json={'script': edited})
    repair_workflow_projections()
    assert client.get(f'/api/projects/{pid}').json()['script'] == edited


def test_project_lifecycle():
    r=client.post('/api/projects',json={'title':'测试短片','concept':'一只会写诗的机器人寻找日出','genre':'动画短片','visual_style':'二维插画','aspect_ratio':'9:16'})
    assert r.status_code == 201, r.text
    project = r.json(); pid = project['id']
    assert project['status'] == 'draft'
    assert client.post(f'/api/projects/{pid}/script/approve').status_code == 409
    r=client.post(f'/api/projects/{pid}/script/demo')
    assert r.status_code == 200
    assert r.json()['status'] == 'script_review'
    assert '固定规则模板' in r.json()['script']
    r=client.put(f'/api/projects/{pid}/script',json={'script':'这是用户自己修改和确认的剧本，第一场发生在凌晨的城市广场。'})
    assert r.status_code == 200
    r=client.post(f'/api/projects/{pid}/script/approve')
    assert r.status_code == 200
    assert r.json()['status'] == 'storyboard_review'
    assert len(r.json()['shots'])==4
    shot = r.json()['shots'][0]
    r=client.patch(f'/api/projects/{pid}/shots/{shot["id"]}',json={'duration_sec':8,'camera':'环绕镜头'})
    assert r.status_code == 200
    assert r.json()['shots'][0]['duration_sec'] == 8
    r=client.post(f'/api/projects/{pid}/storyboard/approve')
    assert r.status_code == 200
    assert r.json()['status'] == 'ready_for_generation'
    assert client.post(f'/api/projects/{pid}/storyboard/approve').status_code==409
    assert client.delete(f'/api/projects/{pid}').status_code==204
    assert client.get(f'/api/projects/{pid}').status_code==404


def test_brief_change_resets_downstream():
    pid=client.post('/api/projects',json={'title':'短片','concept':'森林里的奇妙火车'}).json()['id']
    client.post(f'/api/projects/{pid}/script/demo')
    client.post(f'/api/projects/{pid}/script/approve')
    p=client.patch(f'/api/projects/{pid}',json={'concept':'城市里的奇妙火车'}).json()
    assert p['status']=='draft' and p['shots']==[] and p['script']==''


def test_asset_size_type_validation():
    pid=client.post('/api/projects',json={'title':'素材','concept':'雨中的小镇'}).json()['id']
    bad=client.post(f'/api/projects/{pid}/assets',files={'file':('evil.html',b'<b>test</b>','text/html')})
    assert bad.status_code==415
    good=client.post(f'/api/projects/{pid}/assets',files={'file':('nice.png',b'\x89PNG\r\n\x1a\n','image/png')})
    assert good.status_code==201
    assert len(good.json()['assets'])==1


def test_user_script_import_creates_reviewable_version():
    pid = client.post('/api/projects', json={'title': '导入剧本', 'concept': '一个可以导入文件的短片'}).json()['id']
    imported = client.post(f'/api/projects/{pid}/script/import', files={
        'file': ('episode-01.fountain', b'TITLE: THE NIGHT\n\nINT. CAFE - NIGHT\nA robot waits for sunrise.', 'text/plain'),
    })
    assert imported.status_code == 200, imported.text
    payload = imported.json()
    assert payload['status'] == 'script_review'
    assert 'A robot waits' in payload['script']
    assert payload['shots'] == []
    assert 'episode-01.fountain' in payload['events'][0]['message']
    unsupported = client.post(f'/api/projects/{pid}/script/import', files={
        'file': ('script.docx', b'not parsed here', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    })
    assert unsupported.status_code == 415


def test_noop_project_patch_preserves_storyboard():
    pid=client.post('/api/projects',json={'title':'短片','concept':'森林里的奇妙火车'}).json()['id']
    client.post(f'/api/projects/{pid}/script/demo')
    p=client.post(f'/api/projects/{pid}/script/approve').json()
    same=client.patch(f'/api/projects/{pid}',json={
        'title':p['title'],'concept':p['concept'],'genre':p['genre'],
        'visual_style':p['visual_style'],'aspect_ratio':p['aspect_ratio']}).json()
    assert same['status']=='storyboard_review'
    assert len(same['shots'])==4
    assert same['revision']==p['revision']


def test_unchanged_script_does_not_invalidate_approved_shots():
    pid=client.post('/api/projects',json={'title':'剧本','concept':'小星球上有一家花店'}).json()['id']
    p=client.post(f'/api/projects/{pid}/script/demo').json()
    p=client.post(f'/api/projects/{pid}/script/approve').json()
    same=client.put(f'/api/projects/{pid}/script',json={'script':p['script']}).json()
    assert same['status']=='storyboard_review'
    assert len(same['shots'])==4
    assert same['revision']==p['revision']


def test_p2_mock_workflow_hitl_resume_and_versions():
    pid = client.post('/api/projects', json={'title': 'P2 工作流', 'concept': '一盏灯在海边等待归人'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock', 'run_id': 'p2-run-test-001'})
    assert run.status_code == 201, run.text
    first = run.json()
    assert first['status'] == 'waiting_approval'
    pending = first['state']['pending_approval']
    assert pending['target_type'] == 'script'
    repeat = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock', 'run_id': 'p2-run-test-001'})
    assert repeat.status_code == 201
    assert repeat.json()['id'] == first['id']

    approval = client.post(f'/api/projects/{pid}/approvals', json={
        'run_id': first['id'], 'target_type': 'script', 'target_version_id': pending['target_version_id'], 'decision': 'approved',
    })
    assert approval.status_code == 200, approval.text
    design = client.post(f'/api/projects/{pid}/runs/{first["id"]}/resume', json={}).json()
    assert design['status'] == 'waiting_approval'
    design_pending = design['state']['pending_approval']
    assert design_pending['target_type'] == 'design'

    rejected = client.post(f'/api/projects/{pid}/approvals', json={
        'run_id': first['id'], 'target_type': 'design', 'target_version_id': design_pending['target_version_id'], 'decision': 'rejected', 'reason': '请补充角色动机',
    })
    assert rejected.status_code == 200
    regenerated = client.post(f'/api/projects/{pid}/runs/{first["id"]}/resume', json={}).json()
    assert regenerated['status'] == 'waiting_approval'
    assert regenerated['state']['pending_approval']['target_type'] == 'design'
    assert regenerated['state']['pending_approval']['target_version_id'] != design_pending['target_version_id']

    design_approved = client.post(f'/api/projects/{pid}/approvals', json={
        'run_id': first['id'], 'target_type': 'design', 'target_version_id': regenerated['state']['pending_approval']['target_version_id'], 'decision': 'approved',
    })
    assert design_approved.status_code == 200
    storyboard = client.post(f'/api/projects/{pid}/runs/{first["id"]}/resume', json={}).json()
    assert storyboard['status'] == 'waiting_approval'
    assert storyboard['state']['pending_approval']['target_type'] == 'storyboard'
    final_approval = client.post(f'/api/projects/{pid}/approvals', json={
        'run_id': first['id'], 'target_type': 'storyboard', 'target_version_id': storyboard['state']['pending_approval']['target_version_id'], 'decision': 'approved',
    })
    assert final_approval.status_code == 200
    completed = client.post(f'/api/projects/{pid}/runs/{first["id"]}/resume', json={}).json()
    assert completed['status'] == 'succeeded'
    versions = client.get(f'/api/projects/{pid}/versions').json()
    assert versions['script_versions']
    assert versions['character_versions']
    assert versions['scene_versions']
    assert versions['shot_versions']
    assert len(versions['approvals']) == 4


def test_p3_dry_run_generation_is_idempotent_and_cost_safe():
    pid = client.post('/api/projects', json={'title': 'P3 任务', 'concept': '云上的小屋等待一场雨'}).json()['id']
    run = client.post(f'/api/projects/{pid}/runs', json={'mode': 'mock', 'run_id': 'p3-run-test-001'}).json()
    for target in ('script', 'design', 'storyboard'):
        pending = run['state']['pending_approval']
        assert pending['target_type'] == target
        approved = client.post(f'/api/projects/{pid}/approvals', json={
            'run_id': run['id'], 'target_type': target, 'target_version_id': pending['target_version_id'], 'decision': 'approved',
        })
        assert approved.status_code == 200
        run = client.post(f'/api/projects/{pid}/runs/{run["id"]}/resume', json={}).json()
    assert run['status'] == 'succeeded'

    task = client.post(f'/api/projects/{pid}/generation-tasks', json={
        'kind': 'video', 'mode': 'dry_run', 'idempotency_key': 'p3-task-test-001', 'estimated_cost_usd': 0,
    })
    assert task.status_code == 201, task.text
    assert task.json()['status'] == 'dry_run'
    assert task.json()['provider_job_id'] is None
    assert task.json()['result']['media_type'] == 'video/mp4'
    assert client.get(task.json()['result']['artifact_url']).status_code == 200
    assert any(asset['media_type'] == 'video/mp4' for asset in client.get(f'/api/projects/{pid}').json()['assets'])
    duplicate = client.post(f'/api/projects/{pid}/generation-tasks', json={
        'kind': 'video', 'mode': 'dry_run', 'idempotency_key': 'p3-task-test-001', 'estimated_cost_usd': 0,
    })
    assert duplicate.status_code == 200
    assert duplicate.json()['id'] == task.json()['id']
    blocked = client.post(f'/api/projects/{pid}/generation-tasks', json={'kind': 'video', 'mode': 'real', 'estimated_cost_usd': 0})
    assert blocked.status_code == 409

    retryable = client.post(f'/api/projects/{pid}/generation-tasks', json={
        'kind': 'image', 'mode': 'dry_run', 'idempotency_key': 'p3-retry-test-001', 'parameters': {'fail_once': True},
    })
    assert retryable.status_code == 201
    assert retryable.json()['status'] == 'retryable_failed'
    assert retryable.json()['attempt'] == 1
    retried = client.post(f'/api/projects/{pid}/generation-tasks/{retryable.json()["id"]}/retry')
    assert retried.status_code == 200
    assert retried.json()['status'] == 'dry_run'
    assert retried.json()['attempt'] == 2

    permanent = client.post(f'/api/projects/{pid}/generation-tasks', json={
        'kind': 'audio', 'mode': 'dry_run', 'idempotency_key': 'p3-fail-test-001', 'parameters': {'always_fail': True}, 'max_attempts': 2,
    })
    assert permanent.json()['status'] == 'failed'
    retry_once = client.post(f'/api/projects/{pid}/generation-tasks/{permanent.json()["id"]}/retry')
    assert retry_once.status_code == 200 and retry_once.json()['attempt'] == 2
    retry_exhausted = client.post(f'/api/projects/{pid}/generation-tasks/{permanent.json()["id"]}/retry')
    assert retry_exhausted.status_code == 409

    with sqlite3.connect(DB) as db:
        db.execute("UPDATE generation_tasks SET status='running', updated_at=? WHERE id=?", ('2000-01-01T00:00:00+00:00', retried.json()['id']))
        db.commit()
    recovered = client.post(f'/api/projects/{pid}/generation-tasks/recover')
    assert recovered.status_code == 200
    assert any(item['id'] == retried.json()['id'] and item['status'] == 'retryable_failed' for item in recovered.json()['tasks'])
