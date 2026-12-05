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

Before export, three finishing steps run on the generated model:

- Skin: the makeskin material is flat out of the box (uniform roughness
  0.7, no subsurface scattering, no surface detail beyond the diffuse
  texture). enhance_skin() adds subsurface scattering and a roughness
  variation that is baked into an image so it survives the GLB export
  as a roughness map.
- Hair: the mhclo hair is a stack of coarse cards; where the cards
  overlap, their ledges shade as concentric bands. smooth_hair_cards()
  subdivides the cards and relaxes them into one surface (the
  silhouette edges - hairline and tips - are frozen so the authored
  outline survives), then adds a soft sheen.

  One exporter trap applies to both: do NOT wire a Bump node into these
  materials. The glTF exporter turns a bump fed by the diffuse image
  into a normalTexture that reuses the diffuse image itself, which
  shades as garbage (black, glossy patches) in every glTF viewer.
- Pose: unless pose="apose" is requested, the rigid A-pose is relaxed
  into a natural standing pose by the deformation field in
  human_pose.py, applied to the evaluated (baked) body mesh - MPFB
  shape keys do not follow edits of the Basis mesh, so the evaluated
  shape has to be baked before any vertex is moved.

On success it prints one line "HUMAN_OK " followed by a JSON object with
the exported height in metres and the exported object names. Any failure
raises, which makes Blender exit non-zero and leaves no GLB behind.
"""
import importlib
import json
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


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


# ---------------------------------------------------------------------------
# Skin finishing
# ---------------------------------------------------------------------------

def _box_blur(arr, radius):
    """Separable box blur of a 2D float array (edge-padded, via cumsum)."""
    import numpy as np

    def blur_axis(a, axis):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (radius, radius)
        padded = np.pad(a, pad, mode="edge")
        csum = np.cumsum(padded, axis=axis)
        zero = np.zeros_like(np.take(csum, [0], axis=axis))
        csum = np.concatenate([zero, csum], axis=axis)
        n = a.shape[axis]
        lo = [slice(None), slice(None)]
        hi = [slice(None), slice(None)]
        lo[axis] = slice(0, n)
        hi[axis] = slice(2 * radius + 1, 2 * radius + 1 + n)
        return (csum[tuple(hi)] - csum[tuple(lo)]) / float(2 * radius + 1)

    return blur_axis(blur_axis(arr, 0), 1)


def _roughness_variation_image(name, base=0.55, spread=0.11, size=1024,
                               seed=7):
    """Bake a mottled roughness map (in UV space) for the skin.

    Skin roughness is not uniform: oily zones shine more than dry ones.
    A single scalar makes the whole body read as the same plastic. The
    variation is baked into an image (low-frequency mottling plus a fine
    grain) so the glTF exporter carries it into the GLB as a roughness
    map instead of dropping a procedural node setup.
    """
    import numpy as np

    rng = np.random.default_rng(seed)
    cell = 16
    grid = rng.random((size // cell + 2, size // cell + 2)).astype(np.float32)
    for _ in range(3):
        g = np.pad(grid, 1, mode="edge")
        grid = (g[:-2, :-2] + g[:-2, 1:-1] + g[:-2, 2:]
                + g[1:-1, :-2] + g[1:-1, 1:-1] + g[1:-1, 2:]
                + g[2:, :-2] + g[2:, 1:-1] + g[2:, 2:]) / 9.0
    noise = np.repeat(np.repeat(grid, cell, axis=0), cell, axis=1)
    noise = _box_blur(noise[:size, :size], 12)
    grain = rng.random((size, size)).astype(np.float32)
    grain = (grain + np.roll(grain, 1, 0) + np.roll(grain, 1, 1)
             + np.roll(np.roll(grain, 1, 0), 1, 1)) / 4.0
    field = 0.75 * noise + 0.25 * grain
    rough = np.clip(base + (field - field.mean()) * spread * 2.0,
                    0.25, 0.85).astype(np.float32)
    img = bpy.data.images.new(name, size, size, alpha=False)
    # The colour space must be set BEFORE the pixels are filled:
    # changing it afterwards discards the pixel buffer (verified by
    # probe - the exported map came out empty and the skin rendered
    # with roughness 0, i.e. as a mirror).
    img.colorspace_settings.name = "Non-Color"
    px = np.empty((size, size, 4), dtype=np.float32)
    # glTF metallicRoughnessTexture reads roughness from the GREEN
    # channel and metalness from the BLUE channel: blue must stay 0 or
    # the exported skin turns half-metal. Red is unused by the format.
    px[..., 0] = 1.0
    px[..., 1] = rough
    px[..., 2] = 0.0
    px[..., 3] = 1.0
    img.pixels.foreach_set(px.reshape(-1))
    img.update()
    return img


def enhance_skin(human):
    """Give the makeskin materials a less flat, more skin-like response.

    - subsurface scattering (weight 0.35, skin-like radius) so light
      bleeds warmly under the surface instead of stopping at it;
    - roughness variation from a baked image (see above) around 0.55
      instead of the stock uniform 0.7.
    Fingernails/toenails keep a glossier, non-scattering finish.
    No bump node: the glTF exporter would turn it into a normalTexture
    reusing the diffuse image, which corrupts the exported shading.
    """
    rough_img = None
    for slot in human.data.materials:
        if slot is None or not slot.use_nodes:
            continue
        nt = slot.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"),
                    None)
        if bsdf is None:
            continue
        nails = "nails" in slot.name
        if "Subsurface Weight" in bsdf.inputs:
            bsdf.inputs["Subsurface Weight"].default_value = \
                0.0 if nails else 0.35
        if "Subsurface Radius" in bsdf.inputs:
            bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.45, 0.25)
        if rough_img is None:
            rough_img = _roughness_variation_image("skinRoughnessVariation")
        rtex = nt.nodes.new("ShaderNodeTexImage")
        rtex.image = rough_img
        rtex.label = "roughness variation"
        nt.links.new(rtex.outputs["Color"], bsdf.inputs["Roughness"])
    print("SKIN ENHANCED on", human.name)


# ---------------------------------------------------------------------------
# Hair finishing
# ---------------------------------------------------------------------------

def _hair_sheen(mat):
    """Add a soft sheen to the hair material.

    No bump node: the glTF exporter would turn a bump fed by the
    diffuse image into a normalTexture reusing that image, which
    shades as garbage in the exported GLB.
    """
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return
    for key, val in (("Sheen Weight", 0.3), ("Sheen Roughness", 0.45),
                     ("Sheen Color", (0.32, 0.27, 0.24, 1.0))):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = val
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.35
    print("HAIR SHEEN applied on", mat.name)


def _subdivide_relax_hair(obj, levels=2, radius=0.007, factor=0.5,
                          iterations=4):
    """Subdivide the hair cards, then relax them into one wavy surface.

    The cards are too coarsely tessellated across their width for a
    plain relax to bend them. After subdivision, interior vertices are
    pulled towards the spatial average of all nearby hair vertices
    (other shells included), which levels the ledges where cards stack
    - those ledges are what shades as concentric bands. Vertices on the
    outer silhouette (hairline, outline, tips: boundary vertices with
    no other shell nearby) plus a thin front strip and the bottom tips
    are frozen, with a two-ring dilation, so the authored outline
    survives.
    """
    import mathutils

    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    mod = obj.modifiers.new("hairSub", "SUBSURF")
    mod.subdivision_type = "SIMPLE"
    mod.levels = levels
    bpy.ops.object.modifier_apply(modifier=mod.name)
    obj.select_set(False)
    me = obj.data

    # connected components (shells) via union-find over edges
    parent = list(range(len(me.vertices)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    edge_use = {}
    for p in me.polygons:
        vs = list(p.vertices)
        for i in range(len(vs)):
            a, b = vs[i], vs[(i + 1) % len(vs)]
            key = (a, b) if a < b else (b, a)
            edge_use[key] = edge_use.get(key, 0) + 1
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
    comp = [find(i) for i in range(len(me.vertices))]
    n_comp = len(set(comp))
    boundary = set()
    for (a, b), used in edge_use.items():
        if used == 1:
            boundary.add(a)
            boundary.add(b)
    # classify boundary vertices: shingle rim (other shell close) vs
    # silhouette (nothing nearby)
    kd_all = mathutils.kdtree.KDTree(len(me.vertices))
    for i, v in enumerate(me.vertices):
        kd_all.insert(v.co, i)
    kd_all.balance()
    frozen = set()
    for i in boundary:
        near = kd_all.find_range(me.vertices[i].co, 0.006)
        if not any(comp[j] != comp[i] for _c, j, _d in near):
            frozen.add(i)
    # position-based protection: only the thin front strip (the fringe
    # edge itself) and the bottom tips are frozen even where other
    # shells sit nearby. A wider front/upper freeze protects the
    # hairline but also freezes the visible crown, and the bands return.
    ys = [v.co.y for v in me.vertices]
    zs = [v.co.z for v in me.vertices]
    ymin, ymax = min(ys), max(ys)
    zmin, zmax = min(zs), max(zs)
    y_front = ymin + 0.12 * (ymax - ymin)
    z_tips = zmin + 0.10 * (zmax - zmin)
    for i in boundary:
        co = me.vertices[i].co
        if co.y < y_front or co.z < z_tips:
            frozen.add(i)
    # dilate the frozen set by two edge rings
    adj = {}
    for (a, b) in edge_use:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    for _ in range(2):
        ring = set()
        for i in frozen:
            ring.update(adj.get(i, ()))
        frozen |= ring
    print("HAIR SUBDIV+RELAX comps", n_comp, "boundary", len(boundary),
          "frozen", len(frozen), "verts", len(me.vertices))

    free = [i for i in range(len(me.vertices)) if i not in frozen]
    for _ in range(iterations):
        kd = mathutils.kdtree.KDTree(len(me.vertices))
        for i, v in enumerate(me.vertices):
            kd.insert(v.co, i)
        kd.balance()
        new = {}
        for i in free:
            v = me.vertices[i]
            acc = mathutils.Vector((0.0, 0.0, 0.0))
            n = 0
            for co, j, _d in kd.find_range(v.co, radius):
                if j != i:
                    acc += co
                    n += 1
            if n:
                new[i] = v.co.lerp(acc / n, factor)
        for i, co in new.items():
            me.vertices[i].co = co
    me.update()
    print("HAIR SUBDIV+RELAX done r", radius, "f", factor,
          "it", iterations)


def smooth_hair_cards(hair_obj):
    """Relax the stacked hair cards into one surface (see module docs).

    MPFB leaves a subsurf modifier on the hair, but the glTF exporter
    does not apply it on export, so the exported geometry is the raw
    card mesh. Drop the modifier stack and treat exactly the geometry
    that gets exported.
    """
    for mod in list(hair_obj.modifiers):
        hair_obj.modifiers.remove(mod)
    _subdivide_relax_hair(hair_obj)
    for slot in hair_obj.data.materials:
        if slot is not None and slot.use_nodes:
            _hair_sheen(slot)
    for poly in hair_obj.data.polygons:
        poly.use_smooth = True


# ---------------------------------------------------------------------------
# Pose
# ---------------------------------------------------------------------------

def apply_natural_pose(human):
    """Relax the A-pose into a natural standing pose (human_pose field).

    The evaluated mesh is baked first: MPFB shape keys do not follow
    edits of the Basis mesh, so moving Basis vertices would change
    nothing in the exported shape. Positions are normalised into the
    field's reference frame (a body REFERENCE_HEIGHT tall standing on
    z=0), the field is applied there, and the result is scaled back.
    Only the body mesh is posed; hair and face parts sit in the head
    region, where every field has zero weight.
    """
    import numpy as np

    import human_pose

    dg = bpy.context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(human.evaluated_get(dg))
    human.data = baked
    count = len(baked.vertices)
    verts = np.empty(count * 3, dtype=np.float64)
    baked.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    matrix = np.array(human.matrix_world, dtype=np.float64)
    world = verts @ matrix[:3, :3].T + matrix[:3, 3]
    z0 = float(world[:, 2].min())
    height = float(world[:, 2].max() - z0)
    scale = height / human_pose.REFERENCE_HEIGHT
    floor = np.array([0.0, 0.0, z0])
    normalised = (world - floor) / scale
    axes, centroids = human_pose.compute_landmarks(normalised)
    posed = human_pose.apply_pose(normalised, axes, centroids)
    world = posed * scale + floor
    inv = np.linalg.inv(matrix)
    local = world @ inv[:3, :3].T + inv[:3, 3]
    baked.vertices.foreach_set("co", local.reshape(-1).astype(np.float32))
    baked.update()
    bpy.context.view_layer.objects.active = human
    human.select_set(True)
    try:
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    except Exception as exc:  # noqa: BLE001 - normals fall back to smooth
        print("split normals clear failed:", exc)
    for poly in baked.polygons:
        poly.use_smooth = True
    print("POSE APPLIED natural, height", round(height, 3))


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
    enhance_skin(human)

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
            smooth_hair_cards(hair_obj)
            exported.append(hair_obj)
    exported += [o for o in bpy.data.objects if o.name.startswith("Human.")]

    # Only now, with every asset equipped and fitted, strip the helper
    # geometry so the exported GLB is the body itself (see delete_helpers).
    # Doing this before fitting an asset breaks the fit: mhclo assets are
    # fitted against the helper geometry, and without it they export in raw
    # MakeHuman coordinates (roughly 10x too large).
    delete_helpers(human, TargetService)

    if params.get("pose", "natural") == "natural":
        apply_natural_pose(human)

    bpy.ops.object.select_all(action="DESELECT")
    for obj in exported:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=out_glb, export_format="GLB",
                              use_selection=True)

    dims = human.dimensions
    info = {
        "source": "mpfb",
        "height_m": round(float(dims.z), 4),
        "pose": params.get("pose", "natural"),
        "objects": sorted(o.name for o in exported),
    }
    print("HUMAN_OK " + json.dumps(info))


if __name__ == "__main__":
    main()
