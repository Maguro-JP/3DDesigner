"""Optional real Chromium test for the outline import and downloaded GLB."""
import json
import math
import struct
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from server import Handler


def depth_of(data):
    assert data[:4] == b"glTF"
    size, kind = struct.unpack_from("<II", data, 12)
    assert kind == 0x4E4F534A
    doc = json.loads(data[20:20+size])
    acc = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    view = doc["bufferViews"][acc["bufferView"]]
    assert acc["componentType"] == 5126 and acc["type"] == "VEC3"
    assert struct.unpack_from("<I", data, 24+size)[0] == 0x004E4942
    offset = 28+size+view.get("byteOffset", 0)+acc.get("byteOffset", 0)
    zs = [struct.unpack_from("<f", data, offset+i*view.get("byteStride", 12)+8)[0]
          for i in range(acc["count"])]
    return max(zs)-min(zs)


def main():
    shape = dict(schema="fashiondesigner.shape.v2", unit="mm",
                 points=[[0, 0], [250, 0], [195, 75], [130, 145], [0, 87.5]])
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(accept_downloads=True)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                depth = page.locator("#depth")
                def check(payload, target):

                    page.locator("#file").set_input_files({
                        "name": "shape.json", "mimeType": "application/json",
                        "buffer": json.dumps(payload).encode(),
                    })
                    expect(page.locator("#status")).to_contain_text("読み込みました")
                    expect(depth).to_have_value(str(target))
                    with page.expect_download() as info:
                        page.locator("#glb").click()
                    assert math.isclose(depth_of(Path(info.value.path()).read_bytes()), target, abs_tol=1e-5)
                    checks.append(target)
                checks = []
                check(shape, 20)
                check(dict(shape, depth=12.5), 12.5)
                check(shape, 20)
                depth.fill("7")
                check(dict(shape, depth=12.5), 12.5)
                check(shape, 7)
                print("Browser GLB depths:", checks)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
