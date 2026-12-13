"""server.py の経路の試験: 静的配信の範囲・未知経路・unit の検証"""
import http.client
import json
import struct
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

    def test_mesh_glb_converts_mm_to_meters_without_changing_obj(self):
        # A nonzero origin guards against scaling only the size (or only Z).
        body = json.dumps({
            "points": [[23.125, 7.25], [273.125, 7.25],
                       [273.125, 157.25], [23.125, 157.25]],
            "depth": 17.25, "unit": "mm",
        }).encode()
        status, ctype, data = self.request("POST", "/api/mesh?format=glb", body=body)
        self.assertEqual((status, ctype), (200, "model/gltf-binary"))
        magic, version, length = struct.unpack_from("<4sII", data)
        self.assertEqual((magic, version, length), (b"glTF", 2, len(data)))
        json_size, chunk = struct.unpack_from("<I4s", data, 12)
        self.assertEqual(chunk, b"JSON")
        doc = json.loads(data[20:20 + json_size])
        bin_header = 20 + json_size
        _, chunk = struct.unpack_from("<I4s", data, bin_header)
        self.assertEqual(chunk, b"BIN\x00")
        position_id = doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
        position = doc["accessors"][position_id]
        view = doc["bufferViews"][position["bufferView"]]
        self.assertEqual((position["componentType"], position["type"], position["count"]),
                         (5126, "VEC3", 8))
        start = bin_header + 8 + view.get("byteOffset", 0) + position.get("byteOffset", 0)
        xyz = tuple(zip(*struct.iter_unpack("<fff", data[start:start + position["count"] * 12])))
        minimum, maximum = list(map(min, xyz)), list(map(max, xyz))
        for actual, expected in zip(minimum, [0.023125, -0.15725, 0]):
            self.assertAlmostEqual(actual, expected, places=7)
        for actual, expected in zip(maximum, [0.273125, -0.00725, 0.01725]):
            self.assertAlmostEqual(actual, expected, places=7)
        self.assertEqual(position["min"], minimum)
        self.assertEqual(position["max"], maximum)

        status, _, data = self.request("POST", "/api/mesh?format=obj", body=body)
        self.assertEqual(status, 200)
        points = [tuple(map(float, line.split()[1:]))
                  for line in data.decode().splitlines() if line.startswith("v ")]
        xyz = tuple(zip(*points))
        self.assertEqual(list(map(min, xyz)), [23.125, -157.25, 0])
        self.assertEqual(list(map(max, xyz)), [273.125, -7.25, 17.25])


if __name__ == "__main__":
    unittest.main()
