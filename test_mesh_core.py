"""mesh_core の試験: 三角化・押し出し・書き出し・不正入力の契約"""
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

    def test_non_positive_depth_rejected(self):
        with self.assertRaises(GeometryError):
            mesh_core.extruded_mesh(self.OUTLINE, 0)


if __name__ == "__main__":
    unittest.main()
