"""AtelIer 拡張の試験。拡張の形、ダイアログでメッシュが作れること、本体の置き場読み込みで登録できること"""
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "atelier_extension"))

try:
    from PySide6.QtWidgets import QApplication, QMainWindow
    HAS_QT = True
except ImportError:
    HAS_QT = False


def _app():
    return QApplication.instance() or QApplication([])


@unittest.skipUnless(HAS_QT, "PySide6 が無い環境では拡張の試験をしない")
class ExtensionShapeTest(unittest.TestCase):
    def test_manifest_and_object(self):
        spec = json.loads((ROOT / "atelier_extension" / "extension.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["module"], "designer3d.extension")
        self.assertEqual(spec["attr"], "EXTENSION")
        from designer3d.extension import EXTENSION
        self.assertEqual(EXTENSION.name, "3d-designer")
        self.assertTrue(callable(EXTENSION.attach))

    def test_attach_adds_menu(self):
        _app()
        from designer3d.extension import EXTENSION
        win = QMainWindow()
        EXTENSION.attach(win)
        titles = [a.text() for a in win.menuBar().actions()]
        self.assertIn("3Dデザイン", titles)


@unittest.skipUnless(HAS_QT, "PySide6 が無い環境では拡張の試験をしない")
class DialogTest(unittest.TestCase):
    def setUp(self):
        _app()
        from designer3d.extension import MeshDialog
        self.dlg = MeshDialog()

    def test_default_obj_builds(self):
        obj = self.dlg.current_obj()
        self.assertIn("# 3DDesigner mesh export", obj)
        self.assertTrue(any(line.startswith("v ") for line in obj.splitlines()))
        self.assertTrue(any(line.startswith("f ") for line in obj.splitlines()))
        glb = self.dlg.current_glb()
        self.assertEqual(glb[:4], b"glTF")

    def test_self_intersecting_outline_is_an_error(self):
        # 蝶ネクタイ型（自己交差）の輪郭は core が拒否する
        self.dlg._custom_points = [(0, 0), (100, 100), (100, 0), (0, 100)]
        with self.assertRaises(ValueError):
            self.dlg.current_obj()
        self.dlg._refresh()
        self.assertNotEqual(self.dlg.status.text(), "")
        self.assertTrue(self.dlg.preview.pixmap().isNull())


@unittest.skipUnless(HAS_QT, "PySide6 が無い環境では拡張の試験をしない")
class ExtensionRegressionTest(unittest.TestCase):
    """2026-12-06 07:20 の探索指摘: 保存の書き込み例外・load_core 失敗・
    未知の preset が無言で化ける問題の回帰試験"""

    def setUp(self):
        _app()

    def test_unknown_preset_shape_is_an_error(self):
        from designer3d.extension import preset_points
        with self.assertRaises(ValueError):
            preset_points("star", 100, 100)

    def test_save_failure_warns_instead_of_crashing(self):
        from unittest import mock
        import designer3d.extension as ext
        dlg = ext.MeshDialog()
        bad = str(ROOT / "no-such-dir" / "model.obj")
        with mock.patch.object(ext.QFileDialog, "getSaveFileName",
                               return_value=(bad, "")), \
             mock.patch.object(ext.QMessageBox, "warning",
                               return_value=0) as warn:
            dlg._save_obj()
        self.assertTrue(warn.called)
        self.assertIn("保存できませんでした", dlg.status.text())

    def test_open_dialog_swallows_load_failure_with_a_warning(self):
        from unittest import mock
        import designer3d.extension as ext
        with mock.patch.object(ext, "load_core",
                               side_effect=ImportError("mesh_core.py が見つかりません")), \
             mock.patch.object(ext.QMessageBox, "warning",
                               return_value=0) as warn:
            ext.EXTENSION.open_dialog(None)
        self.assertTrue(warn.called)

    def test_saving_says_so_and_adds_the_suffix(self):
        """保存しても何も出ず、名前だけ付けると拡張子の無いファイルになっていた"""
        from unittest import mock
        import designer3d.extension as ext
        with TemporaryDirectory() as d:
            dlg = ext.MeshDialog()
            with mock.patch.object(ext.QFileDialog, "getSaveFileName", return_value=(str(Path(d) / "箱"), "")):
                dlg._save_glb()
                self.assertEqual((Path(d) / "箱.glb").read_bytes()[:4], b"glTF")
                self.assertIn("保存しました: 箱.glb", dlg.status.text())
                (Path(d) / "箱.glb").write_text("前の物", encoding="utf-8")
                with mock.patch.object(ext.QMessageBox, "question", return_value=ext.QMessageBox.No):
                    dlg._save_glb()
            self.assertEqual((Path(d) / "箱.glb").read_text(encoding="utf-8"), "前の物")


@unittest.skipUnless(HAS_QT, "PySide6 が無い環境では拡張の試験をしない")
class PlaceOnCanvasTest(unittest.TestCase):
    def setUp(self):
        _app()

    @staticmethod
    def press(widget):
        from PySide6.QtWidgets import QPushButton
        next(b for b in widget.findChildren(QPushButton) if b.text() == "キャンバスに置く").click()

    def test_the_chosen_view_goes_to_the_canvas(self):
        """置く口（place_svg）のある AtelIer では、選んだ向きの絵がそのまま届いて窓が閉じる。口の無い前の版では、押せない物を出さない"""
        from designer3d.extension import MeshDialog

        class Window(QMainWindow):
            got = []

            def place_svg(self, svg, name):
                self.got.append((svg, name))
                return True
        win = Window()
        dlg = MeshDialog(win)
        first = dlg.current_svg()
        dlg.turn.setValue(75)
        self.press(dlg)
        self.assertEqual(win.got, [(dlg.current_svg(), "3D")])
        self.assertNotEqual(win.got[0][0], first)
        self.assertEqual(dlg.result(), MeshDialog.Accepted)
        old = QMainWindow()
        with self.assertRaises(StopIteration):
            self.press(MeshDialog(old))

    def test_view_is_solid_on_a_clear_background(self):
        """正面では L 字の外が透明で、真横では奥まった側面まで隙間なく見える"""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        from designer3d.extension import preset_points, view_svg

        def drawn(yaw, pitch):
            r = QSvgRenderer(view_svg(preset_points("ell", 100, 100), 40.0, yaw, pitch).encode())
            img = QImage(r.defaultSize(), QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            r.render(p)
            p.end()
            return img
        front = drawn(0, 0)
        self.assertEqual((front.pixelColor(900, 900).alpha(), front.pixelColor(200, 900).alpha()), (0, 255))
        side = drawn(-90, 0)
        self.assertAlmostEqual(side.width() / side.height(), 0.4, delta=0.02)
        self.assertEqual({side.pixelColor(x, y).alpha() for x in (30, 200, 380) for y in (30, 500, 990)}, {255})


class DropInLoadTest(unittest.TestCase):
    """本体（AtelIer）の load_dropins で、インストールした形のフォルダが登録できること"""

    def test_loads_through_atelier(self):
        atelier_home = os.environ.get("ATELIER_HOME", str(ROOT.parent / "AtelIer-work"))
        if not (Path(atelier_home) / "atelier" / "extensions.py").is_file():
            self.skipTest("AtelIer のソースが近くに無い")
        sys.path.insert(0, atelier_home)
        from atelier import extensions
        with TemporaryDirectory() as d:
            dst = Path(d) / "3DDesigner"
            shutil.copytree(ROOT / "atelier_extension", dst)
            shutil.copy2(ROOT / "mesh_core.py", dst / "mesh_core.py")
            names = extensions.load_dropins(Path(d))
            self.assertIn("3d-designer", names)
            self.assertIn("3d-designer", [e.name for e in extensions.registered()])


if __name__ == "__main__":
    unittest.main()
