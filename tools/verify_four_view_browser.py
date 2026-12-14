"""Drive the real four-view page through the local HTTP server and re-read GLB."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
from threading import Thread
from http.server import ThreadingHTTPServer
import unittest

from server import Handler
from test_visual_hull_native_pixels import VIEWS, exact_masks, rasterize, read_glb
from PIL import Image
from playwright.sync_api import sync_playwright

def png(points, size=(128, 256), bad=None):
    mask = Image.new("RGBA", size, (255, 255, 255, 255))
    for point in points:
        mask.putpixel(point, (0, 0, 0, 255))
    if bad:
        mask.putpixel((0, 0), bad)
    buffer = BytesIO()
    mask.save(buffer, format="PNG")
    return dict(name="test-mask.png", mimeType="image/png", buffer=buffer.getvalue())

class FourViewBrowserTest(unittest.TestCase):
    def test_real_page_native_glb_and_default_grid(self):
        with (ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
              sync_playwright() as pw, tempfile.TemporaryDirectory() as folder):
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = None
            try:
                browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
                page = browser.new_page(accept_downloads=True)
                page.goto(f"http://127.0.0.1:{server.server_port}/four-view.html")
                select = page.locator("#precision")
                button = page.locator("#build")
                requests = []
                page.on("request", lambda r: requests.append(r.post_data_json)
                        if r.url.endswith("/api/visual-hull") else None)
                self.assertEqual(select.input_value(), "grid")
                a = exact_masks()
                for name, points in a.items():
                    page.locator("#" + name).set_input_files(png(points))
                page.wait_for_function("!document.querySelector('#build').disabled")
                with page.expect_download():
                    button.click()
                self.assertEqual(requests[-1]["resolution"], 32)
                self.assertEqual((len(requests[-1]["views"]["front"]), len(requests[-1]["views"]["front"][0])), (64, 32))
                select.select_option("native")
                self.assertTrue(page.locator("#threshold").is_disabled())
                page.wait_for_function("!document.querySelector('#build').disabled")
                for conflict in (False, True):
                    a = exact_masks(conflict=conflict)
                    if conflict:
                        page.locator("#back").set_input_files(png(a["back"]))
                        page.wait_for_function("!document.querySelector('#build').disabled")
                    with page.expect_download() as d:
                        button.click()
                    path = Path(folder) / "download.glb"
                    d.value.save_as(path)
                    request = requests[-1]
                    self.assertEqual(request["precision"], "native")
                    self.assertNotIn("resolution", request)
                    self.assertEqual((len(request["views"]["front"]), len(request["views"]["front"][0])), (256, 128))
                    self.assertEqual(request["views"]["front"][99][96], "1")
                    vertices, indices = read_glb(path)
                    missing = {}
                    for view in VIEWS:
                        rendered = rasterize(vertices, indices, view)
                        self.assertEqual(rendered - a[view], set(), view)
                        missing[view] = len(a[view] - rendered)
                    self.assertEqual(missing, dict(front=int(conflict), back=0, left=0, right=0))
                    status = page.locator("#status").text_content()
                    self.assertIn("128×256", status)
                    self.assertIn("100%未達" if conflict else "4面とも100%", status)
                for raw in (png(a["front"], size=(129,256)),
                            png(a["front"], bad=(127,127,127,255)),
                            png(a["front"], bad=(0,0,0,0))):
                    count = len(requests)
                    page.locator("#front").set_input_files(raw)
                    page.wait_for_function("document.querySelector('#status').textContent.includes('画像を読めません')")
                    self.assertTrue(button.is_disabled())
                    self.assertEqual(len(requests), count)
                    page.locator("#front").set_input_files(png(a["front"]))
                    page.wait_for_function("!document.querySelector('#build').disabled")
                select.select_option("grid")
                page.wait_for_function("!document.querySelector('#build').disabled")
                self.assertFalse(page.locator("#threshold").is_disabled())
                print("Chromium", browser.version, "grid 32×64, native 128×256, missing=0/1, rejects=3")
            finally:
                if browser is not None:
                    browser.close()
                server.shutdown()
                thread.join()

if __name__ == "__main__":
    unittest.main()
