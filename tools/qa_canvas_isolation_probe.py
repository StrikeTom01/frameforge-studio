"""Child-process isolation assertions; invoked once per case by the pytest wrapper."""
import asyncio
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.qa_canvas_server import configure_environment, install_network_boundary


class IsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory(prefix='canvas-boundary-check-')
        # Deliberately inherited synthetic values must not reach the real app.
        os.environ['FRAMEFORGE_MINIMAX_API_KEY'] = 'qa-inheritance-sentinel'
        os.environ['FRAMEFORGE_LLM_API_KEY'] = 'qa-inheritance-sentinel'
        configure_environment(cls.storage.name)
        install_network_boundary()

    @classmethod
    def tearDownClass(cls):
        cls.storage.cleanup()

    def test_environment_and_real_app_use_only_temporary_storage(self):
        self.assertEqual(os.environ['FRAMEFORGE_MINIMAX_API_KEY'], '')
        self.assertEqual(os.environ['FRAMEFORGE_LLM_API_KEY'], '')
        self.assertFalse(Path(os.environ['FRAMEFORGE_CONFIG_FILE']).exists())
        from backend.app import main
        self.assertEqual(main.DATA_DIR.resolve(), Path(self.storage.name).resolve())
        self.assertEqual(main.DB.resolve().parent, Path(self.storage.name).resolve())
        self.assertEqual(Path(main.__file__).resolve(), Path(__file__).resolve().parents[1] / 'backend/app/main.py')

    def test_tcp_dns_and_udp_are_blocked_before_io(self):
        with socket.socket() as sock:
            for method in (sock.connect, sock.connect_ex):
                with self.subTest(method=method.__name__), self.assertRaises(RuntimeError):
                    method(('192.0.2.1', 443))
        with self.assertRaises(RuntimeError):
            socket.getaddrinfo('qa-network-test.invalid', 443)
        with self.assertRaises(RuntimeError):
            socket.gethostbyname('qa-network-test.invalid')
        with self.assertRaises(RuntimeError):
            socket.create_connection(('192.0.2.1', 443))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            with self.assertRaises(RuntimeError):
                sock.sendto(b'not-sent', ('192.0.2.1', 53))

    def test_sync_and_async_http_are_blocked(self):
        with httpx.Client(trust_env=False) as client:
            with self.assertRaises(RuntimeError):
                client.get('https://qa-network-test.invalid')

        async def check():
            async with httpx.AsyncClient(trust_env=False) as client:
                with self.assertRaises(RuntimeError):
                    await client.get('https://qa-network-test.invalid')
        asyncio.run(check())

    def test_external_fixture_transport_still_works_without_network(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={'fixture': True}))
        with httpx.Client(transport=transport, trust_env=False) as client:
            self.assertEqual(client.get('https://qa-network-test.invalid').json(), {'fixture': True})


if __name__ == '__main__':
    unittest.main()
