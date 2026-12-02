"""Pytest/unittest-compatible wrappers; every boundary check gets a fresh process."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest

import httpx

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / 'tools/qa_canvas_isolation_probe.py'


class IsolationTests(unittest.TestCase):
    def run_probe(self, method):
        # Never install the runner boundary or import the app in the pytest process.
        # The root autouse boundary remains active throughout subprocess execution.
        environment = dict(os.environ)
        patched_functions = [
            (socket, name, getattr(socket, name))
            for name in ('getaddrinfo', 'gethostbyname', 'gethostbyname_ex',
                         'gethostbyaddr', 'create_connection')
        ] + [
            (socket.socket, name, getattr(socket.socket, name))
            for name in ('connect', 'connect_ex', 'sendto', 'sendmsg')
            if hasattr(socket.socket, name)
        ] + [
            (httpx.HTTPTransport, 'handle_request', httpx.HTTPTransport.handle_request),
            (httpx.AsyncHTTPTransport, 'handle_async_request', httpx.AsyncHTTPTransport.handle_async_request),
        ]
        application = sys.modules.get('backend.app.main')
        storage = (application.DATA_DIR, application.DB) if application is not None else None
        try:
            result = subprocess.run(
                [sys.executable, '-I', '-B', '-X', 'utf8', str(PROBE), f'IsolationTests.{method}', '-v'],
                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            # Exit success alone is insufficient: the child must execute this exact case.
            self.assertIn(f'{method} (__main__.IsolationTests.{method})', result.stderr)
            self.assertIn('Ran 1 test', result.stderr)
            self.assertTrue(result.stderr.rstrip().endswith('OK'), result.stderr)
        finally:
            # Do not print environment contents: inherited credentials must stay private.
            self.assertTrue(dict(os.environ) == environment, 'Isolation probe modified the parent environment')
            for owner, name, original in patched_functions:
                self.assertIs(getattr(owner, name), original, f'Isolation probe replaced parent {name}')
            self.assertIs(sys.modules.get('backend.app.main'), application)
            if application is not None:
                self.assertEqual((application.DATA_DIR, application.DB), storage)

    def test_environment_and_real_app_use_only_temporary_storage(self):
        self.run_probe(self._testMethodName)

    def test_tcp_dns_and_udp_are_blocked_before_io(self):
        self.run_probe(self._testMethodName)

    def test_sync_and_async_http_are_blocked(self):
        self.run_probe(self._testMethodName)

    def test_external_fixture_transport_still_works_without_network(self):
        self.run_probe(self._testMethodName)


if __name__ == '__main__':
    unittest.main()
