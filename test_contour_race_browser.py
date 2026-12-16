# Run with exact repository server.py running on :8766, Playwright Chromium installed.
# CONTOUR_CANDIDATE=1 expects guarded behavior; otherwise exact main.
import io, json, os, struct
from playwright.sync_api import sync_playwright
fixed = os.getenv("CONTOUR_CANDIDATE") == "1"
def shape(name,width):
    return dict(name=name,mimeType="application/json",buffer=json.dumps({"points":[[0,0],[width,0],[width,8],[0,8]],"unit":"mm"}).encode())
def width(binary):
    magic,version,total,n,kind=struct.unpack_from("<4s4I",binary)
    assert magic==b"glTF" and version==2 and total==len(binary)
    d=json.loads(binary[20:20+n])
    idx=d["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
    a=d["accessors"][idx]; v=d["bufferViews"][a["bufferView"]]
    off=28+n+v.get("byteOffset",0)+a.get("byteOffset",0)
    xs=[struct.unpack_from("<f",binary,off+i*v.get("byteStride",12))[0] for i in range(a["count"])]
    return max(xs)-min(xs)
with sync_playwright() as p:
    browser=p.chromium.launch()
    page=browser.new_page(accept_downloads=True)
    dl=[]
    page.on("download",lambda item:dl.append(item))
    page.goto("http://127.0.0.1:8766/")
    page.evaluate("""() => {const orig=File.prototype.text; File.prototype.text=function(){
      if(this.name!=='slow-a.json')return orig.call(this);
      return new Promise(res=>window.finishA=async()=>{res(await orig.call(this));await new Promise(r=>setTimeout(r,0))})
    }}""")
    page.locator("#file").set_input_files(shape("slow-a.json",11))
    page.locator("#file").set_input_files(shape("b.json",23))
    page.wait_for_function("!document.querySelector('#glb').disabled")
    page.evaluate("window.finishA()")
    with page.expect_download() as ev:
        page.locator("#glb").click()
    returned=width(ev.value.path().read_bytes())
    assert abs(returned-(23 if fixed else 11))<0.0001 or abs(returned-(.023 if fixed else .011))<0.000001, returned
    # Hold completion only after the real server returned a valid B GLB.
    def hold(route):
        response=route.fetch()
        assert response.status==200
        assert width(response.body())>0
        page.locator("#file").set_input_files(shape("c.json",37))
        page.wait_for_function("document.querySelector('#status').textContent.includes('読み込みました')")
        route.fulfill(response=response)
    page.locator("#file").set_input_files(shape("second-b.json",23))
    page.wait_for_function("document.querySelector('#status').textContent.includes('読み込みました')")
    page.route("**/api/mesh?format=glb",hold,times=1)
    if not fixed:
        with page.expect_download() as ev:
            page.locator("#glb").click()
        stale=width(ev.value.path().read_bytes())
        assert abs(stale-23)<0.0001 or abs(stale-.023)<0.000001,stale
        assert "書き出しました" in page.locator("#status").inner_text()
    else:
        with page.expect_response("**/api/mesh?format=glb"):
            page.locator("#glb").click()
        page.wait_for_function("!document.querySelector('#glb').disabled")
        assert "読み込みました" in page.locator("#status").inner_text() and len(dl)==1

        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert len(dl)==1
        with page.expect_download() as result:
            page.locator("#glb").click()
        latest=width(result.value.path().read_bytes())
        assert abs(latest-37)<.0001 or abs(latest-.037)<.000001,latest
    print("Chromium contour fixture passed:", "candidate suppresses stale output and preserves C" if fixed else "baseline serves and downloads stale A and B")
