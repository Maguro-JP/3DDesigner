"""A perfect grid score is not a pixel-perfect reloaded GLB."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

from server import Handler


ROOT = Path(__file__).resolve().parent
WIDTH, HEIGHT = 128, 256
DOWNSAMPLE = """
const fs = require('node:fs'), vm = require('node:vm');
const script = fs.readFileSync('four-view.html', 'utf8').split('<script>')[1].split('</script>')[0];
const context = vm.createContext({document: {getElementById: () => ({addEventListener(){}})}});
vm.runInContext(script, context);
context.original = JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(vm.runInContext(
    "JSON.stringify(Object.fromEntries(names.map(n => [n, downsample(original[n], 32)])))", context));
"""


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


@unittest.skipUnless(shutil.which("node"), "Needs Node to run the browser's exact downsampler")
class OriginalPixelsTest(unittest.TestCase):
    def test_perfect_grid_score_misses_input_strip_after_glb_reload(self):
        box = {(x, y) for y in range(64, 192) for x in range(32, 96)}
        masks = {name: set(box) for name in ("front", "back", "left", "right")}
        masks["front"].update((96, y) for y in range(64, 192))
        masks["back"].update((31, y) for y in range(64, 192))
        views = {name: ["".join("1" if (x, y) in pixels else "0" for x in range(WIDTH))
                        for y in range(HEIGHT)] for name, pixels in masks.items()}
        grid = json.loads(subprocess.check_output(
            ["node", "-e", DOWNSAMPLE], input=json.dumps(views).encode(), cwd=ROOT))

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = Request(f"http://127.0.0.1:{server.server_port}/api/visual-hull",
                              data=json.dumps({"views": grid, "resolution": 32}).encode(),
                              headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=5) as result, tempfile.TemporaryDirectory() as directory:
                    self.assertEqual(json.loads(result.headers["X-Silhouette-Scores"]), dict.fromkeys(views, 1.0))
                    path = Path(directory) / "output.glb"
                    path.write_bytes(result.read())
                    vertices, indices = read_glb(path)
            finally:
                server.shutdown()
                thread.join()

        for view, expected in masks.items():
            projected = rasterize(vertices, indices, view)
            missing = 128 if view in ("front", "back") else 0
            self.assertEqual((len(expected - projected), len(projected - expected)), (missing, 0), view)
            self.assertAlmostEqual(len(expected & projected) / len(expected | projected),
                                   8192 / (8192 + missing), places=8)
