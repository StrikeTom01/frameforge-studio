"""Export contracts. Root conftest installs disposable storage and denies network."""
import json
import asyncio
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from uuid import uuid4

import imageio_ffmpeg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.main import app as studio, MEDIA_DIR
from backend.app.p2.repository import connect, ident, now
from backend.app.exports import repository as repo, service
from backend.app.exports.api import router


@asynccontextmanager
async def export_test_lifespan(application):
    """Own this worker's lifetime without starting unrelated provider monitors."""
    repo.init_schema()
    service.recover_interrupted()
    service.start()
    try:
        yield
    finally:
        await asyncio.to_thread(service.stop)


@contextmanager
def export_test_client():
    api = FastAPI(lifespan=export_test_lifespan)
    api.include_router(router, prefix='/api')
    with TestClient(api) as client:
        yield client


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(service, 'schedule', lambda job_id: None)
    with export_test_client() as client:
        # Project-only requests use main's routes without a nested worker lifetime.
        p = TestClient(studio).post('/api/projects', json={'title': 'Export QA', 'concept': 'offline export test'}).json()
        yield client, p['id']


def media(pid, kind='video', color='red', sound=False):
    aid = ident()
    path = MEDIA_DIR / (aid + ('.mp4' if kind == 'video' else '.wav'))
    args = [imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y', '-f', 'lavfi', '-i']
    if kind == 'video':
        args += [f'color=c={color}:s=96x64:r=24:d=1.2']
        if sound:
            args += ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.2', '-c:a', 'aac']
        args += ['-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    else:
        args += ['sine=frequency=880:duration=0.5']
    subprocess.run(args + [str(path)], check=True, capture_output=True, timeout=30)
    with connect() as db:
        db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?)', (aid, pid, path.name, kind + ('/mp4' if kind == 'video' else '/wav'), '/media/' + path.name, path.stat().st_size, now()))
    return aid, path


def save(c, pid, aid, expected=0, **extra):
    return c.post(f'/api/projects/{pid}/exports/versions', json={'expected_version': expected, 'clips': [{'asset_id': aid, 'in_sec': 0.1, 'out_sec': 0.7}], **extra})


def enqueue(c, pid, version, key=None):
    return c.post(f'/api/projects/{pid}/exports/jobs', json={'version': version, 'request_id': key or str(uuid4())})


def test_versions_cas_immutable_and_scoped(setup):
    c, pid = setup
    aid, _ = media(pid)
    first = save(c, pid, aid)
    assert first.status_code == 201, first.text
    assert first.json()['version'] == 1
    assert save(c, pid, aid).status_code == 409
    assert save(c, pid, aid, 1).json()['version'] == 2
    assert c.get(f'/api/projects/{pid}/exports/versions').json()['versions'][1] == first.json()
    other = TestClient(studio).post('/api/projects', json={'title': 'Other', 'concept': 'other project'}).json()['id']
    assert save(c, other, aid).status_code == 422
    assert c.get('/api/projects/missing/exports/versions').status_code == 404


@pytest.mark.parametrize('changes', [
    {'in_sec': -1}, {'out_sec': 5}, {'in_sec': 0.8, 'out_sec': 0.2},
    {'out_sec': 0}, {'url': 'https://example.com/video.mp4'},
])
def test_invalid_trim_and_arbitrary_input_rejected(setup, changes):
    c, pid = setup
    aid, _ = media(pid)
    r = c.post(f'/api/projects/{pid}/exports/versions', json={'expected_version': 0, 'clips': [{'asset_id': aid, 'in_sec': 0, 'out_sec': 0.5, **changes}]})
    assert r.status_code == 422, r.text


def test_missing_audio_and_unsafe_media_rejected(setup):
    c, pid = setup
    aid, path = media(pid)
    path.unlink()
    assert save(c, pid, aid).status_code == 422
    with connect() as db:
        db.execute('UPDATE assets SET url=? WHERE id=?', ('/media/../outside.mp4', aid))
    assert save(c, pid, aid).status_code == 422
    with connect() as db:
        db.execute('UPDATE assets SET url=? WHERE id=?', ('https://example.com/movie.mp4', aid))
    assert save(c, pid, aid).status_code == 422
    audio, _ = media(pid, 'audio')
    assert save(c, pid, audio).status_code == 422


def test_real_render_order_trim_audio_idempotency_and_download(setup):
    c, pid = setup
    red, _ = media(pid, sound=True)
    blue, _ = media(pid, color='blue')
    music, _ = media(pid, 'audio')
    r = save(c, pid, red, clips=[{'asset_id': blue, 'in_sec': 0.2, 'out_sec': 0.7}, {'asset_id': red, 'in_sec': 0.1, 'out_sec': 0.6}], music={'asset_id': music, 'volume': 0.2})
    assert r.status_code == 201, r.text
    key = str(uuid4())
    job = enqueue(c, pid, 1, key).json()
    assert enqueue(c, pid, 1, key).json()['id'] == job['id']
    assert enqueue(c, pid, 99, key).status_code == 409
    service.run_job(job['id'])
    result = c.get(f'/api/projects/{pid}/exports/jobs/{job["id"]}').json()
    assert result['status'] == 'succeeded', result
    assert result['progress'] == 100
    output = repo.output_path(job['id'], result['attempt'])
    decoded = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-xerror', '-i', str(output), '-f', 'null', '-'], capture_output=True, timeout=30)
    assert decoded.returncode == 0, decoded.stderr
    metadata = service.probe(output)
    assert metadata['has_audio'] and abs(metadata['duration'] - 1) < 0.15
    assert metadata['width'] == 1280 and metadata['height'] == 720
    frame = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-ss', '0.2', '-i', str(output), '-frames:v', '1', '-vf', 'scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, timeout=30)
    assert frame.stdout[2] > frame.stdout[0] + 100  # blue is first, despite insertion order
    download = c.get(f'/api/projects/{pid}/exports/jobs/{job["id"]}/download')
    assert download.status_code == 200 and download.content == output.read_bytes()
    service.run_job(job['id'])
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM export_jobs WHERE project_id=?', (pid,)).fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?', (pid,)).fetchone()[0] == 0


def test_changed_media_fails_and_restart_needs_explicit_retry(setup):
    c, pid = setup
    aid, path = media(pid)
    assert save(c, pid, aid).status_code == 201
    job = enqueue(c, pid, 1).json()
    original = path.read_bytes()
    path.write_bytes(b'broken')
    service.run_job(job['id'])
    url = f'/api/projects/{pid}/exports/jobs/{job["id"]}'
    assert c.get(url).json()['status'] == 'failed'
    assert c.get(url + '/download').status_code == 409
    path.write_bytes(original)
    retry = c.post(url + '/retry', json={'expected_attempt': 1})
    assert retry.status_code == 200, retry.text
    assert c.post(url + '/retry', json={'expected_attempt': 1}).json()['attempt'] == 2
    service.recover_interrupted()
    assert c.get(url).json()['status'] == 'interrupted'
    retry = c.post(url + '/retry', json={'expected_attempt': 2})
    assert retry.json()['attempt'] == 3
    service.run_job(job['id'])
    assert c.get(url).json()['status'] == 'succeeded'


def video_task(pid, aid, status='completed', shot_id=None, shot_version=None, revision=1):
    tid = ident()
    with connect() as db:
        url = db.execute('SELECT url FROM assets WHERE id=?', (aid,)).fetchone()[0]
        db.execute('''INSERT INTO generation_tasks(id,project_id,shot_version_id,kind,mode,provider,idempotency_key,status,parameters_json,result_json,created_at,updated_at)
          VALUES(?,?,?,'video','real','offline-fixture',?,?,?,?,?,?)''', (tid, pid, shot_version, tid, status, json.dumps({'shot_id': shot_id, 'project_revision': revision}), json.dumps({'artifact_url': url}), now(), now()))
    return tid


def test_completed_task_and_media_content_are_required(setup):
    c, pid = setup
    aid, path = media(pid)
    tid = video_task(pid, aid, 'running')
    body = {'expected_version': 0, 'clips': [{'task_id': tid, 'in_sec': 0, 'out_sec': 0.5}]}
    url = f'/api/projects/{pid}/exports/versions'
    assert c.post(url, json=body).status_code == 422
    assert save(c, pid, aid).status_code == 422  # cannot bypass through asset id
    with connect() as db:
        db.execute("UPDATE generation_tasks SET status='completed' WHERE id=?", (tid,))
    assert c.post(url, json=body).status_code == 201
    other = TestClient(studio).post('/api/projects', json={'title': 'Other', 'concept': 'other project'}).json()['id']
    assert c.post(f'/api/projects/{other}/exports/versions', json=body).status_code == 422
    path.write_bytes(b'#EXTM3U\nhttp://127.0.0.1:9999/secret.ts\n')
    with connect() as db:
        db.execute('UPDATE assets SET size_bytes=? WHERE id=?', (path.stat().st_size, aid))
    assert save(c, pid, aid, 1).status_code == 422  # playlist disguised as mp4


def test_cas_concurrent_and_worker_claim_once(setup):
    c, pid = setup
    aid, _ = media(pid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: save(c, pid, aid), range(2)))
    assert sorted(r.status_code for r in results) == [201, 409]
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = list(pool.map(lambda _: enqueue(c, pid, 1, key).json(), range(2)))
    assert jobs[0]['id'] == jobs[1]['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: service.run_job(jobs[0]['id']), range(2)))
    result = c.get(f'/api/projects/{pid}/exports/jobs/{jobs[0]["id"]}').json()
    assert result['status'] == 'succeeded' and result['attempt'] == 1


def test_cross_project_audio_job_download_and_future_retry_rejected(setup):
    c, pid = setup
    aid, _ = media(pid)
    other = TestClient(studio).post('/api/projects', json={'title': 'Other', 'concept': 'other project'}).json()['id']
    music, _ = media(other, 'audio')
    assert save(c, pid, aid, music={'asset_id': music, 'volume': 0.2}).status_code == 422
    assert save(c, pid, aid).status_code == 201
    job = enqueue(c, pid, 1).json()
    for suffix in ('', '/download'):
        assert c.get(f'/api/projects/{other}/exports/jobs/{job["id"]}{suffix}').status_code == 404
    assert c.post(f'/api/projects/{pid}/exports/jobs/{job["id"]}/retry', json={'expected_attempt': 99}).status_code == 409


def test_actual_process_death_is_explicitly_recoverable(setup):
    c, pid = setup
    aid, _ = media(pid)
    assert save(c, pid, aid).status_code == 201
    job = enqueue(c, pid, 1).json()
    code = f"import os; from backend.app.exports import service; service.update=lambda *a:os._exit(23); service.run_job({job['id']!r})"
    crash = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=30)
    assert crash.returncode == 23, crash.stderr
    url = f'/api/projects/{pid}/exports/jobs/{job["id"]}'
    assert c.get(url).json()['status'] == 'running'
    restarted = subprocess.run([sys.executable, '-c', 'from backend.app.exports import service; service.recover_interrupted()'], capture_output=True, timeout=30)
    assert restarted.returncode == 0, restarted.stderr
    assert c.get(url).json()['status'] == 'interrupted'
    assert c.get(url + '/download').status_code == 409
    assert c.post(url + '/retry', json={'expected_attempt': 1}).status_code == 200
    rendered = subprocess.run([sys.executable, '-c', f"from backend.app.exports import service; service.run_job({job['id']!r})"], capture_output=True, timeout=30)
    assert rendered.returncode == 0, rendered.stderr
    assert c.get(url).json()['status'] == 'succeeded'


def test_adopted_shots_snapshot_then_render_independently(setup):
    from backend.app.production.repository import init_schema
    from backend.app.production.api import router as production_router
    init_schema()
    c, _ = setup
    production_app = FastAPI(); production_app.include_router(production_router, prefix='/api')
    production = TestClient(production_app)
    p = TestClient(studio).post('/api/quick-projects', json={'concept': '旅人走过晨光照亮的木桥', 'duration_sec': 4, 'confirm_content': True, 'request_id': str(uuid4())}).json()
    pid = p['id']
    url = f'/api/projects/{pid}/exports/versions/from-adoptions'
    assert c.post(url, json={'expected_version': 0}).status_code == 409
    for shot in p['shots']:
        aid, _ = media(pid)
        with connect() as db:
            vid = db.execute('SELECT id FROM shot_versions WHERE project_id=? AND shot_id=? ORDER BY version DESC', (pid, shot['id'])).fetchone()[0]
        tid = video_task(pid, aid, shot_id=shot['id'], shot_version=vid, revision=p['revision'])
        adopted = production.post(f'/api/projects/{pid}/shots/{shot["id"]}/adoptions', json={'task_id': tid, 'asset_id': aid, 'expected_revision': p['revision'], 'expected_shot_version_id': vid, 'expected_adoption_id': None})
        assert adopted.status_code == 200, adopted.text
    snapshot = c.post(url, json={'expected_version': 0})
    assert snapshot.status_code == 201, snapshot.text
    assert len(snapshot.json()['clips']) == len(p['shots'])
    assert len(snapshot.json()['adoptions']) == len(p['shots'])
    assert snapshot.json()['source_mode'] == 'adoption_snapshot'
    assert snapshot.json()['current_adoption_status'] == 'not_asserted'
    with connect() as db:
        db.execute('UPDATE projects SET revision=revision+1 WHERE id=?', (pid,))
    assert c.post(url, json={'expected_version': 1}).status_code == 409
    assert c.get(f'/api/projects/{pid}/exports/adopted').json()['ready'] is False
    assert c.get(f'/api/projects/{pid}/exports/versions').json()['versions'][0] == snapshot.json()
    job = enqueue(c, pid, 1).json()
    service.run_job(job['id'])
    assert c.get(f'/api/projects/{pid}/exports/jobs/{job["id"]}').json()['status'] == 'succeeded'


def test_many_short_clips_do_not_lose_last_clip_to_container_padding(setup):
    c, pid = setup
    blue, _ = media(pid, color='blue')
    red, _ = media(pid, color='red')
    clips = [{'asset_id': aid, 'in_sec': 0, 'out_sec': 0.22} for aid in [blue] * 24 + [red]]
    assert save(c, pid, blue, clips=clips).status_code == 201
    job = enqueue(c, pid, 1).json()
    service.run_job(job['id'])
    result = c.get(f'/api/projects/{pid}/exports/jobs/{job["id"]}').json()
    assert result['status'] == 'succeeded', result
    output = repo.output_path(job['id'], 1)
    duration = service.probe(output)['duration']
    frame = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-ss', str(duration - 0.1), '-i', str(output), '-frames:v', '1', '-vf', 'scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, timeout=30)
    assert len(frame.stdout) == 3 and frame.stdout[0] > frame.stdout[2] + 100


def test_worker_lifecycle_stop_interrupts_ffmpeg_and_allows_explicit_retry(setup):
    c, pid = setup
    aid, _ = media(pid)
    assert save(c, pid, aid).status_code == 201
    job = enqueue(c, pid, 1).json()
    code = f'''
import time
from backend.app.exports import service
service.start()
service.start()
service.schedule({job['id']!r})
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    with service._lifecycle_lock:
        active = bool(service._processes)
    if active:
        break
    time.sleep(0.005)
assert active, 'worker did not launch FFmpeg'
service.stop()
assert not service._processes
service.stop()
'''
    stopped = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=20)
    assert stopped.returncode == 0, stopped.stderr
    url = f'/api/projects/{pid}/exports/jobs/{job["id"]}'
    assert c.get(url).json()['status'] == 'interrupted'
    assert c.post(url + '/retry', json={'expected_attempt': 1}).status_code == 200
    service.run_job(job['id'])
    assert c.get(url).json()['status'] == 'succeeded'


@pytest.mark.parametrize('headers', [
    {'origin': 'https://untrusted.invalid'}, {'sec-fetch-site': 'cross-site'}, {'host': 'untrusted.invalid'},
])
def test_local_access_rejects_cross_site_mutations_without_writes(setup, headers):
    c, pid = setup
    base = f'/api/projects/{pid}/exports'
    for suffix, body in [('/versions', {'expected_version': 0, 'clips': [{'asset_id': 'not-an-asset', 'in_sec': 0, 'out_sec': 1}]}),
                         ('/versions/from-adoptions', {'expected_version': 0}),
                         ('/jobs', {'version': 1, 'request_id': 'forbidden'}),
                         ('/jobs/not-a-job/retry', {'expected_attempt': 1})]:
        response = c.post(base + suffix, json=body, headers=headers)
        assert response.status_code == 403, response.text
    assert c.get(base + '/sources', headers=headers).status_code == 403
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM export_versions WHERE project_id=?', (pid,)).fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM export_jobs WHERE project_id=?', (pid,)).fetchone()[0] == 0


def test_local_access_rejects_non_loopback_client(setup):
    _, pid = setup
    api = FastAPI(); api.include_router(router, prefix='/api')
    remote = TestClient(api, client=('203.0.113.9', 40000))
    base = f'/api/projects/{pid}/exports'
    assert remote.get(base + '/versions').status_code == 403
    assert remote.post(base + '/jobs', json={'version': 1, 'request_id': 'remote'}).status_code == 403
    assert remote.post(base + '/versions/from-adoptions', json={'expected_version': 0}).status_code == 403


def test_standalone_fixture_after_main_lifespan_shutdown(request, monkeypatch):
    """Reproduce full-suite ordering: main exits before this module's fixture starts."""
    from backend.app.p3 import monitor

    async def offline_monitor():
        await asyncio.Event().wait()

    monkeypatch.setattr(monitor, 'monitor_tasks', offline_monitor)
    with TestClient(studio) as main_client:
        assert main_client.get('/api/health').status_code == 200
    assert service._shutdown.is_set()
    client, pid = request.getfixturevalue('setup')
    aid, _ = media(pid)
    saved = save(client, pid, aid)
    assert saved.status_code == 201, saved.text
    job = enqueue(client, pid, 1).json()
    service.run_job(job['id'])
    assert client.get(f'/api/projects/{pid}/exports/jobs/{job["id"]}').json()['status'] == 'succeeded'


def test_serial_export_lifespans_close_workers_and_recover_only_explicitly(monkeypatch):
    monkeypatch.setattr(service, 'schedule', lambda job_id: None)
    p = TestClient(studio).post('/api/projects', json={'title': 'Serial lifecycle QA', 'concept': 'offline serial restart'}).json()
    pid = p['id']
    aid, path = media(pid)
    with export_test_client() as first:
        assert not service._shutdown.is_set()
        first_pool = service._pool
        assert save(first, pid, aid).status_code == 201
        job = enqueue(first, pid, 1).json()
    assert service._shutdown.is_set() and service._pool is None and not service._processes
    with pytest.raises(ValueError, match='导出服务正在停止'):
        service.probe(path)  # Shutdown gate must still reject new FFmpeg work.
    with export_test_client() as second:
        assert not service._shutdown.is_set() and service._pool is not first_pool
        url = f'/api/projects/{pid}/exports/jobs/{job["id"]}'
        assert second.get(url).json()['status'] == 'interrupted'
        assert not repo.output_path(job['id'], 1).exists()
        assert service.probe(path)['has_video']
        assert second.post(url + '/retry', json={'expected_attempt': 1}).status_code == 200
        service.run_job(job['id'])
        assert second.get(url).json()['status'] == 'succeeded'
    assert service._shutdown.is_set() and service._pool is None and not service._processes
