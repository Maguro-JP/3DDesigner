"""Verify the serialized triangles, not just the hull's score."""
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server import Handler
from visual_hull import VIEWS

WIDTH, HEIGHT = 128, 256


def read_glb(path):
    data = path.read_bytes()
    magic, version, size, json_size = struct.unpack_from("<4sIII", data)
    assert (magic, version, size) == (b"glTF", 2, len(data))
    doc = json.loads(data[20:20 + json_size])
    binary = 28 + json_size
    primitive = doc["meshes"][0]["primitives"][0]

    def read_accessor(index, code):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        start = binary + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return list(struct.iter_unpack(code, data[start:start + struct.calcsize(code) * acc["count"]]))

    return (read_accessor(primitive["attributes"]["POSITION"], "<3f"),
            [i[0] for i in read_accessor(primitive["indices"], "<I")])


def rasterize(vertices, indices, view):
    # Known world frame of this voxel exporter: X/Z ±0.5 and Y 0..2.
    axis = 0 if view in ("front", "back") else 2
    sign = -1 if view in ("back", "right") else 1
    points = [(WIDTH * (0.5 + sign * p[axis]), HEIGHT - WIDTH * p[1]) for p in vertices]
    covered = set()

    def side(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    for i in range(0, len(indices), 3):
        a, b, c = (points[indices[j]] for j in range(i, i + 3))
        area = side(a, b, c)
        if not area:
            continue
        winding = 1 if area > 0 else -1
        for y in range(int(min(a[1], b[1], c[1])), int(max(a[1], b[1], c[1]))):
            for x in range(int(min(a[0], b[0], c[0])), int(max(a[0], b[0], c[0]))):
                p = (x + 0.5, y + 0.5)
                if all(winding * side(u, v, p) >= 0 for u, v in ((a, b), (b, c), (c, a))):
                    covered.add((x, y))
    return covered



def exact_masks(conflict=False):
    masks = {name: set() for name in VIEWS}
    for y in range(64, 192):
        xs = set(range(32, 97))  # includes the one-pixel strip lost by the 32 grid
        zs = set(range(37, 102))
        if y < 90:  # offset, and disjoint intervals on both axes
            xs -= set(range(42, 51))
            zs -= set(range(61, 69))
        masks["front"].update((x, y) for x in xs)
        masks["back"].update((127 - x, y) for x in xs)
        masks["left"].update((z, y) for z in zs)
        masks["right"].update((127 - z, y) for z in zs)
    if conflict:
        masks["back"].remove((31, 99))
    return masks


def rows(masks):
    return {name: ["".join("1" if (x, y) in pixels else "0" for x in range(WIDTH))
                   for y in range(HEIGHT)] for name, pixels in masks.items()}


class NativeHullHTTPTest(unittest.TestCase):
    def request_hull(self, payload):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = Request(f"http://127.0.0.1:{server.server_port}/api/visual-hull",
                              data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=8) as result, tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "native.glb"
                    path.write_bytes(result.read())
                    return json.loads(result.headers["X-Silhouette-Scores"]), read_glb(path)
            finally:
                server.shutdown()
                thread.join()

    def test_original_mask_matches_reloaded_glb_in_all_directions(self):
        expected = exact_masks()
        scores, (vertices, indices) = self.request_hull({"precision":"native","views":rows(expected)})
        for name in VIEWS:
            pixels = rasterize(vertices, indices, name)
            self.assertEqual((len(expected[name]-pixels), len(pixels-expected[name])), (0, 0), name)
            self.assertEqual(scores[name], 1.0, name)

    def test_a_single_conflicting_pixel_is_not_claimed_as_perfect(self):
        expected = exact_masks(conflict=True)
        scores, (vertices, indices) = self.request_hull({"precision":"native","views":rows(expected)})
        for name in VIEWS:
            pixels = rasterize(vertices, indices, name)
            missing = {(96, 99)} if name == "front" else set()
            self.assertEqual(expected[name] - pixels, missing, name)
            self.assertEqual(pixels - expected[name], set(), name)
            self.assertEqual(scores[name], len(pixels) / len(expected[name]))

    def test_native_does_not_accept_grid_resolution_or_oversized_masks(self):
        views = rows(exact_masks())
        for case in ({"precision":"native","views":views,"resolution":32},
                     {"precision":"native","views":{**views, "front": views["front"] + ["1"*128]}}):
            with self.subTest(case=list(case)):
                with self.assertRaises(HTTPError) as failure:
                    self.request_hull(case)
                self.assertEqual(failure.exception.code, 400)
