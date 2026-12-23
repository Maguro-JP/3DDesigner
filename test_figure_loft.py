"""Offline tests for single-image figure lofting (figure_loft + /api/figure)."""
import json
import math
import struct
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import server
from figure_loft import FigureError, build_figure, figure_mesh, parse_mask

W, H = 48, 96


def person_mask():
    """Synthetic front silhouette: round head, neck, torso, two legs."""
    rows = []
    for y in range(H):
        cells = [False] * W
        if (y - 11) ** 2 <= 64:
            half = math.sqrt(64 - (y - 11) ** 2)
            for x in range(W):
                if abs(x - 23.5) <= half:
                    cells[x] = True
        if 18 <= y <= 21:
            for x in range(20, 28):
                cells[x] = True
        if 22 <= y <= 57:
            for x in range(14, 34):
                cells[x] = True
        if y >= 58:
            for x in list(range(15, 23)) + list(range(25, 33)):
                cells[x] = True
        rows.append("".join("1" if c else "0" for c in cells))
    return rows


def signed_volume(vertices, faces):
    return sum(
        (
            vertices[a][0] * (vertices[b][1] * vertices[c][2] - vertices[b][2] * vertices[c][1])
            + vertices[a][1] * (vertices[b][2] * vertices[c][0] - vertices[b][0] * vertices[c][2])
            + vertices[a][2] * (vertices[b][0] * vertices[c][1] - vertices[b][1] * vertices[c][0])
        ) / 6
        for a, b, c in faces
    )


class FigureMeshTests(unittest.TestCase):
    def setUp(self):
        self.mask = person_mask()
        self.vertices, self.faces = figure_mesh(self.mask)

    def test_mesh_is_closed_and_has_positive_volume(self):
        edge_counts = {}
        for face in self.faces:
            for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
                edge = tuple(sorted((a, b)))
                edge_counts[edge] = edge_counts.get(edge, 0) + 1
        self.assertTrue(all(count == 2 for count in edge_counts.values()))
        self.assertGreater(signed_volume(self.vertices, self.faces), 0)

    def test_front_projection_iou_meets_target(self):
        # Measured 0.9929 on this silhouette with default smoothing; the
        # unsmoothed loft reproduces the mask exactly (IoU 1.0), which pins
        # the projection code itself.
        result = build_figure(self.mask)
        self.assertGreaterEqual(result["iou"], 0.95)
        self.assertEqual(build_figure(self.mask, smooth=0)["iou"], 1.0)

    def test_bounding_box_matches_silhouette_extents(self):
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        cell = 1 / W
        # Torso spans cells 14..33 -> world [-14/48+... ] i.e. left edge at
        # 14/W - 0.5 and right edge at 34/W - 0.5 (continuous cell coords).
        self.assertAlmostEqual(min(xs), 14 / W - 0.5, delta=cell)
        self.assertAlmostEqual(max(xs), 34 / W - 0.5, delta=cell)
        # First filled row is 4 (head), last is 95 (legs); ring planes sit at
        # row centres, half a cell inside the silhouette's outer edges.
        self.assertAlmostEqual(max(ys), (H - 4) / W, delta=cell)
        self.assertAlmostEqual(min(ys), 0.0, delta=cell)

    def test_multi_span_rows_loft_both_legs(self):
        leg_y = (H - 70 - 0.5) / W
        ring = [v for v in self.vertices if abs(v[1] - leg_y) < 1e-9]
        # Leg centres sit at continuous cell 19 and 29 -> world x -+0.104;
        # each ring vertex lies within one leg radius (4.5 cells) of a centre.
        left = [v for v in ring if abs(v[0] - (19 / W - 0.5)) < 5 / W]
        right = [v for v in ring if abs(v[0] - (29 / W - 0.5)) < 5 / W]
        self.assertEqual(len(left), 24)
        self.assertEqual(len(right), 24)
        # Each leg ring is a full ellipse: it reaches both its front (+Z)
        # and back (-Z) extremes.
        self.assertGreater(max(v[2] for v in left), 0)
        self.assertLess(min(v[2] for v in left), 0)

    def test_depth_ratio_scales_depth_extent(self):
        def z_extent(ratio):
            vertices, _ = figure_mesh(self.mask, depth_ratio=ratio)
            return max(v[2] for v in vertices) - min(v[2] for v in vertices)

        self.assertAlmostEqual(z_extent(1.0), 2 * z_extent(0.5), places=6)
        # Widest row is the 20-cell torso: depth = width * ratio in world.
        self.assertAlmostEqual(z_extent(0.8), 20 / W * 0.8, delta=1 / W)

    def test_mask_forms_agree(self):
        cells = [[1 if c == "1" else 0 for c in row] for row in self.mask]
        self.assertEqual(parse_mask(cells), parse_mask(self.mask))
        spans = []
        for row in self.mask:
            row_spans, start = [], None
            for x, c in enumerate(row):
                if c == "1" and start is None:
                    start = x
                elif c == "0" and start is not None:
                    row_spans.append([start, x - 1])
                    start = None
            if start is not None:
                row_spans.append([start, W - 1])
            spans.append(row_spans)
        grid = parse_mask(spans)
        # Span rows cannot express trailing empty columns: the parsed grid
        # is the string grid cropped to the rightmost filled cell (33).
        self.assertEqual(grid, [row[:34] for row in parse_mask(self.mask)])

    def test_oversized_span_is_rejected_before_allocating_the_grid(self):
        # 幅の上限チェックより前に巨大なグリッドを確保すると、悪意ある
        # span 1つで GB 級のメモリを確保してしまう。上限で弾くのが先。
        import tracemalloc
        tracemalloc.start()
        try:
            with self.assertRaises(FigureError):
                parse_mask([[[0, 3_000_000]]])
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1_000_000)

    def test_empty_and_degenerate_masks_are_rejected(self):
        for bad in ([], ["0000", "0000"], ["010", "01"], ["0201", "0101"], 42):
            with self.assertRaises(FigureError, msg=repr(bad)):
                figure_mesh(bad)
        with self.assertRaises(FigureError):
            figure_mesh(self.mask, depth_ratio=0)
        with self.assertRaises(FigureError):
            figure_mesh(self.mask, depth_ratio=-1)

    def test_glb_is_valid(self):
        result = build_figure(self.mask)
        glb = result["glb"]
        magic, version, length = struct.unpack_from("<III", glb)
        self.assertEqual((magic, version, length), (0x46546C67, 2, len(glb)))
        json_length, chunk_type = struct.unpack_from("<II", glb, 12)
        self.assertEqual(chunk_type, 0x4E4F534A)
        document = json.loads(glb[20:20 + json_length])
        self.assertEqual(document["accessors"][0]["count"], result["vertex_count"])
        self.assertEqual(document["accessors"][1]["count"], result["face_count"] * 3)
        self.assertTrue(result["obj"].startswith("# 3DDesigner"))


class ConnectedSolidTests(unittest.TestCase):
    """The mesh has the parts the silhouette has, each a closed solid."""

    WIDE, BLANK = "00111100", "00000000"

    def parts(self, mask, **options):
        vertices, faces = figure_mesh(mask, smooth=0, **options)
        edges, parent = set(), list(range(len(vertices)))

        def root(i):
            while parent[i] != i:
                i = parent[i]
            return i

        for face in faces:
            for a, b in zip(face, face[1:] + face[:1]):
                self.assertNotIn((a, b), edges)
                edges.add((a, b))
                parent[root(a)] = root(b)
        self.assertTrue(all((b, a) in edges for a, b in edges))
        solids = {}
        for face in faces:
            solids.setdefault(root(face[0]), []).append(face)
        self.assertTrue(all(signed_volume(vertices, part) > 1e-4 for part in solids.values()))
        return len(solids), build_figure(mask, smooth=0, **options)["iou"]

    def test_one_row_part_has_the_height_of_its_row(self):
        self.assertEqual(self.parts([self.BLANK, self.WIDE, self.BLANK]), (1, 1.0))
        self.assertEqual(self.parts([self.WIDE, self.WIDE, self.BLANK, "00001100", self.BLANK]), (2, 1.0))

    def test_split_and_merge_stay_one_solid(self):
        legs = [self.WIDE] * 4 + ["00100100"] * 4
        ring = [self.WIDE, "00100100", self.WIDE, "00100100", self.WIDE]
        comb = ["11111111", "10101011", "10101000"]
        for mask in (legs, legs[::-1], ring, comb):
            self.assertEqual(self.parts(mask), (1, 1.0), mask)
        for step in (2, 5):
            self.assertEqual(self.parts(legs, row_step=step), (1, 1.0))

    def test_row_step_keeps_short_and_separate_parts(self):
        side = ["00110000", "00110011", "00110011", "00110000"]
        stacked = [self.WIDE] * 2 + [self.BLANK] + [self.WIDE] * 3
        for mask in (side, stacked):
            for step in (1, 2, 3, 16):
                self.assertEqual(self.parts(mask, row_step=step), (2, 1.0), (mask, step))


class FigureEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, payload, query=""):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/figure{query}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_figure_endpoint_returns_glb_with_front_iou(self):
        status, headers, body = self.post({"mask": person_mask(), "depth_ratio": 0.8})
        self.assertEqual(status, 200)
        self.assertEqual(struct.unpack_from("<I", body)[0], 0x46546C67)
        scores = json.loads(headers["X-Silhouette-Scores"])
        self.assertGreaterEqual(scores["front"], 0.95)

    def test_figure_endpoint_obj_format(self):
        status, headers, body = self.post({"mask": person_mask()}, "?format=obj")
        self.assertEqual(status, 200)
        self.assertIn("model/obj", headers["Content-Type"])
        self.assertTrue(body.decode().startswith("# 3DDesigner"))

    def test_figure_endpoint_rejects_empty_silhouette(self):
        status, _, body = self.post({"mask": ["0000", "0000"]})
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))


if __name__ == "__main__":
    unittest.main()
