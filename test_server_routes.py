"""server.py の経路の試験: 静的配信の範囲・未知経路・unit の検証"""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

import server


class ServerRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"} if body else {}
        conn.request(method, path, body=body, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, res.getheader("Content-Type") or "", data

    def test_top_page_is_served(self):
        status, _, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"3DDesigner", data)

    def test_source_files_are_not_served(self):
        for path in ("/server.py", "/figure_base.py", "/test_regressions.py",
                     "/VERSION"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 404, path)

    def test_unknown_post_route_is_json_404(self):
        status, ctype, data = self.request(
            "POST", "/api/no-such-route", body=b"{}")
        self.assertEqual(status, 404)
        self.assertIn("application/json", ctype)
        self.assertIn("error", json.loads(data))

    def test_mesh_rejects_non_mm_unit(self):
        body = json.dumps({"points": [[0, 0], [100, 0], [100, 100], [0, 100]],
                           "depth": 20, "unit": "cm"}).encode()
        status, _, data = self.request("POST", "/api/mesh", body=body)
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))

    def test_mesh_accepts_mm_unit(self):
        body = json.dumps({"points": [[0, 0], [100, 0], [100, 100], [0, 100]],
                           "depth": 20, "unit": "mm"}).encode()
        status, _, data = self.request("POST", "/api/mesh", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(data[:4], b"glTF")


if __name__ == "__main__":
    unittest.main()
