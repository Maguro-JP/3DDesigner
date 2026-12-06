"""visual_hull の試験: 整合入力の IoU・不正ビューの拒否"""
import unittest

from visual_hull import VisualHullError, build_visual_hull

RES = 8


def _box_views():
    """全ビューで中央の矩形が塗られた、矛盾のない4面マスク"""
    rows = []
    for y in range(RES * 2):
        rows.append("".join("1" if 2 <= x < 6 and 4 <= y < 12 else "0"
                            for x in range(RES)))
    return {name: list(rows) for name in ("front", "back", "left", "right")}


class VisualHullTest(unittest.TestCase):
    def test_consistent_views_score_full_iou(self):
        result = build_visual_hull(_box_views(), RES)
        self.assertEqual(result["glb"][:4], b"glTF")
        self.assertGreater(result["occupied_voxels"], 0)
        for name, score in result["scores"].items():
            self.assertEqual(score, 1.0, name)

    def test_unknown_view_key_rejected(self):
        views = _box_views()
        views["top"] = views["front"]
        with self.assertRaises(VisualHullError):
            build_visual_hull(views, RES)

    def test_missing_view_rejected(self):
        views = _box_views()
        del views["left"]
        with self.assertRaises(VisualHullError):
            build_visual_hull(views, RES)

    def test_bad_resolution_rejected(self):
        with self.assertRaises(VisualHullError):
            build_visual_hull(_box_views(), 100)


if __name__ == "__main__":
    unittest.main()
