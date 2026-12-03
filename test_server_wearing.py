import json
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer

import server
from test_shape_format import wearing_doc


class WearingReportEndpointTest(unittest.TestCase):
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
            f"http://127.0.0.1:{self.port}/api/wearing-report",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_good_wearing_report(self):
        status, report = self.post(wearing_doc())
        self.assertEqual(status, 200)
        self.assertTrue(report["ok"])
        self.assertEqual(report["seams"][0]["gap_mm"], 0.0)

    def test_garment_only_document_is_400(self):
        doc = wearing_doc()
        doc["panels"] = [p for p in doc["panels"] if p["role"] == "garment"]
        status, body = self.post(doc)
        self.assertEqual(status, 400)
        self.assertIn("body panel", body["error"])

    def test_body_only_document_is_400(self):
        doc = wearing_doc()
        doc["panels"] = [p for p in doc["panels"] if p["role"] == "body"]
        doc["boundaries"] = []
        doc["seams"] = []
        status, body = self.post(doc)
        self.assertEqual(status, 400)
        self.assertIn("garment panel", body["error"])

    def test_no_seams_still_checks_interference(self):
        doc = wearing_doc()
        doc["seams"] = []
        status, report = self.post(doc)
        self.assertEqual(status, 200)
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["pairs"]), 2)
        self.assertEqual(report["seams"], [])

    def test_invalid_document_is_400(self):
        status, body = self.post({"schema": "nope"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)


if __name__ == "__main__":
    unittest.main()
