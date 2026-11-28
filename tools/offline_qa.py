"""Offline QA: disposable storage before app import, no inherited paid credentials."""
import os
from pathlib import Path
import socket
import tempfile

import httpx
import pytest


# main/repositories capture this path at import time. Individual test files must
# also be safe to run alone without opening the user's real studio database.
_storage = tempfile.TemporaryDirectory(prefix='frameforge-offline-qa-')
os.environ['FRAMEFORGE_DATA'] = _storage.name
# Configuration is loaded during main.py import, before autouse fixtures run.
# Never resolve the user's .env, inherited API key or runtime DPAPI file here.
os.environ['FRAMEFORGE_CONFIG_FILE'] = str(Path(_storage.name) / 'absent-qa-config.env')
os.environ['FRAMEFORGE_MINIMAX_API_KEY'] = ''


@pytest.fixture(autouse=True)
def offline_boundary(monkeypatch):
    for name in tuple(os.environ):
        if name.startswith('FRAMEFORGE_MINIMAX_'):
            monkeypatch.delenv(name)

    def deny_network(*args, **kwargs):
        pytest.fail('External network/DNS is forbidden; inject a fake provider or MockTransport')

    async def deny_async_network(*args, **kwargs):
        deny_network()

    monkeypatch.setattr(socket, 'getaddrinfo', deny_network)
    monkeypatch.setattr(socket, 'create_connection', deny_network)
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', deny_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', deny_async_network)

    # Windows asyncio may create a local socketpair. Permit only that loopback
    # mechanism; direct connections to external numeric IPs are blocked too.
    for method in ('connect', 'connect_ex'):
        original = getattr(socket.socket, method)

        def guarded(sock, address, _original=original):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                if address[0] not in {'127.0.0.1', '::1'}:
                    deny_network()
            return _original(sock, address)

        monkeypatch.setattr(socket.socket, method, guarded)
