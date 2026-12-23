"""絵を板の模型にする道と、作った 3D を選んだ向きでキャンバスに置く道（atelier_parts/to_3d.py）の試験"""
import collections
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import atelier

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(atelier.__file__).resolve().parents[1]))
from atelier.solid import to_3d  # noqa: E402


def person(size=(200, 400), paper=(255, 255, 255), skin=(250, 236, 228)):
    """背景に近い色の肌を、濃い線で囲んだ人形。腕と胴の間は背景が見えている"""
    im = Image.new("RGB", size, paper)
    d = ImageDraw.Draw(im)
    cx = size[0] // 2
    d.ellipse((cx - 30, 10, cx + 30, 80), fill=skin, outline=(40, 30, 30), width=5)
    d.rectangle((cx - 80, 80, cx + 80, 230), fill=(60, 60, 200))
    d.rectangle((cx - 60, 110, cx - 40, 215), fill=paper)
    d.rectangle((cx - 35, 230, cx + 35, 390), fill=skin, outline=(40, 30, 30), width=5)
    return im


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def save(self, img, name="p.png"):
        img.save(self.tmp / name)
        return self.tmp / name

    def test_picture_without_a_person_is_an_error(self):
        """真っ白や全部透明の絵で、面の無い OBJ を書いて「作りました」と出していた"""
        for img in (Image.new("RGB", (80, 90), "white"), Image.new("RGBA", (80, 90))):
            for make in (to_3d.build, to_3d.make_character):
                with self.assertRaisesRegex(ValueError, "人物が見つかりません"):
                    make(self.save(img))
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["p.png"])

    def test_pale_skin_stays_and_open_gap_stays_open(self):
        for paper in ((255, 255, 255), (236, 234, 232)):
            got = np.asarray(to_3d.cutout(person(paper=paper, skin=tuple(c - 10 for c in paper[:2]) + (paper[2] - 16,)))) > 0
            self.assertTrue(got[45, 100] and got[300, 100], paper)   # 顔と脚
            self.assertFalse(got[160, 50], paper)                    # 腕と胴の間

    def test_model_is_closed_and_has_no_flat_part(self):
        """表と裏の間が開いたままで、閉じた形になっていなかった。1 マスの幅の棒にも厚みがある"""
        img = person()
        ImageDraw.Draw(img).rectangle((190, 20, 193, 390), fill="black")
        pos, tris, _uv, _tex = to_3d.read_board(to_3d.build(self.save(img)))
        edges = collections.Counter((int(a), int(b)) for t in tris for a, b in zip(t, np.roll(t, -1)))
        self.assertTrue(all(n == edges[b, a] for (a, b), n in list(edges.items())))
        bar = pos[pos[:, 0] > pos[:, 0].max() - 0.01]
        self.assertGreater(np.ptp(bar[:, 2]), 0.01)

    def test_transparent_paper_does_not_blacken_the_edge(self):
        img = Image.new("RGBA", (200, 200))
        ImageDraw.Draw(img).ellipse((40, 40, 160, 160), fill=(230, 60, 60, 255))
        front = np.asarray(to_3d.picture(to_3d.read_board(to_3d.build(self.save(img))), 0, 0, (200, 200)))
        self.assertGreater(front[front[..., 3] == 255][:, 0].min(), 200)
        self.assertEqual(front[0, 0, 3], 0)

    def test_one_person_on_a_square_canvas_is_not_cut_into_three(self):
        square = Image.new("RGB", (400, 400), "white")
        square.paste(person(), (100, 0))
        sheet = Image.new("RGB", (600, 400), "white")
        for i in range(3):
            sheet.paste(person(), (i * 200, 0))
        self.assertEqual([to_3d._views(to_3d.cutout(i)) for i in (square, sheet, person())], [1, 3, 1])


class PlaceTest(unittest.TestCase):
    def test_turned_model_goes_to_a_new_layer_and_undo_takes_it_back(self):
        from PySide6.QtWidgets import QMainWindow
        from atelier.app.window.image_editing import ImageEditingMixin
        from atelier.paint.canvas import Canvas
        from tests.test_editing import app
        app()

        class Host(QMainWindow, ImageEditingMixin):
            def say(self, text):
                self.said = text

            def notify(self, *a, **_k):
                self.said = a[0]
        host = Host()
        host.canvas = Canvas()
        host.canvas.new_canvas(300, 400)
        before = len(host.canvas.layers)
        src = Path(tempfile.mkdtemp()) / "p.png"
        person().save(src)
        with mock.patch.object(to_3d, "find_blender", return_value=None):
            dlg = to_3d.To3DDialog(str(src), host)
        self.assertFalse(dlg.place_button.isEnabled())
        dlg.make_button.click()
        dlg.turn.setValue(60)
        dlg.place_button.click()
        top = host.canvas.layers[-1]
        self.assertEqual((len(host.canvas.layers), top.name), (before + 1, "3D"))
        want = to_3d.picture(to_3d.read_board(src.parent / "p-3d" / "model.obj"), 60, 0, (300, 400))
        alpha = [[top.image.pixelColor(x, y).alpha() for x in range(0, 300, 10)] for y in range(0, 400, 10)]
        whole = Image.new("L", (300, 400))
        whole.paste(want.getchannel("A"), ((300 - want.width) // 2, (400 - want.height) // 2))
        self.assertLess(np.abs(np.array(alpha) - np.asarray(whole)[::10, ::10]).mean(), 1)
        host.canvas.undo()
        self.assertEqual(len(host.canvas.layers), before)


if __name__ == "__main__":
    unittest.main()
