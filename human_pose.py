"""Natural-standing-pose deformation field for MPFB human figures.

MPFB exports its human in a rigid A-pose: arms held out diagonally,
perfectly symmetric, shoulders raised. This module relaxes that pose
into a natural standing pose with a smooth deformation field over the
body's vertex positions - no skeleton or skinning weights involved:

1. weight shift: a small sideways shear at the pelvis plus a 2-degree
   pelvic roll (a hint of contrapposto), countered at the ribs;
2. shoulder drop: the shoulder band settles by up to 5 mm (the neck is
   excluded);
3. per arm: a two-step rotation about the shoulder joint (sagittal
   plane first, then frontal) that brings the arm from the A-pose axis
   to a natural hanging direction, an elbow bend of 10 degrees, and a
   palm pronation of 55 degrees about the forearm's own axis;
4. the skin web between the raised arm and the torso is tucked up into
   the armpit hollow and lightly smoothed, so it folds instead of
   hanging as a loose sheet.

Every field has zero weight at and above the neck (z >= ~1.47 in the
reference frame), so the face is never touched.

The field constants are tuned for a body about 1.667 m tall standing on
z=0. Callers with a different body size should normalise positions into
that frame first (see blender_human_build.py). The arm axes and
centroids are NOT constants: compute_landmarks measures them from the
actual body by PCA over the arm vertices, so the field follows the
body it is given.

apply_pose works on plain Nx3 numpy arrays of vertex positions in the
body's world frame (metres, z up, front towards -y). It is pure numpy
so it can be unit-tested outside Blender.
"""
import math

import numpy as np

REFERENCE_HEIGHT = 1.667

SHOULDER = np.array([0.200, -0.010, 1.330])
D_N = np.array([0.105, -0.066, -0.991])
D_N = D_N / np.linalg.norm(D_N)
UPPER_LEN = 0.28
ELBOW_BEND_DEG = 10.0
TWIST_DEG = 55.0


def sstep(a, b, v):
    t = np.clip((v - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def rot_matrix(axis, angle_deg):
    a = math.radians(angle_deg)
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    x, y, z = axis
    c, s = math.cos(a), math.sin(a)
    C = 1.0 - c
    return np.array([
        [c + x * x * C, x * y * C - z * s, x * z * C + y * s],
        [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
        [z * x * C - y * s, z * y * C + x * s, c + z * z * C]])


def compute_landmarks(P):
    """PCA arm axes/centroids per side from the (baked) body verts."""
    x, y, z = P[:, 0], P[:, 1], P[:, 2]
    axes, centroids = {}, {}
    for side, sgn in (("R", 1.0), ("L", -1.0)):
        m = (np.sign(x) == sgn) & (np.abs(x) > 0.20) & (z > 0.80) & (z < 1.50)
        Q = P[m]
        c = Q.mean(axis=0)
        C = Q - c
        cov = C.T @ C / len(Q)
        _, vec = np.linalg.eigh(cov)
        axis = vec[:, -1]
        if axis[0] * sgn < 0:
            axis = -axis
        if axis[2] > 0:
            axis = -axis
        axes[side] = axis
        centroids[side] = c
    return axes, centroids


def apply_pose(P_in, axes, centroids):
    P = P_in.copy()
    fold_w = np.zeros(len(P))
    x, y, z = P[:, 0], P[:, 1], P[:, 2]

    # 1. weight shift
    shear = (0.011 * np.exp(-((z - 0.95) / 0.16) ** 2)
             + 0.003 * np.exp(-((z - 0.45) / 0.30) ** 2)
             - 0.004 * np.exp(-((z - 1.32) / 0.10) ** 2))
    shear = shear * (1.0 - sstep(1.44, 1.50, z))
    P[:, 0] += shear

    roll_w = (np.exp(-((z - 0.95) / 0.30) ** 2)
              * (1.0 - sstep(1.30, 1.42, z)) * sstep(0.06, 0.30, z))
    R_roll = rot_matrix([0.0, 1.0, 0.0], 2.0)
    C_roll = np.array([0.0, 0.0, 0.95])
    rel = P - C_roll
    P = P + roll_w[:, None] * ((rel @ R_roll.T) - rel)

    # 2. shoulder drop
    band = (sstep(1.28, 1.36, z) * (1.0 - sstep(1.42, 1.50, z))
            * sstep(0.045, 0.10, np.abs(x))
            * (1.0 - sstep(0.30, 0.38, np.abs(x))))
    P[:, 2] -= 0.005 * band

    # 3. arms
    for side, sgn in (("R", 1.0), ("L", -1.0)):
        S = SHOULDER * np.array([sgn, 1.0, 1.0])
        a = axes[side]
        c = centroids[side]
        d0 = a
        d1 = D_N * np.array([sgn, 1.0, 1.0])
        phi0 = math.atan2(d0[2], d0[1])
        phi1 = math.atan2(d1[2], d1[1])
        Rx = rot_matrix([1.0, 0.0, 0.0], math.degrees(phi1 - phi0))
        d0r = Rx @ d0
        psi0 = math.atan2(d0r[0], d0r[2])
        psi1 = math.atan2(d1[0], d1[2])
        Ry = rot_matrix([0.0, 1.0, 0.0], math.degrees(psi1 - psi0))
        R = Ry @ Rx
        relL = P - c
        t_L = relL @ a
        radial_L = np.linalg.norm(relL - t_L[:, None] * a[None, :], axis=1)
        gate = ((1.0 - sstep(0.13, 0.22, radial_L))
                * sstep(-0.60, -0.47, t_L))
        distS = np.linalg.norm(P - S, axis=1)
        back_leak = ((P[:, 1] > 0.02) & (P[:, 2] > 1.12)
                     & (t_L < -0.44) & (distS > 0.09))
        gate = gate * (~back_leak)
        rel = P - S
        rot = rel @ R.T
        P = P + gate[:, None] * (rot - rel)

        E = S + UPPER_LEN * d1
        rel2 = P - E
        t2 = rel2 @ d1
        radial2 = np.linalg.norm(rel2 - t2[:, None] * d1[None, :], axis=1)
        wb = (sstep(0.235, 0.315, t2) * (1.0 - sstep(0.10, 0.16, radial2))
              * gate)
        Rb = rot_matrix([1.0, 0.0, 0.0], -ELBOW_BEND_DEG)
        rot2 = rel2 @ Rb.T
        P = P + wb[:, None] * (rot2 - rel2)

        d2 = Rb @ d1
        d2 = d2 / np.linalg.norm(d2)
        relF = P - E
        tF = relF @ d2
        perpF = relF - tF[:, None] * d2[None, :]
        gateF = (gate * sstep(0.00, 0.06, tF)
                 * (1.0 - sstep(0.10, 0.16,
                                np.linalg.norm(perpF, axis=1))))
        ang = np.radians(TWIST_DEG * sgn) * sstep(0.02, 0.26, tF)
        cos_a = np.cos(ang)[:, None]
        sin_a = np.sin(ang)[:, None]
        alongF = tF[:, None] * d2[None, :]
        twisted = (alongF + perpF * cos_a
                   + np.cross(d2[None, :], perpF) * sin_a)
        P = P + gateF[:, None] * (twisted - relF)

        # Axilla tuck: the skin web between the raised arm and the
        # torso (verts with intermediate gate weight in the armpit
        # box) ends up hanging as a loose petal once the arm is down.
        # Real skin folds that web UP into the armpit hollow; mimic it
        # by shrinking the mid-weight part of the sheet toward the
        # hollow point (attachments at gate ~0 and ~1 do not move, so
        # nothing tears).
        hollow = np.array([sgn * 0.175, -0.01, 1.26])
        mid = np.sin(np.pi * np.clip(gate, 0.0, 1.0))
        # Smooth box falloff on every bound: a hard box edge made the
        # displacement discontinuous and streaked surfaces that sample
        # this field.
        ax = np.abs(P_in[:, 0])
        box = (sstep(0.11, 0.15, ax) * (1.0 - sstep(0.27, 0.31, ax))
               * sstep(1.06, 1.10, P_in[:, 2])
               * (1.0 - sstep(1.27, 1.31, P_in[:, 2]))
               * sstep(-0.10, -0.07, P_in[:, 1])
               * (1.0 - sstep(0.05, 0.08, P_in[:, 1]))
               * (np.sign(P_in[:, 0]) == sgn))
        k = 0.45 * mid * box
        P = P + k[:, None] * (hollow[None, :] - P)
        fold_w = np.maximum(fold_w, mid * box)

    # Deflate the fold: a few kNN-Laplacian passes over the tucked
    # webbing only, so the folded sheet's spikes soften into a crease.
    idx = np.where(fold_w > 0.02)[0]
    if len(idx) > 12:
        Q = P[idx]
        d2 = ((Q[:, None, :] - Q[None, :, :]) ** 2).sum(axis=2)
        nn = np.argsort(d2, axis=1)[:, 1:7]
        for _ in range(3):
            avg = Q[nn].mean(axis=1)
            Q = Q + (0.5 * fold_w[idx])[:, None] * (avg - Q)
        P[idx] = Q

    return P
