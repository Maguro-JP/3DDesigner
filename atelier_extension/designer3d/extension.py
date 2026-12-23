"""3DDesigner を AtelIer の拡張として付ける（atelier/extensions.py の口）。

本体はこのパッケージを読まない。拡張の置き場（ProgramData\\AtelIer\\extensions\\3DDesigner\\）に
extension.json と一緒に置かれ、本体の窓に「3Dデザイン」のメニューと、3Dモデルを作るダイアログを足す。
生成は 3DDesigner 本体の mesh_core（2D 輪郭を押し出した閉じた三角形メッシュ、標準ライブラリのみ）を使う。
プレビューとキャンバスに置く絵は、同じ形を選んだ向きから平行に写した、面ごとに明るさを変えた絵（SVG）。
このファイルは AtelIer の中で動くので、画面には AtelIer と同じ PySide6 を使う。
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QMenu, QMessageBox, QPushButton, QSlider, QSpinBox, QVBoxLayout)

MENU = "3Dデザイン"

SHAPE_LABELS = (("rect", "長方形"), ("circle", "円"), ("triangle", "三角形"), ("ell", "L字"))


def load_core():
    """mesh_core を探して読む。パッケージの中の物（AtelIer 同梱のとき）を先に、
    無ければ置き場に一緒に入れた物（インストール時）、それも無ければこのリポジトリの根の物（開発時）を使う"""
    here = Path(__file__).resolve()
    candidates = [here.parent / "mesh_core.py",              # パッケージの中（AtelIer 同梱のとき）
                  here.parents[1] / "mesh_core.py",          # 拡張の置き場 / atelier_extension の直下
                  here.parents[2] / "mesh_core.py"]          # リポジトリの根
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location("designer3d_core", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise ImportError("mesh_core.py が見つかりません")


def preset_points(kind: str, width: float, height: float) -> list[tuple[float, float]]:
    """形の見本を、幅・高さに合わせて点列（画像座標、y は下向き）にする"""
    if kind not in ("rect", "circle", "triangle", "ell"):
        # 未知の形を無言で長方形に化けさせない。
        raise ValueError(f"unknown preset shape: {kind!r}")
    if kind == "circle":
        pts = [(50 + 50 * math.cos(2 * math.pi * i / 24), 50 + 50 * math.sin(2 * math.pi * i / 24))
               for i in range(24)]
    elif kind == "triangle":
        pts = [(50, 0), (100, 100), (0, 100)]
    elif kind == "ell":
        pts = [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)]
    else:
        pts = [(0, 0), (100, 0), (100, 100), (0, 100)]
    return [(x * width / 100.0, y * height / 100.0) for x, y in pts]


COLOR = (107, 148, 243)   # 光の正面から当たる面の色
LIGHT = (-0.35, 0.55, 0.76)
SIZE = 1024               # 絵の長い辺（置くときに線の絵のまま伸び縮みする）


def view_svg(points, depth: float, yaw: float, pitch: float) -> str:
    """押し出した形を、横の向き（度。正で右を向く）と縦の向き（度。正で上から見る）で写した、背景の無い SVG。
    奥の側面から順に塗り、手前のふたを最後に塗る"""
    a, b = math.radians(yaw), math.radians(pitch)

    def turn(x, y, z):   # 見る人から見て x は右、y は上、z は手前
        x, z = x * math.cos(a) + z * math.sin(a), z * math.cos(a) - x * math.sin(a)
        return x, y * math.cos(b) - z * math.sin(b), y * math.sin(b) + z * math.cos(b)

    outline = [(x, -y) for x, y in points]   # 絵の y は下向き、3D の y は上向き
    if sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(outline, outline[1:] + outline[:1])) < 0:
        outline.reverse()
    toward = (-math.cos(b) * math.sin(a), math.sin(b))   # 見る人の方向を、輪郭の面の上に落とした物
    across = (toward[1], -toward[0])
    sides = []
    for p, q in zip(outline, outline[1:] + outline[:1]):
        length = math.hypot(q[0] - p[0], q[1] - p[1])
        normal = ((q[1] - p[1]) / length, (p[0] - q[0]) / length)
        if normal[0] * toward[0] + normal[1] * toward[1] > 1e-9:
            sides.append((p, q, normal, sorted(c[0] * across[0] + c[1] * across[1] for c in (p, q))))

    def hides(s, t) -> bool:
        """側面 s が t の手前にあるか。輪郭は交わらないので、どちらかの延長線のどちら側にいるかで決まる"""
        if min(s[3][1], t[3][1]) - max(s[3][0], t[3][0]) <= 1e-9:
            return False
        out = [(c[0] - t[0][0]) * t[2][0] + (c[1] - t[0][1]) * t[2][1] for c in s[:2]]
        if min(out) >= -1e-9:
            return True
        if max(out) <= 1e-9:
            return False
        return max((c[0] - s[0][0]) * s[2][0] + (c[1] - s[0][1]) * s[2][1] for c in t[:2]) <= 1e-9

    faces = []
    while sides:
        k = next((k for k, t in enumerate(sides) if not any(hides(t, s) for s in sides if s is not t)), 0)
        p, q, normal, _ = sides.pop(k)
        faces.append(([(*p, 0.0), (*q, 0.0), (*q, depth), (*p, depth)], (*normal, 0.0)))
    facing = math.cos(a) * math.cos(b)
    if abs(facing) > 1e-9:
        faces.append(([(x, y, depth if facing > 0 else 0.0) for x, y in outline], (0.0, 0.0, 1.0 if facing > 0 else -1.0)))
    seen = [([turn(*c) for c in ring], turn(*normal)) for ring, normal in faces]
    xs, ys = [c[0] for ring, _ in seen for c in ring], [c[1] for ring, _ in seen for c in ring]
    left, top, wide, high = min(xs), max(ys), max(xs) - min(xs), max(ys) - min(ys)
    scale = (SIZE - 2) / max(wide, high)
    w, h = max(1, round(wide * scale + 2)), max(1, round(high * scale + 2))
    shapes = []
    for ring, normal in seen:
        lit = 0.55 + 0.45 * max(0.0, sum(n * v for n, v in zip(normal, LIGHT)))
        color = "#" + "".join(f"{round(c * lit):02x}" for c in COLOR)
        at = " ".join(f"{(x - left) * scale + 1:.2f},{(top - y) * scale + 1:.2f}" for x, y, _ in ring)
        # 面と同じ色の細い線で、隣の面との間に下が透ける筋を出さない
        shapes.append(f'<polygon points="{at}" fill="{color}" stroke="{color}" stroke-width="1.5" stroke-linejoin="round"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(shapes)}</svg>'


class MeshDialog(QDialog):
    """輪郭の形と厚みと向きを選び、押し出した形を見て、キャンバスに置くか、OBJ / GLB で保存するダイアログ"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.core = load_core()
        self._custom_points = None   # 試験や将来の読み込み用: 点列を直接渡すとき
        self.setWindowTitle("3Dモデルを作る")
        self.shape = QComboBox()
        for key, label in SHAPE_LABELS:
            self.shape.addItem(label, key)
        self.width = self._spin(10, 1000, 100)
        self.height = self._spin(10, 1000, 100)
        self.depth = self._spin(1, 500, 20)
        form = QFormLayout()
        form.addRow("形", self.shape)
        form.addRow("幅", self.width)
        form.addRow("高さ", self.height)
        form.addRow("厚み", self.depth)
        self.turn = self._slider(-180, 180, -30)
        self.tilt = self._slider(-90, 90, 20)
        form.addRow("横の向き", self.turn)
        form.addRow("縦の向き", self.tilt)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(320, 320)
        self.status = QLabel("")
        save_obj = QPushButton("OBJで保存…")
        save_glb = QPushButton("GLBで保存…")
        close = QPushButton("閉じる")
        save_obj.clicked.connect(self._save_obj)
        save_glb.clicked.connect(self._save_glb)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        if hasattr(parent, "place_svg"):   # AtelIer 0.1.513 から
            place = QPushButton("キャンバスに置く")
            place.setToolTip("上に見えている向きのまま、背景の透明な絵にして、新しいレイヤーに置きます")
            place.clicked.connect(self._place_on_canvas)
            row.addWidget(place)
        row.addWidget(save_obj)
        row.addWidget(save_glb)
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.preview)
        lay.addWidget(self.status)
        lay.addLayout(row)
        self.shape.currentIndexChanged.connect(self._refresh)
        for w in (self.width, self.height, self.depth, self.turn, self.tilt):
            w.valueChanged.connect(self._refresh)
        self._refresh()

    @staticmethod
    def _spin(lo, hi, val):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        return s

    @staticmethod
    def _slider(lo, hi, val):
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setPageStep(15)
        s.setValue(val)
        return s

    def points(self) -> list[tuple[float, float]]:
        if self._custom_points is not None:
            return list(self._custom_points)
        return preset_points(self.shape.currentData(), self.width.value(), self.height.value())

    def current_mesh(self):
        """今の入力でメッシュ（頂点, 面）を作る。輪郭が不正なら core のエラーをそのまま上げる"""
        return self.core.extruded_mesh(self.points(), float(self.depth.value()))

    def current_obj(self) -> str:
        return self.core.export_obj(self.points(), float(self.depth.value()))

    def current_glb(self) -> bytes:
        return self.core.export_glb(self.points(), float(self.depth.value()))

    def current_svg(self) -> str:
        """今の形を今の向きから写した絵。輪郭が不正なら core のエラーをそのまま上げる"""
        self.current_mesh()
        return view_svg(self.points(), float(self.depth.value()), self.turn.value(), self.tilt.value())

    def _refresh(self):
        try:
            vertices, faces = self.current_mesh()
        except Exception as e:   # noqa: BLE001  入力の誤りはプレビューの代わりに理由を出す
            self.status.setText(str(e))
            self.preview.setPixmap(QPixmap())
            return
        self.status.setText(f"頂点 {len(vertices)}、面 {len(faces)}")
        drawing = QSvgRenderer(self.current_svg().encode("utf-8"))
        size = drawing.defaultSize().scaled(300, 300, Qt.KeepAspectRatio)
        pix = QPixmap(size)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        drawing.render(p)
        p.end()
        self.preview.setPixmap(pix)

    def _place_on_canvas(self):
        """今の向きの絵を、AtelIer のキャンバスの新しいレイヤーに置いて閉じる"""
        try:
            svg = self.current_svg()
        except Exception as e:   # noqa: BLE001
            QMessageBox.warning(self, "3Dモデルを作れません", str(e))
            return
        if self.parent().place_svg(svg, "3D"):
            self.accept()

    def _save_obj(self):
        self._save("OBJで保存", "model.obj", "OBJ (*.obj)", lambda: self.current_obj().encode("utf-8"))

    def _save_glb(self):
        self._save("GLBで保存", "model.glb", "GLB (*.glb)", self.current_glb)

    def _save(self, title, name, kind, make):
        try:
            data = make()
        except Exception as e:   # noqa: BLE001
            QMessageBox.warning(self, "3Dモデルを作れません", str(e))
            return
        path, _ = QFileDialog.getSaveFileName(self, title, name, kind)
        if not path:
            return
        path = Path(path)
        if not path.suffix:   # 拡張子を消して名前を付けると、どの道具でも開けないファイルになった
            path = path.with_suffix(Path(name).suffix)
            if path.exists() and QMessageBox.question(self, title, f"{path.name} はもうあります。置き換えますか？") != QMessageBox.Yes:
                return
        try:
            path.write_bytes(data)
        except OSError as e:   # ディスク満杯・権限なし等はダイアログを落とさず理由を出す
            self.status.setText(f"保存できませんでした: {e}")
            QMessageBox.warning(self, "保存できません", str(e))
            return
        self.status.setText(f"保存しました: {path.name}")


class Designer3DExtension:
    name = "3d-designer"

    def open_dialog(self, window) -> None:
        """ダイアログを開く。生成側と同じく、失敗は無言で落とさず理由を出す"""
        try:
            MeshDialog(window).exec()
        except Exception as e:   # noqa: BLE001  load_core 失敗など設置の壊れ
            QMessageBox.warning(window, "3Dモデルを作れません", str(e))

    def attach(self, window) -> None:
        menu = QMenu(MENU, window)
        act = QAction("3Dモデルを作る…", window)
        act.setToolTip("輪郭の形と厚みから 3D を作り、選んだ向きの絵をキャンバスに置くか、OBJ / GLB で保存します")
        act.triggered.connect(lambda _=False: self.open_dialog(window))
        menu.addAction(act)
        if hasattr(window, "chara3d_from_canvas"):   # 履歴の右クリックからしか開けず、メニューからは届かなかった
            solid = QAction("絵を立体にする…", window)
            solid.setToolTip("今のキャンバスの絵から、骨付きの 3D キャラ（VRM・glTF）や板の模型を作ります")
            solid.triggered.connect(lambda _=False: window.chara3d_from_canvas())
            menu.addAction(solid)
        window.menuBar().addMenu(menu)
        window.designer3d_menu = menu   # 窓に参照を持たせる（メニューが消えないように）


EXTENSION = Designer3DExtension()
