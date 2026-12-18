import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from scripts.web.web_server import AutoApplyWebHandler


class PublicPrivacyTest(unittest.TestCase):
    def test_owner_telemetry_requires_authentication(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), AutoApplyWebHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for path in ('/api/overview', '/api/applications'):
                with self.subTest(path=path):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}{path}')
                    self.assertEqual(error.exception.code, 401)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

class SnapshotPrivacyTest(unittest.TestCase):
    def test_public_snapshot_rejects_private_fields(self):
        from scripts.web.build_web_data import public_snapshot
        data = {'projectName': 'MK AutoApply', 'version': '1.0',
                'profile': {'fullName': 'Secret'}, 'answers': [{'answer': 'Secret'}],
                'recentApplications': [{'company': 'Secret'}],
                'totals': {'submitted': 4, 'private': 'Secret'},
                'unknown': 'Secret'}
        result = public_snapshot(data)
        self.assertEqual(result, {'projectName': 'MK AutoApply', 'version': '1.0',
                                  'totals': {'submitted': 4}})

    def test_invalid_values_are_excluded(self):
        from scripts.web.build_web_data import public_snapshot
        data = {'totals': {'submitted': {'private': 'secret'}, 'failed': 'secret', 'skipped': 2}}
        self.assertEqual(public_snapshot(data), {'totals': {'skipped': 2}})


class StaticContainmentTest(unittest.TestCase):
    def test_sibling_and_symlink_are_forbidden(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dist = root / 'dist'
            dist.mkdir()
            sibling = root / 'dist-private'
            sibling.mkdir()
            (sibling / 'secret.txt').write_text('secret')
            (dist / 'leak').symlink_to(sibling, target_is_directory=True)
            with patch('scripts.web.web_server.DIST_DIR', dist):
                server = ThreadingHTTPServer(('127.0.0.1', 0), AutoApplyWebHandler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    for path in ('/../dist-private/secret.txt', '/leak/secret.txt'):
                        with self.subTest(path=path):
                            with self.assertRaises(urllib.error.HTTPError) as err:
                                urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}{path}')
                            self.assertEqual(err.exception.code, 403)
                            err.exception.close()
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()
