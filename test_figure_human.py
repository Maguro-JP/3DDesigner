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

    def test_skin_asset_follows_gender_age_and_ethnicity(self):
        # Default parameters keep the historical young caucasian female
        # skin; a different mix must select the matching MPFB skin asset
        # instead of always using the default one.
        result = build_human_figure({"hair": "none"}, timeout=600)
        self.assertEqual(result["info"]["skin"],
                         "young_caucasian_female.mhmat")
        result = build_human_figure(
            {"hair": "none", "gender": 0.0, "age": 0.9,
             "caucasian": 0.2, "african": 0.8}, timeout=600)
        self.assertEqual(result["info"]["skin"], "old_african_male.mhmat")


if __name__ == "__main__":
    unittest.main()
