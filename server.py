"""Local HTTP bridge for the standalone 3DDesigner outline-to-mesh tool."""
import json
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from mesh_core import GeometryError, export_glb, export_obj
from visual_hull import build_visual_hull
from shape_format import ShapeError, verify_wearing
from figure_loft import FigureError, build_figure
from figure_human import HumanFigureError, build_human_figure
from figure_base import BaseBodyError, build_base_body
ROOT = Path(__file__).resolve().parent
MAX_BODY = 512 * 1024
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)
    def _content_length(self):
        """Content-Length as an int, or None when the header is not a number.

        int() on a bogus header used to raise outside every handler's error
        handling and drop the connection without any response.
        """
        try:
            return int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
    def _send_error_json(self, message):
        payload = json.dumps({"error": message}).encode()
        self.send_response(400)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
    def do_POST(self):
        route = urlsplit(self.path)
        length = self._content_length()
        if length is None:
            self._send_error_json("Content-Length must be an integer")
            return
        if route.path == "/api/visual-hull":
            self.handle_visual_hull(length)
            return
        if route.path == "/api/wearing-report":
            self.handle_wearing_report(length)
            return
        if route.path == "/api/figure":
            self.handle_figure(length, route.query)
            return
        if route.path == "/api/human-figure":
            self.handle_human_figure(length)
            return
        if route.path == "/api/base-body":
            self.handle_base_body(length)
            return
        if route.path != "/api/mesh":
            self.send_error(404)
            return
        if length <= 0 or length > MAX_BODY:
            self.send_error(413, "Invalid mesh request size")
            return
        try:
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            points, depth = data.get("points"), data.get("depth")
            if not isinstance(points, list):
                raise ValueError("points must be an array")
            if not isinstance(depth, (int, float)) or isinstance(depth, bool):
                raise ValueError("depth must be a positive number")
            fmt = parse_qs(route.query).get("format", ["glb"])[0].lower()
            if fmt == "glb":
                payload, mime, filename = export_glb(points, float(depth)), "model/gltf-binary", "outline-mesh.glb"
            elif fmt == "obj":
                payload, mime, filename = export_obj(points, float(depth)).encode(), "model/obj", "outline-mesh.obj"
            else:
                raise ValueError("format must be glb or obj")
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(payload)
        except (GeometryError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def handle_wearing_report(self, length):
        if length <= 0 or length > MAX_BODY:
            self.send_error(413, "Invalid wearing report request size")
            return
        try:
            data = json.loads(self.rfile.read(length))
            report = verify_wearing(data)
            payload = json.dumps(report).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (ShapeError, GeometryError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def handle_figure(self, length, query):
        if length <= 0 or length > MAX_BODY:
            self.send_error(413, "Invalid figure request size")
            return
        try:
            data = json.loads(self.rfile.read(length))
            if isinstance(data, list):
                data = {"mask": data}
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object or an array of mask rows")
            result = build_figure(
                data.get("mask"),
                depth_ratio=data.get("depth_ratio", 0.8),
                segments=data.get("segments", 24),
                row_step=data.get("row_step", 1),
                smooth=data.get("smooth", 1),
            )
            fmt = parse_qs(query).get("format", ["glb"])[0].lower()
            if fmt == "glb":
                payload, mime, filename = result["glb"], "model/gltf-binary", "figure.glb"
            elif fmt == "obj":
                payload, mime, filename = result["obj"].encode(), "model/obj", "figure.obj"
            else:
                raise ValueError("format must be glb or obj")
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Silhouette-Scores", json.dumps({"front": result["iou"]}, separators=(",", ":")))
            self.end_headers()
            self.wfile.write(payload)
        except (FigureError, GeometryError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def handle_human_figure(self, length):
        if length < 0 or length > MAX_BODY:
            self.send_error(413, "Invalid human figure request size")
            return
        try:
            data = json.loads(self.rfile.read(length)) if length > 0 else {}
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            result = build_human_figure(data)
            payload = result["glb"]
            self.send_response(200)
            self.send_header("Content-Type", "model/gltf-binary")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", 'attachment; filename="human-figure.glb"')
            self.send_header("X-Figure-Info", json.dumps(result["info"], separators=(",", ":")))
            self.end_headers()
            self.wfile.write(payload)
        except (HumanFigureError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def handle_base_body(self, length):
        if length < 0 or length > MAX_BODY:
            self.send_error(413, "Invalid base body request size")
            return
        try:
            data = json.loads(self.rfile.read(length)) if length > 0 else {}
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            result = build_base_body(data)
            payload = result["glb"]
            self.send_response(200)
            self.send_header("Content-Type", "model/gltf-binary")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", 'attachment; filename="base-body.glb"')
            self.send_header("X-Figure-Info", json.dumps(result["info"], separators=(",", ":")))
            self.end_headers()
            self.wfile.write(payload)
        except (BaseBodyError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def handle_visual_hull(self, length):
        if length <= 0 or length > MAX_BODY:
            self.send_error(413, "Invalid visual hull request size")
            return
        try:
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            result = build_visual_hull(data.get("views"), data.get("resolution", 32))
            payload = result["glb"]
            self.send_response(200)
            self.send_header("Content-Type", "model/gltf-binary")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", 'attachment; filename="four-view-visual-hull.glb"')
            self.send_header("X-Silhouette-Scores", json.dumps(result["scores"], separators=(",", ":")))
            self.end_headers()
            self.wfile.write(payload)
        except (GeometryError, ValueError, TypeError, KeyError, json.JSONDecodeError) as e:
            payload = json.dumps({"error": str(e)}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

if __name__ == "__main__":
    print("3DDesigner: http://127.0.0.1:8766/")
    ThreadingHTTPServer(("127.0.0.1", 8766), Handler).serve_forever()
