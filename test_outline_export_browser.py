"""Exercise the outline page's actual OBJ and GLB download buttons."""
import json
import os
from pathlib import Path
import struct
import threading
import unittest

import server
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "Playwright not installed")
class OutlineExportBrowser(unittest.TestCase):
    def test_download(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(httpd.shutdown)

        points = [[0,0],[250,0],[250,150],[0,150]]
        spec = json.dumps({"format":"fashiondesigner.shape.v2","unit":"mm","points":points}).encode()
        url = f"http://127.0.0.1:{httpd.server_port}"
        mime = {"glb":"model/gltf-binary", "obj":"model/obj"}

        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROME_EXECUTABLE"))
            for fmt in mime:
                for case in ("live","valid-mock","html","wrong-body","truncated","http-error","body-read-error"):
                    with self.subTest(fmt=fmt,case=case):
                        page = browser.new_page(accept_downloads=True)
                        try:
                            if case == "body-read-error":
                                page.add_init_script("""
                                    const original=window.fetch;
                                    window.fetch=async function(...args){
                                      const r=await original.apply(this,args);
                                      if(String(args[0]).startsWith('/api/mesh'))r.blob=async()=>{throw new Error('body unavailable')};
                                      return r;
                                    };
                                """)
                            page.goto(url)
                            page.locator("#file").set_input_files({
                                "name":"outline.json","mimeType":"application/json","buffer":spec,
                            })
                            button=page.locator("#"+fmt)
                            page.wait_for_function("(s) => !document.querySelector(s).disabled", arg="#" + fmt)
                            expected=page.request.post(url+f"/api/mesh?format={fmt}",data={
                                "points":points,"depth":20,"unit":"mm"
                            }).body()
                            if case=="valid-mock":
                                page.route("**/api/mesh?format="+fmt,lambda r:r.fulfill(
                                    status=200,content_type=mime[fmt],body=expected))
                            if case=="html":
                                page.route("**/api/mesh?format="+fmt,lambda r:r.fulfill(
                                    status=200,content_type="text/html",body="<html>Maintenance</html>"))
                            if case=="wrong-body":
                                bad=b"RANDOM" if fmt=="glb" else b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 99"
                                page.route("**/api/mesh?format="+fmt,lambda r:r.fulfill(
                                    status=200,content_type=mime[fmt],body=bad))
                            if case=="truncated":
                                page.route("**/api/mesh?format="+fmt,lambda r:r.fulfill(
                                    status=200,content_type=mime[fmt],body=expected[:-4]))
                            if case=="http-error":
                                page.route("**/api/mesh?format="+fmt,lambda r:r.fulfill(
                                    status=400,content_type="application/json",body='{"error":"bad fixture"}'))
                            events=[]
                            page.on("download",lambda d: events.append(d.suggested_filename))
                            if case in ("live","valid-mock"):
                                with page.expect_download(timeout=4000) as result:
                                    button.click()
                                d=result.value
                                self.assertEqual(d.suggested_filename,"outline-mesh."+fmt)
                                saved=Path(d.path()).read_bytes()
                                self.assertEqual(saved,expected)
                                if fmt=="glb":
                                    self.assertEqual(struct.unpack("<4sII",saved[:12]),(b"glTF",2,len(saved)))
                                else:
                                    self.assertIn(b"\nf ",saved)
                                status="を書き出しました"
                            else:
                                button.click()
                                status="bad fixture" if case=="http-error" else (
                                    "body unavailable" if case=="body-read-error" else "保存しませんでした")
                            page.wait_for_function("() => document.querySelector('#status').textContent !== 'メッシュを生成しています…'",
                                                   timeout=4000)
                            self.assertIn(status,page.locator("#status").inner_text())
                            self.assertTrue(button.is_enabled())
                            if case not in ("live","valid-mock"):
                                self.assertEqual(events,[])
                        finally:
                            page.close()
            browser.close()
