"""Independent C11 evidence gaps: byte-accurate reference transfer and concurrency.

Normal repository conftest sets disposable storage before application imports.
Only synthetic credentials, existing offline fixture, and httpx.MockTransport.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
from threading import Barrier
from uuid import uuid4

from backend.tests.test_image_generation import (
    gateway, client, project, upload, quote, image_input, invokes,
)
from backend.app.image_generation.provider import H3ImageProvider
from backend.app.p2.repository import connect


def test_actual_uploaded_reference_bytes_match_frozen_hashes_in_order(gateway, monkeypatch):
    calls, _ = gateway
    p = project()
    red, blue = upload(p, 'red'), upload(p, 'blue')
    refs = [blue, red]
    payload = image_input()
    payload.update(mode='multi-reference', references=[
        {'purpose': 'composition', 'source': {'type': 'asset', 'asset_id': aid}}
        for aid in refs
    ])
    q = quote(p, payload)
    assert [r['asset_id'] for r in q['references']] == refs
    assert not any(path == '/v1/files' for _, path, _ in calls)
    captured = []
    original_client = H3ImageProvider._client

    async def capture(request):
        if request.url.path != '/v1/files':
            return
        raw = await request.aread()
        message = BytesParser(policy=policy.default).parsebytes(
            ('Content-Type: ' + request.headers['content-type'] + '\r\nMIME-Version: 1.0\r\n\r\n').encode() + raw
        )
        files = [part for part in message.walk() if part.get_filename()]
        assert len(files) == 1
        data = files[0].get_payload(decode=True)
        captured.append({'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)})

    def instrument(self, **kwargs):
        assert 'event_hooks' not in kwargs
        return original_client(self, event_hooks={'request': [capture]}, **kwargs)

    monkeypatch.setattr(H3ImageProvider, '_client', instrument)
    response = client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json={
        'request_id': str(uuid4()), 'quote_id': q['quote_id'],
        'expected_input_digest': q['input_digest'], 'confirm_paid': True,
        'confirm_reference_transfer': True,
    })
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'submitted'
    assert len(captured) == 2
    assert [item['sha256'] for item in captured] == [r['sha256'] for r in q['references']]
    assert all(item['size'] > 0 for item in captured)
    assert len(invokes(calls)) == 1
    assert invokes(calls)[0][2]['params']['images'] == [
        'https://cdn.token6688.com/reference-1.png', 'https://cdn.token6688.com/reference-2.png',
    ]


def test_simultaneous_image_commands_consume_one_quote_once(gateway):
    calls, _ = gateway
    p = project()
    q = quote(p)
    barrier = Barrier(2)
    commands = [{
        'request_id': str(uuid4()), 'quote_id': q['quote_id'],
        'expected_input_digest': q['input_digest'], 'confirm_paid': True,
        'confirm_reference_transfer': False,
    } for _ in range(2)]

    def confirm(body):
        barrier.wait(timeout=5)
        return client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(confirm, commands))
    assert sorted(r.status_code for r in responses) == [200, 201], [(r.status_code, r.text) for r in responses]
    assert responses[0].json()['id'] == responses[1].json()['id']
    assert len(invokes(calls)) == 1
    tid = responses[0].json()['id']
    for command in commands:
        recovered = client.get(f'/api/projects/{p["id"]}/visual-assets/image-requests/{command["request_id"]}')
        assert recovered.status_code == 200 and recovered.json()['id'] == tid
    with connect() as db:
        assert db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?', (p['id'],)).fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM usage_ledger WHERE project_id=?', (p['id'],)).fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM image_commands WHERE project_id=?', (p['id'],)).fetchone()[0] == 2
