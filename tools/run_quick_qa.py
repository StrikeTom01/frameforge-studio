"""Quick browser QA: real application, temporary DB, external HTTP fixtures only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.qa_canvas_server import BLOCKED_NETWORK, configure_environment, install_network_boundary


def main():
    with tempfile.TemporaryDirectory(prefix='frameforge-quick-qa-') as folder:
        configure_environment(folder)
        install_network_boundary()
        # Ephemeral, deliberately synthetic credential: never copied from operator settings.
        os.environ['FRAMEFORGE_MINIMAX_API_KEY'] = 'qa-not-a-real-key-' + secrets.token_hex(16)
        os.environ['FRAMEFORGE_FRONTEND_DIST'] = str(ROOT / 'frontend/dist-quick-qa')
        for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
            os.environ.pop(name, None)

        import httpx
        import imageio_ffmpeg
        from PIL import Image, ImageDraw

        fixtures = Path(folder) / 'fixtures'
        fixtures.mkdir()
        poster = fixtures / 'OFFLINE_FIXTURE_NOT_AI.png'
        frame = Image.new('RGB', (256, 256), (24, 62, 96))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((50, 50, 206, 180), outline='white', width=5)
        draw.text((20, 210), 'OFFLINE QA - NOT AI', fill='white')
        frame.save(poster)
        video = fixtures / 'OFFLINE_FIXTURE_NOT_AI.mp4'
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                        '-loop', '1', '-i', str(poster), '-t', '4', '-r', '24', '-an', '-c:v', 'libx264',
                        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)], check=True, timeout=25)
        audio = fixtures / 'OFFLINE_FIXTURE_NOT_AI.wav'
        with wave.open(str(audio), 'wb') as stream:
            stream.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            stream.writeframes(b'\0\0' * 16000 * 2)
        video_bytes = video.read_bytes()
        video_hash = hashlib.sha256(video_bytes).hexdigest()
        events, jobs, unexpected = [], {}, []
        scenario = {'name': 'success'}
        real_dns = socket.getaddrinfo

        def fixture_dns(host, *args, **kwargs):
            if host == 'cdn.token6688.com':
                # Synthetic answer for the real adapter's SSRF validation; no DNS request.
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))]
            return real_dns(host, *args, **kwargs)

        socket.getaddrinfo = fixture_dns

        def transport_handler(request):
            host, path, method = request.url.host, request.url.path, request.method
            if request.url.scheme != 'https':
                raise AssertionError('QA transport requires HTTPS fixture URLs')
            payload = json.loads(request.content) if request.content else None
            if host == 'ningke.token6688.com':
                if method == 'GET' and path == '/v1/skills/models':
                    return httpx.Response(200, json={'models': []})
                if method == 'GET' and path == '/v1/skills/models/minimax-h3':
                    return httpx.Response(200, json={'name': 'minimax-h3'})
                if method == 'POST' and path == '/v1/pricing-estimate':
                    events.append({'type': 'estimate', 'payload': payload})
                    if scenario['name'] == 'quote_failure':
                        return httpx.Response(503, json={'message': 'Offline fixture quote unavailable'})
                    return httpx.Response(200, json={
                        'effective_total_rmb': 1.25, 'max_effective_total_rmb': 1.75,
                        'required_freeze_rmb': 1.50, 'billing_mode': 'fixed_amount'})
                if method == 'POST' and path == '/v1/media/generate':
                    reference_hashes = {}
                    safe_params = dict(payload['params'])
                    for field in ('images', 'videos', 'audios'):
                        values = safe_params.get(field, [])
                        reference_hashes[field] = [hashlib.sha256(base64.b64decode(v.split(',', 1)[1], validate=True)).hexdigest()
                                                   for v in values]
                        if values:
                            safe_params[field] = [f'sha256:{digest}' for digest in reference_hashes[field]]
                    job_id = f'quick-fixture-{len(jobs) + 1}'
                    jobs[job_id] = {'scenario': scenario['name'], 'polls': 0}
                    events.append({'type': 'submit', 'job_id': job_id, 'client_request_id': payload['client_request_id'],
                                   'prompt': payload['prompt'], 'parameters': safe_params, 'reference_hashes': reference_hashes})
                    if scenario['name'] == 'lost_provider_receipt':
                        raise httpx.ReadTimeout('Synthetic accepted order, lost provider receipt')
                    return httpx.Response(200, json={'data': {'task_id': job_id}})
                if method == 'GET' and path.startswith('/v1/tasks/'):
                    job_id = path.rsplit('/', 1)[1]
                    job = jobs[job_id]
                    job['polls'] += 1
                    events.append({'type': 'status', 'job_id': job_id})
                    if job['scenario'] == 'remote_failure':
                        return httpx.Response(200, json={'status': 'failed', 'is_final': True,
                                                       'error': {'message': 'OFFLINE_FIXTURE_REMOTE_FAILURE'}})
                    if job['scenario'] == 'running' or job['polls'] == 1:
                        return httpx.Response(200, json={'status': 'running', 'is_final': False})
                    return httpx.Response(200, json={'status': 'completed', 'is_final': True,
                                                   'output_url': f'https://cdn.token6688.com/{job_id}.mp4'})
            if host == 'cdn.token6688.com' and method == 'GET' and path.endswith('.mp4'):
                job_id = path.removeprefix('/').removesuffix('.mp4')
                job = jobs[job_id]
                events.append({'type': 'download', 'job_id': job_id})
                content = b'NOT_A_VIDEO' if job['scenario'] == 'invalid_video' else video_bytes
                return httpx.Response(200, content=content, headers={'content-type': 'video/mp4'})
            unexpected.append(f'{method} {host}{path}')
            raise AssertionError('Unexpected external fixture route')

        transport = httpx.MockTransport(transport_handler)
        real_async_client = httpx.AsyncClient

        class FixtureClient(real_async_client):
            def __init__(self, *args, **kwargs):
                kwargs.update(transport=transport, trust_env=False)
                super().__init__(*args, **kwargs)

        # Preserve actual provider normalization, submit/status/download, task service and DB.
        httpx.AsyncClient = FixtureClient
        from backend.app.main import app, DATA_DIR, DB
        from backend.app.p3.connection import require_local
        from backend.app.p3.repository import connect
        from fastapi import Request
        from fastapi.responses import FileResponse
        from pydantic import BaseModel
        from typing import Literal

        if DATA_DIR.resolve() != Path(folder).resolve() or DB.resolve().parent != Path(folder).resolve():
            raise RuntimeError('Quick QA storage isolation failed')
        if not (Path(os.environ['FRAMEFORGE_FRONTEND_DIST']) / 'index.html').is_file():
            raise RuntimeError('Build frontend/dist-quick-qa before starting quick QA')

        class Scenario(BaseModel):
            name: Literal['success', 'running', 'quote_failure', 'remote_failure', 'invalid_video', 'lost_provider_receipt']

        @app.get('/api/qa-isolation')
        def isolation():
            return {'suite': 'quick', 'temporary_data': True, 'external_network': False, 'provider': 'HTTP_MOCK_NOT_AI'}

        @app.post('/api/qa-scenario')
        def set_scenario(body: Scenario, request: Request):
            require_local(request)
            scenario['name'] = body.name
            return {'name': body.name}

        @app.get('/api/qa-events')
        def evidence(request: Request):
            require_local(request)
            with connect() as db:
                counts = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                          for table in ('projects', 'assets', 'generation_tasks', 'usage_ledger')}
            return {'events': events, 'orders': len(jobs), 'counts': counts, 'unexpected': unexpected,
                    'blocked_network': BLOCKED_NETWORK, 'artifact_sha256': video_hash,
                    'fixture': True, 'ai_quality_verified': False}

        @app.get('/api/qa-fixtures/video')
        def reference_video():
            return FileResponse(video, media_type='video/mp4')

        @app.get('/api/qa-fixtures/audio')
        def reference_audio():
            return FileResponse(audio, media_type='audio/wav')

        import uvicorn
        uvicorn.run(app, host='127.0.0.1', port=8794, log_level='warning')


if __name__ == '__main__':
    main()
