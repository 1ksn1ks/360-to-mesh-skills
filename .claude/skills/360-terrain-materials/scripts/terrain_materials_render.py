#!/usr/bin/env python3
"""terrain_materials_render.py - QA renders of the classified ground zones with their materials.

    blender_client.py terrain_materials_render.py --port $BL_PORT -- zones.npz materials.json --out-dir DIR
        [--dem terrain/dem.npz] [--res 1600]

Builds one mesh from the zone label grid (a quad per classified cell, material `tm_<class>` per face),
heights from --dem when given (flat 0 otherwise), then renders: two eye-level views (~1.7 m) from
opposite corners of the extent under sun + Nishita sky (Standard view transform, color_mgmt.apply_qa_view),
and two top-down ortho maps of the whole zone grid: `zones_top.png` in the measured sRGB of each class as
flat emission - under the Standard view that reproduces the measured colour exactly, where a lit top view
overexposes it (sun 3.5 W/m2 plus sky clipped soil #996952 to a pale peach) - and `zones_top_debug.png`
in one strong false colour per class, so the zone split reads regardless of lighting or measured colour.
The grid is `zmap` (the classifier's smooth zone map) when zones.npz carries one, else `labels`.
Renders only - nothing is saved. numpy + bpy.
"""
import argparse
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STAGED = os.path.normpath(os.path.join(HERE, "..", "..", "360-staged-modelling", "scripts"))
sys.path.insert(0, STAGED)
sys.path.insert(0, HERE)

import color_mgmt                      # noqa: E402
import terrain_materials_lib as tmlib  # noqa: E402


def build_zone_mesh(z, mats, dem, builder=None):
    import bpy
    import numpy as np
    labels = z["zmap"] if "zmap" in z.files else z["labels"]
    x0, y0, G = float(z["x0"]), float(z["y0"]), float(z["G"])
    ny, nx = labels.shape
    names = list(mats.keys())
    verts, faces, fmat = [], [], []
    zs = None
    if dem is not None:
        d = np.load(dem)
        zs = d["dem"] if "dem" in d.files else None
    for iy in range(ny):
        for ix in range(nx):
            c = int(labels[iy, ix])
            if c < 0:
                continue
            xa, ya = x0 + ix * G, y0 + iy * G
            xb, yb = xa + G, ya + G
            if zs is not None:
                zz = float(zs[min(iy, zs.shape[0] - 1), min(ix, zs.shape[1] - 1)])
                if not math.isfinite(zz):
                    zz = 0.0
            else:
                zz = 0.0
            base = len(verts)
            verts += [(xa, ya, zz), (xb, ya, zz), (xb, yb, zz), (xa, yb, zz)]
            faces.append((base, base + 1, base + 2, base + 3))
            fmat.append(names.index(names[c]) if c < len(names) else 0)
    mesh = bpy.data.meshes.new("zones")
    mesh.from_pydata(verts, [], faces)
    build = builder or (lambda n, e: tmlib.build_material(n, e, 1.0))
    for nm in mats:
        mesh.materials.append(build(f"tm_{nm}", mats[nm]))
    for poly, mi in zip(mesh.polygons, fmat):
        poly.material_index = mi
    mesh.update()
    ob = bpy.data.objects.new("zones", mesh)
    bpy.context.scene.collection.objects.link(ob)
    return ob


FALSE_PALETTE = [(230, 25, 25), (25, 160, 25), (30, 70, 230), (240, 200, 20),
                 (230, 20, 200), (20, 200, 200), (240, 120, 20), (120, 60, 200)]


def _srgb_to_linear(c):
    import numpy as np
    c = np.asarray(c, float) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _debug_builder(name, entry):
    import bpy
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*_srgb_to_linear(entry["srgb"]), 1.0)
    em.inputs["Strength"].default_value = 1.0
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def render_flat_top(ob, out_dir, res, fname):
    """Top-down ortho of one zone mesh (its own flat materials), Standard view; every other mesh hidden."""
    import bpy
    import mathutils
    scene = bpy.context.scene
    bb = [ob.matrix_world @ v.co for v in ob.data.vertices]
    xs = [p.x for p in bb]
    ys = [p.y for p in bb]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    cam_data = bpy.data.cameras.new("cam_top")
    cam = bpy.data.objects.new("cam_top", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.location = (cx, cy, span * 1.2)
    d = mathutils.Vector((cx, cy, 0)) - mathutils.Vector(cam.location)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = span * 1.05
    scene.render.resolution_x = scene.render.resolution_y = res
    scene.render.image_settings.file_format = "PNG"
    hidden = [o for o in scene.objects if o.type == "MESH" and o is not ob]
    for o in hidden:
        o.hide_render = True
    snap = color_mgmt.snapshot_view(scene)
    color_mgmt.apply_qa_view(scene)
    path = os.path.join(out_dir, fname)
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    color_mgmt.restore_view(scene, snap)
    for o in hidden:
        o.hide_render = False
    print(f"terrain_materials_render: {path}")
    return path


def render_views(ob, out_dir, res):
    import bpy
    scene = bpy.context.scene
    bb = [ob.matrix_world @ v.co for v in ob.data.vertices]
    xs = [p.x for p in bb]
    ys = [p.y for p in bb]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 3.5
    sun_data.angle = math.radians(0.53)
    sun = bpy.data.objects.new("sun", sun_data)
    sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    scene.collection.objects.link(sun)
    world = scene.world or bpy.data.worlds.new("world")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    sky = nt.nodes.new("ShaderNodeTexSky")
    try:
        sky.sky_type = "NISHITA"
        sky.sun_elevation = math.radians(45)
    except (TypeError, AttributeError):
        pass
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 0.2
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    cam_data = bpy.data.cameras.new("cam")
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    scene.render.resolution_x = scene.render.resolution_y = res
    scene.render.image_settings.file_format = "PNG"
    snap = color_mgmt.snapshot_view(scene)
    color_mgmt.apply_qa_view(scene)
    import mathutils
    views = [("eye_a", (min(xs) + span * 0.05, min(ys) + span * 0.05, 1.7), (cx, cy, 0.5)),
             ("eye_b", (max(xs) - span * 0.05, max(ys) - span * 0.05, 1.7), (cx, cy, 0.5))]
    made = []
    for tag, loc, look in views:
        cam.location = loc
        d = mathutils.Vector(look) - mathutils.Vector(loc)
        cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
        cam.data.type = "PERSP"
        cam.data.lens = 28.0
        path = os.path.join(out_dir, f"zones_{tag}.png")
        scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        made.append(path)
        print(f"terrain_materials_render: {path}")
    color_mgmt.restore_view(scene, snap)
    return made


def main(argv=None):
    argv = list(sys.argv[sys.argv.index("--") + 1:]) if "--" in sys.argv else list(sys.argv[1:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zones")
    ap.add_argument("materials")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--dem", default="")
    ap.add_argument("--res", type=int, default=1600)
    a = ap.parse_args(argv)
    import bpy
    import json
    import numpy as np
    os.makedirs(a.out_dir, exist_ok=True)
    z = np.load(a.zones)
    mats = json.loads(open(a.materials, encoding="utf-8").read())
    ob = build_zone_mesh(z, mats, a.dem or None)
    render_views(ob, os.path.abspath(a.out_dir), a.res)
    meas_mats = {nm: {"srgb": mats[nm]["srgb"]} for nm in mats}
    ob_meas = build_zone_mesh(z, meas_mats, a.dem or None, builder=_debug_builder)
    render_flat_top(ob_meas, os.path.abspath(a.out_dir), a.res, "zones_top.png")
    debug_mats = {nm: {"srgb": FALSE_PALETTE[i % len(FALSE_PALETTE)]} for i, nm in enumerate(mats)}
    dbg = build_zone_mesh(z, debug_mats, a.dem or None, builder=_debug_builder)
    render_flat_top(dbg, os.path.abspath(a.out_dir), a.res, "zones_top_debug.png")
    return 0


if __name__ == "__main__":
    rc = main()
    if rc:
        sys.exit(rc)