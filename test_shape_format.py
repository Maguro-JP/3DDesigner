import json
import unittest

import shape_format as sf


def rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def panel(pid, role, outline, depth, offset=None, z=None):
    p = {"id": pid, "role": role, "outline": outline, "depth": depth}
    placement = {}
    if offset is not None:
        placement["offset"] = offset
    if z is not None:
        placement["z"] = z
    if placement:
        p["placement"] = placement
    return p


def wearing_doc(garment_z=35.0, right_panel_dx=0.0):
    """Body torso 300x500x30 at z 0..30; two garment panels sewn side by side
    in front of it (z garment_z..+10), sharing the x=0 edge."""
    doc = {
        "schema": sf.SCHEMA,
        "unit": "mm",
        "panels": [
            panel("torso", "body", rect(-150, 0, 300, 500), 30, z=0),
            panel("front_left", "garment", rect(-160, -10, 160, 520), 10, z=garment_z),
            panel("front_right", "garment",
                  rect(right_panel_dx, -10, 160, 520), 10, z=garment_z),
        ],
        "boundaries": [
            {"id": "left.right", "panel": "front_left", "from": 1, "to": 2},
            {"id": "right.left", "panel": "front_right", "from": 3, "to": 0},
        ],
        "seams": [{"id": "center_front", "a": "left.right", "b": "right.left"}],
    }
    return doc


class ValidationTest(unittest.TestCase):
    def test_good_document_validates(self):
        summary = sf.validate_shape(wearing_doc())
        self.assertEqual(summary["panels"], 3)
        self.assertEqual(summary["body_panels"], 1)
        self.assertEqual(summary["garment_panels"], 2)
        self.assertEqual(summary["seams"], 1)

    def test_bad_seam_reference_rejected(self):
        doc = wearing_doc()
        doc["seams"] = [{"id": "s", "a": "left.right", "b": "nope"}]
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)

    def test_unknown_boundary_panel_rejected(self):
        doc = wearing_doc()
        doc["boundaries"][0]["panel"] = "ghost"
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)

    def test_mismatched_boundary_lengths_rejected(self):
        doc = wearing_doc()
        # Right panel becomes 260 tall: its left edge is 260 vs 520 sewn to it.
        doc["panels"][2]["outline"] = rect(-10, -10, 170, 260)
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)

    def test_wrong_unit_rejected(self):
        doc = wearing_doc()
        doc["unit"] = "cm"
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)

    def test_boundary_index_out_of_range_rejected(self):
        doc = wearing_doc()
        doc["boundaries"][0]["to"] = 9
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)

    def test_non_numeric_outline_coordinate_is_shape_error(self):
        # Regression: a non-numeric outline coordinate used to leak a raw
        # ValueError out of validate_shape instead of the documented
        # ShapeError (float() inside mesh_core is not wrapped by _panel_map).
        doc = wearing_doc()
        doc["panels"][0]["outline"] = [[0, 0], [100, 0], [100, "abc"], [0, 100]]
        with self.assertRaises(sf.ShapeError):
            sf.validate_shape(doc)


class ConversionTest(unittest.TestCase):
    def test_from_fashion_shape(self):
        fashion = {"schema": "fashiondesigner.shape.v2", "unit": "mm",
                   "points": [[0, 0], [100, 0], [100, 200], [0, 200]]}
        doc = sf.from_fashion_shape(fashion, depth=5)
        self.assertEqual(doc["panels"][0]["role"], "garment")
        self.assertEqual(doc["panels"][0]["outline"][2], [100.0, 200.0])
        self.assertEqual(sf.boundary_length(doc["panels"][0], doc["boundaries"][0]), 400.0)

    def test_fashion_file_extrusion_depth_survives_common_format(self):
        fashion = {"schema": "fashiondesigner.shape.v2", "unit": "mm",
                   "points": rect(0, 0, 100, 200), "depth": 73.25}
        panel = sf.from_fashion_shape(fashion)["panels"][0]
        xyz, _ = sf.panel_mesh(panel)
        self.assertEqual(panel["depth"], 73.25)
        self.assertEqual(max(v[2] for v in xyz) - min(v[2] for v in xyz), 73.25)
        self.assertEqual(sf.from_fashion_shape(fashion, depth=17)["panels"][0]["depth"], 17)
        del fashion["depth"]
        self.assertEqual(sf.from_fashion_shape(fashion)["panels"][0]["depth"], 10)

    def test_fashion_file_rejects_invalid_extrusion_depth(self):
        fashion = {"schema": "fashiondesigner.shape.v2", "unit": "mm",
                   "points": rect(0, 0, 100, 200)}
        for value in (None, True, "73.25", float("inf"), 0, -3):
            with self.subTest(value=value), self.assertRaises(sf.ShapeError):
                sf.from_fashion_shape({**fashion, "depth": value})

    def test_from_fashion_shape_rejects_other_schema(self):
        with self.assertRaises(sf.ShapeError):
            sf.from_fashion_shape({"schema": "other", "unit": "mm",
                                   "points": [[0, 0], [1, 0], [1, 1]]})

    def test_from_fashion_shape_rejects_three_coordinate_point(self):
        # Regression: a 3-coordinate point used to be silently truncated
        # to its first two coordinates.
        with self.assertRaises(sf.ShapeError):
            sf.from_fashion_shape({"schema": "fashiondesigner.shape.v2", "unit": "mm",
                                   "points": [[0, 0, 9], [100, 0, 9],
                                              [100, 100, 9], [0, 100, 9]]})

    def test_from_fashion_shape_rejects_string_point(self):
        # Regression: the string "12" used to be accepted as the point
        # (1.0, 2.0) by indexing its characters.
        with self.assertRaises(sf.ShapeError):
            sf.from_fashion_shape({"schema": "fashiondesigner.shape.v2", "unit": "mm",
                                   "points": ["12", [100, 0], [100, 100], [0, 100]]})

    def test_from_fashion_shape_rejects_non_numeric_coordinate(self):
        # Regression: a non-numeric coordinate used to leak a raw
        # ValueError instead of the documented ShapeError.
        with self.assertRaises(sf.ShapeError):
            sf.from_fashion_shape({"schema": "fashiondesigner.shape.v2", "unit": "mm",
                                   "points": [["a", 0], [100, 0], [100, 100], [0, 100]]})

    def test_parametric_body_is_valid_and_measurable(self):
        doc = sf.parametric_body({"height": 1700})
        summary = sf.validate_shape(doc)
        self.assertEqual(summary["body_panels"], 4)
        verts, faces = sf.panel_mesh(doc["panels"][0])
        xs = [v[0] for v in verts]
        self.assertAlmostEqual(max(xs) - min(xs), 380.0, places=3)

    def test_parametric_body_small_height_is_valid(self):
        # 小さい height では torso の角丸半径が torso 高さの半分を超え、
        # 弧同士が重なって自己交差エラーになっていた（height <= 352）。
        for height in (352, 300, 200):
            doc = sf.parametric_body({"height": height})
            summary = sf.validate_shape(doc)
            self.assertEqual(summary["body_panels"], 4)

    def test_parametric_body_rejects_unknown_measurement(self):
        with self.assertRaises(sf.ShapeError):
            sf.parametric_body({"shoe_size": 42})

    def test_merge_documents(self):
        body = sf.parametric_body()
        fashion = sf.from_fashion_shape(
            {"schema": "fashiondesigner.shape.v2", "unit": "mm",
             "points": [[-200, -20], [200, -20], [200, 560], [-200, 560]]},
            depth=8, placement={"offset": [0, 0], "z": 130})
        merged = sf.merge_documents(body, fashion)
        summary = sf.validate_shape(merged)
        self.assertEqual(summary["panels"], 5)
        report = sf.verify_wearing(merged)
        pair = [p for p in report["pairs"] if p["body"] == "torso"][0]
        self.assertFalse(pair["penetrating"])
        self.assertGreater(pair["min_clearance_mm"], 0)


class WearingTest(unittest.TestCase):
    def test_known_good_wearing(self):
        report = sf.verify_wearing(wearing_doc())
        self.assertTrue(report["ok"], report)
        for pair in report["pairs"]:
            self.assertFalse(pair["penetrating"])
            self.assertAlmostEqual(pair["min_clearance_mm"], 5.0, places=2)
        self.assertEqual(report["seams"][0]["gap_mm"], 0.0)
        self.assertTrue(report["seams"][0]["meets"])

    def test_penetration_detected(self):
        # Garment slab at z 10..20 sits inside the body's z 0..30.
        report = sf.verify_wearing(wearing_doc(garment_z=10.0))
        self.assertFalse(report["ok"])
        pair = report["pairs"][0]
        self.assertTrue(pair["penetrating"])
        self.assertGreater(pair["inside"], 0)
        self.assertLess(pair["min_clearance_mm"], 0)

    def test_seam_gap_detected(self):
        # Right panel shifted +10 in x: the sewn edges no longer meet.
        doc = wearing_doc(right_panel_dx=10.0)
        report = sf.verify_wearing(doc)
        self.assertFalse(report["ok"])
        self.assertFalse(report["seams"][0]["meets"])
        self.assertAlmostEqual(report["seams"][0]["gap_mm"], 10.0, places=2)

    def test_report_is_json_ready(self):
        json.dumps(sf.verify_wearing(wearing_doc()))


if __name__ == "__main__":
    unittest.main()
