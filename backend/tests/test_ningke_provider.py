"""Independent Ningke contract tests; no external requests or paid generation.

Run from the project root:
    python -B -m pytest backend/tests/test_ningke_provider.py -q -p no:cacheprovider

Contract source: ../ningke-openapi.json, OpenAPI 3.1.0, info.version=1.
Snapshot SHA256: 1f2d500447a774bdfc507b49ade802b458cc5bbe59203206e93006457c172fe0
Relevant operations: POST /v1/media/generate and GET /v1/tasks/{task_id}.
The snapshot specifies the envelope, idempotency, is_final, output_url and 503
semantics. H3 enum values and SHA256 key derivation are the integration contract
supplied by the task owner; the generic OpenAPI does not specify H3's schema.

Hard gates: every case passes; no xfail, skips, real credentials or network.
Product failures belong to the implementation owner, not to weaker assertions.
Downloads are replaced with a recording stub. Service regressions use in-memory
SQLite; actual CDN/media integrity, process restart, multi-worker coordination
and live gateway billing remain outside this suite.

QA baseline (2026-11-20): Python 3.13.9, pytest 8.4.2, httpx 0.28.1.
Observed: 26 passed / 4 failed, exit 1; no automatic retries or assertion changes.
Failure family: final error as string/object, status failed/completed. Upstream
"Upstream generation rejected" is replaced by a generic failure notice. Status
is safely failed, but the diagnostic reason is lost (test assertion below).
Implementation fingerprint at observation:
  providers.py: 6389ea822404f472c7b787edf85868dad2c0665db60b9373f819c591ead22dc6
  ningke.py: 3fa23a5917f3a32ecb520d51ed08d108fe23f6f7c4e115626859e2ff5db9debe
Stop on product failure; implementation owner repairs, then rerun the full file.

Final verification (2026-11-20, same environment): 37 passed in 0.61s, exit 0.
All discovered failures are retained as regression tests. Repairs verified:
  - preserve sanitized upstream failure reasons (4 initially failing cases);
  - suppress raw transport exception chains (submit and status);
  - bind one paid quote to one order despite differing client idempotency keys;
  - retain monitor eligibility after transient status failures;
  - concurrent refresh downloads once; redact bearer/sk tokens and signed URLs.
Earlier expanded run: 26 passed / 8 failed; after safe_error: 30 passed / 4 failed.
Final source SHA256 fingerprints (product edits belong to the implementation owner):
  providers.py: 6389ea822404f472c7b787edf85868dad2c0665db60b9373f819c591ead22dc6
  ningke.py: 40aef6982d30cbebedfd2bd74d9aed99c6442734ec24ab5906cb98d2290bf5cc
  service.py: cb9c595e35a41890a54bbf6835f6aa37baa4815e0c278f7ca252b6636a91d8ed
  connection.py: 0522772d7a32d1f81dd16beeb62c9534b173ac49c71ea82a1473f95874cd8fbc
  monitor.py: b0391cca4cd9f6ae631ec47bd484031bd1cf12f9565b66661e6db131da551d8c
"""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
import socket
import sqlite3
import traceback

import httpx
import pytest

from backend.app.p3.providers import MiniMaxVideoProvider, ProviderError


BASE_URL = 'https://ningke.token6688.com'
API_KEY = 'qa-ningke-test-only'
TASK_ID = 'task-qa-1788487332631-3'
OUTPUT_URL = 'https://cdn.example.invalid/qa/result.mp4'
PARAMETERS = {
    'prompt': 'A quiet mountain lake at sunrise',
    'duration_sec': 6,
    'resolution': '768p',
    'aspect_ratio': '16:9',
    'mode': 'text-to-video',
}
ARTIFACT = {
    'artifact_url': '/media/generated/qa-result.mp4',
    'artifact_filename': 'qa-result.mp4',
    'media_type': 'video/mp4',
}


def run(awaitable):
    return asyncio.run(awaitable)


def submitted_body():
    return {
        'code': 200,
        'msg': 'Task created',
        'data': {'task_id': TASK_ID, 'status': 'pending', 'is_final': False},
    }


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path, offline_boundary):
    # Exercise production defaults without inheriting a real account or endpoint.
    for name in tuple(os.environ):
        if name.startswith('FRAMEFORGE_MINIMAX_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', API_KEY)
    monkeypatch.setenv('FRAMEFORGE_DATA', str(tmp_path))

    def deny_network(*args, **kwargs):
        pytest.fail('Real network/DNS access is forbidden in Ningke contract tests')

    async def deny_async_network(*args, **kwargs):
        deny_network()

    # Defense in depth if implementation bypasses the injected AsyncClient.
    monkeypatch.setattr(socket, 'getaddrinfo', deny_network)
    monkeypatch.setattr(socket, 'create_connection', deny_network)
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', deny_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', deny_async_network)


@pytest.fixture
def harness(monkeypatch):
    provider = MiniMaxVideoProvider()
    requests = []
    downloads = []
    original_client = httpx.AsyncClient

    def install(handler):
        def dispatch(request):
            requests.append(request)
            return handler(request)

        transport = httpx.MockTransport(dispatch)

        def client(*args, **kwargs):
            kwargs.update(transport=transport, trust_env=False, mounts={})
            return original_client(*args, **kwargs)

        monkeypatch.setattr(httpx, 'AsyncClient', client)

    async def download(url, provider_job_id):
        downloads.append((url, provider_job_id))
        return dict(ARTIFACT)

    monkeypatch.setattr(provider, '_download', download)
    return provider, install, requests, downloads


def assert_query_request(request):
    assert request.method == 'GET'
    assert str(request.url) == f'{BASE_URL}/v1/tasks/{TASK_ID}'
    assert request.headers['authorization'] == f'Bearer {API_KEY}'
    assert not request.content


def assert_redacted(value, caplog):
    public_text = f'{value!s}\n{value!r}\n{caplog.text}'
    assert API_KEY not in public_text, 'API credential escaped through result/error/logs'


@pytest.mark.parametrize('resolution', ['768p', '2k'])
@pytest.mark.parametrize('duration', [6, '10'])
def test_submit_uses_ningke_envelope_and_h3_parameters(harness, resolution, duration):
    provider, install, requests, downloads = harness
    install(lambda request: httpx.Response(200, json=submitted_body()))
    parameters = {**PARAMETERS, 'duration_sec': duration, 'resolution': resolution,
                  'aspect_ratio': '9:16'}
    original = deepcopy(parameters)
    result = run(provider.submit('video', parameters, 'qa-order-1', 1))

    assert len(requests) == 1
    request = requests[0]
    assert request.method == 'POST'
    assert str(request.url) == f'{BASE_URL}/v1/media/generate'
    assert request.headers['authorization'] == f'Bearer {API_KEY}'
    assert request.headers['content-type'].startswith('application/json')
    payload = json.loads(request.content)
    assert payload['model'] == 'minimax-h3'
    assert payload['prompt'] == parameters['prompt']
    assert payload['client_request_id'] == hashlib.sha256(b'qa-order-1').hexdigest()
    assert payload['params']['duration'] == str(duration)
    assert payload['params']['resolution'] == resolution
    assert payload['params']['aspect_ratio'] == '9:16'
    assert payload['params']['mode'] == 'text-to-video'
    assert not {'duration', 'duration_sec', 'resolution', 'aspect_ratio', 'mode'} & payload.keys()
    assert 'prompt' not in payload['params']
    assert 'client_request_id' not in payload['params']
    assert API_KEY not in request.content.decode()
    assert parameters == original, 'Submit mutated caller-owned generation parameters'
    assert result['status'] == 'submitted'
    assert result['provider_job_id'] == TASK_ID
    assert downloads == []


def test_submit_defaults_to_text_to_video(harness):
    provider, install, requests, _ = harness
    install(lambda request: httpx.Response(200, json=submitted_body()))
    parameters = {key: value for key, value in PARAMETERS.items() if key != 'mode'}
    run(provider.submit('video', parameters, 'qa-default-mode', 1))
    assert json.loads(requests[0].content)['params']['mode'] == 'text-to-video'


def test_submit_reads_data_task_id(harness):
    provider, install, requests, _ = harness
    install(lambda request: httpx.Response(200, json=submitted_body()))
    result = run(provider.submit('video', PARAMETERS, 'qa-envelope', 1))
    assert len(requests) == 1
    assert result['provider_job_id'] == TASK_ID


def test_idempotency_is_sha256_stable_across_attempts_and_distinct_per_order(harness):
    provider, install, requests, _ = harness
    install(lambda request: httpx.Response(200, json=submitted_body(),
                                         headers={'X-Idempotent-Replay': 'true'}))
    key = 'qa-order-' + '\u5b81\u5ba2' * 100
    for current_key, attempt in [(key, 1), (key, 2), (key + '-different', 1)]:
        result = run(provider.submit('video', PARAMETERS, current_key, attempt))
        assert result['provider_job_id'] == TASK_ID
    assert len(requests) == 3
    ids = [json.loads(request.content)['client_request_id'] for request in requests]
    assert ids == [hashlib.sha256(value.encode('utf-8')).hexdigest()
                   for value in [key, key, key + '-different']]
    assert all(len(value) == 64 for value in ids)


@pytest.mark.parametrize('upstream_status', ['processing', 'needs_review', 'future_vendor_state'])
def test_nonfinal_states_map_to_running_without_download(harness, upstream_status):
    provider, install, requests, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': upstream_status, 'is_final': False,
        'stage': 'downloading', 'output_url': OUTPUT_URL,
    }))
    result = run(provider.status(TASK_ID))
    assert len(requests) == 1
    assert_query_request(requests[0])
    assert result['status'] == 'running'
    assert result['provider_job_id'] == TASK_ID
    assert not result.get('result')
    assert downloads == []


def test_is_final_false_overrides_completed_label_and_url(harness):
    provider, install, _, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': 'completed', 'is_final': False,
        'output_url': OUTPUT_URL, 'video_url': OUTPUT_URL,
    }))
    result = run(provider.status(TASK_ID))
    assert result['status'] == 'running'
    assert not result.get('result')
    assert downloads == []


def test_completed_downloads_authoritative_output_url_with_list_shaped_data(harness):
    provider, install, requests, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': 'completed', 'is_final': True,
        'output_url': OUTPUT_URL,
        'data': [{'url': OUTPUT_URL, 'type': 'video'}],
        'video_url': 'https://wrong.example.invalid/legacy.mp4',
    }))
    result = run(provider.status(TASK_ID))
    assert len(requests) == 1
    assert_query_request(requests[0])
    assert result['status'] == 'completed'
    assert result['provider_job_id'] == TASK_ID
    assert result['result'] == ARTIFACT
    assert downloads == [(OUTPUT_URL, TASK_ID)]


@pytest.mark.parametrize('output_url', [None, ''])
def test_completed_without_output_url_is_never_success(harness, output_url):
    provider, install, _, downloads = harness
    body = {'id': TASK_ID, 'status': 'completed', 'is_final': True}
    if output_url is not None:
        body['output_url'] = output_url
    install(lambda request: httpx.Response(200, json=body))
    # Both explicit failed results and typed provider errors are safe failure APIs.
    try:
        result = run(provider.status(TASK_ID))
    except ProviderError as error:
        assert error.code
        assert str(error)
    else:
        assert result['status'] == 'failed', 'Final completion without an artifact cannot succeed or poll forever'
        assert not result.get('result')
    assert downloads == []


@pytest.mark.parametrize('status', ['failed', 'completed'])
@pytest.mark.parametrize('error', ['Upstream generation rejected',
                                  {'code': 'generation_failed', 'message': 'Upstream generation rejected'}])
def test_final_error_never_becomes_success_even_with_output_url(harness, status, error):
    provider, install, _, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': status, 'is_final': True,
        'error': error, 'output_url': OUTPUT_URL, 'video_url': OUTPUT_URL,
    }))
    try:
        result = run(provider.status(TASK_ID))
    except ProviderError as failure:
        assert failure.transient is False
        assert str(failure)
    else:
        assert result['status'] == 'failed'
        assert not result.get('result')
        assert 'rejected' in str(result), 'Preserve a usable upstream failure reason'
    assert downloads == []


def test_failed_without_error_text_is_still_failed(harness):
    provider, install, _, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': 'failed', 'is_final': True, 'output_url': OUTPUT_URL,
    }))
    try:
        result = run(provider.status(TASK_ID))
    except ProviderError as error:
        assert error.transient is False
    else:
        assert result['status'] == 'failed'
        assert not result.get('result')
    assert downloads == []


def test_query_503_is_retryable_and_does_not_resubmit(harness, caplog):
    provider, install, requests, downloads = harness
    install(lambda request: httpx.Response(503, json={
        'error': {'code': 'task_status_unavailable', 'message': f'temporarily unavailable {API_KEY}'},
    }))
    with pytest.raises(ProviderError) as caught:
        run(provider.status(TASK_ID))
    assert caught.value.transient is True
    assert_redacted(caught.value, caplog)
    assert len(requests) == 1
    assert_query_request(requests[0])
    assert downloads == []


@pytest.mark.parametrize('error_type', [httpx.ConnectError, httpx.ReadTimeout])
def test_submit_network_failure_is_retryable_redacted_and_not_automatically_reposted(harness, caplog, error_type):
    provider, install, requests, downloads = harness

    def fail(request):
        raise error_type(f'Connection interrupted; Authorization: Bearer {API_KEY}', request=request)

    install(fail)
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('video', PARAMETERS, 'qa-network-order', 1))
    assert caught.value.transient is True
    assert_redacted(caught.value, caplog)
    assert len(requests) == 1, 'Network uncertainty must not trigger blind paid resubmission'
    assert downloads == []


def test_explicit_retry_after_timeout_reuses_client_request_id(harness):
    provider, install, requests, _ = harness

    def timeout_then_replay(request):
        if len(requests) == 1:
            raise httpx.ReadTimeout('Response lost after acceptance', request=request)
        return httpx.Response(200, json=submitted_body(), headers={'X-Idempotent-Replay': 'true'})

    install(timeout_then_replay)
    with pytest.raises(ProviderError):
        run(provider.submit('video', PARAMETERS, 'qa-accepted-but-timeout', 1))
    result = run(provider.submit('video', PARAMETERS, 'qa-accepted-but-timeout', 2))
    assert len(requests) == 2
    assert result['provider_job_id'] == TASK_ID
    expected = hashlib.sha256(b'qa-accepted-but-timeout').hexdigest()
    assert [json.loads(request.content)['client_request_id'] for request in requests] == [expected, expected]


@pytest.mark.parametrize('operation', ['submit', 'status'])
def test_http_rejection_redacts_echoed_credentials(harness, caplog, operation):
    provider, install, requests, _ = harness
    install(lambda request: httpx.Response(401, json={
        'error': {'code': 'invalid_api_key', 'message': f'Invalid Authorization: Bearer {API_KEY}'},
    }))
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('video', PARAMETERS, 'qa-rejected', 1)
            if operation == 'submit' else provider.status(TASK_ID))
    assert caught.value.transient is False
    assert_redacted(caught.value, caplog)
    assert len(requests) == 1


def test_failed_task_message_redacts_echoed_credentials(harness, caplog):
    provider, install, _, downloads = harness
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': 'failed', 'is_final': True,
        'error': f'Upstream rejected Bearer {API_KEY}',
    }))
    try:
        result = run(provider.status(TASK_ID))
    except ProviderError as error:
        assert_redacted(error, caplog)
    else:
        assert result['status'] == 'failed'
        assert_redacted(result, caplog)
    assert downloads == []


def test_submit_missing_task_id_is_rejected_and_redacted(harness, caplog):
    provider, install, _, _ = harness
    install(lambda request: httpx.Response(200, json={
        'code': 200, 'msg': f'Unexpected response {API_KEY}', 'data': {},
    }))
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('video', PARAMETERS, 'qa-missing-id', 1))
    assert_redacted(caught.value, caplog)


@pytest.mark.parametrize('operation', ['submit', 'status'])
def test_missing_credentials_fails_before_http(harness, monkeypatch, operation):
    provider, install, requests, _ = harness
    monkeypatch.delenv('FRAMEFORGE_MINIMAX_API_KEY')
    install(lambda request: pytest.fail('Missing credentials must fail before sending HTTP'))
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('video', PARAMETERS, 'qa-no-key', 1)
            if operation == 'submit' else provider.status(TASK_ID))
    assert caught.value.transient is False
    assert requests == []


def test_non_video_kind_fails_before_http(harness):
    provider, install, requests, _ = harness
    install(lambda request: pytest.fail('Non-video tasks must not be submitted to H3'))
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('image', PARAMETERS, 'qa-wrong-kind', 1))
    assert caught.value.transient is False
    assert requests == []


@pytest.mark.parametrize('operation', ['submit', 'status'])
def test_network_exception_chain_does_not_expose_credentials(harness, operation):
    provider, install, requests, _ = harness

    def fail(request):
        raise httpx.ConnectError(f'Upstream echoed Authorization: Bearer {API_KEY}', request=request)

    install(fail)
    with pytest.raises(ProviderError) as caught:
        run(provider.submit('video', PARAMETERS, 'qa-traceback', 1)
            if operation == 'submit' else provider.status(TASK_ID))
    rendered = ''.join(traceback.format_exception(caught.value))
    assert API_KEY not in rendered, 'Chained transport exception leaks the key in logger.exception/tracebacks'
    assert len(requests) == 1


@pytest.fixture
def memory_service(monkeypatch):
    """Exercise the reviewed call chain only against an in-memory database."""
    from backend.app.p3 import connection, repository, service

    database = sqlite3.connect(':memory:')
    database.row_factory = sqlite3.Row
    database.executescript('''
        CREATE TABLE projects (id TEXT PRIMARY KEY, status TEXT, revision INTEGER, aspect_ratio TEXT);
        CREATE TABLE assets (id TEXT PRIMARY KEY, project_id TEXT, filename TEXT,
                             media_type TEXT, url TEXT, size_bytes INTEGER, created_at TEXT);
        CREATE TABLE approvals (project_id TEXT, target_type TEXT, target_version_id TEXT, decision TEXT, created_at TEXT);
        CREATE TABLE shot_versions (id TEXT PRIMARY KEY, project_revision INTEGER);
        INSERT INTO projects VALUES ('qa-project', 'ready_for_generation', 1, '16:9');
        INSERT INTO shot_versions VALUES ('qa-approved-shot-version', 1);
        INSERT INTO approvals VALUES ('qa-project', 'storyboard', 'qa-approved-shot-version', 'approved', '2026-11-20');
    ''')

    @contextmanager
    def connect():
        with database:
            yield database

    monkeypatch.setattr(repository, 'connect', connect)
    monkeypatch.setattr(service, 'connect', connect)
    monkeypatch.setattr(service, 'read_settings', lambda db, project_id: {})
    if hasattr(service, '_refresh_locks'):
        monkeypatch.setattr(service, '_refresh_locks', {})
    monkeypatch.setattr(connection, 'quotes', {})
    repository.init_schema()
    try:
        yield service.GenerationTaskService(), database
    finally:
        database.close()


def test_one_paid_confirmation_cannot_create_two_orders_via_custom_idempotency_keys(harness, memory_service, monkeypatch):
    from backend.app.p3 import connection, service
    from backend.app.p3.domain import GenerationTaskCreate

    provider, install, requests, _ = harness
    task_service, database = memory_service
    price = {'estimated_rmb': 1.0, 'maximum_rmb': 2.0, 'currency': 'CNY'}

    async def estimate(parameters):
        return dict(price)

    monkeypatch.setattr(provider, 'estimate', estimate)
    monkeypatch.setattr(service, 'provider_for', lambda mode: provider)
    install(lambda request: httpx.Response(200, json=submitted_body()))
    quote = connection.issue_quote('qa-project', 1, PARAMETERS, price)

    async def create_twice():
        for key in ['qa-first-order', 'qa-second-order']:
            body = GenerationTaskCreate(kind='video', mode='real', parameters=PARAMETERS,
                                        quote_id=quote['quote_id'], confirm_paid=True,
                                        max_cost_rmb=2.0, idempotency_key=key)
            try:
                await task_service.create('qa-project', body)
            except Exception as error:
                from fastapi import HTTPException
                if not (key == 'qa-second-order' and isinstance(error, HTTPException)
                        and error.status_code == 409):
                    raise

    run(create_twice())
    assert len(requests) == 1, 'One confirmed quote created multiple independently billable submissions'
    assert database.execute('SELECT COUNT(*) FROM generation_tasks').fetchone()[0] == 1


def test_query_503_keeps_existing_remote_task_eligible_for_monitor(harness, memory_service, monkeypatch):
    from backend.app.p3 import connection, service

    provider, install, requests, _ = harness
    task_service, database = memory_service
    monkeypatch.setattr(service, 'provider_for', lambda mode: provider)
    parameters = {**PARAMETERS, 'project_revision': 1, '_credential_id': connection.credential_id()}
    database.execute('''INSERT INTO generation_tasks
        (id, project_id, kind, mode, provider, idempotency_key, status, provider_job_id,
         parameters_json, attempt, max_attempts, created_at, updated_at)
        VALUES (?, ?, 'video', 'real', 'minimax-h3', ?, 'submitted', ?, ?, 1, 3, ?, ?)''',
        ('qa-local-task', 'qa-project', 'qa-poll-existing', TASK_ID, json.dumps(parameters),
         '2026-11-20T00:00:00+00:00', '2026-11-20T00:00:00+00:00'))
    database.commit()
    install(lambda request: httpx.Response(503, json={'error': {'code': 'task_status_unavailable'}}))
    result = run(task_service.refresh('qa-project', 'qa-local-task'))
    assert len(requests) == 1
    assert_query_request(requests[0])
    assert result['provider_job_id'] == TASK_ID
    assert result['status'] in {'submitted', 'running'}, 'Transient polling error removed the job from monitor eligibility'
    assert result['attempt'] == 1


def test_concurrent_refresh_of_completed_remote_job_downloads_only_once(harness, memory_service, monkeypatch):
    from backend.app.p3 import connection, service

    provider, install, requests, downloads = harness
    task_service, database = memory_service
    monkeypatch.setattr(service, 'provider_for', lambda mode: provider)
    parameters = {**PARAMETERS, 'project_revision': 1, '_credential_id': connection.credential_id()}
    database.execute('''INSERT INTO generation_tasks
        (id, project_id, kind, mode, provider, idempotency_key, status, provider_job_id,
         parameters_json, attempt, max_attempts, created_at, updated_at)
        VALUES (?, ?, 'video', 'real', 'minimax-h3', ?, 'submitted', ?, ?, 1, 3, ?, ?)''',
        ('qa-concurrent-task', 'qa-project', 'qa-concurrent', TASK_ID, json.dumps(parameters),
         '2026-11-20T00:00:00+00:00', '2026-11-20T00:00:00+00:00'))
    database.commit()

    async def complete(request):
        # Yield while the first request is in flight, giving the second refresh
        # the opportunity to overlap unless the implementation serializes it.
        await asyncio.sleep(0)
        return httpx.Response(200, json={'id': TASK_ID, 'status': 'completed',
                                        'is_final': True, 'output_url': OUTPUT_URL})

    install(complete)

    async def refresh_twice():
        return await asyncio.wait_for(asyncio.gather(
            task_service.refresh('qa-project', 'qa-concurrent-task'),
            task_service.refresh('qa-project', 'qa-concurrent-task'),
        ), timeout=5)

    results = run(refresh_twice())
    assert all(result['status'] == 'completed' for result in results)
    assert len(requests) == 1
    assert downloads == [(OUTPUT_URL, TASK_ID)]
    assert database.execute('SELECT COUNT(*) FROM assets').fetchone()[0] == 1


@pytest.mark.parametrize('as_object', [False, True])
def test_failed_error_preserves_reason_but_removes_tokens_and_signed_urls(harness, caplog, as_object):
    provider, install, _, _ = harness
    extra_token = 'qa-other-bearer-token'
    sk_token = 'sk-' + 'qa-only-fake-provider-token'
    signed_url = 'https://cdn.example.invalid/secret.mp4?signature=qa-private-signature'
    message = f'Generation rejected: {API_KEY}; Bearer {extra_token} {sk_token} {signed_url}'
    error = {'code': 'generation_failed', 'message': message} if as_object else message
    install(lambda request: httpx.Response(200, json={
        'id': TASK_ID, 'status': 'failed', 'is_final': True, 'error': error,
    }))
    result = run(provider.status(TASK_ID))
    assert result['status'] == 'failed'
    assert 'rejected' in str(result)
    assert_redacted(result, caplog)
    for sensitive in (extra_token, sk_token, signed_url, 'qa-private-signature'):
        assert sensitive not in str(result)
        assert sensitive not in caplog.text
