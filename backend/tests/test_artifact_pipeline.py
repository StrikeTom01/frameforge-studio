"""Offline artifact delivery integration, NOT evidence of real AI generation.

Only DNS/public-IP resolution and outbound HTTP are simulated. Production quote,
submit, status, _download, FFmpeg validation, DB projection and /media serving
execute unchanged against disposable test storage. MP4 bytes are generated
locally by FFmpeg. No remote provider, real credential or billable call is used.

2026-11-20 focused validation with test_restart_defaults.py:
10 passed, 1 dependency deprecation warning, 2.60s, exit 0.
This covers recovery of committed queued orders and HTML-to-valid-MP4 polling
without resubmission. Real AI quality, live gateway compatibility/billing and
OS process-crash durability remain outside this offline integration.
"""
import hashlib
import json
import socket
import subprocess
import uuid

import httpx
import imageio_ffmpeg
import pytest

from backend.app.main import MEDIA_DIR
from backend.app.p3.repository import connect
from backend.tests.test_real_workflow import approved_project, client
from backend.tests.test_reference_security import quote_order


class VideoStream(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        for offset in range(0, len(self.data), 127):
            yield self.data[offset:offset + 127]


@pytest.fixture
def artifact_gateway(monkeypatch, tmp_path, offline_boundary):
    source = tmp_path / 'offline-ffmpeg-fixture.mp4'
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi',
        '-i', 'color=c=blue:s=256x256:r=24:d=1', '-c:v', 'libx264',
        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(source),
    ], check=True, capture_output=True, timeout=30)
    video = source.read_bytes()
    assert len(video) > 32
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-artifact-test-only')
    # Keep the real downloader and mounted StaticFiles on the same disposable
    # root already selected by conftest before importing the application.
    monkeypatch.setenv('FRAMEFORGE_DATA', str(MEDIA_DIR.parent))
    remote_id = 'qa-offline-artifact-' + uuid.uuid4().hex
    cdn_url = 'https://artifact.example.invalid/output.mp4?signature=qa-only'
    artifact_url = '/media/generated/minimax-' + hashlib.sha256(remote_id.encode()).hexdigest()[:32] + '.mp4'
    state = {'requests': [], 'dns': [], 'video': video, 'content': video,
             'final': True, 'remote_id': remote_id, 'artifact_url': artifact_url}

    def dns(host, port, *args, **kwargs):
        assert host == 'artifact.example.invalid' and port == 443
        state['dns'].append((host, port))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))]

    monkeypatch.setattr(socket, 'getaddrinfo', dns)

    def handle(request):
        state['requests'].append(request)
        if request.url.host == 'artifact.example.invalid':
            assert str(request.url) == cdn_url
            assert request.method == 'GET'
            assert 'authorization' not in request.headers
            assert 'cookie' not in request.headers
            # Even HTML deliberately claims to be video: inspect actual bytes.
            return httpx.Response(200, headers={'Content-Type': 'video/mp4'},
                                  stream=VideoStream(state['content']))
        assert request.url.host == 'ningke.token6688.com'
        assert request.headers['authorization'] == 'Bearer qa-artifact-test-only'
        assert 'qa-artifact-test-only' not in request.content.decode()
        if request.url.path == '/v1/pricing-estimate':
            assert request.method == 'POST'
            return httpx.Response(200, json={'data': {'effective_total_rmb': 1,
                'max_effective_total_rmb': 2, 'required_freeze_rmb': 2}})
        if request.url.path == '/v1/media/generate':
            assert request.method == 'POST'
            assert len(json.loads(request.content)['client_request_id']) == 64
            return httpx.Response(200, json={'code': 200, 'data': {'task_id': remote_id}},
                                  headers={'X-Request-Id': 'qa-artifact-submit'})
        if request.url.path == f'/v1/tasks/{remote_id}':
            assert request.method == 'GET'
            return httpx.Response(200, json={'id': remote_id, 'is_final': state['final'],
                'status': 'completed' if state['final'] else 'processing', 'output_url': cdn_url})
        pytest.fail(f'Unexpected fake HTTP operation: {request.method} {request.url.path}')

    original_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs.update(transport=httpx.MockTransport(handle), trust_env=False, mounts={})
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', fake_client)
    return state


def create_order(state):
    pid = approved_project()
    body = quote_order(pid, {'prompt': 'Offline fixture, not AI-generated video'})
    assert [request.url.path for request in state['requests']] == ['/v1/pricing-estimate']
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert created.status_code == 201, created.text
    assert created.json()['status'] == 'submitted'
    assert created.json()['provider_job_id'] == state['remote_id']
    assert [request.url.path for request in state['requests']] == [
        '/v1/pricing-estimate', '/v1/pricing-estimate', '/v1/media/generate']
    assert state['dns'] == []
    return pid, created.json()['id']


def assert_delivered(pid, task_id, response, state):
    assert response.status_code == 200, response.text
    task = response.json()
    assert task['status'] == 'completed'
    assert task['request_id'] == 'qa-artifact-submit'
    assert task['result']['artifact_url'] == state['artifact_url']
    assert 'artifact.example.invalid' not in response.text
    assert 'qa-artifact-test-only' not in response.text
    path = MEDIA_DIR / state['artifact_url'].removeprefix('/media/')
    assert path.is_file()
    assert path.read_bytes() == state['video']
    assert not path.with_suffix('.part').exists()

    project = client.get(f'/api/projects/{pid}')
    assert project.status_code == 200, project.text
    assets = project.json()['assets']
    assert len(assets) == 1
    assert assets[0]['url'] == state['artifact_url']
    assert assets[0]['media_type'] == 'video/mp4'
    assert assets[0]['size_bytes'] == len(state['video'])
    served = client.get(assets[0]['url'])
    assert served.status_code == 200
    assert served.headers['content-type'].startswith('video/mp4')
    assert served.content == state['video']
    assert hashlib.sha256(served.content).digest() == hashlib.sha256(path.read_bytes()).digest()
    with connect() as db:
        ledger = db.execute('SELECT * FROM usage_ledger WHERE task_id=?', (task_id,)).fetchone()
        assert ledger['status'] == 'completed'
        assert ledger['actual_cost_usd'] is None, 'Offline integration cannot claim a real billing amount'
        assert db.execute('SELECT COUNT(*) FROM assets WHERE project_id=?', (pid,)).fetchone()[0] == 1

    # Reopening/refreshing a completed order must not download or submit again.
    count = len(state['requests'])
    again = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert again.status_code == 200 and again.json()['status'] == 'completed'
    assert len(state['requests']) == count
    assert len(client.get(f'/api/projects/{pid}').json()['assets']) == 1
    assert sum(request.url.path == '/v1/media/generate' for request in state['requests']) == 1


def test_offline_quote_submit_query_download_asset_and_media_bytes(artifact_gateway):
    state = artifact_gateway
    pid, task_id = create_order(state)
    state['final'] = False
    pending = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert pending.status_code == 200 and pending.json()['status'] == 'running'
    assert state['dns'] == []
    assert client.get(f'/api/projects/{pid}').json()['assets'] == []
    state['final'] = True
    completed = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert_delivered(pid, task_id, completed, state)
    assert state['dns'] == [('artifact.example.invalid', 443)]
    assert [request.url.path for request in state['requests']] == [
        '/v1/pricing-estimate', '/v1/pricing-estimate', '/v1/media/generate',
        f'/v1/tasks/{state["remote_id"]}', f'/v1/tasks/{state["remote_id"]}', '/output.mp4']


def test_html_download_never_succeeds_and_valid_retry_only_polls_original_order(artifact_gateway):
    state = artifact_gateway
    pid, task_id = create_order(state)
    state['content'] = b'<html><body>Gateway error, definitely not an MP4 video</body></html>'
    response = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert response.status_code == 200, response.text
    task = response.json()
    assert task['status'] == 'submitted', 'Invalid bytes must stay eligible for polling, never completed'
    assert task['provider_job_id'] == state['remote_id']
    assert task['attempt'] == 1
    assert task['errors'][-1]['code'] == 'INVALID_VIDEO'
    assert not task['result']
    path = MEDIA_DIR / state['artifact_url'].removeprefix('/media/')
    assert not path.exists()
    assert not path.with_suffix('.part').exists()
    assert client.get(state['artifact_url']).status_code == 404
    assert client.get(f'/api/projects/{pid}').json()['assets'] == []
    with connect() as db:
        row = db.execute('SELECT status,result_json FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
        assert row['status'] == 'submitted' and json.loads(row['result_json']) == {}
        assert db.execute('SELECT status FROM usage_ledger WHERE task_id=?', (task_id,)).fetchone()[0] == 'submitted'

    state['content'] = state['video']
    response = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert_delivered(pid, task_id, response, state)
    assert state['dns'] == [('artifact.example.invalid', 443)] * 2
    assert sum(request.url.path == '/output.mp4' for request in state['requests']) == 2
