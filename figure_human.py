"""Human figure generation from the MPFB body model, driven through Blender.

This is the second figure route next to figure_loft:

- figure_loft builds a mesh from ONE front silhouette. Its depth and back
  are an ESTIMATE (elliptical cross-sections), not a measurement.
- figure_human generates the body from the MPFB (MakeHuman) human model
  itself, running Blender headless. The result is real model geometry on
  every side - front, sides and back - with eyes, brows, lashes, skin and
  hair attached. Nothing is inferred from an image.

The generation needs a local Blender install with the MPFB add-on and its
system assets. Blender is located the same way the Blender job harness does
it: $BLENDER_BIN first, then the newest ~/workspace/blender/blender-*/
directory, then a "blender" on PATH. When Blender or MPFB is missing the
build raises HumanFigureError with that reason instead of guessing.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_SCRIPT = ROOT / "blender_human_build.py"
DEFAULT_TIMEOUT = 900

# Macro parameters of the MPFB human, each a 0..1 slider.
MACRO_RANGES = {
    "gender": (0.0, 1.0),      # 0 = male, 1 = female
    "age": (0.0, 1.0),
    "muscle": (0.0, 1.0),
    "weight": (0.0, 1.0),
    "height": (0.0, 1.0),
    "proportions": (0.0, 1.0),
    "cupsize": (0.0, 1.0),
    "firmness": (0.0, 1.0),
    "caucasian": (0.0, 1.0),
    "african": (0.0, 1.0),
    "asian": (0.0, 1.0),
}

# The three ethnicity macros are weights of one mix: together they may
# not exceed 1, or the mix MPFB receives is meaningless.
ETHNICITY_KEYS = ("caucasian", "african", "asian")

DEFAULTS = {
    "gender": 1.0,
    "age": 0.52,
    "muscle": 0.52,
    "weight": 0.42,
    "height": 0.55,
    "proportions": 0.5,
    "caucasian": 1.0,
    "african": 0.0,
    "asian": 0.0,
    "cupsize": 0.55,
    "firmness": 0.55,
    "hair": "long",
}

HAIR_CHOICES = ("long", "bob", "short", "none")


class HumanFigureError(ValueError):
    """Raised when a human figure cannot be generated."""


def find_blender() -> str | None:
    """Locate the Blender binary, or None when no install is found."""
    env = os.environ.get("BLENDER_BIN")
    if env and Path(env).is_file() and os.access(env, os.X_OK):
        return env
    # A stale BLENDER_BIN must not end the search: fall through to the
    # remaining candidates, as the module docstring promises.
    candidates = sorted(
        glob.glob(str(Path.home() / "workspace" / "blender" / "blender-*" / "blender")))
    if candidates:
        return candidates[-1]
    return shutil.which("blender")


def mpfb_data_present() -> bool:
    """Best-effort check that MPFB's downloaded assets exist on this machine."""
    # Any Blender version's config directory counts; pinning one version
    # would silently report "no assets" after a Blender upgrade.
    pattern = str(Path.home() / ".config" / "blender" / "*" / "extensions"
                  / ".user" / "user_default" / "mpfb" / "data"
                  / "hair" / "long01" / "long01.mhclo")
    return any(Path(p).is_file() for p in glob.glob(pattern))


def validate_options(options) -> dict:
    """Normalise user options to the parameter dict the builder consumes.

    Every macro parameter is a number inside its 0..1 range; hair must be
    one of HAIR_CHOICES. Anything else raises HumanFigureError so the API
    can answer 400 instead of passing junk into Blender.
    """
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise HumanFigureError("options must be an object")
    unknown = sorted(set(options) - set(DEFAULTS))
    if unknown:
        raise HumanFigureError(f"unknown option(s): {', '.join(unknown)}")
    params = dict(DEFAULTS)
    for key, value in options.items():
        if key == "hair":
            if value not in HAIR_CHOICES:
                raise HumanFigureError(
                    f"hair must be one of {', '.join(HAIR_CHOICES)}")
            params[key] = value
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise HumanFigureError(f"{key} must be a number")
        lo, hi = MACRO_RANGES[key]
        if not lo <= float(value) <= hi:
            raise HumanFigureError(f"{key} must be between {lo} and {hi}")
        params[key] = float(value)
    ethnicity_total = sum(params[key] for key in ETHNICITY_KEYS)
    if ethnicity_total > 1.0 + 1e-9:
        raise HumanFigureError(
            "caucasian + african + asian must not exceed 1 "
            f"(got {ethnicity_total:.3f})")
    return params


def build_human_figure(options=None, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Generate one human figure and return {"glb": bytes, "info": {...}}.

    Runs Blender headless with blender_human_build.py. Raises
    HumanFigureError when Blender or MPFB is unavailable, when Blender
    fails, or when it produces no GLB.
    """
    if (not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or timeout <= 0):
        raise HumanFigureError("timeout must be a positive number of seconds")
    params = validate_options(options)
    blender = find_blender()
    if blender is None:
        raise HumanFigureError(
            "Blender binary not found (set BLENDER_BIN or install Blender "
            "under ~/workspace/blender/)")
    if not BUILD_SCRIPT.is_file():
        raise HumanFigureError(f"builder script missing: {BUILD_SCRIPT}")
    with tempfile.TemporaryDirectory(prefix="designer3d-human-") as tmp:
        params_path = Path(tmp) / "params.json"
        out_glb = Path(tmp) / "human-figure.glb"
        params_path.write_text(json.dumps(params), encoding="utf-8")
        try:
            proc = subprocess.run(
                [blender, "--background", "--factory-startup",
                 "--python", str(BUILD_SCRIPT), "--",
                 str(params_path), str(out_glb)],
                capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise HumanFigureError(
                f"Blender did not finish within {timeout} seconds") from exc
        info = None
        for line in proc.stdout.splitlines():
            if line.startswith("HUMAN_OK "):
                try:
                    info = json.loads(line[len("HUMAN_OK "):])
                except json.JSONDecodeError as exc:
                    raise HumanFigureError(
                        "Blender reported success with a malformed "
                        f"HUMAN_OK line: {exc}") from exc
        if proc.returncode != 0 or info is None or not out_glb.is_file():
            tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-15:])
            raise HumanFigureError(
                "Blender/MPFB figure generation failed "
                f"(exit {proc.returncode}):\n{tail}")
        return {"glb": out_glb.read_bytes(), "info": info}
