"""QA-only network boundary: use spies, never make an external connection."""
import socket

import httpx
import pytest

from backend.app.exports.qa_server import offline_network


def test_qa_boundary_blocks_connect_connect_ex_and_dns_and_restores(monkeypatch):
    calls = []
    def connect_spy(sock, address):
        calls.append(address)
        return 0
    def dns_spy(*args):
        calls.append(args)
        return []
    monkeypatch.setattr(socket.socket, 'connect', connect_spy)
    monkeypatch.setattr(socket.socket, 'connect_ex', connect_spy)
    monkeypatch.setattr(socket, 'getaddrinfo', dns_spy)
    with offline_network():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as stream:
            for method in (stream.connect, stream.connect_ex):
                with pytest.raises(RuntimeError, match='forbidden'):
                    method(('203.0.113.9', 443))
                with pytest.raises(RuntimeError, match='forbidden'):
                    method(('external.invalid', 443))
                method(('127.0.0.1', 8798))
        for lookup in (socket.gethostbyname, socket.gethostbyname_ex, socket.gethostbyaddr):
            with pytest.raises(RuntimeError, match='forbidden'):
                lookup('external.invalid')
        with pytest.raises(RuntimeError, match='forbidden'):
            socket.getaddrinfo('external.invalid', 443)
        socket.getaddrinfo('localhost', 8798)
        assert socket.gethostbyname('localhost') == '127.0.0.1'
        with pytest.raises(RuntimeError, match='forbidden'):
            httpx.HTTPTransport().handle_request(httpx.Request('GET', 'https://external.invalid'))
        # No event loop: its Windows wake-up socket must not use our connect spy.
        pending = httpx.AsyncHTTPTransport().handle_async_request(httpx.Request('GET', 'https://external.invalid'))
        with pytest.raises(RuntimeError, match='forbidden'):
            pending.send(None)
    assert socket.socket.connect is connect_spy
    assert socket.socket.connect_ex is connect_spy
    assert socket.getaddrinfo is dns_spy
    assert all('external.invalid' not in str(call) and '203.0.113.9' not in str(call) for call in calls)


def test_qa_boundary_blocks_udp_without_a_connected_socket():
    with offline_network(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:
        with pytest.raises(RuntimeError, match='forbidden'):
            stream.sendto(b'offline-test', ('203.0.113.9', 53))
