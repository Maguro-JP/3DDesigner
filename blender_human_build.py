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
import os
import sys

import bpy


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
    bpy.ops.object.mode_set(mode="OBJECT", toggle=False)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = basemesh
    basemesh.select_set(True)
    for needle in ("HelperGeometry", "JointCubes"):
        group_idx = None
        for group in basemesh.vertex_groups:
            if needle in group.name:
                group_idx = group.index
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
    argv = sys.argv[sys.argv.index("--") + 1:]
    params_path, out_glb = argv[0], argv[1]
    with open(params_path, encoding="utf-8") as fh:
        params = json.load(fh)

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
    for rel, weight in FACE_TARGETS:
        path = os.path.join(troot, rel)
        if os.path.exists(path):
            TargetService.load_target(human, path, weight=weight)

    for subdir, fname, atype in [
        ("eyes", "low-poly.mhclo", "Eyes"),
        ("eyebrows", "eyebrow001.mhclo", "Eyebrows"),
        ("eyelashes", "eyelashes01.mhclo", "Eyelashes"),
    ]:
        path = AssetService.find_asset_absolute_path(fname, asset_subdir=subdir)
        if path is None:
            raise RuntimeError(f"MPFB asset not found: {fname}")
        HumanService.add_mhclo_asset(path, human, asset_type=atype)

    mhmat = AssetService.find_asset_absolute_path(
        "young_caucasian_female.mhmat", asset_subdir="skins")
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
    info = {
        "source": "mpfb",
        "height_m": round(float(dims.z), 4),
        "objects": sorted(o.name for o in exported),
    }
    print("HUMAN_OK " + json.dumps(info))


if __name__ == "__main__":
    main()
