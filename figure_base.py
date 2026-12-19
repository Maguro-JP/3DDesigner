"""Parametric female base body (素体) generation, native to 3DDesigner.

This is the third figure route, built to answer the failures of the other
two:

- figure_loft lofts ONE front silhouette with plain elliptical sections.
  It cannot express front/back asymmetry (bust, buttocks, spine curve),
  and its head is just the top of the silhouette: no chin, nose, lips or
  jaw can exist. The result reads as a flat board / tin doll.
- figure_human delegates generation to Blender + MPFB (MakeHuman). The
  face is the MakeHuman base mesh and reads as a doll, the parameters are
  unit-less 0..1 sliders with no relation to real measurements, and the
  route does not run at all without Blender and the MPFB assets.

figure_base generates the body procedurally in plain Python from real
measurements. Anatomical stations (chin, shoulder, bust, waist, hip,
crotch, knee, ankle, and a dense set for the head) carry cross-sections
built from an ellipse plus angular gaussian bumps, so the bust is two
front lobes, the buttocks two back lobes, and the head gets a chin, lips,
a nose whose protrusion is a parameter, eye sockets and a jaw that
narrows from the cheeks. The stations are interpolated smoothly and
lofted into one closed mesh; the arms are tapered tubes hung from the
shoulder joints. Everything is parameterised in metres - height, head
count (頭身), shoulder width, bust / waist / hip girths, neck girth,
face width, jaw ratio and nose protrusion - so the body can be re-made
to a different specification instead of being a one-off build.

Honest limits: the shape is DESIGNED from anatomical parameters, not
measured from a real person; the back and the depth follow the same
parameter canon as the front. The underside of the pelvis is closed
with a flat cap, the hands are flattened mitts, and fingers, ears, hair
and clothing are outside what a base body is.
"""
from __future__ import annotations

import json
import math
import struct


class BaseBodyError(ValueError):
    """Raised when base body parameters cannot produce a body."""


# Every parameter is a real measurement (metres) or an explicit ratio.
PARAM_RANGES = {
    "height": (1.30, 1.90),          # total height, m
    "heads": (5.5, 8.5),             # head count (頭身)
    "shoulder_width": (0.30, 0.50),  # outer shoulder width, m
    "bust": (0.65, 1.15),            # bust circumference, m
    "waist": (0.48, 0.95),           # waist circumference, m
    "hip": (0.68, 1.20),             # hip circumference, m
    "neck_girth": (0.26, 0.42),      # neck circumference, m
    "face_width": (0.85, 1.10),      # cheek width vs the canon for the head size
    "jaw_ratio": (0.55, 0.85),       # jaw width / cheek width
    "nose_protrusion": (0.012, 0.035),  # nose tip proud of the face plane, m
    "segments": (24, 64),            # angular segments per ring (integer)
}

DEFAULTS = {
    "height": 1.58,
    "heads": 7.0,
    "shoulder_width": 0.365,
    "bust": 0.84,
    "waist": 0.62,
    "hip": 0.90,
    "neck_girth": 0.32,
    "face_width": 1.0,
    "jaw_ratio": 0.72,
    "nose_protrusion": 0.022,
    "segments": 48,
}


def validate_options(options) -> dict:
    """Normalise user options to the parameter dict the builder consumes.

    Mirrors figure_human.validate_options: unknown keys, booleans,
    non-numbers and out-of-range values raise BaseBodyError so the API
    can answer 400 instead of building a nonsense body.
    """
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise BaseBodyError("options must be an object")
    unknown = sorted(set(options) - set(DEFAULTS))
    if unknown:
        raise BaseBodyError(f"unknown option(s): {', '.join(unknown)}")
    params = dict(DEFAULTS)
    for key, value in options.items():
        if key == "segments" and (isinstance(value, bool)
                                  or not isinstance(value, int)):
            # figure_loft requires an int here too; silently truncating
            # 48.9 to 48 hid a caller bug.
            raise BaseBodyError("segments must be an integer")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BaseBodyError(f"{key} must be a number")
        if not math.isfinite(float(value)):
            raise BaseBodyError(f"{key} must be finite")
        lo, hi = PARAM_RANGES[key]
        if not lo <= float(value) <= hi:
            raise BaseBodyError(f"{key} must be between {lo} and {hi}")
        params[key] = int(value) if key == "segments" else float(value)
    if params["waist"] >= params["bust"] or params["waist"] >= params["hip"]:
        raise BaseBodyError("waist must be smaller than both bust and hip")
    return params


def _ellipse_circumference(a: float, b: float) -> float:
    """Ramanujan's second approximation for an ellipse's circumference."""
    return math.pi * (3.0 * (a + b) - math.sqrt((3.0 * a + b) * (a + 3.0 * b)))


def _radii_from_girth(girth: float, ratio: float) -> tuple[float, float]:
    """Semi-axes (a, b) of an ellipse with this circumference and b = ratio*a."""
    lo, hi = 1e-6, girth
    for _ in range(64):
        mid = (lo + hi) / 2.0
        if _ellipse_circumference(mid, ratio * mid) < girth:
            lo = mid
        else:
            hi = mid
    a = (lo + hi) / 2.0
    return a, ratio * a


def anatomy(params: dict) -> dict:
    """Landmark heights (metres from the ground) implied by the parameters."""
    height = params["height"]
    head_len = height / params["heads"]
    return {
        "height": height,
        "head_len": head_len,
        "chin": height - head_len,
        "shoulder": height - 1.35 * head_len,
        "bust": height - 2.0 * head_len,
        "waist": height - 2.8 * head_len,
        "hip": height - 3.5 * head_len,
        "crotch": height - 3.95 * head_len,
        "knee": 0.27 * height,
        "ankle": 0.05 * height,
    }


def _station(y, cx, a, b, zc=0.0, bumps=None):
    return {"y": y, "cx": cx, "a": a, "b": b, "zc": zc, "bumps": bumps or {}}


def _body_stations(params: dict, ana: dict):
    """Torso + neck + head stations, bottom to top, as one column."""
    p, H = params, ana["height"]
    stations = []

    def girth_station(y, girth, ratio, zc=0.0, bumps=None):
        a, b = _radii_from_girth(girth, ratio)
        stations.append(_station(y, 0.0, a, b, zc, bumps))

    # Pelvis and torso. Below the crotch the column keeps shrinking for
    # two more stations so the underside curves under like briefs and
    # the closing cap is a small disc tucked between the thighs, instead
    # of a full-width flat plate at crotch height.
    girth_station(ana["crotch"] - 0.050, p["hip"] * 0.50, 0.74, zc=-0.006)
    girth_station(ana["crotch"] - 0.024, p["hip"] * 0.70, 0.74, zc=-0.004)
    girth_station(ana["crotch"], p["hip"] * 0.85, 0.74)
    girth_station(ana["crotch"] + 0.040, p["hip"] * 0.925, 0.735)
    girth_station(ana["hip"] - 0.045, p["hip"] * 0.96, 0.73)
    girth_station(ana["hip"], p["hip"], 0.72, bumps={
        # Buttocks: two lobes on the back (phi = +/- (pi - 0.55)).
        "buttock_l": (2.59, 0.50, 0.09), "buttock_r": (-2.59, 0.50, 0.09)})
    girth_station(ana["hip"] + 0.055, p["hip"] * 0.955, 0.71)
    girth_station(ana["waist"] - 0.05, p["waist"] * 1.07, 0.68)
    girth_station(ana["waist"], p["waist"], 0.68, zc=-0.004)
    girth_station(ana["waist"] + 0.07, p["waist"] * 1.11, 0.69)
    girth_station(ana["bust"] - 0.06, p["bust"] * 0.865, 0.70)
    girth_station(ana["bust"], p["bust"], 0.72, zc=0.003, bumps={
        # Bust: two lobes on the front (phi = +/- 0.60 from the front).
        "bust_l": (0.60, 0.40, 0.14), "bust_r": (-0.60, 0.40, 0.14)})
    girth_station(ana["bust"] + 0.055, p["bust"] * 0.94, 0.70, zc=0.002)
    girth_station(ana["shoulder"] - 0.045, p["bust"] * 0.90, 0.68)
    shoulder_a = p["shoulder_width"] / 2.0
    neck_a, neck_b = _radii_from_girth(p["neck_girth"], 0.88)
    # The shoulder crest is kept below the full shoulder width: the
    # deltoid tubes carry the outer silhouette, and a full-width flat
    # ring here reads as a shelf across the shoulders.
    stations.append(_station(ana["shoulder"], 0.0, shoulder_a - 0.012,
                             0.26 * p["shoulder_width"]))
    stations.append(_station(ana["shoulder"] + 0.028, 0.0, neck_a * 2.18, 0.080))
    girth_station(ana["chin"] - 0.038, p["neck_girth"] * 1.10, 0.86)
    girth_station(ana["chin"] - 0.012, p["neck_girth"] * 1.02, 0.88)

    # Head: dense stations, t = fraction of head length above the chin.
    head_len = ana["head_len"]
    cheek_a = 0.335 * head_len * p["face_width"]
    head_b = 0.40 * head_len
    head_zc = -0.055 * head_len
    jaw_a = cheek_a * p["jaw_ratio"]
    nose_amp = p["nose_protrusion"] / (head_b * 0.90)
    head = [
        # t, a, b, zc shift, bumps (phi from the front, sigma, amplitude)
        (0.00, cheek_a * 0.55, head_b * 0.62, 0.004, {"chin": (0.0, 0.30, 0.10)}),
        (0.08, jaw_a * 1.04, head_b * 0.74, 0.002, {}),
        (0.16, jaw_a * 1.12, head_b * 0.80, 0.001, {}),
        (0.225, cheek_a * 0.87, head_b * 0.83, 0.0, {"lips": (0.0, 0.22, 0.055)}),
        (0.245, cheek_a * 0.88, head_b * 0.84, 0.0, {"lips": (0.0, 0.20, -0.028)}),
        (0.265, cheek_a * 0.89, head_b * 0.85, 0.0, {"lips": (0.0, 0.22, 0.05)}),
        (0.31, cheek_a * 0.93, head_b * 0.86, 0.0, {"lips": (0.0, 0.24, 0.008)}),
        (0.38, cheek_a * 0.97, head_b * 0.88, 0.0, {"nose": (0.0, 0.26, nose_amp * 0.55)}),
        (0.46, cheek_a * 0.99, head_b * 0.90, 0.0, {"nose": (0.0, 0.22, nose_amp)}),
        (0.52, cheek_a * 1.00, head_b * 0.93, 0.0, {
            "nose": (0.0, 0.20, nose_amp * 0.25),
            "socket_l": (0.44, 0.17, -0.085), "socket_r": (-0.44, 0.17, -0.085)}),
        (0.60, cheek_a * 1.00, head_b * 0.94, 0.0, {
            "brow": (0.0, 0.55, 0.02),
            "socket_l": (0.44, 0.19, -0.02), "socket_r": (-0.44, 0.19, -0.02)}),
        (0.72, cheek_a * 0.97, head_b * 0.97, -0.002, {}),
        (0.84, cheek_a * 0.93, head_b * 1.03, -0.008, {}),
        (0.93, cheek_a * 0.80, head_b * 0.90, -0.010, {}),
        (0.985, cheek_a * 0.52, head_b * 0.68, -0.010, {}),
        (1.00, cheek_a * 0.30, head_b * 0.42, -0.010, {}),
    ]
    for t, a, b, zshift, bumps in head:
        stations.append(_station(ana["chin"] + t * head_len, 0.0, a, b,
                                 head_zc + zshift, bumps))
    return stations


def _leg_stations(params: dict, ana: dict, side: float):
    """One leg column (thigh to foot), bottom stations appended in order."""
    hip_a, _ = _radii_from_girth(params["hip"], 0.72)
    # The thigh root's outer edge must land on the hip outline, not
    # beyond it: cx + a at the root equals hip_a by construction here.
    cx = side * hip_a * 0.52
    knee, ankle = ana["knee"], ana["ankle"]
    crotch, hip = ana["crotch"], ana["hip"]
    raw = [
        # y, a (half width), b (half depth), zc
        (0.000, 0.034, 0.112, 0.056),          # foot, sole on the ground
        (0.006, 0.036, 0.115, 0.058),          # foot
        (0.028, 0.038, 0.105, 0.052),          # foot
        (ankle - 0.030, 0.036, 0.085, 0.038),  # foot instep
        (ankle, 0.033, 0.055, 0.018),          # ankle into foot
        (ankle + 0.005, 0.031, 0.036, 0.0),    # ankle
        (ankle + 0.095, 0.038, 0.042, 0.0),    # lower calf
        (knee - 0.13, 0.057, 0.062, -0.002),   # calf fullest
        (knee - 0.06, 0.052, 0.056, 0.0),      # below knee
        (knee, 0.053, 0.058, 0.0),             # knee
        (knee + 0.05, 0.058, 0.062, 0.0),      # above knee
        ((crotch + knee) / 2.0, 0.072, 0.078, 0.0),  # mid thigh
        (hip - 0.02, 0.079, 0.086, 0.0),       # thigh top
        (crotch + 0.012, 0.080, 0.088, 0.0),   # thigh root
    ]
    bumps = {
        knee: {"kneecap": (0.0, 0.50, 0.05)},
        knee - 0.13: {"calf": (math.pi, 0.60, 0.06)},
    }
    stations = []
    for y, a, b, zc in raw:
        stations.append(_station(y, cx, a, b, zc, bumps.get(y)))
    stations.sort(key=lambda s: s["y"])
    return stations


def _smoothstep(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def _sample_stations(stations, heights):
    """Interpolate stations onto the given heights (inside their y range).

    Returns {height: station} with every numeric field and every named
    bump channel interpolated; a bump missing at one end fades to zero.
    """
    stations = sorted(stations, key=lambda s: s["y"])
    sampled = {}
    j = 0
    for y in heights:
        if y < stations[0]["y"] - 1e-9 or y > stations[-1]["y"] + 1e-9:
            continue
        while j + 1 < len(stations) and stations[j + 1]["y"] < y:
            j += 1
        lo = stations[j]
        hi = stations[j + 1] if j + 1 < len(stations) else lo
        span = hi["y"] - lo["y"]
        t = _smoothstep(0.0 if span <= 0 else min(1.0, max(0.0, (y - lo["y"]) / span)))
        out = {"y": y}
        for key in ("cx", "a", "b", "zc"):
            out[key] = lo[key] + (hi[key] - lo[key]) * t
        bumps = {}
        for name in set(lo["bumps"]) | set(hi["bumps"]):
            bl = lo["bumps"].get(name)
            bh = hi["bumps"].get(name)
            if bl is None:
                bl = (bh[0], bh[1], 0.0)
            if bh is None:
                bh = (bl[0], bl[1], 0.0)
            bumps[name] = tuple(bl[k] + (bh[k] - bl[k]) * t for k in range(3))
        out["bumps"] = bumps
        sampled[y] = out
    return sampled


def _ring_points(station, segments):
    """One cross-section ring: ellipse modulated by the angular bumps."""
    points = []
    for j in range(segments):
        theta = 2.0 * math.pi * j / segments
        ux, uz = math.cos(theta), math.sin(theta)
        # phi: angle from the front (+Z), wrapped to [-pi, pi].
        phi = math.atan2(ux, uz)
        m = 1.0
        for cphi, sigma, amp in station["bumps"].values():
            d = phi - cphi
            while d > math.pi:
                d -= 2.0 * math.pi
            while d < -math.pi:
                d += 2.0 * math.pi
            m += amp * math.exp(-((d / sigma) ** 2))
        points.append((
            station["cx"] + station["a"] * ux * m,
            station["y"],
            station["zc"] + station["b"] * uz * m,
        ))
    return points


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


def _loft_columns(columns, segments):
    """Loft several vertical columns (torso/head, leg, leg) into one mesh.

    columns: list of {height: station}. Rows are the sorted union of all
    heights; at each row every column inside its range contributes one
    ring. Rings in neighbouring rows are stitched when their X intervals
    overlap (the figure_loft rule); a ring with no partner above starts
    with a top cap, a ring with no partner below ends with a bottom cap,
    so the pelvis closes at the crotch and each leg/foot stands alone.
    """
    heights = sorted({y for column in columns for y in column})
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    rows = []  # per height: list of (ring_base, left, right)
    for y in heights:
        rings = []
        for column in columns:
            station = column.get(y)
            if station is None:
                continue
            points = _ring_points(station, segments)
            base = len(vertices)
            vertices.extend(points)
            xs = [pt[0] for pt in points]
            rings.append((base, min(xs), max(xs)))
        rows.append(rings)

    def add_cap(ring_base, y, top):
        xs = [vertices[ring_base + j][0] for j in range(segments)]
        zs = [vertices[ring_base + j][2] for j in range(segments)]
        centre = len(vertices)
        vertices.append((sum(xs) / segments, y, sum(zs) / segments))
        for j in range(segments):
            k = (j + 1) % segments
            if top:
                faces.append((centre, ring_base + k, ring_base + j))
            else:
                faces.append((centre, ring_base + j, ring_base + k))

    def overlap(a, b):
        return min(a[2], b[2]) - max(a[1], b[1])

    for i, rings in enumerate(rows):
        y = heights[i]
        upper = rows[i - 1] if i > 0 else []
        pairs, used_here, used_upper = [], set(), set()
        candidates = []
        for hi_, here in enumerate(rings):
            for ui, up in enumerate(upper):
                ov = overlap(here, up)
                if ov > 0:
                    candidates.append((ov, hi_, ui))
        candidates.sort(reverse=True)
        for _, hi_, ui in candidates:
            if hi_ not in used_here and ui not in used_upper:
                used_here.add(hi_)
                used_upper.add(ui)
                pairs.append((ui, hi_))
        for ui, hi_ in pairs:
            a_base = upper[ui][0]
            b_base = rings[hi_][0]
            for j in range(segments):
                k = (j + 1) % segments
                faces.append((a_base + j, b_base + j, b_base + k))
                faces.append((a_base + j, b_base + k, a_base + k))
        for hi_, ring in enumerate(rings):
            if hi_ not in used_here:
                add_cap(ring[0], y, top=True)
        if i > 0:
            for ui, ring in enumerate(upper):
                if ui not in used_upper:
                    add_cap(ring[0], heights[i - 1], top=False)
        if i == len(rows) - 1:
            for ring in rings:
                add_cap(ring[0], y, top=False)
    return vertices, faces


def _arm_mesh(params, ana, side, segments):
    """One arm: a tapered tube hung from the shoulder joint, plus a hand.

    Stations run along the arm axis (s = metres from the joint). The
    section is a circle of radius r, flattened (rz scale) for the hand.
    """
    shoulder_a = params["shoulder_width"] / 2.0
    joint = (side * (shoulder_a - 0.030), ana["shoulder"] - 0.015, 0.0)
    tilt_out = math.radians(6.0)
    tilt_fwd = math.radians(1.5)
    axis = (side * math.sin(tilt_out), -math.cos(tilt_out), math.sin(tilt_fwd))
    norm = math.sqrt(sum(v * v for v in axis))
    axis = tuple(v / norm for v in axis)
    # Ring frame: u roughly across the body, v completing the basis.
    u = (axis[2], 0.0, -axis[0])
    un = math.sqrt(u[0] ** 2 + u[2] ** 2)
    u = (u[0] / un, 0.0, u[2] / un)
    v = (
        axis[1] * u[2] - axis[2] * u[1],
        axis[2] * u[0] - axis[0] * u[2],
        axis[0] * u[1] - axis[1] * u[0],
    )
    stations = [
        # s, radius across (u), radius along v, v-scale (flattening)
        (0.000, 0.054, 0.054, 1.0),
        (0.060, 0.056, 0.056, 1.0),
        (0.140, 0.047, 0.047, 1.0),
        (0.260, 0.038, 0.038, 1.0),
        (0.300, 0.036, 0.036, 1.0),
        (0.360, 0.043, 0.043, 1.0),
        (0.440, 0.040, 0.040, 1.0),
        (0.520, 0.027, 0.027, 1.0),
        (0.545, 0.030, 0.030, 0.55),
        (0.600, 0.027, 0.027, 0.48),
        (0.635, 0.020, 0.020, 0.45),
    ]
    # Sample along the axis every ~0.018 m with smooth interpolation.
    sampled = []
    total = stations[-1][0]
    steps = max(2, int(total / 0.018))
    for i in range(steps + 1):
        s = total * i / steps
        j = 0
        while j + 1 < len(stations) and stations[j + 1][0] < s:
            j += 1
        lo = stations[j]
        hi = stations[j + 1] if j + 1 < len(stations) else lo
        span = hi[0] - lo[0]
        t = _smoothstep(0.0 if span <= 0 else min(1.0, max(0.0, (s - lo[0]) / span)))
        sampled.append(tuple(lo[k] + (hi[k] - lo[k]) * t for k in range(4)))
        sampled[-1] = (s,) + sampled[-1][1:]
    vertices, faces = [], []
    rings = []
    for s, ru, rv, flat in sampled:
        centre = tuple(joint[k] + axis[k] * s for k in range(3))
        base = len(vertices)
        for j in range(segments):
            ang = 2.0 * math.pi * j / segments
            off_u = ru * math.cos(ang)
            off_v = rv * math.sin(ang) * flat
            vertices.append(tuple(
                centre[k] + u[k] * off_u + v[k] * off_v for k in range(3)))
        rings.append(base)
    for i in range(len(rings) - 1):
        a_base, b_base = rings[i], rings[i + 1]
        for j in range(segments):
            k = (j + 1) % segments
            # u × v points along the arm axis; follow the ring before advancing.
            faces.append((a_base + j, b_base + k, b_base + j))
            faces.append((a_base + j, a_base + k, b_base + k))
    for ring_base, top in ((rings[0], True), (rings[-1], False)):
        centre = len(vertices)
        xs = [vertices[ring_base + j] for j in range(segments)]
        vertices.append(tuple(sum(p[k] for p in xs) / segments for k in range(3)))
        for j in range(segments):
            k = (j + 1) % segments
            if top:
                faces.append((centre, ring_base + k, ring_base + j))
            else:
                faces.append((centre, ring_base + j, ring_base + k))
    if _signed_volume(vertices, faces) < 0:
        faces = [(a, c, b) for a, b, c in faces]
    return vertices, faces


def base_body_parts(params):
    """Build the body in parts: (loft_vertices, loft_faces, arms).

    arms is a list of (vertices, faces), one per side. The loft holds the
    torso, neck, head, legs and feet; measurements of the torso and head
    are taken on the loft alone so the arms hanging beside the body do
    not inflate the widths.
    """
    params = validate_options(params)
    ana = anatomy(params)
    segments = params["segments"]
    # Global sample heights: fine enough for the head (<= 0.008 m apart).
    heights = []
    y = 0.0
    while y < ana["height"]:
        heights.append(round(y, 6))
        y += 0.008
    heights.append(ana["height"])
    body = _sample_stations(_body_stations(params, ana), heights)
    leg_l = _sample_stations(_leg_stations(params, ana, -1.0), heights)
    leg_r = _sample_stations(_leg_stations(params, ana, 1.0), heights)
    vertices, faces = _loft_columns([body, leg_l, leg_r], segments)
    arm_segments = max(16, segments // 2)
    arms = [_arm_mesh(params, ana, side, arm_segments) for side in (-1.0, 1.0)]
    return vertices, faces, arms


def base_body_mesh(params, parts=None):
    """Build the base body mesh. Returns (vertices, faces), metres, Y up.

    ``parts`` may carry a prebuilt base_body_parts(params) result so a
    caller that also needs the loft alone (build_base_body) does not pay
    for the full generation twice.
    """
    vertices, faces, arms = parts if parts is not None else base_body_parts(params)
    vertices = list(vertices)
    faces = list(faces)
    for arm_v, arm_f in arms:
        offset = len(vertices)
        vertices.extend(arm_v)
        faces.extend((a + offset, b + offset, c + offset) for a, b, c in arm_f)
    if _signed_volume(vertices, faces) < 0:
        faces = [(a, c, b) for a, b, c in faces]
    return vertices, faces


def _band(vertices, y_lo, y_hi):
    return [v for v in vertices if y_lo <= v[1] <= y_hi]


def measure_body(vertices, params, all_vertices=None):
    """Numeric measurements of a built mesh, for the API info and tests.

    Widths and depths are read on the loft (torso/head/legs) so the arms
    hanging beside the body do not inflate them; the total height uses
    all_vertices (the whole mesh) when given.
    """
    ana = anatomy(params)
    head_len = ana["head_len"]
    whole = all_vertices if all_vertices is not None else vertices

    def width_at(y, band=0.008):
        pts = _band(vertices, y - band, y + band)
        return round(max(v[0] for v in pts) - min(v[0] for v in pts), 4) if pts else None

    def depth_at(y, band=0.008):
        pts = _band(vertices, y - band, y + band)
        return round(max(v[2] for v in pts) - min(v[2] for v in pts), 4) if pts else None

    nose_band = _band(vertices, ana["chin"] + 0.40 * head_len,
                      ana["chin"] + 0.52 * head_len)
    nose_candidates = [v[2] for v in nose_band if abs(v[0]) < 0.02]
    # None (like width_at/depth_at) when the band is empty: 0.0 would be
    # indistinguishable from a nose tip measured at z = 0.
    nose_tip_z = round(max(nose_candidates), 4) if nose_candidates else None
    return {
        "height_m": round(max(v[1] for v in whole) - min(v[1] for v in whole), 4),
        "head_m": round(head_len, 4),
        "heads_measured": round(params["height"] / head_len, 3),
        "bust_width_m": width_at(ana["bust"]),
        "bust_depth_m": depth_at(ana["bust"]),
        "waist_width_m": width_at(ana["waist"]),
        "hip_width_m": width_at(ana["hip"]),
        "hip_depth_m": depth_at(ana["hip"]),
        "cheek_width_m": width_at(ana["chin"] + 0.52 * head_len, 0.006),
        "jaw_width_m": width_at(ana["chin"] + 0.10 * head_len, 0.006),
        "nose_tip_z_m": nose_tip_z,
    }


def mesh_obj(vertices, faces):
    lines = ["# 3DDesigner base body (parametric design, not a measurement)"]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices)
    lines.extend(f"f {a + 1} {b + 1} {c + 1}" for a, b, c in faces)
    return "\n".join(lines) + "\n"


def mesh_glb(vertices, faces):
    """Write a standards-shaped glTF 2.0 binary (GLB) with one indexed mesh."""
    if not vertices or not faces:
        raise BaseBodyError("cannot export an empty mesh")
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
        "asset": {"version": "2.0", "generator": "3DDesigner base body"},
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


def build_base_body(options=None) -> dict:
    """Generate one parametric base body and measure it.

    Returns the GLB and OBJ encodings, the parameters used, numeric
    measurements of the result, mesh counts and the bounding box. The
    shape is designed from the parameters (see the module docstring);
    nothing is measured from or restored from a real person.
    """
    params = validate_options(options)
    parts = base_body_parts(params)
    loft_v, loft_f, arms = parts
    vertices, faces = base_body_mesh(params, parts)
    measurements = measure_body(loft_v, params, all_vertices=vertices)
    bbox = {
        "min": [round(min(v[i] for v in vertices), 6) for i in range(3)],
        "max": [round(max(v[i] for v in vertices), 6) for i in range(3)],
    }
    return {
        "glb": mesh_glb(vertices, faces),
        "obj": mesh_obj(vertices, faces),
        "info": {
            "source": "parametric base body (3DDesigner figure_base)",
            "params": params,
            "measurements": measurements,
        },
        "vertex_count": len(vertices),
        "face_count": len(faces),
        "bbox": bbox,
    }
