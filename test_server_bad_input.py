"""不正な入力でもサーバが応答なしに接続を切らないことの試験。

Content-Length が数値でない場合と、JSON 本文がオブジェクトでない場合は、
例外が漏れて接続が切れるのではなく 400 が返らなければならない
（/api/wearing-report の既存の形に揃える）。
"""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

import server


class BadInputEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def raw_post(self, path, body, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_non_numeric_content_length_is_400(self):
        status, _ = self.raw_post("/api/mesh", b"{}", {"Content-Length": "abc"})
        self.assertEqual(status, 400)

    def test_non_object_json_is_400_with_error_body(self):
        for path, body in (
            ("/api/mesh", b"[1, 2, 3]"),
            ("/api/visual-hull", b"[1, 2, 3]"),
            ("/api/figure", b'"hello"'),
            ("/api/figure", b"42"),
        ):
            with self.subTest(path=path, body=body):
                status, payload = self.raw_post(
                    path, body, {"Content-Type": "application/json"})
                self.assertEqual(status, 400)
                self.assertIn("error", json.loads(payload))

    def test_good_mesh_request_still_works(self):
        body = json.dumps(
            {"points": [[0, 0], [10, 0], [10, 10], [0, 10]], "depth": 5}).encode()
        status, _ = self.raw_post(
            "/api/mesh", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
