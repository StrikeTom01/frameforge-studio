"""Project reference regressions: actual local media, fake gateway, no paid calls.

Hard gate: all cases pass, no skips/xfails. Retain failing security assertions
for the product owner; never repair product code from the independent QA task.

Observed 2026-11-20: focused suite 28 passed / 2 failed, exit 1 (5.49s).
Reproduce: .venv/Scripts/python.exe -B -m pytest
    backend/tests/test_reference_security.py -q -p no:cacheprovider --tb=short
Failure evidence retained as regressions:
  recovery_privacy: recover emits parameters_json containing private fields;
    expected public task serializer, actual raw database row.
  quote_default_resolution: omitted resolution gets a successful 768p quote;
    submit returns 422 because saved local settings use a different default.
Evaluator repair: compare exact JSON field names, avoiding sort_order false
positives; explicit 768p in media probes isolates them from the default defect.
Limits: no live gateway compatibility/billing or multi-process race guarantee.
"""
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess

import httpx
import imageio_ffmpeg
from PIL import Image
import pytest

from backend.app.main import MEDIA_DIR
from backend.app.p3 import references
from backend.app.p3.ningke import normalize
from backend.app.p3.providers import ProviderError
from backend.app.p3.repository import connect
from backend.tests.test_real_workflow import approved_project, client, persisted_orders


def png(size=(256, 256), color='blue'):
    buffer = BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


def upload(pid, data, media_type='image/png'):
    response = client.post(f'/api/projects/{pid}/assets', files={'file': ('qa-reference', data, media_type)})
    assert response.status_code == 201, response.text
    asset = next(asset for asset in response.json()['assets']
                 if (MEDIA_DIR / Path(asset['url']).name).read_bytes() == data)
    return asset


def parameters(asset_id):
    return {'prompt': 'Animate the project reference', 'mode': 'first-frame',
            'duration_sec': 4, 'resolution': '768p', 'image_asset_ids': [asset_id]}


def quote_order(pid, params):
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 200, response.text
    return {'kind': 'video', 'mode': 'real', 'parameters': params, 'quote_id': response.json()['quote_id'],
            'confirm_paid': True, 'max_cost_rmb': 2}


@pytest.fixture
def gateway(monkeypatch, offline_boundary):
    monkeypatch.setenv('FRAMEFORGE_MINIMAX_API_KEY', 'qa-reference-server-key')
    requests = []
    original = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        assert request.headers['authorization'] == 'Bearer qa-reference-server-key'
        if request.url.path == '/v1/pricing-estimate':
            return httpx.Response(200, json={'data': {'effective_total_rmb': 1,
                                  'max_effective_total_rmb': 2, 'required_freeze_rmb': 2}})
        if request.url.path == '/v1/media/generate':
            return httpx.Response(200, json={'code': 200, 'data': {'task_id': 'qa-reference-remote'}})
        pytest.fail(f'Unexpected provider operation: {request.method} {request.url.path}')

    def fake_client(*args, **kwargs):
        kwargs.update(transport=httpx.MockTransport(handler), trust_env=False, mounts={})
        return original(*args, **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', fake_client)
    return requests


def assert_public(response, encoded):
    assert response.status_code in {200, 201}, response.text
    for forbidden in ('data:', encoded, 'qa-reference-server-key'):
        assert forbidden not in response.text, f'Internal data escaped in browser response: {forbidden[:40]}'

    def inspect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                assert not key.startswith('_'), f'Internal field escaped: {key}'
                assert key != 'parameters_json', 'Recovery bypassed the public task serializer'
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)

    inspect(response.json())


@pytest.mark.parametrize('mode', ['first-frame', 'first-last', 'reference'])
def test_only_confirmed_submit_transmits_data_urls_and_storage_remains_reference_only(gateway, mode):
    pid = approved_project()
    data = png()
    asset = upload(pid, data)
    params = {**parameters(asset['id']), 'mode': mode}
    last_data = png(color='red')
    if mode == 'first-last':
        last = upload(pid, last_data)
        params['image_asset_ids'].append(last['id'])
    body = quote_order(pid, params)
    encoded = base64.b64encode(data).decode()
    assert len(gateway) == 1
    assert gateway[0].url.path == '/v1/pricing-estimate'
    estimate = json.loads(gateway[0].content)['params']
    assert estimate['images'] == [f'https://frameforge.invalid/reference/{asset["id"]}']
    if mode == 'first-last':
        assert estimate['end_image_url'] == f'https://frameforge.invalid/reference/{last["id"]}'
    assert 'data:' not in gateway[0].content.decode()
    assert encoded not in gateway[0].content.decode()

    response = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert_public(response, encoded)
    assert response.json()['status'] == 'submitted'
    assert [request.url.path for request in gateway] == ['/v1/pricing-estimate', '/v1/pricing-estimate', '/v1/media/generate']
    assert 'data:' not in gateway[1].content.decode()
    wire = json.loads(gateway[-1].content)['params']
    assert wire['images'] == ['data:image/png;base64,' + encoded]
    if mode == 'first-last':
        assert wire['end_image_url'] == 'data:image/png;base64,' + base64.b64encode(last_data).decode()
    assert 'asset://' not in gateway[-1].content.decode()
    with connect() as db:
        persisted = db.execute('SELECT parameters_json FROM generation_tasks WHERE id=?', (response.json()['id'],)).fetchone()[0]
        assert encoded not in persisted and 'data:' not in persisted
        assert f'asset://{asset["id"]}/{hashlib.sha256(data).hexdigest()}' in persisted
        assert json.loads(persisted)['_project_id'] == pid
    for endpoint in (f'/api/projects/{pid}', f'/api/projects/{pid}/generation-tasks',
                     f'/api/projects/{pid}/generation-tasks/{response.json()["id"]}'):
        assert_public(client.get(endpoint), encoded)


def test_recover_does_not_return_private_task_parameters(gateway):
    pid = approved_project()
    data = png()
    asset = upload(pid, data)
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=quote_order(pid, parameters(asset['id'])))
    assert created.status_code == 201, created.text
    calls_before = len(gateway)
    recovered = client.post(f'/api/projects/{pid}/generation-tasks/recover')
    assert_public(recovered, base64.b64encode(data).decode())
    assert recovered.json()['tasks'][0]['id'] == created.json()['id']
    assert len(gateway) == calls_before, 'Recovery must not resubmit an accepted remote task'


@pytest.mark.parametrize('field', ['image_asset_ids', 'video_asset_ids', 'audio_asset_ids'])
def test_cross_project_asset_id_is_rejected_before_gateway(gateway, field):
    owner = approved_project()
    outsider = approved_project()
    asset = upload(owner, png())
    # Ownership is checked before decoding, for each supported ID field.
    params = {'prompt': 'Do not read another project', 'mode': 'reference', field: [asset['id']],
              '_project_id': owner}
    response = client.post(f'/api/projects/{outsider}/generation-quote', json={'parameters': params})
    assert response.status_code == 400, response.text
    assert gateway == []
    assert persisted_orders(outsider) == {'generation_tasks': [], 'usage_ledger': []}


def test_modified_file_invalidates_quote_without_creating_or_submitting_order(gateway):
    pid = approved_project()
    asset = upload(pid, png())
    body = quote_order(pid, parameters(asset['id']))
    (MEDIA_DIR / Path(asset['url']).name).write_bytes(png(color='red'))
    before = persisted_orders(pid)
    response = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert response.status_code == 409, response.text
    assert persisted_orders(pid) == before
    assert len(gateway) == 1, 'Changed content must fail before repricing or paid submission'


@pytest.mark.parametrize('estimate', [False, True])
def test_wire_resolution_rechecks_sha256_after_preparation(estimate):
    pid = approved_project()
    asset = upload(pid, png())
    prepared = references.prepare_references(pid, parameters(asset['id']))
    params = normalize(prepared)['params']
    (MEDIA_DIR / Path(asset['url']).name).write_bytes(png(color='red'))
    with pytest.raises(ProviderError) as failure:
        references.wire_references(prepared, params, estimate=estimate)
    assert failure.value.code == 'INVALID_REFERENCE_ASSET'


@pytest.mark.parametrize('kind', ['foreign-project', 'forged-digest'])
def test_forged_asset_token_cannot_bypass_project_and_hash_checks(kind):
    owner = approved_project()
    asset = upload(owner, png())
    prepared = references.prepare_references(owner, parameters(asset['id']))
    if kind == 'foreign-project':
        prepared['_project_id'] = approved_project()
    else:
        prepared['images'] = [f'asset://{asset["id"]}/{"0" * 64}']
    with pytest.raises(ProviderError):
        references.wire_references(prepared, normalize(prepared)['params'])


@pytest.mark.parametrize('refs', [['data:image/png;base64,cHJpdmF0ZQ=='], ['asset://fake/' + '0' * 64]])
def test_browser_cannot_inject_data_urls_or_internal_asset_tokens(gateway, refs):
    pid = approved_project()
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': {
        'prompt': 'Untrusted browser input', 'mode': 'first-frame', 'images': refs}})
    assert response.status_code == 400, response.text
    assert gateway == []


@pytest.mark.parametrize('size', [(255, 256), (5761, 2560), (256, 641), (641, 256)])
def test_image_dimensions_and_aspect_ratio_rejected_before_quote(gateway, size):
    pid = approved_project()
    asset = upload(pid, png(size))
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': parameters(asset['id'])})
    assert response.status_code == 400, response.text
    assert gateway == []


@pytest.mark.parametrize('mutation', ['duplicate', 'wrong-type', 'missing', 'mixed-url', 'path-traversal'])
def test_invalid_reference_selection_is_rejected_before_quote(gateway, mutation):
    pid = approved_project()
    asset = upload(pid, png())
    params = parameters(asset['id'])
    if mutation == 'duplicate':
        params['image_asset_ids'] *= 2
    elif mutation == 'wrong-type':
        params = {'prompt': 'Wrong type', 'mode': 'reference', 'video_asset_ids': [asset['id']]}
    elif mutation == 'missing':
        params['image_asset_ids'] = ['missing-asset']
    elif mutation == 'mixed-url':
        params['images'] = ['https://example.invalid/reference.png']
    else:
        with connect() as db:
            db.execute('UPDATE assets SET url=? WHERE id=?', ('/media/../studio.sqlite3', asset['id']))
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 400, response.text
    assert gateway == []


def make_media(tmp_path, kind, seconds):
    path = tmp_path / ('reference.mp4' if kind == 'video' else 'reference.wav')
    source = f'color=c=blue:s=256x256:r=24:d={seconds}' if kind == 'video' else f'sine=frequency=440:duration={seconds}'
    codec = ['-c:v', 'libx264', '-pix_fmt', 'yuv420p'] if kind == 'video' else ['-c:a', 'pcm_s16le']
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi', '-i', source,
                    *codec, str(path)], check=True, capture_output=True, timeout=30)
    return path.read_bytes()


@pytest.mark.parametrize('kind', ['video', 'audio'])
def test_server_probes_local_media_and_transmits_content_only_on_submit(gateway, tmp_path, kind):
    pid = approved_project()
    data = make_media(tmp_path, kind, 3)
    media_type = 'video/mp4' if kind == 'video' else 'audio/wav'
    asset = upload(pid, data, media_type)
    params = {'prompt': 'Use actual server duration', 'mode': 'reference', 'duration_sec': 4, 'resolution': '768p',
              f'{kind}_asset_ids': [asset['id']], 'video_total_duration_sec': 999}
    if kind == 'audio':
        params['image_asset_ids'] = [upload(pid, png())['id']]
    body = quote_order(pid, params)
    estimate = json.loads(gateway[0].content)['params']
    if kind == 'video':
        assert estimate['video_total_duration_sec'] == pytest.approx(3, abs=0.05)
    assert estimate[kind + 's'] == [f'https://frameforge.invalid/reference/{asset["id"]}']
    encoded = base64.b64encode(data).decode()
    assert encoded not in gateway[0].content.decode()
    created = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert_public(created, encoded)
    assert created.json()['status'] == 'submitted'
    wire = json.loads(gateway[-1].content)['params']
    assert wire[kind + 's'] == [f'data:{media_type};base64,{encoded}']
    with connect() as db:
        stored = db.execute('SELECT parameters_json FROM generation_tasks WHERE id=?', (created.json()['id'],)).fetchone()[0]
    assert 'data:' not in stored and encoded not in stored


def test_quote_and_submit_apply_same_default_resolution(gateway):
    pid = approved_project()
    asset = upload(pid, png())
    params = parameters(asset['id'])
    params.pop('resolution')
    body = quote_order(pid, params)
    assert json.loads(gateway[0].content)['params']['resolution'] == '768p'
    response = client.post(f'/api/projects/{pid}/generation-tasks', json=body)
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'submitted'
    assert json.loads(gateway[-1].content)['params']['resolution'] == '768p'


@pytest.mark.parametrize('kind', ['video', 'audio'])
@pytest.mark.parametrize('seconds', [1, 16])
def test_client_duration_cannot_disguise_out_of_range_actual_media(gateway, tmp_path, kind, seconds):
    pid = approved_project()
    asset = upload(pid, make_media(tmp_path, kind, seconds), 'video/mp4' if kind == 'video' else 'audio/wav')
    params = {'prompt': 'Check actual duration', 'mode': 'reference', f'{kind}_asset_ids': [asset['id']],
              'video_total_duration_sec': 3}
    if kind == 'audio':
        params['image_asset_ids'] = [upload(pid, png())['id']]
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 400, response.text
    assert gateway == []


@pytest.mark.parametrize('kind', ['video', 'audio'])
def test_combined_reference_duration_is_probed_and_capped(gateway, tmp_path, kind):
    pid = approved_project()
    data = make_media(tmp_path, kind, 8)
    media_type = 'video/mp4' if kind == 'video' else 'audio/wav'
    upload(pid, data, media_type)
    upload(pid, data, media_type)
    ids = [asset['id'] for asset in client.get(f'/api/projects/{pid}').json()['assets']]
    assert len(ids) == 2
    params = {'prompt': 'Sixteen seconds exceeds aggregate cap', 'mode': 'reference',
              f'{kind}_asset_ids': ids, 'video_total_duration_sec': 3}
    if kind == 'audio':
        params['image_asset_ids'] = [upload(pid, png())['id']]
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 400, response.text
    assert gateway == []


@pytest.mark.parametrize('kind,media_type', [('image', 'image/png'), ('video', 'video/mp4'), ('audio', 'audio/wav')])
def test_declared_media_type_does_not_replace_actual_content_validation(gateway, kind, media_type):
    pid = approved_project()
    asset = upload(pid, b'<html>not valid media</html>', media_type)
    params = {'prompt': 'Inspect actual bytes', 'mode': 'reference', f'{kind}_asset_ids': [asset['id']]}
    response = client.post(f'/api/projects/{pid}/generation-quote', json={'parameters': params})
    assert response.status_code == 400, response.text
    assert gateway == []
