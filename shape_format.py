"""Common shape format for 3DDesigner: panels, boundaries and seams.

One JSON document (schema ``designer3d.shape.v1``) describes body panels and
garment panels in a single shared coordinate system so that a garment can be
placed on a body and the fit can be *measured* instead of eyeballed.

Coordinates and units
---------------------
- ``unit`` is always ``"mm"``.
- Panel outlines are 2D points in the same convention as :mod:`mesh_core`:
  x to the right, y *down* in the outline plane. ``mesh_core`` flips y when
  extruding, so the resulting 3D space is x right, y up, z towards the
  viewer, exactly like ``mesh_core.extruded_mesh``.
- A panel is its outline extruded by ``depth`` (mm), then translated by
  ``placement``: ``offset`` [x, y] in the outline plane and ``z`` along the
  extrusion axis. The panel therefore occupies z in [z, z + depth].

Panels, boundaries, seams
-------------------------
- ``panels``: ``{"id", "role": "body"|"garment", "outline", "depth",
  "placement": {"offset": [x, y], "z": z}}`` (placement optional, default 0).
- ``boundaries``: ``{"id", "panel", "from", "to"}`` — the chain of outline
  vertices from index ``from`` to index ``to`` following the outline order
  (wrapping past the last vertex back to 0 is allowed). A boundary is a named
  edge chain of one panel, e.g. a side edge or a shoulder line.
- ``seams``: ``{"id", "a", "b"}`` — boundary ``a`` is sewn to boundary ``b``.
  The two boundary lengths must agree within tolerance (see
  :func:`validate_shape`); sewing a 300 mm edge to a 100 mm edge is a data
  error, not a fit problem.

What the verification does and does not prove
---------------------------------------------
:func:`verify_wearing` builds each panel's closed mesh with
``mesh_core.extruded_mesh`` and then *samples*: garment mesh vertices and
face centroids are tested against the body meshes. It reports, per
garment/body panel pair, how many samples fall inside the body and the
minimum clearance (negative when a sample is inside: minus the distance to
the body surface, an estimate of penetration depth). Seam gaps are the
largest sampled distance between the two sewn boundary polylines.
This is a sampling check on extruded flat panels — it is not cloth
simulation, it does not model drape, stretch or thickness of real fabric,
and a panel edge that crosses the body between two samples can be missed.
"""
from __future__ import annotations

import math
from typing import Sequence

import mesh_core

SCHEMA = "designer3d.shape.v1"

# Sewn boundaries may differ by at most this much before the document is
# rejected as inconsistent data.
SEAM_LENGTH_TOLERANCE_MM = 2.0
SEAM_LENGTH_TOLERANCE_RATIO = 0.05

Vec3 = tuple[float, float, float]


class ShapeError(ValueError):
    """Raised when a common-format document is invalid or inconsistent."""


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def _num(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ShapeError(f"{what} must be a number")
    out = float(value)
    if not math.isfinite(out):
        raise ShapeError(f"{what} must be finite")
    return out


def _panel_map(doc) -> dict[str, dict]:
    if not isinstance(doc, dict):
        raise ShapeError("shape document must be an object")
    if doc.get("schema") != SCHEMA:
        raise ShapeError(f"schema must be {SCHEMA!r}")
    if doc.get("unit") != "mm":
        raise ShapeError('unit must be "mm" (the shared coordinate system)')
    panels = doc.get("panels")
    if not isinstance(panels, list) or not panels:
        raise ShapeError("panels must be a non-empty array")
    result: dict[str, dict] = {}
    for panel in panels:
        if not isinstance(panel, dict):
            raise ShapeError("each panel must be an object")
        pid = panel.get("id")
        if not isinstance(pid, str) or not pid:
            raise ShapeError("each panel needs a non-empty string id")
        if pid in result:
            raise ShapeError(f"duplicate panel id: {pid}")
        if panel.get("role") not in ("body", "garment"):
            raise ShapeError(f"panel {pid}: role must be 'body' or 'garment'")
        try:
            mesh_core.triangulate(panel.get("outline") or [])
        except (mesh_core.GeometryError, TypeError, ValueError) as exc:
            # ValueError: float() inside mesh_core rejects a non-numeric
            # coordinate with a bare ValueError; the documented contract
            # for an invalid document is ShapeError.
            raise ShapeError(f"panel {pid}: invalid outline: {exc}") from exc
        depth = _num(panel.get("depth"), f"panel {pid} depth")
        if depth <= 0:
            raise ShapeError(f"panel {pid}: depth must be positive")
        placement = panel.get("placement") or {}
        if not isinstance(placement, dict):
            raise ShapeError(f"panel {pid}: placement must be an object")
        offset = placement.get("offset", [0, 0])
        if not isinstance(offset, (list, tuple)) or len(offset) != 2:
            raise ShapeError(f"panel {pid}: placement.offset must be [x, y]")
        _num(offset[0], f"panel {pid} offset x")
        _num(offset[1], f"panel {pid} offset y")
        _num(placement.get("z", 0), f"panel {pid} placement z")
        result[pid] = panel
    return result


def boundary_vertex_indices(panel: dict, boundary: dict) -> list[int]:
    """Outline vertex indices of a boundary, from..to in outline order."""
    count = len(panel["outline"])
    start, end = boundary.get("from"), boundary.get("to")
    for name, idx in (("from", start), ("to", end)):
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < count:
            raise ShapeError(
                f"boundary {boundary.get('id')}: {name} must be a vertex index 0..{count - 1}"
            )
    if start == end:
        raise ShapeError(f"boundary {boundary.get('id')}: from and to must differ")
    indices = [start]
    while indices[-1] != end:
        indices.append((indices[-1] + 1) % count)
    return indices


def _placed_outline(panel: dict) -> list[tuple[float, float]]:
    placement = panel.get("placement") or {}
    ox, oy = (placement.get("offset") or [0, 0])
    return [(float(x) + float(ox), float(y) + float(oy)) for x, y in panel["outline"]]


def boundary_polyline(panel: dict, boundary: dict) -> list[Vec3]:
    """The boundary as 3D points on the panel's front face (z = placement z).

    Uses the mesh_core convention: outline y is flipped, so a placed outline
    point (x, y) becomes (x, -y, z).
    """
    placement = panel.get("placement") or {}
    z = float(placement.get("z", 0))
    outline = _placed_outline(panel)
    return [
        (outline[i][0], -outline[i][1], z)
        for i in boundary_vertex_indices(panel, boundary)
    ]


def _polyline_length(points: Sequence[Vec3]) -> float:
    return sum(
        math.dist(points[i], points[i + 1]) for i in range(len(points) - 1)
    )


def boundary_length(panel: dict, boundary: dict) -> float:
    return _polyline_length(boundary_polyline(panel, boundary))


def validate_shape(doc) -> dict:
    """Validate a common-format document. Returns a summary dict.

    Raises ShapeError for structural problems, unknown references, and seam
    pairs whose boundary lengths disagree beyond tolerance.
    """
    panels = _panel_map(doc)
    boundaries = doc.get("boundaries") or []
    if not isinstance(boundaries, list):
        raise ShapeError("boundaries must be an array")
    bmap: dict[str, dict] = {}
    for boundary in boundaries:
        if not isinstance(boundary, dict):
            raise ShapeError("each boundary must be an object")
        bid = boundary.get("id")
        if not isinstance(bid, str) or not bid:
            raise ShapeError("each boundary needs a non-empty string id")
        if bid in bmap:
            raise ShapeError(f"duplicate boundary id: {bid}")
        panel = panels.get(boundary.get("panel"))
        if panel is None:
            raise ShapeError(f"boundary {bid}: unknown panel {boundary.get('panel')!r}")
        boundary_vertex_indices(panel, boundary)  # range checks
        bmap[bid] = boundary
    seams = doc.get("seams") or []
    if not isinstance(seams, list):
        raise ShapeError("seams must be an array")
    seen_seams: set[str] = set()
    for seam in seams:
        if not isinstance(seam, dict):
            raise ShapeError("each seam must be an object")
        sid = seam.get("id")
        if not isinstance(sid, str) or not sid:
            raise ShapeError("each seam needs a non-empty string id")
        if sid in seen_seams:
            raise ShapeError(f"duplicate seam id: {sid}")
        seen_seams.add(sid)
        for key in ("a", "b"):
            if seam.get(key) not in bmap:
                raise ShapeError(f"seam {sid}: unknown boundary {seam.get(key)!r}")
        if seam["a"] == seam["b"]:
            raise ShapeError(f"seam {sid}: a boundary cannot be sewn to itself")
        la = boundary_length(panels[bmap[seam["a"]]["panel"]], bmap[seam["a"]])
        lb = boundary_length(panels[bmap[seam["b"]]["panel"]], bmap[seam["b"]])
        allowed = max(SEAM_LENGTH_TOLERANCE_MM, SEAM_LENGTH_TOLERANCE_RATIO * max(la, lb))
        if abs(la - lb) > allowed:
            raise ShapeError(
                f"seam {sid}: boundary lengths differ by {abs(la - lb):.1f} mm "
                f"({la:.1f} vs {lb:.1f}), beyond the {allowed:.1f} mm tolerance"
            )
    return {
        "panels": len(panels),
        "body_panels": sum(1 for p in panels.values() if p["role"] == "body"),
        "garment_panels": sum(1 for p in panels.values() if p["role"] == "garment"),
        "boundaries": len(bmap),
        "seams": len(seams),
    }


# --------------------------------------------------------------------------
# converters
# --------------------------------------------------------------------------

_MISSING_DEPTH = object()


def from_fashion_shape(data, *, panel_id: str = "garment", depth=_MISSING_DEPTH,
                       placement: dict | None = None) -> dict:
    """Convert a FashionDesigner ``fashiondesigner.shape.v2`` document.

    The shape is a single outline in mm. If present, depth in mm is used
    unless the caller supplied an override. Legacy documents default to 10 mm.
    It becomes one garment panel whose single boundary ``<panel_id>.outline`` runs from the first
    vertex to the last in outline order. The closing edge (last vertex back
    to the first) is not part of the boundary, because a boundary whose
    ``from`` equals its ``to`` is rejected by design.
    """
    if not isinstance(data, dict) or data.get("schema") != "fashiondesigner.shape.v2":
        raise ShapeError("expected a fashiondesigner.shape.v2 document")
    if data.get("unit") != "mm":
        raise ShapeError('fashion shape unit must be "mm"')
    points = data.get("points")
    if not isinstance(points, list) or len(points) < 3:
        raise ShapeError("fashion shape needs at least 3 points")
    outline = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ShapeError("fashion shape points must be [x, y] pairs")
        outline.append([_num(point[0], "fashion shape point x"),
                        _num(point[1], "fashion shape point y")])
    file_depth = _num(data.get("depth", 10.0), "fashion shape file depth")
    if file_depth <= 0:
        raise ShapeError("fashion shape file depth must be positive")
    depth_value = file_depth if depth is _MISSING_DEPTH else _num(depth, "fashion shape depth")
    if depth_value <= 0:
        raise ShapeError("fashion shape depth must be positive")
    panel = {
        "id": panel_id,
        "role": "garment",
        "outline": outline,
        "depth": depth_value,
    }
    if placement:
        panel["placement"] = placement
    doc = {
        "schema": SCHEMA,
        "unit": "mm",
        "panels": [panel],
        "boundaries": [
            {"id": f"{panel_id}.outline", "panel": panel_id,
             "from": 0, "to": len(points) - 1}
        ],
        "seams": [],
    }
    validate_shape(doc)
    return doc


def _regular_polygon(cx: float, cy: float, radius: float, count: int) -> list[list[float]]:
    return [
        [cx + radius * math.cos(2 * math.pi * i / count),
         cy + radius * math.sin(2 * math.pi * i / count)]
        for i in range(count)
    ]


def _rounded_rect(cx: float, cy: float, w: float, h: float, r: float) -> list[list[float]]:
    """Rectangle outline (y down) with rounded corners, as line/arc samples."""
    pts: list[list[float]] = []
    corners = [
        (cx + w / 2 - r, cy - h / 2 + r, -math.pi / 2),
        (cx + w / 2 - r, cy + h / 2 - r, 0.0),
        (cx - w / 2 + r, cy + h / 2 - r, math.pi / 2),
        (cx - w / 2 + r, cy - h / 2 + r, math.pi),
    ]
    for ccx, ccy, start in corners:
        for k in range(5):
            a = start + (k / 4) * (math.pi / 2)
            pts.append([ccx + r * math.cos(a), ccy + r * math.sin(a)])
    return pts


def parametric_body(measurements: dict | None = None) -> dict:
    """A simple parametric body form in the common format.

    Honest scope: this is NOT a human model. It is a set of extruded
    primitive panels (torso, head, two legs) sized from a few measurements,
    standing in the shared coordinates so garment panels can be checked
    against *something* measurable. Measurements (mm): height (default
    1700), chest_width (380), chest_depth (220), head_radius (110),
    leg_width (150), leg_depth (180). The torso outline is centred at
    x = 0; y in the outline plane runs downward from the neck.
    """
    m = {
        "height": 1700.0, "chest_width": 380.0, "chest_depth": 220.0,
        "head_radius": 110.0, "leg_width": 150.0, "leg_depth": 180.0,
    }
    for key, value in (measurements or {}).items():
        if key not in m:
            raise ShapeError(f"unknown body measurement: {key}")
        m[key] = _num(value, f"measurement {key}")
        if m[key] <= 0:
            raise ShapeError(f"measurement {key} must be positive")
    torso_h = m["height"] * 0.34
    leg_h = m["height"] * 0.48
    gap = m["chest_width"] * 0.08
    leg_cx = (m["leg_width"] + gap) / 2
    panels = [
        {"id": "torso", "role": "body",
         "outline": _rounded_rect(0, torso_h / 2, m["chest_width"], torso_h,
                                  min(60.0, m["chest_width"] / 4, torso_h / 2)),
         "depth": m["chest_depth"],
         "placement": {"offset": [0, 0], "z": -m["chest_depth"] / 2}},
        {"id": "head", "role": "body",
         "outline": _regular_polygon(0, -m["head_radius"] - 10, m["head_radius"], 16),
         "depth": m["head_radius"] * 1.6,
         "placement": {"offset": [0, 0], "z": -m["head_radius"] * 0.8}},
        {"id": "leg_left", "role": "body",
         "outline": _rounded_rect(-leg_cx, torso_h + leg_h / 2,
                                  m["leg_width"], leg_h,
                                  min(m["leg_width"] / 3, leg_h / 2)),
         "depth": m["leg_depth"],
         "placement": {"offset": [0, 0], "z": -m["leg_depth"] / 2}},
        {"id": "leg_right", "role": "body",
         "outline": _rounded_rect(leg_cx, torso_h + leg_h / 2,
                                  m["leg_width"], leg_h,
                                  min(m["leg_width"] / 3, leg_h / 2)),
         "depth": m["leg_depth"],
         "placement": {"offset": [0, 0], "z": -m["leg_depth"] / 2}},
    ]
    doc = {"schema": SCHEMA, "unit": "mm", "panels": panels,
           "boundaries": [], "seams": []}
    validate_shape(doc)
    return doc


def merge_documents(*docs: dict) -> dict:
    """Merge panel/boundary/seam lists of several documents into one.

    Ids must stay unique across the merged documents.
    """
    merged: dict = {"schema": SCHEMA, "unit": "mm",
                    "panels": [], "boundaries": [], "seams": []}
    for doc in docs:
        validate_shape(doc)
        merged["panels"].extend(doc.get("panels") or [])
        merged["boundaries"].extend(doc.get("boundaries") or [])
        merged["seams"].extend(doc.get("seams") or [])
    validate_shape(merged)
    return merged


# --------------------------------------------------------------------------
# geometry: meshes, point containment, distances
# --------------------------------------------------------------------------

def panel_mesh(panel: dict) -> tuple[list[Vec3], list[tuple[int, int, int]]]:
    """Closed triangle mesh of one panel, in shared 3D coordinates."""
    placement = panel.get("placement") or {}
    z = float(placement.get("z", 0))
    vertices, faces = mesh_core.extruded_mesh(_placed_outline(panel), float(panel["depth"]))
    return [(x, y, zz + z) for x, y, zz in vertices], faces


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _point_triangle_distance(p: Vec3, a: Vec3, b: Vec3, c: Vec3) -> float:
    """Exact distance from a point to one triangle (Ericson's method)."""
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return math.dist(p, a)
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return math.dist(p, b)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        t = d1 / (d1 - d3)
        return math.dist(p, (a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2]))
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return math.dist(p, c)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        t = d2 / (d2 - d6)
        return math.dist(p, (a[0] + t * ac[0], a[1] + t * ac[1], a[2] + t * ac[2]))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        t = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        bc = _sub(c, b)
        return math.dist(p, (b[0] + t * bc[0], b[1] + t * bc[1], b[2] + t * bc[2]))
    denom = 1.0 / (va + vb + vc)
    v, w = vb * denom, vc * denom
    q = (a[0] + ab[0] * v + ac[0] * w,
         a[1] + ab[1] * v + ac[1] * w,
         a[2] + ab[2] * v + ac[2] * w)
    return math.dist(p, q)


def _min_distance_to_mesh(p: Vec3, vertices, faces) -> float:
    return min(
        _point_triangle_distance(p, vertices[a], vertices[b], vertices[c])
        for a, b, c in faces
    )


def _point_in_mesh(p: Vec3, vertices, faces) -> bool:
    """Parity ray cast along +x against a closed triangle mesh."""
    direction = (1.0, 0.0, 0.0)
    hits = 0
    for a, b, c in faces:
        v0, v1, v2 = vertices[a], vertices[b], vertices[c]
        e1, e2 = _sub(v1, v0), _sub(v2, v0)
        h = _cross(direction, e2)
        det = _dot(e1, h)
        if abs(det) < 1e-12:
            continue
        inv = 1.0 / det
        s = _sub(p, v0)
        u = inv * _dot(s, h)
        if u < -1e-9 or u > 1.0 + 1e-9:
            continue
        q = _cross(s, e1)
        v = inv * _dot(direction, q)
        if v < -1e-9 or u + v > 1.0 + 1e-9:
            continue
        t = inv * _dot(e2, q)
        if t > 1e-9:
            hits += 1
    return hits % 2 == 1


def _segment_distance(p: Vec3, a: Vec3, b: Vec3) -> float:
    ab = _sub(b, a)
    denom = _dot(ab, ab)
    t = 0.0 if denom == 0 else max(0.0, min(1.0, _dot(_sub(p, a), ab) / denom))
    return math.dist(p, (a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2]))


def _polyline_gap(pa: list[Vec3], pb: list[Vec3]) -> float:
    """Largest sampled distance between two polylines (vertices + midpoints)."""
    def samples(points: list[Vec3]) -> list[Vec3]:
        out = list(points)
        for i in range(len(points) - 1):
            a, b = points[i], points[i + 1]
            out.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2))
        return out

    def farthest(src: list[Vec3], dst: list[Vec3]) -> float:
        worst = 0.0
        for p in samples(src):
            d = min(_segment_distance(p, dst[i], dst[i + 1])
                    for i in range(len(dst) - 1))
            worst = max(worst, d)
        return worst

    return max(farthest(pa, pb), farthest(pb, pa))


# --------------------------------------------------------------------------
# wearing verification
# --------------------------------------------------------------------------

def verify_wearing(doc, *, seam_tolerance_mm: float = 1.0) -> dict:
    """Measure garment-on-body interference and seam closure.

    Returns a JSON-ready report::

        {"ok": bool, "summary": {...},
         "pairs": [{"garment", "body", "samples", "inside",
                    "penetrating": bool, "min_clearance_mm": float}, ...],
         "seams": [{"id", "gap_mm": float, "meets": bool}, ...]}

    ``min_clearance_mm`` is the smallest distance from a garment sample to
    the body surface; when a sample is inside the body it is reported
    negative (minus the distance to the surface, an estimate of how deep
    the deepest sample sits). Pairs whose bounding boxes are disjoint still
    get a clearance figure. ``ok`` is True only when no pair penetrates and
    every seam meets within ``seam_tolerance_mm``.
    """
    summary = validate_shape(doc)
    panels = _panel_map(doc)
    meshes = {pid: panel_mesh(p) for pid, p in panels.items()}
    body_ids = [pid for pid, p in panels.items() if p["role"] == "body"]
    garment_ids = [pid for pid, p in panels.items() if p["role"] == "garment"]

    pairs = []
    for gid in garment_ids:
        gverts, gfaces = meshes[gid]
        samples: list[Vec3] = list(gverts)
        for a, b, c in gfaces:
            va, vb, vc = gverts[a], gverts[b], gverts[c]
            samples.append(((va[0] + vb[0] + vc[0]) / 3,
                            (va[1] + vb[1] + vc[1]) / 3,
                            (va[2] + vb[2] + vc[2]) / 3))
        for bid in body_ids:
            bverts, bfaces = meshes[bid]
            inside = 0
            min_clearance = math.inf
            for p in samples:
                d = _min_distance_to_mesh(p, bverts, bfaces)
                if d <= 1e-9:
                    min_clearance = min(min_clearance, 0.0)
                    continue
                if _point_in_mesh(p, bverts, bfaces):
                    inside += 1
                    min_clearance = min(min_clearance, -d)
                else:
                    min_clearance = min(min_clearance, d)
            pairs.append({
                "garment": gid,
                "body": bid,
                "samples": len(samples),
                "inside": inside,
                "penetrating": inside > 0,
                "min_clearance_mm": round(min_clearance, 3),
            })

    bmap = {b["id"]: b for b in doc.get("boundaries") or []}
    seam_reports = []
    for seam in doc.get("seams") or []:
        ba, bb = bmap[seam["a"]], bmap[seam["b"]]
        pa = boundary_polyline(panels[ba["panel"]], ba)
        pb = boundary_polyline(panels[bb["panel"]], bb)
        gap = _polyline_gap(pa, pb)
        seam_reports.append({
            "id": seam["id"],
            "gap_mm": round(gap, 3),
            "meets": gap <= seam_tolerance_mm,
        })

    # With no garment/body pair there is nothing the check actually
    # examined; reporting ok=True would confuse "no target" with "no
    # penetration", so an empty pair list is not a pass.
    ok = bool(pairs) and all(not p["penetrating"] for p in pairs) and all(
        s["meets"] for s in seam_reports
    )
    return {
        "ok": ok,
        "summary": summary,
        "pairs": pairs,
        "seams": seam_reports,
        "seam_tolerance_mm": seam_tolerance_mm,
    }
