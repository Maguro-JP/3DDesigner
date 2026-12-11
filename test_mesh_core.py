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

    def test_caps_preserve_winding_and_area_for_all_start_vertices(self):
        shapes = (
            [(0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4)],
            [(0, 0), (2, 0), (4, 0), (4, 3), (0, 3)],
        )
        for shape in shapes:
            for order in (shape, shape[::-1]):
                for k in range(len(order)):
                    outline = order[k:] + order[:k]
                    with self.subTest(outline=outline):
                        points, triangles = mesh_core.triangulate(outline)
                        twice_area = 2 * mesh_core.signed_area(points)
                        parts = [mesh_core._orientation(*(points[i] for i in tri))
                                 for tri in triangles]
                        self.assertEqual(len(triangles), len(points) - 2)
                        self.assertTrue(all(t * twice_area > 0 for t in parts), parts)
                        self.assertAlmostEqual(sum(parts), twice_area)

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

    def test_concave_obj_glb_have_outward_caps(self):
        outline = [(0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4)]
        obj = mesh_core.export_obj(outline, 2)
        rows = [line.split() for line in obj.splitlines()]
        obj_v = [tuple(map(float, r[1:])) for r in rows if r[0] == "v"]
        obj_f = [tuple(int(i) - 1 for i in r[1:]) for r in rows if r[0] == "f"]
        glb = mesh_core.export_glb(outline, 2)
        n = struct.unpack_from("<I", glb, 12)[0]
        doc = json.loads(glb[20:20+n])
        vertices, indices = doc["bufferViews"]
        start = 28+n
        glb_v = list(struct.iter_unpack("<3f", glb[start:start+vertices["byteLength"]]))
        start += indices["byteOffset"]
        glb_f = list(struct.iter_unpack("<3I", glb[start:start+indices["byteLength"]]))
        for points, faces in ((obj_v, obj_f), (glb_v, glb_f)):
            for z, direction in ((0, -1), (2, 1)):
                caps = [mesh_core._orientation(*(points[i][:2] for i in f))
                        for f in faces if all(points[i][2] == z for i in f)]
                self.assertEqual(len(caps), len(outline) - 2)
                self.assertTrue(all(a * direction > 0 for a in caps), caps)
                self.assertAlmostEqual(sum(caps), direction * 24)

    def test_non_positive_depth_rejected(self):
        with self.assertRaises(GeometryError):
            mesh_core.extruded_mesh(self.OUTLINE, 0)


if __name__ == "__main__":
    unittest.main()
