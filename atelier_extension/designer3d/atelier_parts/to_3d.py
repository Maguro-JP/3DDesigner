"""描いたキャラクターの絵から 3D に進む入口。

最初の一歩は、絵から人物を切り抜き、縁から内へ膨らませた厚みのある板の模型（OBJ と MTL と色の絵）を作ること。
正面から見ると元の絵のままで、回すと厚みが付く。ここから Blender で形を起こし、三面図に合わせて作り込む。
Blender は数百 MB あるのでアプリに同梱しない。見つからなければ公式の取得の画面を開き、利用者が入れる。
"""
from __future__ import annotations

import base64
import io
import math
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

import atelier

GRID = 96          # 長い辺を何マスに分けるか（多いほど細かく、ファイルが大きい）
DEPTH = 0.18       # いちばん厚い所の厚み（高さ 1 に対して）
SAME_AS_PAPER = 6  # 穴の色が背景とこれ以下の差なら、背景が見えている所とみる
BLENDER_URL = "https://www.blender.org/download/"
NOT_FOUND = "人物が見つかりません。背景が透明か 1 色で、人物が背景と違う色の絵を使ってください"


def cutout(img: Image.Image, tol: int = 24) -> Image.Image:
    """人物の所を 255 にした型。透明があれば透明を使い、無ければ四隅の色を背景として抜く"""
    if img.mode == "RGBA" and img.getextrema()[3][0] < 250:
        return img.getchannel("A").point(lambda a: 255 if a > 127 else 0)
    rgb = img.convert("RGB")
    w, h = rgb.size
    corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, bg)).convert("L")
    mask = diff.point(lambda d: 255 if d > tol else 0)
    mask = mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    return _fill_holes(mask, rgb)


def _fill_holes(mask: Image.Image, rgb: Image.Image) -> Image.Image:
    """人物の中の穴のうち、背景の色ではない所を埋める。背景に近い色の肌や服が抜け、胴に穴のあいた模型になった。
    腕と胴の間のように、背景が見えている所はあけたまま残す。背景は濃淡のある絵が多いので、穴と同じ高さの背景の色と比べる"""
    import numpy as np
    from scipy import ndimage
    solid, colors = np.array(mask) > 0, np.asarray(rgb).astype(int)
    outside = ~ndimage.binary_fill_holes(solid)
    holes, _ = ndimage.label(~outside & ~solid)
    for k, (rows, cols) in enumerate(ndimage.find_objects(holes), 1):
        hole, paper = holes[rows, cols] == k, colors[rows][outside[rows]]
        if len(paper) and np.abs(np.median(colors[rows, cols][hole], 0) - np.median(paper, 0)).max() > SAME_AS_PAPER:
            solid[rows, cols] |= hole
    return Image.fromarray(solid.astype(np.uint8) * 255)


def _spread(img: Image.Image, mask: Image.Image) -> Image.Image:
    """人物の外を、いちばん近い人物の色で塗った絵。模型の縁のマスは人物の外まで届くので、背景の色や透明の下の黒が縁に出た。
    外周の 1 画素は背景と混ざった色なので、その内側の色を使う"""
    import numpy as np
    from scipy import ndimage
    solid = np.asarray(mask) > 0
    inner = ndimage.binary_erosion(solid, np.ones((3, 3)), border_value=1)
    near = ndimage.distance_transform_edt(~(inner if inner.any() else solid), return_distances=False, return_indices=True)
    return Image.fromarray(np.asarray(img.convert("RGB"))[tuple(near)])


def _depth(mask: Image.Image) -> list[list[float]]:
    """縁からの近さで厚みを決める（縁で 0、内へ行くほど厚い）。削りを繰り返して距離を数える"""
    import numpy as np
    w, h = mask.size
    dist = np.zeros((h, w), dtype=np.int64)
    cur, step = mask, 0
    while cur.getextrema()[1] and step < max(w, h):
        step += 1
        dist[np.asarray(cur) != 0] = step   # 画素ごとの Python のループをやめた（256x374 で 0.2 秒かかった）
        cur = cur.filter(ImageFilter.MinFilter(3))
    top = max(1, step)
    return [[(d / top) ** 0.5 for d in row] for row in dist.tolist()]   # 平方根で丸みを付ける


def _smooth_rim(verts: list, uvs: list, rim: dict, gw: int, gh: int) -> None:
    """縁の点を、隣り合う縁の点とならす（縮みの少ない Taubin）。マスの角のままだと、輪郭がマスごとの階段になった。
    絵の上の位置も一緒に動かすので、正面から見た絵はずれない"""
    import numpy as np
    ids = {v: k for k, v in enumerate(rim)}
    pairs = np.array([(ids[a], ids[b]) for a in rim for b in rim[a]])
    at = np.array([uvs[v - 1] for v in rim])
    count = np.bincount(pairs[:, 0], minlength=len(at))[:, None]
    for push in (0.5, -0.53) * 6:
        near = np.zeros_like(at)
        np.add.at(near, pairs[:, 0], at[pairs[:, 1]])
        at = at + push * (near / count - at)
    for v, (u, t) in zip(rim, at.tolist()):
        uvs[v - 1] = (u, t)
        verts[v - 1] = ((u - 0.5) * gw / gh, t, 0.0)


def build(src: str | Path, out_dir: str | Path | None = None, grid: int = GRID) -> Path:
    """絵から厚みのある板の模型を作り、OBJ の道を返す"""
    src = Path(src)
    img = Image.open(src)
    shape = cutout(img)
    scale = grid / max(img.size)
    gw, gh = max(2, round(img.width * scale)), max(2, round(img.height * scale))
    mask = shape.resize((gw, gh), Image.NEAREST)
    if not mask.getbbox():
        raise ValueError(NOT_FOUND)   # 面の無い OBJ を書いて「作りました」と出していた
    out = Path(out_dir) if out_dir else src.parent / f"{src.stem}-3d"
    out.mkdir(parents=True, exist_ok=True)
    _spread(img, shape).save(out / "color.png")
    depth = _depth(mask)
    m = mask.load()
    aspect = gw / gh
    verts, uvs, faces = [], [], []
    index: dict[tuple[float, float, int], int] = {}

    def height(x: int, y: int) -> float:
        """マスの角の厚み。周りの 4 マスがそろう所だけ厚くし、縁の角は 0 にする"""
        around = [(cx, cy) for cx in (x - 1, x) for cy in (y - 1, y) if 0 <= cx < gw and 0 <= cy < gh and m[cx, cy]]
        return sum(depth[cy][cx] for cx, cy in around) / 4 if len(around) == 4 else 0.0

    def vert(x: float, y: float, side: int, thick: float) -> int:
        # 縁の角は表と裏で同じ点を使う。別の点にすると、表と裏の間が開いたままの、閉じていない模型になった
        key = (x, y, side if thick else 0)
        if key not in index:
            verts.append(((x / gw - 0.5) * aspect, 1 - y / gh, DEPTH * thick * side))
            uvs.append((x / gw, 1 - y / gh))
            index[key] = len(verts)
        return index[key]

    for y in range(gh):
        for x in range(gw):
            if not m[x, y]:
                continue
            corners = [(x, y), (x, y + 1), (x + 1, y + 1), (x + 1, y)]
            thick = [height(*c) for c in corners]
            for side in (1, -1):
                ring = [vert(*c, side, t) for c, t in zip(corners, thick)][::side]
                if any(thick):
                    faces.append(tuple(ring))
                else:   # 1 マスの幅しか無い所は角が全部縁になる。真ん中を持ち上げ、厚みの無い板にしない
                    top = vert(x + 0.5, y + 0.5, side, depth[y][x])
                    faces += [(ring[k], ring[(k + 1) % 4], top) for k in range(4)]
    rim: dict[int, list[int]] = {}
    for y in range(gh):
        for x in range(gw):
            if m[x, y]:
                for dx, dy, a, b in ((-1, 0, (x, y), (x, y + 1)), (1, 0, (x + 1, y), (x + 1, y + 1)),
                                     (0, -1, (x, y), (x + 1, y)), (0, 1, (x, y + 1), (x + 1, y + 1))):
                    if not (0 <= x + dx < gw and 0 <= y + dy < gh and m[x + dx, y + dy]):
                        i, j = index[(*a, 0)], index[(*b, 0)]
                        rim.setdefault(i, []).append(j)
                        rim.setdefault(j, []).append(i)
    _smooth_rim(verts, uvs, rim, gw, gh)
    lines = ["mtllib model.mtl", "usemtl color"]
    lines += [f"v {x:.4f} {y:.4f} {z:.4f}" for x, y, z in verts]
    lines += [f"vt {u:.4f} {v:.4f}" for u, v in uvs]
    lines += ["f " + " ".join(f"{i}/{i}" for i in f) for f in faces]
    obj = out / "model.obj"
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "model.mtl").write_text("newmtl color\nKd 1 1 1\nmap_Kd color.png\n", encoding="utf-8")
    return obj


def find_blender() -> str | None:
    """PATH、取ってきた置き場（.cache/engine）、Windows の既定の入れ場所の順に探す"""
    found = shutil.which("blender")
    if found:
        return found
    root = Path(atelier.__file__).resolve().parents[1] / ".cache" / "engine"
    cands = list(root.glob("blender*/blender")) + list(root.glob("blender*/blender.exe"))
    if sys.platform == "win32":
        cands += list(Path("C:/Program Files/Blender Foundation").glob("Blender*/blender.exe"))
    return str(cands[0]) if cands else None


def open_in_blender(blender: str, obj: Path):
    """Blender を開き、模型を読み込ませる"""
    import subprocess
    script = f"import bpy; bpy.ops.wm.obj_import(filepath={str(obj)!r})"
    subprocess.Popen([blender, "--python-expr", script])


def _views(mask: Image.Image) -> int:
    """三面図なら 3、1 枚絵なら 1。3 等分したどれにも立った姿があり、境目が空いているときだけ三面図とみる。
    絵の縦横の比だけで決めると、正方形のキャンバスに 1 人を描いた絵が三面図として 3 つに切られ、背景だけの模型になった"""
    import numpy as np
    m = np.asarray(mask) > 0
    h, w = m.shape
    if w < h * 0.8:
        return 1
    tall = m.sum(axis=0) / h
    thirds = [tall[i * w // 3:(i + 1) * w // 3] for i in range(3)]
    seams = [tall[max(0, round(w * (i / 3 - 1 / 12))):round(w * (i / 3 + 1 / 12))] for i in (1, 2)]
    return 3 if all(t.size and t.max() > 0.4 for t in thirds) and all(g.size and g.min() < 0.1 for g in seams) else 1


def make_character(src: str | Path, out_dir: str | Path | None = None) -> dict:
    """骨付きの 3D キャラ（tools/engine/chara3d.py）を作り、4 枚の写しを横に並べた絵の道を info["sheet"] に足す"""
    with Image.open(src) as img:
        shape, faint = cutout(img), cutout(img, 10)   # 10 は chara3d の抜き方と同じ
    if not faint.getbbox():
        raise ValueError(NOT_FOUND)
    root = Path(atelier.__file__).resolve().parents[1] / "tools" / "engine"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import chara3d
    src = Path(src)
    out = Path(out_dir) if out_dir else src.parent / f"{src.stem}-chara3d"
    info = chara3d.make(src, out, views=_views(shape))
    shots = [Image.open(info[f"shot_{k}"]) for k in ("front", "side", "back", "pose")]
    sheet = Image.new("RGB", (sum(i.width for i in shots), max(i.height for i in shots)), "white")
    x = 0
    for im in shots:
        sheet.paste(im, (x, 0))
        x += im.width
    info["sheet"] = str(out / f"{src.stem}-views.png")
    sheet.save(info["sheet"])
    return info


def read_board(obj: str | Path):
    """build が書いた板の模型を読み戻す（点、三角形、絵の上の位置、貼る絵）。位置の縦は上から数える"""
    import numpy as np
    obj = Path(obj)
    rows: dict[str, list] = {"v": [], "vt": [], "f": []}
    for line in obj.read_text(encoding="utf-8").splitlines():
        kind, *rest = line.split()
        if kind in rows:
            rows[kind].append([int(t.split("/")[0]) - 1 for t in rest] if kind == "f" else [float(t) for t in rest])
    uv = np.array(rows["vt"])
    tris = [(f[0], f[k], f[k + 1]) for f in rows["f"] for k in range(1, len(f) - 1)]
    return np.array(rows["v"]), np.array(tris), np.stack([uv[:, 0], 1 - uv[:, 1]], 1), Image.open(obj.parent / "color.png").convert("RGB")


def read_character(glb: str | Path):
    """骨付きの 3D キャラの .glb を読み戻す（返す物は read_board と同じ）"""
    import chara3d
    g, get = chara3d.read_glb(Path(glb))
    shape = g["meshes"][0]["primitives"][0]
    view = g["bufferViews"][g["images"][0]["bufferView"]]
    data = Path(glb).read_bytes()
    start = 20 + int.from_bytes(data[12:16], "little") + 8 + view.get("byteOffset", 0)
    tex = Image.open(io.BytesIO(data[start:start + view["byteLength"]])).convert("RGB")
    at = shape["attributes"]
    return get(at["POSITION"]).astype(float), get(shape["indices"]).reshape(-1, 3), get(at["TEXCOORD_0"]).astype(float), tex


def _turned(pos, yaw: float, pitch: float):
    """横の向き（度。正で右を向く）と縦の向き（度。正で上から見る）に回した点"""
    import numpy as np
    a, b = math.radians(yaw), math.radians(pitch)
    p = (pos - (pos.max(0) + pos.min(0)) / 2) @ np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]).T
    return p @ np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]]).T


def picture(model, yaw: float, pitch: float, box: tuple[int, int]) -> Image.Image:
    """模型を、その向きから写した絵（背景は透明）。box に収まる一番大きい形にし、余りは付けない。
    縦横 2 倍の点で数えてから縮め、縁をなめらかにする"""
    import numpy as np
    pos, tris, uv, tex = model
    p = _turned(pos, yaw, pitch)
    wide, high = np.maximum(np.ptp(p[:, :2], axis=0), 1e-6)
    k = min(box[0] / wide, box[1] / high)
    w, h = max(1, round(wide * k)), max(1, round(high * k))
    W, H = w * 2, h * 2
    sx, sy = (p[:, 0] - p[:, 0].min()) * k * 2, (p[:, 1].max() - p[:, 1]) * k * 2
    X, Y, Z = sx[tris], sy[tris], p[:, 2][tris]
    den = (Y[:, 1] - Y[:, 2]) * (X[:, 0] - X[:, 2]) + (X[:, 2] - X[:, 1]) * (Y[:, 0] - Y[:, 2])
    x0, x1 = np.floor(X.min(1)).clip(0, W - 1).astype(int), np.ceil(X.max(1)).clip(1, W).astype(int)
    y0, y1 = np.floor(Y.min(1)).clip(0, H - 1).astype(int), np.ceil(Y.max(1)).clip(1, H).astype(int)
    colors = np.asarray(tex)
    near, out = np.full(W * H, -np.inf), np.zeros((W * H, 4), np.uint8)
    use = np.nonzero(np.abs(den) > 1e-9)[0]
    nx, area = (x1 - x0), (x1 - x0) * (y1 - y0)
    cuts = np.searchsorted(np.cumsum(area[use]), np.arange(1, area[use].sum() // 2_000_000 + 1) * 2_000_000)
    for part in np.split(use, cuts):   # 覆う点をまとめて数える。三角形を 1 つずつ塗ると 1 枚に 7 秒かかり、向きを選べなかった
        t = np.repeat(part, area[part])
        if not t.size:
            continue
        step = np.arange(t.size) - np.repeat(np.cumsum(area[part]) - area[part], area[part])
        px, py = x0[t] + step % nx[t], y0[t] + step // nx[t]
        gx, gy = px + 0.5, py + 0.5
        a = ((Y[t, 1] - Y[t, 2]) * (gx - X[t, 2]) + (X[t, 2] - X[t, 1]) * (gy - Y[t, 2])) / den[t]
        b = ((Y[t, 2] - Y[t, 0]) * (gx - X[t, 2]) + (X[t, 0] - X[t, 2]) * (gy - Y[t, 2])) / den[t]
        c = 1 - a - b
        hit = np.nonzero((a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6))[0]
        t, spot, a, b, c = t[hit], (py * W + px)[hit], a[hit], b[hit], c[hit]
        z = a * Z[t, 0] + b * Z[t, 1] + c * Z[t, 2]
        order = np.lexsort((-z, spot))
        first = order[np.unique(spot[order], return_index=True)[1]]   # 同じ点では、いちばん手前だけを残す
        first = first[z[first] > near[spot[first]]]
        t, spot, a, b, c = t[first], spot[first], a[first], b[first], c[first]
        near[spot] = z[first]
        at = a[:, None] * uv[tris[t, 0]] + b[:, None] * uv[tris[t, 1]] + c[:, None] * uv[tris[t, 2]]
        th, tw = colors.shape[:2]
        out[spot, :3] = colors[(at[:, 1] * th).astype(int).clip(0, th - 1), (at[:, 0] * tw).astype(int).clip(0, tw - 1)]
        out[spot, 3] = 255
    return Image.fromarray(out.reshape(H, W, 4)).resize((w, h), Image.BOX)


def picture_svg(img: Image.Image) -> str:
    """写した絵を、AtelIer のキャンバスに置く口（place_svg）へ渡す形にする"""
    data = io.BytesIO()
    img.save(data, "PNG")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{img.width}" height="{img.height}" '
            f'viewBox="0 0 {img.width} {img.height}"><image width="{img.width}" height="{img.height}" '
            f'xlink:href="data:image/png;base64,{base64.b64encode(data.getvalue()).decode()}"/></svg>')


def run_in_background(fn, on_done, parent=None):
    """fn を裏の糸で動かし、結果（例外なら例外）を画面の糸で on_done に渡す。戻り値は持っておく物"""
    import threading
    from PySide6.QtCore import QObject, Signal

    class _Relay(QObject):
        finished = Signal(object)

    relay = _Relay(parent)
    relay.finished.connect(on_done)

    def work():
        try:
            result = fn()
        except Exception as e:  # noqa: BLE001  理由を画面に出すために全部受ける
            result = e
        try:
            relay.finished.emit(result)
        except RuntimeError:   # 作っている間にアプリが閉じた。渡す先が無い
            pass

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return relay, t


class To3DDialog:
    """絵から 3D に進む画面。骨付きの 3D キャラを作る、板の模型を作る、作った物を選んだ向きでキャンバスに置く、
    Blender で開く（無ければ取りに行く）を置く"""

    def __new__(cls, path: str, parent=None):
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtGui import QDesktopServices, QImage, QPixmap
        from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout
        from shiboken6 import isValid
        dlg = QDialog(parent)
        dlg.setWindowTitle("3D に進む")
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        lay = QVBoxLayout(dlg)
        pic = QLabel(alignment=Qt.AlignCenter)
        pic.setPixmap(QPixmap(path).scaled(280, 280, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(pic)
        status = QLabel("")
        status.setWordWrap(True)
        lay.addWidget(status)
        row = QHBoxLayout()
        rig = QPushButton("骨付きの 3D キャラを作る")
        rig.setToolTip("三面図か 1 枚絵から、骨付きでアニメ調の陰の 3D（VRM と glTF）を作り、正面・横・後ろ・動かした姿を撮る。"
                       "ゲームの道具（Unity、Unreal、Godot）や VRM の道具で読めます")
        shot = QLabel(alignment=Qt.AlignCenter)
        make = QPushButton("模型を作る")
        make.setToolTip("人物を切り抜き、厚みのある板の模型（OBJ）を絵の隣のディレクトリに作る")
        blender = find_blender()
        go = QPushButton("Blender で開く" if blender else "Blender を取りに行く")
        go.setToolTip("作った模型を Blender で開き、形を起こす" if blender
                      else "Blender は同梱していません。公式の取得の画面を開きます。入れたら、もう一度この画面を開く")
        go.setEnabled(not blender)
        dlg.obj = dlg.model = None

        # 作った 3D を回す所。作るまでは出さない
        view = QLabel(alignment=Qt.AlignCenter)
        turn, tilt = QSlider(Qt.Horizontal), QSlider(Qt.Horizontal)
        turns = QGridLayout()
        for line, (name, slider, low, high) in enumerate((("横の向き", turn, -180, 180), ("縦の向き", tilt, -90, 90))):
            slider.setRange(low, high)
            slider.setPageStep(15)
            label = QLabel(name)
            turns.addWidget(label, line, 0)
            turns.addWidget(slider, line, 1)
            for part in (label, slider):
                part.hide()
        view.hide()
        place = QPushButton("キャンバスに置く")
        place.setToolTip("上に見えている向きのまま、背景の透明な絵にして、新しいレイヤーに置きます")
        place.setEnabled(False)

        def look():
            if dlg.model is not None:
                img = picture(dlg.model, turn.value(), tilt.value(), (280, 280))
                view.setPixmap(QPixmap.fromImage(QImage(img.tobytes(), img.width, img.height, img.width * 4, QImage.Format_RGBA8888).copy()))

        def take(model):
            dlg.model = model
            for part in (view, turn, tilt, turns.itemAtPosition(0, 0).widget(), turns.itemAtPosition(1, 0).widget()):
                part.show()
            pic.hide()   # 正面の向きが元の絵と同じに見えるので、並べずに入れ替える（窓が画面の高さを越えないように）
            place.setEnabled(True)
            look()

        def do_place():
            layers = parent.canvas.layers
            img = picture(dlg.model, turn.value(), tilt.value(), parent.canvas.size_px() if layers else (1024, 1024))
            if parent.place_svg(picture_svg(img), "3D"):
                dlg.close()

        def do_make():
            try:
                dlg.obj = build(path)
                take(read_board(dlg.obj))
            except Exception as e:  # noqa: BLE001  人物の無い絵、書けない置き場など。理由を出して押し直せるようにする
                status.setText(f"作れませんでした: {e}")
                return
            status.setText(f"作りました: {dlg.obj.parent.name}")
            go.setEnabled(True)

        def do_go():
            if blender and dlg.obj:
                try:
                    open_in_blender(blender, dlg.obj)
                except OSError as e:
                    status.setText(f"Blender を開けませんでした: {e}")
            elif not blender:
                QDesktopServices.openUrl(QUrl(BLENDER_URL))

        def done(result):
            if isinstance(result, Exception):   # 人物が切り抜けない絵など。理由を出して押し直せるようにする
                said = f"作れませんでした: {result}"
            else:
                info, model = result
                said = f"作りました: {Path(info['vrm']).name} と .glb（{Path(info['vrm']).parent}）"
            if not isValid(dlg):   # 作っている間に画面を閉じた。黙って終わらせず、窓の知らせに出す
                if hasattr(parent, "say") and isValid(parent):
                    parent.say(said)
                return
            rig.setEnabled(True)
            status.setText(said)
            if isinstance(result, Exception):
                return
            dlg.info = info
            shot.setPixmap(QPixmap(info["sheet"]).scaled(560, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            take(model)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(info["vrm"]).parent)))

        def work():
            info = make_character(path)
            return info, read_character(info["glb"])

        def do_rig():
            # 裏の糸で作り、終わったら信号で画面に戻す（前で作ると 20 秒ほどアプリが固まった）
            status.setText("作っています（20 秒ほど。ほかの操作はそのまま続けられます）…")
            rig.setEnabled(False)
            dlg.job = run_in_background(work, done, parent)

        rig.clicked.connect(do_rig)
        make.clicked.connect(do_make)
        go.clicked.connect(do_go)
        place.clicked.connect(do_place)
        turn.valueChanged.connect(look)
        tilt.valueChanged.connect(look)
        lay.addWidget(shot)
        lay.addWidget(view)
        lay.addLayout(turns)
        row.addWidget(rig)
        row.addWidget(make)
        if hasattr(parent, "place_svg"):   # AtelIer 0.1.513 から
            row.addWidget(place)
        else:
            place.hide()
        row.addWidget(go)
        lay.addLayout(row)
        dlg.make_button, dlg.go_button, dlg.status, dlg.rig_button = make, go, status, rig
        dlg.turn, dlg.tilt, dlg.view, dlg.place_button = turn, tilt, view, place
        return dlg
