import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from scripts.web.web_server import AutoApplyWebHandler

class SessionLogoutTest(unittest.TestCase):
    def test_logout_invalidates_only_that_session_and_preserves_bearer(self):
        class Handler(AutoApplyWebHandler):
            admin_token = 'synthetic-test-token'
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        def request(path, body=None, headers=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers or {})
            with urllib.request.urlopen(req) as response:
                return json.load(response), response.headers
        try:
            _, h1 = request('/api/auth/login', {'token':'synthetic-test-token'})
            _, h2 = request('/api/auth/login', {'token':'synthetic-test-token'})
            c1, c2 = h1['Set-Cookie'].split(';')[0], h2['Set-Cookie'].split(';')[0]
            self.assertNotEqual(c1, c2)
            self.assertTrue(request('/api/auth/status', headers={'Cookie':c1})[0]['authenticated'])
            request('/api/auth/logout', {}, {'Cookie':c1})
            self.assertFalse(request('/api/auth/status', headers={'Cookie':c1})[0]['authenticated'])
            self.assertTrue(request('/api/auth/status', headers={'Cookie':c2})[0]['authenticated'])
            self.assertTrue(request('/api/auth/status', headers={'Authorization':'Bearer synthetic-test-token'})[0]['authenticated'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
