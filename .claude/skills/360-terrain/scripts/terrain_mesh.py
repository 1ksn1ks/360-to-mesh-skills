#!/usr/bin/env python3
"""terrain_mesh.py - TERRAIN stage step 4: the game-ready terrain mesh from the DTM grid. Run in Blender.

    blender -b --python terrain_mesh.py -- --dem terrain/dem.npz [--bases terrain/bases.json]
            [--color-json terrain/ground_material.json] [--max-tris 150000] [--planar-angle 5]
            [--pad-fix] [--pad-margin 1.5] [--out terrain/terrain.blend]

The grid becomes one mesh over the COVERED cells only (where the drone data exists - nothing is
invented outside it): a vertex per covered cell, a quad per 2x2 block of covered cells.
--pad-fix (--bases): under each footprint box the terrain is set to the building's base height and
blended back to the DTM over --pad-margin metres, so the terrain meets the building base (no
floating, no buried walls) where the interpolation drifted.
Triangles: planar decimation (--planar-angle degrees) collapses the flat areas first, then a
collapse decimate fits --max-tris. Clean PBR material "Terrain_Ground": --color-json (measured
sRGB + roughness/metallic, e.g. terrain_color.py's output) through color_mgmt.apply_measured_color,
else a neutral default; never a photo texture.
Out: a versioned .blend (never overwritten) with collection "Terrain" holding object "Terrain".
Prints vertices/faces/triangles and the material. Runs under Blender (numpy only).
"""
import argparse
import json
import math
import os
import re
import sys


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dem", required=True)
    ap.add_argument("--bases", default="")
    ap.add_argument("--color-json", default="")
    ap.add_argument("--max-tris", type=int, default=150000)
    ap.add_argument("--planar-angle", type=float, default=5.0, help="planar decimate angle (deg)")
    ap.add_argument("--pad-fix", action="store_true", help="flatten the terrain to each footprint base height")
    ap.add_argument("--pad-margin", type=float, default=1.5, help="pad blend margin outside the box (m)")
    ap.add_argument("--out", required=True)
    return ap.parse_args(argv)


def versioned(path):
    """never overwrite: bump the trailing _vN, or add _v1."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    m = re.search(r"_v(\d+)$", root)
    base, n = (root[:m.start()], int(m.group(1)) + 1) if m else (root, 1)
    while os.path.exists(f"{base}_v{n}{ext}"):
        n += 1
    return f"{base}_v{n}{ext}"


def main(argv):
    a = parse_args(argv)
    import bpy
    import numpy as np

    HERE = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "360-staged-modelling", "scripts")))
    from color_mgmt import apply_measured_color

    d = np.load(a.dem, allow_pickle=True)
    x0, y0, G = float(d["x0"]), float(d["y0"]), float(d["G"])
    dem = d["dem"].astype(np.float64)
    covered = d["covered"].astype(bool) & np.isfinite(dem)
    if covered.sum() < 100:
        raise SystemExit(f"terrain_mesh: {int(covered.sum())} covered cells - nothing to mesh")

    pad_fixed = 0
    if a.pad_fix and a.bases:
        xs = x0 + (np.arange(dem.shape[1]) + 0.5) * G
        ys = y0 + (np.arange(dem.shape[0]) + 0.5) * G
        XX, YY = np.meshgrid(xs, ys)
        with open(a.bases, "r", encoding="utf-8") as fh:
            bases = json.load(fh)["bases"]
        # largest zone first, smallest last: inventory boxes overlap (buildings inside yard zones),
        # and the most specific zone must win at its own wall line - last write wins
        bases.sort(key=lambda b: -(b["box"][2] - b["box"][0]) * (b["box"][3] - b["box"][1]))
        for b in bases:
            bx0, by0, bx1, by1 = b["box"]
            dx = np.maximum(np.maximum(bx0 - XX, XX - bx1), 0.0)
            dy = np.maximum(np.maximum(by0 - YY, YY - by1), 0.0)
            dist_out = np.hypot(dx, dy)
            w = np.clip(1.0 - dist_out / max(a.pad_margin, 1e-6), 0.0, 1.0) * covered
            dem = np.where(w > 0, dem * (1.0 - w) + float(b["base_z"]) * w, dem)
            pad_fixed += int((w > 0).sum())

    # one vertex per covered cell; one quad per 2x2 block of covered cells (CCW, normal +Z)
    idx = -np.ones(dem.shape, np.int64)
    idx[covered] = np.arange(int(covered.sum()))
    rows, cols = np.nonzero(covered)
    verts = np.stack([x0 + (cols + 0.5) * G, y0 + (rows + 0.5) * G, dem[covered]], 1)
    blk = covered[:-1, :-1] & covered[1:, :-1] & covered[:-1, 1:] & covered[1:, 1:]
    jr, ic = np.nonzero(blk)
    faces = list(zip(idx[jr, ic].tolist(), idx[jr, ic + 1].tolist(),
                     idx[jr + 1, ic + 1].tolist(), idx[jr + 1, ic].tolist()))
    print(f"terrain_mesh: {len(verts)} vertices, {len(faces)} quads over {int(covered.sum())} covered cells"
          + (f", {pad_fixed} cells pad-fixed" if pad_fixed else ""))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    me = bpy.data.meshes.new("Terrain_mesh")
    me.from_pydata([tuple(v) for v in verts], [], faces)
    me.validate()
    obj = bpy.data.objects.new("Terrain", me)
    coll = bpy.data.collections.new("Terrain")
    bpy.context.scene.collection.children.link(coll)
    coll.objects.link(obj)

    mat = bpy.data.materials.new("Terrain_Ground")
    mat.use_nodes = True
    if a.color_json and os.path.exists(a.color_json):
        with open(a.color_json, "r", encoding="utf-8") as fh:
            cm = json.load(fh)
        apply_measured_color(mat, cm["color_srgb"], metallic=float(cm.get("metallic", 0.0)),
                             roughness=float(cm.get("roughness", 0.9)))
        print(f"terrain_mesh: material from {a.color_json}: sRGB {cm['color_srgb']}")
    else:
        apply_measured_color(mat, (0.42, 0.38, 0.33), metallic=0.0, roughness=0.9)
        print("terrain_mesh: neutral default material (run terrain_color.py for the measured colour)")
    me.materials.append(mat)

    def evaluated_mesh():
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        return bpy.data.meshes.new_from_object(obj.evaluated_get(dg))

    me.calc_loop_triangles()
    tris0 = len(me.loop_triangles)
    mod = obj.modifiers.new("planar", "DECIMATE")
    mod.decimate_type = "DISSOLVE"
    mod.angle_limit = math.radians(a.planar_angle)
    me2 = evaluated_mesh()
    obj.data = me2
    bpy.data.meshes.remove(me)
    me = me2
    me.calc_loop_triangles()
    tris1 = len(me.loop_triangles)
    if a.max_tris and tris1 > a.max_tris:
        mod = obj.modifiers.new("collapse", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = a.max_tris / tris1
        me2 = evaluated_mesh()
        obj.data = me2
        bpy.data.meshes.remove(me)
        me = me2
    me.name = "Terrain_mesh"
    me.materials.clear()
    me.materials.append(mat)
    me.calc_loop_triangles()
    tris = len(me.loop_triangles)

    out = versioned(a.out)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    print(f"terrain_mesh: {tris0} -> {tris1} (planar {a.planar_angle:g} deg) -> {tris} triangles "
          f"(budget {a.max_tris}) -> {out}")
    return 0




# --- append a terrain collection (was terrain_attach.py).
def ta_versioned(path):
    """never overwrite: bump the trailing _vN, or add _v1."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    m = re.search('_v(\\d+)$', root)
    base, n = (root[:m.start()], int(m.group(1)) + 1) if m else (root, 1)
    while os.path.exists(f'{base}_v{n}{ext}'):
        n += 1
    return f'{base}_v{n}{ext}'

def ta_main(argv):
    import bpy
    rest = argv[argv.index('--') + 1:] if '--' in argv else argv[1:]
    a = {'village': None, 'terrain': None, 'out': '', 'collection': 'Terrain'}
    i = 0
    while i < len(rest):
        k = rest[i].lstrip('-').replace('-', '_')
        if k not in a:
            print(f'terrain_attach: unknown option {rest[i]}')
            return 2
        a[k] = rest[i + 1]
        i += 2
    if not a['village'] or not a['terrain']:
        print('terrain_attach: --village and --terrain required')
        return 2
    out = ta_versioned(a['out'] or os.path.join(os.path.dirname(a['village']), os.path.splitext(os.path.basename(a['village']))[0] + '_with_terrain.blend'))
    bpy.ops.wm.open_mainfile(filepath=os.path.abspath(a['village']))
    with bpy.data.libraries.load(os.path.abspath(a['terrain']), link=False) as (src, dst):
        if a['collection'] not in src.collections:
            print(f"terrain_attach: collection {a['collection']!r} not in {a['terrain']} (has {list(src.collections)})")
            return 2
        dst.collections = [a['collection']]
    coll = dst.collections[0]
    bpy.context.scene.collection.children.link(coll)
    tris = 0
    for ob in coll.all_objects:
        if ob.type == 'MESH':
            ob.data.calc_loop_triangles()
            tris += len(ob.data.loop_triangles)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    print(f"terrain_attach: appended collection {a['collection']!r} ({len(coll.all_objects)} objects, {tris} triangles) -> {out}")
    return 0


if __name__ == "__main__":
    _raw = sys.argv
    _tail = _raw[_raw.index("--") + 1:] if "--" in _raw else _raw[1:]
    if "--village" in _tail:
        sys.exit(ta_main(_raw))
    sys.exit(main(_tail))