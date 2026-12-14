"""Run with Playwright, Pillow, and CHROME pointing to Chromium."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from playwright.sync_api import sync_playwright
import os
from PIL import Image,ImageDraw
def inp(x):
 im=Image.new("RGB",(64,128),"white"); ImageDraw.Draw(im).rectangle((x,25,x+12,92),fill="black"); im.save(f"{x}.png")
pages = [Path(x).resolve() for x in sys.argv[1:]] or [Path(__file__).resolve().with_name("figure.html")]
fixtures = TemporaryDirectory()
os.chdir(fixtures.name)
inp(8);inp(40);Path("bad.png").write_bytes(b"x")
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ["CHROME"],args=["--no-sandbox"])
 for pagefile in pages:
  pg=b.new_page(); pg.goto(pagefile.as_uri())
  pg.evaluate("""()=>{window.requests=[]; window.replies=[];
    window.fetch=(url,opts)=>{requests.push(JSON.parse(opts.body));return new Promise(r=>replies.push(()=>r(new Response('o figure'))))};
    const Real=window.Image;window.pendingImages=[];
    window.Image=function(){const img=new Real();const src=Object.getOwnPropertyDescriptor(HTMLImageElement.prototype,'src');Object.defineProperty(img,'src',{set(v){pendingImages.push(()=>src.set.call(img,v))}});return img}
  }""")
  def file(name): pg.locator("#image").set_input_files(name)
  def load(i): pg.evaluate("(i)=>pendingImages[i]()",i);pg.wait_for_timeout(180)
  def enabled(): return pg.locator("#obj").is_enabled()
  def change(): pg.locator("#threshold").evaluate("(e)=>{e.value=30;e.dispatchEvent(new Event('input'))}")
  def validB():
   req=pg.evaluate("requests.at(-1)")
   if not req:return False
   row=req["mask"][90]
   return row.index("1")>64
  file("8.png");load(0)
  file("40.png"); pending_off=not enabled()
  file("8.png");file("40.png");load(3);load(2)
  pg.locator("#obj").click();right=validB()
  # A new input supersedes a generation already waiting for the server.
  downloads=[];pg.on("download",lambda d: downloads.append(d.suggested_filename))
  file("bad.png");load(4);blocked_bad=not enabled();pg.evaluate("replies[0]()");pg.wait_for_timeout(220)
  old_export=not downloads
  # Clear a selection, then recalculate a different image threshold without restoring an old selection.
  file([]); cleared=not enabled()
  file("8.png");change();load(6);load(5);usable=enabled()
  checks=[pending_off,right,blocked_bad,old_export,cleared,usable]
  print(pagefile,checks,flush=True)
  if pagefile == pages[-1]: assert all(checks), checks
