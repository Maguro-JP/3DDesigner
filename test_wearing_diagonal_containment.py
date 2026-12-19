import unittest

from shape_format import SCHEMA, verify_wearing


def panel(id_, role, outline, depth, z=0):
    return dict(id=id_, role=role, outline=outline, depth=depth,
                placement=dict(z=z))


class DiagonalContainmentTest(unittest.TestCase):
    def check_pair(self, outline, z):
        body = panel("body", "body", outline, 10)
        cloth = panel("cloth", "garment", [[2, 2], [3, 2], [3, 3], [2, 3]], 2, z)
        result = verify_wearing(dict(schema=SCHEMA, unit="mm", panels=[body, cloth]))
        return result["pairs"][0]

    def test_body_side_triangle_diagonal_is_not_two_crossings(self):
        pair = self.check_pair([[0, 0], [10, 0], [10, 10], [0, 10]], 2)
        self.assertEqual(pair["inside"], pair["samples"])
        self.assertTrue(pair["penetrating"])

    def test_exterior_z_and_concave_notch_are_not_penetration(self):
        for outline, z in (
            ([[0, 0], [10, 0], [10, 10], [0, 10]], 11),
            ([[0, 0], [10, 0], [10, 1], [1, 1], [1, 10], [0, 10]], 2),
        ):
            with self.subTest(z=z):
                pair = self.check_pair(outline, z)
                self.assertEqual(pair["inside"], 0)
                self.assertFalse(pair["penetrating"])
