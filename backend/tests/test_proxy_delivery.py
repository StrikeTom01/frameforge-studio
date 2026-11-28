"""Offline CDN fake-IP proxy and original-order recovery security regressions.

The HTTPX client chooses its real proxy transport; only that transport's HTTP
handler is replaced with MockTransport. Thus NO_PROXY routing is exercised
without connecting to any proxy, CDN, gateway or other external address.

2026-11-20 focused result: 31 passed / 3 failed, exit 1, 7.18s.
Retained failures: can_retry remains true after credential/approval/revision
changes, although the retry endpoint returns 409 without invoking a provider.
This is a public eligibility inconsistency, not an observed paid-call bypass.
"""
import asyncio
import socket
import ssl
import subprocess

import httpx
import imageio_ffmpeg
import pytest

from backend.app.p3.providers import MiniMaxVideoProvider, ProviderError
from backend.app.p3.repository import connect
from backend.tests.test_real_workflow import approved_project, client, fake_gateway, order


PROXY_VARS = ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy',
              'ALL_PROXY', 'all_proxy', 'NO_PROXY', 'no_proxy')
CDN = 'cdn.token6688.com'


@pytest.fixture
def proxy_environment(monkeypatch, tmp_path, offline_boundary):
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('FRAMEFORGE_DATA', str(tmp_path))
    return tmp_path


def dns_records(ips):
    return [(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '',
             (ip, 443, 0, 0) if ':' in ip else (ip, 443)) for ip in ips]


@pytest.mark.parametrize('proxy_scheme,variable', [('http', 'HTTPS_PROXY'), ('https', 'https_proxy')])
@pytest.mark.parametrize('no_proxy', ['*', CDN, '.token6688.com'])
def test_exact_cdn_fake_ips_force_explicit_verified_proxy_despite_no_proxy(proxy_environment, monkeypatch, proxy_scheme, variable, no_proxy):
    root = proxy_environment
    source = root / 'qa-generated-fixture.mp4'
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi', '-i',
                    'color=c=blue:s=64x64:d=0.2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)],
                   check=True, capture_output=True, timeout=30)
    video = source.read_bytes()
    proxy = f'{proxy_scheme}://127.0.0.1:18999'
    monkeypatch.setenv(variable, proxy)
    monkeypatch.setenv('NO_PROXY', no_proxy)
    monkeypatch.setenv('no_proxy', no_proxy)
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: dns_records(['198.18.0.24', '198.19.255.254']))
    requests, options, validations = [], [], []
    original_client = httpx.AsyncClient
    original_run = subprocess.run
    url = f'https://{CDN}/offline-test.mp4'

    def handler(request):
        requests.append(request)
        assert str(request.url) == url
        assert 'authorization' not in request.headers
        return httpx.Response(200, content=video)

    def fake_client(*args, **kwargs):
        options.append(dict(kwargs))
        assert kwargs['proxy'] == proxy
        assert kwargs['trust_env'] is False
        assert kwargs['follow_redirects'] is False
        assert kwargs.get('verify', True) is True
        real = original_client(*args, **kwargs)
        # Unlike dropping the proxy kwarg, this proves that HTTPX ignores
        # NO_PROXY for the mandatory explicit route.
        transport = real._transport_for_url(httpx.URL(url))
        assert transport is not real._transport, 'NO_PROXY incorrectly selected direct transport'
        tls = transport._pool._ssl_context
        assert tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname
        monkeypatch.setattr(transport, 'handle_async_request', httpx.MockTransport(handler).handle_async_request)
        return real

    def inspect_ffmpeg(command, **kwargs):
        validations.append(command)
        index = command.index('-protocol_whitelist')
        assert command[index + 1] == 'file,pipe'
        assert index < command.index('-i')
        return original_run(command, **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', fake_client)
    monkeypatch.setattr(subprocess, 'run', inspect_ffmpeg)
    result = asyncio.run(MiniMaxVideoProvider()._download(url, 'qa-proxy-test-only'))
    assert (root / 'media/generated' / result['artifact_filename']).read_bytes() == video
    assert len(requests) == len(options) == len(validations) == 1


@pytest.mark.parametrize('host,ips,proxy', [
    (CDN, ['198.18.0.24'], None),
    (CDN, ['198.18.0.24'], 'socks5://127.0.0.1:18999'),
    (CDN, ['198.18.0.24'], 'ftp://127.0.0.1:18999'),
    (CDN, ['127.0.0.1'], 'http://127.0.0.1:18999'),
    (CDN, ['10.0.0.1'], 'http://127.0.0.1:18999'),
    (CDN, ['192.168.1.1'], 'http://127.0.0.1:18999'),
    (CDN, ['169.254.169.254'], 'http://127.0.0.1:18999'),
    (CDN, ['::1'], 'http://127.0.0.1:18999'),
    (CDN, ['::ffff:198.18.0.24'], 'http://127.0.0.1:18999'),
    (CDN, ['198.18.0.24', '10.0.0.1'], 'http://127.0.0.1:18999'),
    (CDN, ['198.18.0.24', '8.8.8.8'], 'http://127.0.0.1:18999'),
    (CDN, [], 'http://127.0.0.1:18999'),
    ('other.example.invalid', ['198.18.0.24'], 'http://127.0.0.1:18999'),
    ('cdn.token6688.com.evil.invalid', ['198.18.0.24'], 'http://127.0.0.1:18999'),
    ('sub.cdn.token6688.com', ['198.18.0.24'], 'http://127.0.0.1:18999'),
    ('127.0.0.1', ['127.0.0.1'], 'http://127.0.0.1:18999'),
])
def test_proxy_exception_never_allows_missing_proxy_private_or_other_hosts(proxy_environment, monkeypatch, host, ips, proxy):
    if proxy is not None:
        monkeypatch.setenv('HTTPS_PROXY', proxy)
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: dns_records(ips))

    def forbidden_client(*args, **kwargs):
        pytest.fail('Unsafe destination reached the HTTP client')

    monkeypatch.setattr(httpx, 'AsyncClient', forbidden_client)
    with pytest.raises(ProviderError) as failure:
        asyncio.run(MiniMaxVideoProvider()._download(f'https://{host}/result.mp4', 'qa-blocked'))
    assert failure.value.code == 'UNSAFE_ARTIFACT_URL'
    assert not list(proxy_environment.rglob('*.part'))


def create_failed_delivery(fake_gateway, monkeypatch, code='UNSAFE_ARTIFACT_URL', remote=True):
    pid = approved_project()
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=order(pid))
    assert created.status_code == 201, created.text
    task_id = created.json()['id']

    async def fail_delivery(self, job):
        fake_gateway.append(('status', job))
        raise ProviderError('qa delivery failure', transient=False, code=code)

    # Go through the real failure recording path, not just a synthetic payload.
    with monkeypatch.context() as failure:
        failure.setattr(MiniMaxVideoProvider, 'status', fail_delivery)
        response = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/refresh')
    assert response.status_code == 200 and response.json()['status'] == 'failed'
    if not remote:
        with connect() as db:
            db.execute('UPDATE generation_tasks SET provider_job_id=NULL WHERE id=?', (task_id,))
    fake_gateway.clear()
    return pid, task_id


@pytest.mark.parametrize('code', ['UNSAFE_ARTIFACT_URL', 'DOWNLOAD_DNS_ERROR', 'DOWNLOAD_FAILED', 'INVALID_VIDEO', 'ARTIFACT_TOO_LARGE'])
def test_failed_delivery_can_retry_only_by_querying_original_remote_job(fake_gateway, monkeypatch, code):
    pid, task_id = create_failed_delivery(fake_gateway, monkeypatch, code)
    task = client.get(f'/api/projects/{pid}/generation-tasks/{task_id}').json()
    assert task['can_retry'] is True
    assert client.get(f'/api/projects/{pid}/generation-tasks').json()['tasks'][0]['can_retry'] is True
    result = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/retry')
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'running'
    assert result.json()['provider_job_id'] == 'qa-boundary-remote'
    assert result.json()['attempt'] == 2
    assert result.json()['can_retry'] is False
    assert fake_gateway == [('status', 'qa-boundary-remote')], 'Delivery recovery must never estimate or submit'
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?', (pid,)).fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM usage_ledger WHERE project_id=?', (pid,)).fetchone()[0] == 1


@pytest.mark.parametrize('case', ['remote-failed', 'unknown-error', 'missing-remote-id', 'attempt-limit'])
def test_nonrecoverable_orders_hide_retry_and_reject_without_provider(fake_gateway, monkeypatch, case):
    code = {'remote-failed': 'REMOTE_GENERATION_FAILED', 'unknown-error': 'QA_UNKNOWN'}.get(case, 'UNSAFE_ARTIFACT_URL')
    pid, task_id = create_failed_delivery(fake_gateway, monkeypatch, code, remote=case != 'missing-remote-id')
    if case == 'attempt-limit':
        with connect() as db:
            db.execute('UPDATE generation_tasks SET attempt=max_attempts WHERE id=?', (task_id,))
    task = client.get(f'/api/projects/{pid}/generation-tasks/{task_id}').json()
    response = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/retry')
    assert response.status_code == 409, response.text
    assert task['can_retry'] is False
    assert fake_gateway == []


@pytest.mark.parametrize('change', ['credential', 'approval', 'revision'])
def test_can_retry_agrees_with_server_guards_after_context_changes(fake_gateway, monkeypatch, change):
    pid, task_id = create_failed_delivery(fake_gateway, monkeypatch)
    if change == 'credential':
        monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-rotated-test-only')
    else:
        with connect() as db:
            if change == 'approval':
                db.execute("UPDATE projects SET status='draft' WHERE id=?", (pid,))
            else:
                db.execute('UPDATE projects SET revision=revision+1 WHERE id=?', (pid,))
    task = client.get(f'/api/projects/{pid}/generation-tasks/{task_id}').json()
    response = client.post(f'/api/projects/{pid}/generation-tasks/{task_id}/retry')
    assert response.status_code == 409, response.text
    assert fake_gateway == []
    assert task['can_retry'] is False, f'UI offers recovery despite the server rejecting {change} mismatch'
