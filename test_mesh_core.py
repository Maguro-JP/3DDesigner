"""mesh_core の試験: 三角化・押し出し・書き出し・不正入力の契約"""
import json
import struct
import unittest

import mesh_core
from mesh_core import GeometryError


class TriangulateTest(unittest.TestCase):
    def test_rectangle(self):
        points, triangles = mesh_core.triangulate(
            [(0, 0), (100, 0), (100, 200), (0, 200)])
        self.assertEqual(len(points), 4)
        self.assertEqual(len(triangles), 2)

    def test_l_shape(self):
        points, triangles = mesh_core.triangulate(
            [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
        self.assertEqual(len(triangles), len(points) - 2)

    def test_reflex_vertex_on_ear_diagonal(self):
        # 凹頂点 (30, 30) が耳の対角線上にちょうど乗る矢印形。
        points, triangles = mesh_core.triangulate(
            [(0, 0), (60, 0), (60, 60), (30, 30), (0, 60)])
        self.assertEqual(len(triangles), len(points) - 2)

    def test_bad_point_types_raise_geometry_error(self):
        # 数値でない点・None の点は素の ValueError / TypeError ではなく
        # GeometryError で返ること（モジュールの例外契約）。
        with self.assertRaises(GeometryError):
            mesh_core.triangulate([(0, 0), ("a", 1), (10, 10)])
        with self.assertRaises(GeometryError):
            mesh_core.triangulate([(0, 0), None, (10, 10)])
        with self.assertRaises(GeometryError):
            mesh_core.triangulate([(0, 0), (1,), (10, 10)])

    def test_self_intersection_rejected(self):
        with self.assertRaises(GeometryError):
            mesh_core.triangulate([(0, 0), (100, 100), (100, 0), (0, 100)])

    def test_zero_area_rejected(self):
        with self.assertRaises(GeometryError):
            mesh_core.triangulate([(0, 0), (10, 0), (20, 0)])


class ExportTest(unittest.TestCase):
    OUTLINE = [(0, 0), (100, 0), (100, 200), (0, 200)]

    def test_extruded_mesh_is_closed(self):
        vertices, faces = mesh_core.extruded_mesh(self.OUTLINE, 20)
        self.assertEqual(len(vertices), 8)
        self.assertTrue(all(len(f) == 3 for f in faces))

    def test_obj_and_glb(self):
        obj = mesh_core.export_obj(self.OUTLINE, 20)
        self.assertTrue(any(line.startswith("v ") for line in obj.splitlines()))
        glb = mesh_core.export_glb(self.OUTLINE, 20)
        self.assertEqual(glb[:4], b"glTF")

    def read_glb(self, glb):
        size = struct.unpack_from("<I", glb, 12)[0]
        info = json.loads(glb[20:20 + size])
        count = info["accessors"][0]["count"]
        return info, [struct.unpack_from("<3f", glb, 28 + size + 12 * i) for i in range(count)]

    def test_narrow_outline_far_from_the_origin_keeps_its_width(self):
        # float32 の目が粗い所にある幅 0.01 の輪郭が、幅ゼロの GLB になって成功していた（#36）
        glb = mesh_core.export_glb([(1e6, 0), (1e6 + .01, 0), (1e6 + .01, 10), (1e6, 10)], 2)
        info, points = self.read_glb(glb)
        move = info["nodes"][0]["translation"]
        for axis, (low, high) in enumerate(((1e6, 1e6 + .01), (-10, 0), (0, 2))):
            got = [p[axis] for p in points]
            self.assertAlmostEqual(min(got) + move[axis], low, places=6)
            self.assertAlmostEqual(max(got) + move[axis], high, places=6)
            self.assertEqual((min(got), max(got)), (info["accessors"][0]["min"][axis], info["accessors"][0]["max"][axis]))
        self.assertNotIn("translation", self.read_glb(mesh_core.export_glb(self.OUTLINE, 20))[0]["nodes"][0])

    def test_shape_float32_cannot_hold_is_an_error(self):
        with self.assertRaises(GeometryError):
            mesh_core.export_glb([(0, 0), (1e7, 0), (1e7, 1), (1e7 - .01, 1), (1e7 - .01, .5), (0, .5)], 2)

    def test_non_positive_depth_rejected(self):
        with self.assertRaises(GeometryError):
            mesh_core.extruded_mesh(self.OUTLINE, 0)


if __name__ == "__main__":
    unittest.main()
