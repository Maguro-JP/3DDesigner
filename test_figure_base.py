"""figure_base（素体生成）の回帰試験。

素体の寸法比率と形状の健全性を数値で固定する:
- 身長・頭身がパラメータどおりになる
- バスト/ウエスト/ヒップの幅が周長パラメータから決まる楕円幅と一致し、
  ウエストが両者より細い（女性の素体としての輪郭）
- 鼻が顔の前面より前に出て、顎が頬より狭い（顔の造形が存在する）
- 脚が2本に分かれ、足が前に伸び、腕が体の横に付く
- 全パーツが閉じた多様体で、体積が正
- パラメータ検証（未知キー・範囲外・ウエスト>=バスト等）はエラー
- 決め打ち生成ではなく、パラメータを変えると寸法が追随する
"""
import http.client
import json
import math
import struct
import threading
import unittest
from collections import Counter
from http.server import ThreadingHTTPServer

import figure_base
import server


def _mesh(params=None):
    return figure_base.base_body_mesh(figure_base.validate_options(params or {}))


def _band(vertices, y_lo, y_hi):
    return [v for v in vertices if y_lo <= v[1] <= y_hi]


class MeshShapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.params = figure_base.validate_options({})
        cls.vertices, cls.faces = _mesh()
        cls.ana = figure_base.anatomy(cls.params)

    def test_height_and_heads_match_parameters(self):
        ys = [v[1] for v in self.vertices]
        self.assertAlmostEqual(max(ys) - min(ys), self.params["height"], places=3)
        self.assertAlmostEqual(min(ys), 0.0, places=6)
        head = self.params["height"] - self.ana["chin"]
        self.assertAlmostEqual(head, self.params["height"] / self.params["heads"],
                               places=6)

    def test_closed_manifold_parts(self):
        loft_v, loft_f, arms = figure_base.base_body_parts(self.params)
        for verts, faces in [(loft_v, loft_f)] + arms:
            counts = Counter()
            for a, b, c in faces:
                for edge in ((a, b), (b, c), (c, a)):
                    counts[tuple(sorted(edge))] += 1
            self.assertTrue(counts)
            self.assertTrue(all(n == 2 for n in counts.values()),
                            "every edge must be shared by exactly two faces")
            self.assertGreater(figure_base._signed_volume(verts, faces), 0.0)

    def test_no_degenerate_or_nan_vertices(self):
        for v in self.vertices:
            self.assertTrue(all(math.isfinite(x) for x in v))
        self.assertEqual(len(set(self.vertices)), len(self.vertices))

    def test_girth_widths_follow_parameters(self):
        loft_v, _, _ = figure_base.base_body_parts(self.params)
        m = figure_base.measure_body(loft_v, self.params, all_vertices=self.vertices)
        for key, girth, ratio in (("bust_width_m", "bust", 0.72),
                                  ("waist_width_m", "waist", 0.68),
                                  ("hip_width_m", "hip", 0.72)):
            a, _ = figure_base._radii_from_girth(self.params[girth], ratio)
            self.assertAlmostEqual(m[key], 2 * a, delta=0.006, msg=key)
        self.assertLess(m["waist_width_m"], m["bust_width_m"])
        self.assertLess(m["waist_width_m"], m["hip_width_m"])

    def test_face_has_nose_chin_and_jaw(self):
        loft_v, _, _ = figure_base.base_body_parts(self.params)
        ana, head_len = self.ana, self.ana["head_len"]
        m = figure_base.measure_body(loft_v, self.params, all_vertices=self.vertices)
        # The jaw is narrower than the cheeks, the cheeks narrower than
        # the shoulders: the head is a shaped head, not a cylinder.
        self.assertLess(m["jaw_width_m"], m["cheek_width_m"])
        self.assertLess(m["cheek_width_m"], self.params["shoulder_width"])
        # The nose tip is the foremost point of the face band and stands
        # proud of the forehead plane.
        forehead = _band(loft_v, ana["chin"] + 0.70 * head_len,
                         ana["chin"] + 0.76 * head_len)
        forehead_z = max(v[2] for v in forehead if abs(v[0]) < 0.02)
        self.assertGreater(m["nose_tip_z_m"], forehead_z + 0.008)
        # Eye sockets are dents: at the eye line the surface at the
        # socket angles sits behind the front-centre surface.
        ring = _band(loft_v, ana["chin"] + 0.515 * head_len,
                     ana["chin"] + 0.525 * head_len)
        self.assertTrue(ring)

        def front_z_at(target_phi):
            best = None
            for v in ring:
                phi = math.atan2(v[0], v[2] + 0.0124)
                d = abs(phi - target_phi)
                if best is None or d < best[0]:
                    best = (d, v[2])
            return best[1]

        self.assertLess(front_z_at(0.44), front_z_at(0.0) - 0.0015)

    def test_legs_split_and_feet_point_forward(self):
        loft_v, _, _ = figure_base.base_body_parts(self.params)
        shin = _band(loft_v, self.ana["knee"] - 0.10, self.ana["knee"] - 0.05)
        self.assertTrue(shin)
        self.assertTrue(all(abs(v[0]) > 0.02 for v in shin),
                        "no vertices may bridge the gap between the legs")
        foot = _band(loft_v, 0.0, 0.03)
        ankle = _band(loft_v, self.ana["ankle"] - 0.005, self.ana["ankle"] + 0.005)
        self.assertGreater(max(v[2] for v in foot), max(v[2] for v in ankle) + 0.08)

    def test_arms_hang_beside_the_body(self):
        xs = [abs(v[0]) for v in self.vertices]
        self.assertGreater(max(xs), self.params["shoulder_width"] / 2 + 0.03)
        hand = [v for v in self.vertices if abs(v[0]) > 0.15 and v[1] < 0.75]
        self.assertTrue(hand, "hands must reach below hip height")
        self.assertGreater(min(v[1] for v in hand), 0.45)

    def test_glb_is_well_formed(self):
        result = figure_base.build_base_body({})
        glb = result["glb"]
        self.assertEqual(glb[:4], b"glTF")
        magic, version, total = struct.unpack("<III", glb[:12])
        self.assertEqual(version, 2)
        self.assertEqual(total, len(glb))
        json_len = struct.unpack("<I", glb[12:16])[0]
        doc = json.loads(glb[20:20 + json_len])
        self.assertEqual(doc["accessors"][0]["count"], result["vertex_count"])
        self.assertIn("parametric", result["info"]["source"])

    def test_deterministic(self):
        v1, f1 = _mesh()
        v2, f2 = _mesh()
        self.assertEqual(v1, v2)
        self.assertEqual(f1, f2)

    def test_parameters_change_the_body(self):
        tall = figure_base.build_base_body({"height": 1.75, "heads": 7.5})
        self.assertAlmostEqual(tall["info"]["measurements"]["height_m"], 1.75,
                               places=3)
        wide = figure_base.build_base_body({"hip": 1.05})
        base = figure_base.build_base_body({})
        self.assertGreater(wide["info"]["measurements"]["hip_width_m"],
                           base["info"]["measurements"]["hip_width_m"] + 0.05)
        nose = figure_base.build_base_body({"nose_protrusion": 0.032})
        self.assertGreater(nose["info"]["measurements"]["nose_tip_z_m"],
                           base["info"]["measurements"]["nose_tip_z_m"] + 0.005)


class ValidationTest(unittest.TestCase):
    def test_unknown_option_rejected(self):
        with self.assertRaises(figure_base.BaseBodyError):
            figure_base.validate_options({"shoe_size": 24})

    def test_out_of_range_rejected(self):
        for bad in ({"height": 2.4}, {"heads": 4.0}, {"bust": 0.4},
                    {"segments": 12}, {"nose_protrusion": 0.06}):
            with self.assertRaises(figure_base.BaseBodyError, msg=str(bad)):
                figure_base.validate_options(bad)

    def test_non_number_rejected(self):
        for bad in ({"height": "160"}, {"height": True}, {"height": None}):
            with self.assertRaises(figure_base.BaseBodyError, msg=str(bad)):
                figure_base.validate_options(bad)

    def test_waist_must_be_smallest(self):
        with self.assertRaises(figure_base.BaseBodyError):
            figure_base.validate_options({"waist": 0.90, "bust": 0.84})

    def test_non_object_rejected(self):
        with self.assertRaises(figure_base.BaseBodyError):
            figure_base.validate_options([1, 2, 3])


class EndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, payload):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/base-body", body=json.dumps(payload),
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            return resp.status, resp.getheader("X-Figure-Info"), resp.read()
        finally:
            conn.close()

    def test_endpoint_returns_glb_and_info(self):
        status, info, body = self.post({})
        self.assertEqual(status, 200)
        self.assertEqual(body[:4], b"glTF")
        parsed = json.loads(info)
        self.assertAlmostEqual(parsed["measurements"]["height_m"], 1.58, places=3)

    def test_endpoint_rejects_bad_params(self):
        status, _, body = self.post({"height": 3.0})
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))


if __name__ == "__main__":
    unittest.main()
