"""Decode actual bytes delivered by a fake HTTP server, without contacting any network."""
import asyncio
import socket
import subprocess

import httpx
import imageio_ffmpeg
import pytest

from backend.app.p3.providers import MiniMaxVideoProvider, ProviderError


def test_download_checks_actual_video_and_does_not_forward_credentials(tmp_path, monkeypatch):
    source = tmp_path / 'source.mp4'
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:d=0.2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)], check=True)
    monkeypatch.setenv('FRAMEFORGE_DATA', str(tmp_path))
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))])
    real_client = httpx.AsyncClient
    requests = []
    content = [source.read_bytes()]
    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=content[0])
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)))
    provider = MiniMaxVideoProvider()
    result = asyncio.run(provider._download('https://cdn.example.com/video.mp4', '../../unsafe-id'))
    assert requests[0].headers.get('Authorization') is None
    assert (tmp_path / 'media/generated' / result['artifact_filename']).is_file()
    assert '..' not in result['artifact_filename']
    content[0] = b'<html>upstream failure</html>'
    with pytest.raises(ProviderError, match='视频'):
        asyncio.run(provider._download('https://cdn.example.com/video.mp4', 'invalid-result'))
    assert not list((tmp_path / 'media/generated').glob('*.part'))


@pytest.mark.parametrize('url', ['http://example.com/video', 'https://127.0.0.1/video', 'https://user:secret@example.com/video'])
def test_download_rejects_non_public_or_credential_urls(url, monkeypatch):
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(ProviderError):
        asyncio.run(MiniMaxVideoProvider()._download(url, 'test'))
