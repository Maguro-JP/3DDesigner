"""継続バグ探索（Issue #7 / 2026-12-06 06:20・07:20）の指摘への回帰試験。

各テストは、直す前は失敗し直した後に合格することを意図している。
"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import figure_base
import figure_human
import figure_loft
import shape_format
from figure_human import HumanFigureError


class FigureHumanValidationTest(unittest.TestCase):
    def test_macro_ranges_cover_every_numeric_default(self):
        numeric = {k for k, v in figure_human.DEFAULTS.items()
                   if isinstance(v, (int, float))}
        self.assertLessEqual(numeric, set(figure_human.MACRO_RANGES))

    def test_ethnicity_values_must_not_sum_above_one(self):
        with self.assertRaises(HumanFigureError):
            figure_human.validate_options(
                {"caucasian": 1.0, "african": 1.0, "asian": 0.0})
        params = figure_human.validate_options(
            {"caucasian": 0.5, "african": 0.3, "asian": 0.2})
        self.assertEqual(params["african"], 0.3)

    def test_invalid_blender_bin_falls_through_to_next_candidate(self):
        with mock.patch.dict(os.environ, {"BLENDER_BIN": "/no/such/blender"}):
            with mock.patch.object(figure_human.shutil, "which",
                                   return_value="/fake/bin/blender"):
                with mock.patch.object(figure_human.glob, "glob",
                                       return_value=[]):
                    self.assertEqual(figure_human.find_blender(),
                                     "/fake/bin/blender")

    def test_malformed_human_ok_line_is_a_human_figure_error(self):
        script = Path(tempfile.mkdtemp()) / "fake-blender"
        script.write_text("#!/bin/sh\necho 'HUMAN_OK {not json'\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        with mock.patch.dict(os.environ, {"BLENDER_BIN": str(script)}):
            with self.assertRaises(HumanFigureError):
                figure_human.build_human_figure({})

    def test_non_positive_timeout_rejected(self):
        with self.assertRaises(HumanFigureError):
            figure_human.build_human_figure({}, timeout=0)


class BlenderBuildScriptTest(unittest.TestCase):
    """blender_human_build は Blender 外でも import でき、入力検証を持つ"""

    def test_validate_params(self):
        import blender_human_build as build
        build.validate_params({"hair": "long", "gender": 1.0})
        with self.assertRaises(RuntimeError):
            build.validate_params({"hair": "mohawk"})
        with self.assertRaises(RuntimeError):
            build.validate_params({"gender": float("nan")})
        with self.assertRaises(RuntimeError):
            build.validate_params({"gender": 2.0})
        with self.assertRaises(RuntimeError):
            build.validate_params(["not", "a", "dict"])

    def test_skin_asset_name_follows_parameters(self):
        import blender_human_build as build
        self.assertEqual(
            build.skin_asset_name({"gender": 1.0, "age": 0.52,
                                   "caucasian": 1.0}),
            "young_caucasian_female.mhmat")
        self.assertEqual(
            build.skin_asset_name({"gender": 0.0, "age": 0.9,
                                   "african": 0.8, "caucasian": 0.2}),
            "old_african_male.mhmat")


class FigureBaseValidationTest(unittest.TestCase):
    def test_fractional_segments_rejected(self):
        with self.assertRaises(figure_base.BaseBodyError):
            figure_base.validate_options({"segments": 48.9})

    def test_build_base_body_generates_the_body_once(self):
        calls = []
        original = figure_base.base_body_parts

        def counting(params):
            calls.append(1)
            return original(params)

        with mock.patch.object(figure_base, "base_body_parts", counting):
            figure_base.build_base_body({})
        self.assertEqual(len(calls), 1)


class FigureLoftMaskTest(unittest.TestCase):
    def test_float_cells_rejected(self):
        with self.assertRaises(figure_loft.FigureError):
            figure_loft.parse_mask([[1.0, 0], [0, 1]])

    def test_oversized_string_mask_rejected(self):
        with self.assertRaises(figure_loft.FigureError):
            figure_loft.parse_mask(["1" * (figure_loft.MAX_WIDTH + 1)])

    def test_oversized_cells_mask_rejected(self):
        with self.assertRaises(figure_loft.FigureError):
            figure_loft.parse_mask([[1] * (figure_loft.MAX_WIDTH + 1)])


class ShapeFormatRegressionTest(unittest.TestCase):
    FASHION = {"schema": "fashiondesigner.shape.v2", "unit": "mm",
               "points": [[0, 0], [100, 0], [100, 200], [0, 200]]}

    def test_from_fashion_shape_depth_contract(self):
        for bad in (None, "abc", "10", float("nan"), 0, -5):
            with self.assertRaises(shape_format.ShapeError, msg=repr(bad)):
                shape_format.from_fashion_shape(self.FASHION, depth=bad)
        doc = shape_format.from_fashion_shape(self.FASHION, depth=12)
        self.assertEqual(doc["panels"][0]["depth"], 12.0)

    def test_documented_example_validates(self):
        text = (ROOT / "docs" / "shape-format.md").read_text(encoding="utf-8")
        block = text.split("```json", 1)[1].split("```", 1)[0]
        doc = json.loads(block)
        summary = shape_format.validate_shape(doc)
        self.assertEqual(summary["seams"], 1)

    def test_wearing_report_without_a_pair_is_not_ok(self):
        doc = shape_format.from_fashion_shape(self.FASHION)
        report = shape_format.verify_wearing(doc)
        self.assertEqual(report["pairs"], [])
        self.assertFalse(report["ok"])


if __name__ == "__main__":
    unittest.main()
