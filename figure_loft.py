"""Single-image figure generation: loft one front silhouette into a mesh.

The input is ONE front silhouette mask. Each filled row of the mask becomes
one or more elliptical cross-sections: the width comes from the silhouette
row, and the depth is ESTIMATED as width * depth_ratio under the assumption
that the cross-section is an ellipse centred on the row. The back side is
the far half of that ellipse. Nothing here recovers the real unseen shape:
a single image cannot show the back or the true depth, so the depth and the
back are a stated assumption the user can adjust through depth_ratio, not a
measurement. The front projection of the result is scored against the input
silhouette (IoU) so the part that IS known stays honest.

Masks follow the visual_hull convention: rows from top to bottom, either
"0"/"1" strings, rows of 0/1 integers, or rows of [start, end] filled spans
(inclusive cell indices). Coordinates match visual_hull: X spans
[-0.5, 0.5] across the mask width, one cell is 1/width in world units, Y is
up (top row highest), Z is depth centred on 0.
"""
from __future__ import annotations

import json
import math
import struct


class FigureError(ValueError):
    """Raised when a silhouette cannot be lofted into a figure mesh."""


MAX_WIDTH = 256
MAX_HEIGHT = 512


def parse_mask(mask):
    """Normalise a silhouette mask to a list of rows of booleans.

    Accepts rows of "0"/"1" strings (the visual_hull convention), rows of
    0/1 integers, or rows of [start, end] inclusive spans. All rows must use
    the same form. Raises FigureError for empty, ragged or out-of-range
    input and for a silhouette with no filled cell. Span rows carry no
    explicit width: the width is the rightmost filled cell + 1, so trailing
    empty columns cannot be expressed in that form (string/cell rows keep
    the full width).
    """
    if not isinstance(mask, list) or not mask:
        raise FigureError("mask must be a non-empty array of rows")
    if len(mask) > MAX_HEIGHT:
        raise FigureError(f"mask height exceeds the {MAX_HEIGHT} row limit")
    kinds = set()
    for row in mask:
        if isinstance(row, str):
            kinds.add("string")
        elif isinstance(row, list):
            if not row:
                continue  # an empty row is neutral: blank in every form
            kinds.add("spans" if isinstance(row[0], (list, tuple)) else "cells")
        else:
            raise FigureError("mask rows must be strings or arrays")
    if len(kinds) > 1:
        raise FigureError("mask rows must all use the same form")
    kind = kinds.pop() if kinds else "cells"
    grid: list[list[bool]] = []
    width = None
    if kind == "string":
        width = len(mask[0])
        if not 2 <= width <= MAX_WIDTH:
            # Reject before building the grid, like the span form does.
            raise FigureError(f"mask width must be from 2 to {MAX_WIDTH} cells")
        for row in mask:
            if len(row) != width or set(row) - {"0", "1"}:
                raise FigureError("string mask rows must share one width of 0/1 characters")
            grid.append([c == "1" for c in row])
    elif kind == "cells":
        width = max(len(row) for row in mask)
        if not 2 <= width <= MAX_WIDTH:
            raise FigureError(f"mask width must be from 2 to {MAX_WIDTH} cells")
        for row in mask:
            if not row:
                grid.append([False] * width)
                continue
            if len(row) != width or any(
                    not isinstance(v, int) or isinstance(v, bool)
                    or v not in (0, 1) for v in row):
                raise FigureError("cell mask rows must share one width of 0/1 integers")
            grid.append([v == 1 for v in row])
    else:
        spans_rows = []
        for row in mask:
            spans = []
            for span in row:
                if (
                    not isinstance(span, (list, tuple))
                    or len(span) != 2
                    or any(not isinstance(v, int) or isinstance(v, bool) for v in span)
                ):
                    raise FigureError("spans must be [start, end] integer pairs")
                start, end = span
                if start < 0 or end < start:
                    raise FigureError("spans must satisfy 0 <= start <= end")
                if end >= MAX_WIDTH:
                    # Reject before the grid is built: allocating a row of
                    # end + 1 cells first would let one span force a huge
                    # allocation that the width check below only sees later.
                    raise FigureError(f"mask width must be from 2 to {MAX_WIDTH} cells")
                spans.append((start, end))
            spans_rows.append(spans)
        width = max((end + 1 for spans in spans_rows for _, end in spans), default=0)
        for spans in spans_rows:
            row = [False] * width
            for start, end in spans:
                for x in range(start, end + 1):
                    row[x] = True
            grid.append(row)
    if width is None or not 2 <= width <= MAX_WIDTH:
        raise FigureError(f"mask width must be from 2 to {MAX_WIDTH} cells")
    if not any(any(row) for row in grid):
        raise FigureError("silhouette is empty")
    return grid


def _row_spans(row):
    """Filled runs of one mask row as continuous (left, right) cell spans."""
    spans = []
    start = None
    for x, filled in enumerate(row):
        if filled and start is None:
            start = x
        elif not filled and start is not None:
            spans.append((float(start), float(x)))
            start = None
    if start is not None:
        spans.append((float(start), float(len(row))))
    return spans


def _smooth_profiles(profiles, passes):
    """Moving-average each span's centre/half-width over neighbouring rows.

    A span is matched to the most-overlapping span in the row above and the
    row below (weights 0.25 / 0.5 / 0.25), so a stack of per-row ellipses
    does not step abruptly. Spans with no overlapping neighbour keep their
    own values. This deliberately trades a little silhouette exactness at
    abrupt width changes for a continuous surface; the front IoU is still
    measured on the final mesh.
    """
    for _ in range(passes):
        smoothed = []
        for i, spans in enumerate(profiles):
            out_spans = []
            for left, right in spans:
                centre, half = (left + right) / 2.0, (right - left) / 2.0
                total, weight = centre * 0.5, 0.5
                total_half = half * 0.5  # weight_half always equals weight
                for j in (i - 1, i + 1):
                    if not 0 <= j < len(profiles):
                        continue
                    best, best_overlap = None, 0.0
                    for n_left, n_right in profiles[j]:
                        overlap = min(right, n_right) - max(left, n_left)
                        if overlap > best_overlap:
                            best, best_overlap = (n_left, n_right), overlap
                    if best is not None:
                        total += (best[0] + best[1]) / 2.0 * 0.25
                        total_half += (best[1] - best[0]) / 2.0 * 0.25
                        weight += 0.25
                centre, half = total / weight, total_half / weight
                out_spans.append((centre - half, centre + half))
            smoothed.append(out_spans)
        profiles = smoothed
    return profiles


def _match_spans(upper, lower):
    """Greedy maximum-overlap matching between two rows' span lists."""
    candidates = []
    for ui, (u_left, u_right) in enumerate(upper):
        for li, (l_left, l_right) in enumerate(lower):
            overlap = min(u_right, l_right) - max(u_left, l_left)
            if overlap > 0:
                candidates.append((overlap, ui, li))
    candidates.sort(reverse=True)
    used_u, used_l, pairs = set(), set(), []
    for _, ui, li in candidates:
        if ui not in used_u and li not in used_l:
            used_u.add(ui)
            used_l.add(li)
            pairs.append((ui, li))
    return pairs, used_u, used_l


def _signed_volume(vertices, faces):
    volume = 0.0
    for a, b, c in faces:
        ax, ay, az = vertices[a]
        bx, by, bz = vertices[b]
        cx, cy, cz = vertices[c]
        volume += (
            ax * (by * cz - bz * cy)
            + ay * (bz * cx - bx * cz)
            + az * (bx * cy - by * cx)
        ) / 6.0
    return volume


def figure_mesh(mask, depth_ratio=0.8, segments=24, row_step=1, smooth=1):
    """Loft a silhouette mask into a closed triangle mesh.

    Returns (vertices, faces) in the mesh_core representation. Each sampled
    row's spans become elliptical rings (depth = width * depth_ratio, an
    estimate — see the module docstring). Rings of overlapping spans in
    neighbouring sampled rows are stitched; a span that appears or vanishes
    (one leg of a split, an arm) starts or ends with a flat fan cap, so
    multi-span rows are lofted as merging/splitting tubes rather than one
    merged blob. The topmost and bottommost rings are capped flat.
    """
    if (
        not isinstance(depth_ratio, (int, float))
        or isinstance(depth_ratio, bool)
        or not math.isfinite(depth_ratio)
        or not 0 < depth_ratio <= 3
    ):
        raise FigureError("depth_ratio must be a finite number in (0, 3]")
    if not isinstance(segments, int) or isinstance(segments, bool) or not 8 <= segments <= 64:
        raise FigureError("segments must be an integer from 8 to 64")
    if not isinstance(row_step, int) or isinstance(row_step, bool) or not 1 <= row_step <= 16:
        raise FigureError("row_step must be an integer from 1 to 16")
    if not isinstance(smooth, int) or isinstance(smooth, bool) or not 0 <= smooth <= 3:
        raise FigureError("smooth must be an integer from 0 to 3")
    grid = parse_mask(mask)
    height, width = len(grid), len(grid[0])
    profiles = [_row_spans(row) for row in grid]
    if smooth:
        profiles = _smooth_profiles(profiles, smooth)
    filled_rows = [r for r, spans in enumerate(profiles) if spans]
    sampled = list(range(filled_rows[0], filled_rows[-1] + 1, row_step))
    if sampled[-1] != filled_rows[-1]:
        sampled.append(filled_rows[-1])

    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def add_ring(row, left, right):
        centre, half = (left + right) / 2.0, (right - left) / 2.0
        cx = centre / width - 0.5
        rx = half / width
        rz = rx * depth_ratio
        y = (height - row - 0.5) / width
        base = len(vertices)
        for j in range(segments):
            angle = 2.0 * math.pi * j / segments
            vertices.append((cx + rx * math.cos(angle), y, rz * math.sin(angle)))
        return base

    def add_cap(ring_base, cx, y, top):
        centre_index = len(vertices)
        vertices.append((cx, y, 0.0))
        for j in range(segments):
            k = (j + 1) % segments
            if top:
                faces.append((centre_index, ring_base + k, ring_base + j))
            else:
                faces.append((centre_index, ring_base + j, ring_base + k))

    # rings[row] = list of (ring_base, left, right) for sampled rows.
    rings = {}
    for row in sampled:
        rings[row] = [
            (add_ring(row, left, right), left, right) for left, right in profiles[row]
        ]
    for position, row in enumerate(sampled):
        y = (height - row - 0.5) / width
        upper = rings[row]
        lower = rings[sampled[position + 1]] if position + 1 < len(sampled) else []
        pairs, used_u, used_l = _match_spans(
            [(left, right) for _, left, right in upper],
            [(left, right) for _, left, right in lower],
        ) if lower else ([], set(), set())
        for ui, li in pairs:
            a_base = upper[ui][0]
            b_base = lower[li][0]
            for j in range(segments):
                k = (j + 1) % segments
                faces.append((a_base + j, a_base + k, b_base + k))
                faces.append((a_base + j, b_base + k, b_base + j))
        for ui, (ring_base, left, right) in enumerate(upper):
            if position == 0:
                add_cap(ring_base, (left + right) / 2.0 / width - 0.5, y, top=True)
            if ui not in used_u:
                # No continuation below: close the tube at this ring. The
                # very last sampled row is the figure's bottom; a span that
                # vanishes mid-figure ends the same way.
                add_cap(ring_base, (left + right) / 2.0 / width - 0.5, y, top=False)
        for li, (ring_base, left, right) in enumerate(lower):
            if li not in used_l and position + 1 < len(sampled):
                lower_y = (height - sampled[position + 1] - 0.5) / width
                add_cap(ring_base, (left + right) / 2.0 / width - 0.5, lower_y, top=True)
    if _signed_volume(vertices, faces) < 0:
        faces = [(a, c, b) for a, b, c in faces]
    return vertices, faces


def front_projection_iou(vertices, faces, mask):
    """IoU between the mesh's front projection and the input silhouette.

    The mesh is scanline-projected along Z: for every mask row, the cross
    sections just above and just below that row's ring plane are intersected
    with the mesh triangles, the covered X intervals are unioned, and a cell
    counts as covered when its centre falls inside. Horizontal cap faces
    never contribute. This measures only the front view — the one direction
    the input actually constrains.
    """
    grid = parse_mask(mask)
    height, width = len(grid), len(grid[0])
    eps = 0.01 / width
    intervals: list[list[tuple[float, float]]] = [[] for _ in range(height)]
    for face in faces:
        points = [vertices[index] for index in face]
        ys = [p[1] for p in points]
        ymin, ymax = min(ys), max(ys)
        if ymax - ymin < 1e-12:
            continue
        first = max(0, math.ceil(height - 0.5 - (ymax + eps) * width))
        last = min(height - 1, math.floor(height - 0.5 - (ymin - eps) * width))
        for row in range(first, last + 1):
            y_row = (height - row - 0.5) / width
            for sample in (y_row - eps, y_row + eps):
                if not ymin - 1e-12 <= sample <= ymax + 1e-12:
                    continue
                crossings = []
                for i in range(3):
                    a, b = points[i], points[(i + 1) % 3]
                    if (a[1] <= sample < b[1]) or (b[1] <= sample < a[1]):
                        t = (sample - a[1]) / (b[1] - a[1])
                        crossings.append(a[0] + t * (b[0] - a[0]))
                if len(crossings) >= 2:
                    intervals[row].append((min(crossings), max(crossings)))
    intersection = union = 0
    for row in range(height):
        spans = sorted(intervals[row])
        merged: list[list[float]] = []
        for lo, hi in spans:
            if merged and lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        for x in range(width):
            centre = (x + 0.5) / width - 0.5
            hit = any(lo - 1e-9 <= centre <= hi + 1e-9 for lo, hi in merged)
            if hit and grid[row][x]:
                intersection += 1
            if hit or grid[row][x]:
                union += 1
    return round(intersection / union if union else 1.0, 6)


def mesh_obj(vertices, faces):
    lines = ["# 3DDesigner single-image figure (depth estimated from silhouette)"]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices)
    lines.extend(f"f {a + 1} {b + 1} {c + 1}" for a, b, c in faces)
    return "\n".join(lines) + "\n"


def mesh_glb(vertices, faces):
    """Write a standards-shaped glTF 2.0 binary (GLB) with one indexed mesh."""
    if not vertices or not faces:
        raise FigureError("cannot export an empty mesh")
    binary = bytearray()
    for vertex in vertices:
        binary.extend(struct.pack("<3f", *vertex))
    while len(binary) % 4:
        binary.append(0)
    index_offset = len(binary)
    indices = [index for face in faces for index in face]
    for index in indices:
        binary.extend(struct.pack("<I", index))
    while len(binary) % 4:
        binary.append(0)
    mins = [min(v[i] for v in vertices) for i in range(3)]
    maxs = [max(v[i] for v in vertices) for i in range(3)]
    document = {
        "asset": {"version": "2.0", "generator": "3DDesigner single-image figure loft"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": index_offset, "target": 34962},
            {"buffer": 0, "byteOffset": index_offset, "byteLength": len(indices) * 4, "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(vertices), "type": "VEC3", "min": mins, "max": maxs},
            {"bufferView": 1, "componentType": 5125, "count": len(indices), "type": "SCALAR", "min": [0], "max": [len(vertices) - 1]},
        ],
    }
    chunk = json.dumps(document, separators=(",", ":")).encode()
    chunk += b" " * ((4 - len(chunk) % 4) % 4)
    total = 12 + 8 + len(chunk) + 8 + len(binary)
    return (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(chunk), 0x4E4F534A)
        + chunk
        + struct.pack("<II", len(binary), 0x004E4942)
        + bytes(binary)
    )


def _depth_survives_export(vertices, output_format):
    low = min(v[2] for v in vertices)
    high = max(v[2] for v in vertices)
    if output_format == "obj":
        # Compare numeric values, so -0.000000 and 0.000000 are equal.
        return float(f"{low:.6f}") < float(f"{high:.6f}")
    if output_format == "glb":
        low32, high32 = struct.unpack("<2f", struct.pack("<2f", low, high))
        return low32 < high32
    raise FigureError("format must be glb or obj")


def build_figure(mask, depth_ratio=0.8, segments=24, row_step=1, smooth=1, *, output_format=None):
    """Generate a figure mesh from one silhouette mask and score it.

    Returns the GLB and OBJ encodings, the front-projection IoU against the
    input silhouette, mesh counts and the bounding box. Depth and the back
    side are estimated from the silhouette by the elliptical cross-section
    assumption (see the module docstring); the IoU covers the front only.
    With output_format, emit only that encoding and reject a collapsed Z span.
    """
    vertices, faces = figure_mesh(
        mask, depth_ratio=depth_ratio, segments=segments, row_step=row_step, smooth=smooth
    )
    if output_format is not None and not _depth_survives_export(vertices, output_format):
        raise FigureError(f"{output_format.upper()} depth rounds to zero; increase depth_ratio")
    iou = front_projection_iou(vertices, faces, mask)
    bbox = {
        "min": [round(min(v[i] for v in vertices), 6) for i in range(3)],
        "max": [round(max(v[i] for v in vertices), 6) for i in range(3)],
    }
    return {
        **({"glb": mesh_glb(vertices, faces)} if output_format in (None, "glb") else {}),
        **({"obj": mesh_obj(vertices, faces)} if output_format in (None, "obj") else {}),
        "iou": iou,
        "vertex_count": len(vertices),
        "face_count": len(faces),
        "bbox": bbox,
    }
