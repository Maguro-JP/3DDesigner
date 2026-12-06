"""Blender-side builder for MPFB human figures (run inside Blender).

This script is executed by figure_human.build_human_figure() as:

    blender --background --factory-startup \
        --python blender_human_build.py -- PARAMS.json OUTPUT.glb

It enables the MPFB add-on, creates a human from the MakeHuman body model,
applies the macro parameters and bundled face targets, attaches eyes,
eyebrows, eyelashes, skin and (optionally) hair, then exports a GLB.

Unlike figure_loft (which ESTIMATES depth and the back from one silhouette),
the body here is generated from the MPFB human model itself, so the whole
body - front, sides and back - is real model geometry.

On success it prints one line "HUMAN_OK " followed by a JSON object with the
exported height in metres and the exported object names. Any failure raises,
which makes Blender exit non-zero and leaves no GLB behind.
"""
import importlib
import json
import math
import os
import sys

# bpy is imported inside main()/delete_helpers() so this module can be
# imported (and its parameter validation tested) outside Blender.


def dynamic_import(absolute_package_str, key):
    for amod in sys.modules:
        if amod.endswith(absolute_package_str):
            mpfb_mod = importlib.import_module(amod)
            if not hasattr(mpfb_mod, key):
                raise AttributeError(f"Module {amod} does not have attribute {key}")
            return getattr(mpfb_mod, key)
    raise ValueError(f"No module found with name ending in {absolute_package_str}")


MACRO_PROPS = ("gender", "age", "muscle", "weight", "height", "proportions",
               "caucasian", "african", "asian", "cupsize", "firmness")

# Subtle face shaping from the bundled MPFB targets (same set the standalone
# figure build used; weights are fixed so the face stays natural).
FACE_TARGETS = [
    ("head/head-oval.target.gz", 0.30),
    ("cheek/l-cheek-bones-incr.target.gz", 0.30),
    ("cheek/r-cheek-bones-incr.target.gz", 0.30),
    ("chin/chin-width-decr.target.gz", 0.20),
    ("nose/nose-volume-decr.target.gz", 0.12),
]

# hair choice -> mhclo file name inside the MPFB "hair" asset folder.
HAIR_FILES = {
    "long": "long01.mhclo",
    "bob": "bob01.mhclo",
    "short": "short01.mhclo",
}

HAIR_CHOICES = tuple(HAIR_FILES) + ("none",)


def validate_params(params):
    """Check the parameter JSON before anything touches MPFB.

    figure_human.validate_options is the normal gate, but this script is
    also run standalone, so it must not trust its input file: an unknown
    hair choice used to surface as a bare KeyError, and macro values were
    passed through with no range or finiteness check (Python's json.load
    even accepts NaN/Infinity literals). Raises RuntimeError with the
    reason; Blender then exits non-zero, as the module docstring states.
    """
    if not isinstance(params, dict):
        raise RuntimeError("params JSON must be an object")
    for key in MACRO_PROPS:
        if key not in params:
            continue
        value = params[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuntimeError(f"macro parameter {key} must be a number")
        if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
            raise RuntimeError(
                f"macro parameter {key} must be a finite number in 0..1")
    ethnicity_total = sum(float(params.get(key, 0.0)) for key in
                          ("caucasian", "african", "asian"))
    if ethnicity_total > 1.0 + 1e-9:
        raise RuntimeError(
            "caucasian + african + asian must not exceed 1")
    hair = params.get("hair", "long")
    if hair not in HAIR_CHOICES:
        raise RuntimeError(
            f"hair must be one of {', '.join(HAIR_CHOICES)} (got {hair!r})")
    return params


def skin_asset_name(params):
    """MPFB skin asset matching the requested gender/age/ethnicity mix.

    MPFB ships skins named ``<age band>_<ethnicity>_<sex>.mhmat``. The
    ethnicity is the dominant macro of the three, the sex follows the
    gender macro, and the age band is a coarse split of the age macro
    (young below 0.6, middleage below 0.85, old above) — the default
    parameters (age 0.52) therefore keep the historical young skin.
    """
    gender = float(params.get("gender", 1.0))
    age = float(params.get("age", 0.52))
    mix = {key: float(params.get(key, 0.0))
           for key in ("caucasian", "african", "asian")}
    ethnicity = max(mix, key=mix.get) if any(mix.values()) else "caucasian"
    band = "young" if age < 0.6 else "middleage" if age < 0.85 else "old"
    sex = "female" if gender >= 0.5 else "male"
    return f"{band}_{ethnicity}_{sex}.mhmat"


def delete_helpers(basemesh, TargetService):
    """Remove MakeHuman helper geometry from the basemesh before export.

    create_human() only HIDES the helpers (skirt/hair/joint helper meshes)
    behind a MASK modifier, and the glTF exporter does not apply that
    modifier on a mesh with shape keys - so without this step the exported
    GLB contains the helpers as a fused skirt cone, face cards and joint
    cubes. This mirrors MPFB's own delete-helpers operator: delete the
    HelperGeometry and JointCubes vertex groups, drop the mask modifier,
    then reapply the detail targets.
    """
    import bpy
    bpy.ops.object.mode_set(mode="OBJECT", toggle=False)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = basemesh
    basemesh.select_set(True)
    for needle in ("HelperGeometry", "JointCubes"):
        group_idx = None
        for group in basemesh.vertex_groups:
            if needle in group.name:
                group_idx = group.index
                break  # first match wins; keeping the last was arbitrary
        if group_idx is None:
            continue
        for vertex in basemesh.data.vertices:
            vertex.select = any(g.group == group_idx for g in vertex.groups)
        bpy.ops.object.mode_set(mode="EDIT", toggle=False)
        bpy.ops.mesh.delete(type="VERT")
        bpy.ops.object.mode_set(mode="OBJECT", toggle=False)
    for modifier in list(basemesh.modifiers):
        if modifier.type == "MASK" and modifier.vertex_group == "body":
            basemesh.modifiers.remove(modifier)
    if TargetService.has_any_shapekey(basemesh):
        TargetService.reapply_all_details(basemesh)
    basemesh.select_set(False)


def main():
    import bpy
    if "--" not in sys.argv:
        raise RuntimeError(
            "usage: blender --python blender_human_build.py -- "
            "PARAMS.json OUTPUT.glb")
    argv = sys.argv[sys.argv.index("--") + 1:]
    if len(argv) < 2:
        raise RuntimeError(
            "usage: blender --python blender_human_build.py -- "
            "PARAMS.json OUTPUT.glb")
    params_path, out_glb = argv[0], argv[1]
    with open(params_path, encoding="utf-8") as fh:
        params = validate_params(json.load(fh))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module="bl_ext.user_default.mpfb")

    HumanService = dynamic_import("mpfb.services.humanservice", "HumanService")
    TargetService = dynamic_import("mpfb.services.targetservice", "TargetService")
    HumanObjectProperties = dynamic_import(
        "mpfb.entities.objectproperties", "HumanObjectProperties")
    AssetService = dynamic_import("mpfb.services.assetservice", "AssetService")
    LocationService = dynamic_import(
        "mpfb.services.locationservice", "LocationService")

    human = HumanService.create_human()
    for key in MACRO_PROPS:
        if key in params:
            HumanObjectProperties.set_value(key, float(params[key]),
                                            entity_reference=human)
    TargetService.reapply_macro_details(human)

    troot = LocationService.get_mpfb_data("targets")
    missing_targets = []
    for rel, weight in FACE_TARGETS:
        path = os.path.join(troot, rel)
        if os.path.exists(path):
            TargetService.load_target(human, path, weight=weight)
        else:
            missing_targets.append(rel)
    if len(missing_targets) == len(FACE_TARGETS):
        # Face shaping is part of what this build promises; with every
        # target missing the result would silently be a different face.
        raise RuntimeError(
            "no MPFB face targets found under " + str(troot))
    if missing_targets:
        print("FACE_TARGETS_MISSING " + ", ".join(missing_targets))

    for subdir, fname, atype in [
        ("eyes", "low-poly.mhclo", "Eyes"),
        ("eyebrows", "eyebrow001.mhclo", "Eyebrows"),
        ("eyelashes", "eyelashes01.mhclo", "Eyelashes"),
    ]:
        path = AssetService.find_asset_absolute_path(fname, asset_subdir=subdir)
        if path is None:
            raise RuntimeError(f"MPFB asset not found: {fname}")
        HumanService.add_mhclo_asset(path, human, asset_type=atype)

    skin_name = skin_asset_name(params)
    mhmat = AssetService.find_asset_absolute_path(
        skin_name, asset_subdir="skins")
    if mhmat is None and skin_name != "young_caucasian_female.mhmat":
        # Older MPFB installs may carry fewer skins; fall back to the
        # historical default rather than failing the whole build.
        mhmat = AssetService.find_asset_absolute_path(
            "young_caucasian_female.mhmat", asset_subdir="skins")
        skin_name = "young_caucasian_female.mhmat"
    if mhmat is None:
        raise RuntimeError("MPFB skin asset not found")
    HumanService.set_character_skin(mhmat, human, skin_type="MAKESKIN")

    exported = [human]
    hair_choice = params.get("hair", "long")
    if hair_choice != "none":
        hair_file = HAIR_FILES[hair_choice]
        hair_path = AssetService.find_asset_absolute_path(
            hair_file, asset_subdir="hair")
        if hair_path is None:
            raise RuntimeError(f"MPFB hair asset not found: {hair_file}")
        hair_obj = HumanService.add_mhclo_asset(hair_path, human,
                                                asset_type="Hair")
        if hair_obj is not None:
            exported.append(hair_obj)
    exported += [o for o in bpy.data.objects if o.name.startswith("Human.")]

    # Only now, with every asset equipped and fitted, strip the helper
    # geometry so the exported GLB is the body itself (see delete_helpers).
    # Doing this before fitting an asset breaks the fit: mhclo assets are
    # fitted against the helper geometry, and without it they export in raw
    # MakeHuman coordinates (roughly 10x too large).
    delete_helpers(human, TargetService)

    bpy.ops.object.select_all(action="DESELECT")
    for obj in exported:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=out_glb, export_format="GLB",
                              use_selection=True)

    dims = human.dimensions
    if not math.isfinite(float(dims.z)) or float(dims.z) <= 0:
        raise RuntimeError(f"generated human has invalid height: {dims.z}")
    info = {
        "source": "mpfb",
        "height_m": round(float(dims.z), 4),
        "skin": skin_name,
        "objects": sorted(o.name for o in exported),
    }
    print("HUMAN_OK " + json.dumps(info))


if __name__ == "__main__":
    main()
