"""Disposable canvas QA backend. No operator configuration or external network."""
import os
from pathlib import Path
import socket
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BLOCKED_NETWORK = []


def deny_network(*args, **kwargs):
    BLOCKED_NETWORK.append('Unexpected real network/DNS attempt blocked')
    raise RuntimeError('Canvas QA forbids external network/DNS; use MockTransport')


def install_network_boundary():
    """Same transport/socket boundary as offline_qa, with DNS and UDP covered."""
    import httpx

    async def deny_async(*args, **kwargs):
        deny_network()

    httpx.HTTPTransport.handle_request = deny_network
    httpx.AsyncHTTPTransport.handle_async_request = deny_async
    loopback = {'127.0.0.1', '::1', b'127.0.0.1', b'::1'}
    original_dns = socket.getaddrinfo

    def local_dns(host, *args, **kwargs):
        if host is not None and host not in loopback:
            deny_network()
        return original_dns(host, *args, **kwargs)

    socket.getaddrinfo = local_dns
    socket.gethostbyname = deny_network
    socket.gethostbyname_ex = deny_network
    socket.gethostbyaddr = deny_network
    socket.create_connection = deny_network
    socket.socket.sendto = deny_network
    if hasattr(socket.socket, 'sendmsg'):
        socket.socket.sendmsg = deny_network
    # Windows asyncio needs a loopback socketpair. Keep that mechanism usable.
    for method in ('connect', 'connect_ex'):
        original = getattr(socket.socket, method)

        def local_connect(sock, address, _original=original):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in loopback:
                deny_network()
            return _original(sock, address)

        setattr(socket.socket, method, local_connect)


def configure_environment(folder):
    # Never let inherited provider settings or a real .env affect this process.
    for name in tuple(os.environ):
        if name.startswith(('FRAMEFORGE_MINIMAX_', 'FRAMEFORGE_LLM_', 'LANGSMITH_', 'LANGCHAIN_')):
            del os.environ[name]
    os.environ.update({
        'FRAMEFORGE_DATA': str(folder),
        'FRAMEFORGE_CONFIG_FILE': str(Path(folder) / 'absent.env'),
        'FRAMEFORGE_MINIMAX_API_KEY': '',
        'FRAMEFORGE_LLM_API_KEY': '',
        'FRAMEFORGE_LLM_MODE': 'mock',
        'FRAMEFORGE_ENABLE_EXTERNAL_MODELS': 'false',
        'FRAMEFORGE_ALLOW_PAID_EXTERNAL_CALLS': 'false',
        'LANGCHAIN_TRACING_V2': 'false',
        'LANGSMITH_TRACING': 'false',
    })


def main():
    with tempfile.TemporaryDirectory(prefix='frameforge-c01-qa-') as folder:
        configure_environment(folder)
        install_network_boundary()
        from backend.app.main import app, DATA_DIR, DB
        if DATA_DIR.resolve() != Path(folder).resolve() or DB.resolve().parent != Path(folder).resolve():
            raise RuntimeError('QA storage isolation failed')

        @app.get('/api/qa-isolation')
        def isolation():
            return {'suite': 'canvas-C01', 'temporary_data': True, 'external_network': False}

        import uvicorn
        uvicorn.run(app, host='127.0.0.1', port=8791, log_level='warning')


if __name__ == '__main__':
    main()
