#!/usr/bin/env python3
"""terrain_materials_render.py - QA renders of the classified ground zones with their materials.

    blender_client.py terrain_materials_render.py --port $BL_PORT -- zones.npz materials.json --out-dir DIR
        [--dem terrain/dem.npz] [--res 1600]

Builds one mesh from the zone label grid (a quad per classified cell, material `tm_<class>` per face),
heights from --dem when given (flat 0 otherwise), then renders: one top-down ortho view of the whole
zone map and two eye-level views (~1.7 m) from opposite corners of the extent, looking across the
zones. Sun + Nishita sky, Standard view transform (color_mgmt.apply_qa_view), like the library preview.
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


def build_zone_mesh(z, mats, dem):
    import bpy
    import numpy as np
    labels = z["labels"]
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
    for nm in mats:
        mesh.materials.append(tmlib.build_material(f"tm_{nm}", mats[nm], 1.0))
    for poly, mi in zip(mesh.polygons, fmat):
        poly.material_index = mi
    mesh.update()
    ob = bpy.data.objects.new("zones", mesh)
    bpy.context.scene.collection.objects.link(ob)
    return ob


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
    views = [("top", (cx, cy, span * 1.2), (cx, cy, 0), "ORTHO", span * 1.05),
             ("eye_a", (min(xs) + span * 0.05, min(ys) + span * 0.05, 1.7), (cx, cy, 0.5), "PERSP", None),
             ("eye_b", (max(xs) - span * 0.05, max(ys) - span * 0.05, 1.7), (cx, cy, 0.5), "PERSP", None)]
    made = []
    for tag, loc, look, kind, ortho in views:
        cam.location = loc
        d = mathutils.Vector(look) - mathutils.Vector(loc)
        cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
        if kind == "ORTHO":
            cam.data.type = "ORTHO"
            cam.data.ortho_scale = ortho
        else:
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
    import bpy  # noqa: F401  (fails fast outside Blender)
    import json
    import numpy as np
    os.makedirs(a.out_dir, exist_ok=True)
    z = np.load(a.zones)
    mats = json.loads(open(a.materials, encoding="utf-8").read())
    ob = build_zone_mesh(z, mats, a.dem or None)
    render_views(ob, os.path.abspath(a.out_dir), a.res)
    return 0


if __name__ == "__main__":
    rc = main()
    if rc:
        sys.exit(rc)