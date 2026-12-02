"""Disposable offline browser fixture. Run as a module; never imported by production."""
import os
import socket
import subprocess
import tempfile
from contextlib import contextmanager, ExitStack
from pathlib import Path
from unittest.mock import patch


@contextmanager
def offline_network():
    """Allow loopback server plumbing without any external HTTP, socket or DNS."""
    import httpx

    def forbidden(*args, **kwargs):
        raise RuntimeError('External network/DNS forbidden in export QA')

    async def async_forbidden(*args, **kwargs):
        forbidden()

    def loopback(host):
        if isinstance(host, bytes):
            host = host.decode('ascii')
        if host not in ('127.0.0.1', '::1', 'localhost'):
            forbidden()
        return '127.0.0.1' if host == 'localhost' else host

    original_dns = socket.getaddrinfo

    def numeric_addresses(host, port, family=0, type=0, proto=0, flags=0):
        numeric = loopback(host)
        if host == 'localhost' and family == socket.AF_INET6:
            numeric = '::1'
        return original_dns(numeric, port, family, type, proto, flags | socket.AI_NUMERICHOST)

    def guarded_connect(original):
        def guarded(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                address = (loopback(address[0]), *address[1:])
            return original(sock, address)
        return guarded

    original_sendto = socket.socket.sendto
    def sendto(sock, data, *args):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            address = args[-1]
            args = (*args[:-1], (loopback(address[0]), *address[1:]))
        return original_sendto(sock, data, *args)

    with ExitStack() as stack:
        stack.enter_context(patch.object(httpx.HTTPTransport, 'handle_request', forbidden))
        stack.enter_context(patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', async_forbidden))
        for method in ('connect', 'connect_ex'):
            stack.enter_context(patch.object(socket.socket, method, guarded_connect(getattr(socket.socket, method))))
        stack.enter_context(patch.object(socket.socket, 'sendto', sendto))
        stack.enter_context(patch.object(socket, 'getaddrinfo', numeric_addresses))
        stack.enter_context(patch.object(socket, 'gethostbyname', loopback))
        stack.enter_context(patch.object(socket, 'gethostbyname_ex', lambda host: ('localhost', [], [loopback(host)])))
        stack.enter_context(patch.object(socket, 'gethostbyaddr', lambda host: ('localhost', [], [loopback(host)])))
        yield


def main():
    with tempfile.TemporaryDirectory(prefix='frameforge-export-qa-') as directory, offline_network():
        os.environ.update(FRAMEFORGE_DATA=directory, FRAMEFORGE_CONFIG_FILE=str(Path(directory) / 'absent.env'),
                          FRAMEFORGE_MINIMAX_API_KEY='', FRAMEFORGE_LLM_API_KEY='', FRAMEFORGE_LLM_MODE='mock',
                          FRAMEFORGE_ENABLE_EXTERNAL_MODELS='false', FRAMEFORGE_ALLOW_PAID_EXTERNAL_CALLS='false')
        from backend.app.main import app, MEDIA_DIR
        from .api import router as export_router
        from . import repository as repo, service
        # main owns schema/router registration and the sole startup/shutdown lifespan.
        pid, timestamp = repo.ident(), repo.now()
        with repo.connect() as db:
            db.execute('INSERT INTO projects VALUES(?,?,?,?,?,?,?,?,?,?,?)', (pid, '本地导出 QA', 'Offline fixture', 'QA', 'QA', '16:9', 'draft', '', timestamp, timestamp, 1))
        paths = {}
        for name, color in [('red.mp4', 'red'), ('blue.mp4', 'blue'), ('music.wav', None)]:
            aid = repo.ident()
            path = MEDIA_DIR / (aid + Path(name).suffix)
            args = [service.ffmpeg(), '-v', 'error', '-y', '-f', 'lavfi', '-i']
            args += [f'color=c={color}:s=96x64:r=24:d=1.2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p'] if color else ['sine=frequency=880:duration=0.5']
            subprocess.run(args + [str(path)], check=True, capture_output=True, timeout=30)
            with repo.connect() as db:
                db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?,?)', (aid, pid, name, 'video/mp4' if color else 'audio/wav', '/media/' + path.name, path.stat().st_size, timestamp))
            paths[aid] = path

        @app.get('/api/exports-qa')
        def isolation():
            with repo.connect() as db:
                count = db.execute('SELECT COUNT(*) FROM generation_tasks WHERE project_id=?', (pid,)).fetchone()[0]
            registrations = sum(getattr(route, 'original_router', None) is export_router or
                                (getattr(route, 'path', None) == '/api/projects/{project_id}/exports/jobs' and 'POST' in (getattr(route, 'methods', None) or ()))
                                for route in app.routes)
            return {'project_id': pid, 'temporary_data': str(repo.DATA_DIR) == directory, 'external_network': False, 'orders': count,
                    'export_router_registrations': registrations, 'export_worker_started': service._pool is not None and not service._shutdown.is_set()}

        @app.post('/api/exports-qa/media/{asset_id}')
        def hide_media(asset_id: str, hidden: bool):
            from fastapi import HTTPException
            if asset_id not in paths:
                raise HTTPException(404)
            path = paths[asset_id]
            (path if hidden else path.with_suffix('.hidden')).rename(path.with_suffix('.hidden') if hidden else path)
            return {'hidden': hidden}

        import uvicorn
        uvicorn.run(app, host='127.0.0.1', port=8798, log_level='warning')


if __name__ == '__main__':
    main()
