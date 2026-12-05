"""Tests for MPFB human figure generation (figure_human + /api/human-figure).

The offline tests pin the option validation, the Blender discovery and the
HTTP plumbing (with the builder stubbed). The end-to-end test only runs when
Blender and the MPFB assets are actually installed, and then checks the
exported GLB really is a human-sized body mesh.
"""
import json
import struct
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import figure_human
import server
from figure_human import HumanFigureError, build_human_figure, validate_options


class ValidateOptionsTest(unittest.TestCase):
    def test_defaults(self):
        params = validate_options(None)
        self.assertEqual(params["hair"], "long")
        self.assertEqual(params["gender"], 1.0)
        for key in figure_human.MACRO_RANGES:
            self.assertIn(key, params)

    def test_overrides_are_normalised_to_float(self):
        params = validate_options({"gender": 0, "height": 0.8, "hair": "none"})
        self.assertEqual(params["gender"], 0.0)
        self.assertEqual(params["height"], 0.8)
        self.assertEqual(params["hair"], "none")

    def test_rejects_out_of_range(self):
        with self.assertRaises(HumanFigureError):
            validate_options({"muscle": 1.5})
        with self.assertRaises(HumanFigureError):
            validate_options({"age": -0.1})

    def test_rejects_bad_types_and_choices(self):
        with self.assertRaises(HumanFigureError):
            validate_options({"gender": "female"})
        with self.assertRaises(HumanFigureError):
            validate_options({"gender": True})
        with self.assertRaises(HumanFigureError):
            validate_options({"hair": "mohawk"})
        with self.assertRaises(HumanFigureError):
            validate_options({"wings": 0.5})
        with self.assertRaises(HumanFigureError):
            validate_options([1, 2, 3])

    def test_pose_default_and_choices(self):
        self.assertEqual(validate_options(None)["pose"], "natural")
        self.assertEqual(validate_options({"pose": "apose"})["pose"],
                         "apose")
        self.assertEqual(validate_options({"pose": "natural"})["pose"],
                         "natural")
        with self.assertRaises(HumanFigureError):
            validate_options({"pose": "tpose"})
        with self.assertRaises(HumanFigureError):
            validate_options({"pose": 1.0})


try:
    import numpy as np

    import human_pose
except ImportError:  # pragma: no cover - numpy ships with Blender
    np = None


@unittest.skipUnless(np is not None, "numpy not available")
class PoseFieldTest(unittest.TestCase):
    """Numerical contract of the natural-pose deformation field.

    The field was once broken by a single-character transcription error
    in the rotation matrix (a '+' became a '*'), which silently turned
    rotations into collapses. These tests pin the behaviour so a broken
    field fails loudly instead of deforming exported figures.
    """

    SHOULDER = np.array([0.200, -0.010, 1.330])
    AXIS = np.array([0.487, -0.628, -0.607])

    def _cloud(self):
        rng = np.random.default_rng(3)
        axis = self.AXIS / np.linalg.norm(self.AXIS)
        pts = []
        for sgn in (1.0, -1.0):
            shoulder = self.SHOULDER * np.array([sgn, 1.0, 1.0])
            arm_axis = axis * np.array([sgn, 1.0, 1.0])
            for t in np.linspace(0.05, 0.75, 40):
                pts.append(shoulder + arm_axis * t
                           + rng.normal(0, 0.01, 3))
            for _ in range(60):
                pts.append(np.array([rng.uniform(-0.16, 0.16),
                                     rng.uniform(-0.12, 0.12),
                                     rng.uniform(0.3, 1.45)]))
        return np.array(pts), axis

    def test_rot_matrix_is_a_proper_rotation(self):
        for axis, angle in (((1, 0, 0), 41.4), ((0, 1, 0), 23.4),
                            ((0, 0, 1), 77.0), ((1, 2, 3), 33.0)):
            rot = human_pose.rot_matrix(axis, angle)
            self.assertAlmostEqual(float(np.linalg.det(rot)), 1.0,
                                   places=9)
            self.assertLess(
                float(np.abs(rot @ rot.T - np.eye(3)).max()), 1e-9)

    def test_fingertip_moves_inward_and_down_head_untouched(self):
        cloud, axis = self._cloud()
        axes, centroids = human_pose.compute_landmarks(cloud)
        original = cloud.copy()
        human_pose.apply_pose(cloud, axes, centroids)
        self.assertTrue(np.array_equal(cloud, original),
                        "apply_pose must not mutate its input")
        tip = self.SHOULDER + axis * 0.75
        moved = human_pose.apply_pose(tip[None, :], axes, centroids)[0]
        self.assertLess(abs(moved[0]), abs(tip[0]) - 0.1)
        self.assertLess(moved[2], tip[2] - 0.1)
        head = np.array([[0.0, 0.0, 1.60]])
        self.assertTrue(np.allclose(
            human_pose.apply_pose(head, axes, centroids), head),
            "the field must never touch the head")



class BuildWithoutBlenderTest(unittest.TestCase):
    def test_missing_blender_is_a_clear_error(self):
        with mock.patch.object(figure_human, "find_blender", return_value=None):
            with self.assertRaises(HumanFigureError) as ctx:
                build_human_figure({})
        self.assertIn("Blender", str(ctx.exception))


class ServerPlumbingTest(unittest.TestCase):
    """The HTTP route must hand options to the builder and stream the GLB."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/human-figure",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        return urllib.request.urlopen(req, timeout=30)

    def test_route_returns_glb_and_info_header(self):
        fake = {"glb": b"glTF" + b"\x00" * 12,
                "info": {"source": "mpfb", "height_m": 1.7, "objects": ["Body"]}}
        with mock.patch.object(server, "build_human_figure", return_value=fake) as m:
            with self.post({"gender": 0.25}) as res:
                self.assertEqual(res.status, 200)
                self.assertEqual(res.read(), fake["glb"])
                info = json.loads(res.headers["X-Figure-Info"])
        m.assert_called_once_with({"gender": 0.25})
        self.assertEqual(info["source"], "mpfb")
        self.assertEqual(info["height_m"], 1.7)

    def test_bad_options_are_400(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"muscle": 9})
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read())
        self.assertIn("muscle", body["error"])


def glb_json(payload: bytes) -> dict:
    if payload[:4] != b"glTF":
        raise AssertionError("missing glTF magic")
    json_len = struct.unpack_from("<I", payload, 12)[0]
    return json.loads(payload[20:20 + json_len])


@unittest.skipUnless(
    figure_human.find_blender() and figure_human.mpfb_data_present(),
    "Blender or MPFB assets not installed")
class EndToEndTest(unittest.TestCase):
    def test_generated_glb_is_a_human_sized_body(self):
        result = build_human_figure({"hair": "long"}, timeout=600)
        doc = glb_json(result["glb"])
        self.assertEqual(result["info"]["source"], "mpfb")
        # A standing adult from the model: roughly 1.4-2.0 m tall.
        self.assertTrue(1.4 <= result["info"]["height_m"] <= 2.0,
                        result["info"]["height_m"])
        names = [node.get("name", "") for node in doc.get("nodes", [])]
        self.assertTrue(any("Body" in n or "human" in n.lower() for n in names),
                        names)
        extents = []
        for mesh in doc.get("meshes", []):
            for prim in mesh["primitives"]:
                acc = doc["accessors"][prim["attributes"]["POSITION"]]
                extents.append([acc["max"][i] - acc["min"][i] for i in range(3)])
        # The body mesh spans the full height in the exported (Y-up) space.
        self.assertTrue(any(e[1] > 1.4 for e in extents), extents)
        # No part may be wildly off scale: MakeHuman helper geometry left in
        # the body fuses the legs into a skirt cone, and an asset fitted
        # after the helpers were deleted exports in raw MakeHuman
        # coordinates (a ~7 m hair mesh). Every part of a 1.8 m figure
        # stays well under 3 m in every dimension.
        for e in extents:
            self.assertTrue(all(v < 3.0 for v in e), extents)
        # The default build is the finished figure: natural pose, the
        # hair cards subdivided far beyond the raw asset, and a baked
        # roughness map on the skin materials.
        self.assertEqual(result["info"]["pose"], "natural")
        hair_counts = []
        for node in doc.get("nodes", []):
            if "long01" in node.get("name", "") and "mesh" in node:
                mesh = doc["meshes"][node["mesh"]]
                hair_counts += [
                    doc["accessors"][p["attributes"]["POSITION"]]["count"]
                    for p in mesh["primitives"]]
        self.assertTrue(hair_counts and max(hair_counts) > 10000,
                        hair_counts)
        body_mats = [m for m in doc.get("materials", [])
                     if m.get("name") == "Human.body"]
        self.assertTrue(body_mats)
        pbr = body_mats[0].get("pbrMetallicRoughness", {})
        self.assertIn("metallicRoughnessTexture", pbr)

    def test_natural_pose_narrows_the_body(self):
        def body_width(payload):
            doc = glb_json(payload)
            widths = []
            for node in doc.get("nodes", []):
                if node.get("name") != "Human" or "mesh" not in node:
                    continue
                for prim in doc["meshes"][node["mesh"]]["primitives"]:
                    acc = doc["accessors"][prim["attributes"]["POSITION"]]
                    widths.append((acc["count"],
                                   acc["max"][0] - acc["min"][0]))
            # The skin primitive is by far the largest one.
            return max(widths)[1]

        apose = build_human_figure({"hair": "none", "pose": "apose"},
                                   timeout=600)
        natural = build_human_figure({"hair": "none", "pose": "natural"},
                                     timeout=600)
        self.assertEqual(apose["info"]["pose"], "apose")
        self.assertEqual(natural["info"]["pose"], "natural")
        # Arms hanging at the sides instead of held out diagonally:
        # the posed body is much narrower, at the same height.
        self.assertLess(body_width(natural["glb"]),
                        body_width(apose["glb"]) - 0.15)
        self.assertAlmostEqual(apose["info"]["height_m"],
                                 natural["info"]["height_m"], delta=0.02)


if __name__ == "__main__":
    unittest.main()
