#!/usr/bin/env python3
"""terrain_render.py - TERRAIN stage step 6 (renders) + the final-mesh base-contact check. Run in Blender.

    blender -b --python terrain_render.py -- --terrain terrain/terrain_v1.blend
            [--buildings buildings/b01/b01_v3.blend] [--bases terrain/bases.json] [--building B01]
            [--out terrain/qa] [--res 960x600] [--res-top 720x720] [--engine workbench|eevee]
            [--samples 16] [--cam-dist 6] [--eye 1.6] [--wall-in 0.25]

Opens the terrain .blend, optionally appends every object of --buildings (the building blends), then
renders with a red Freestyle edge overlay (silhouette + border + crease) so base contact is visible:
  - terrain_top.png: orthographic top-down over the terrain extent;
  - terrain_corner_{sw,se,ne,nw}.png: eye-level (--eye m above the local terrain) at the 4 corners of
    the target building box, looking at its base centre. Target box: --building ID, else the largest
    box in --bases, else the terrain extent corners.
Also checks the FINAL mesh: for every footprint box, raycast the terrain at the 4 edge midpoints
(--wall-in m inside the box) and compare with base_z - the wall line vs the terrain the building
stands on. With terrain_mesh.py --pad-fix these are ~0 by construction; without it they show the
true gap. Printed per building (worst first) and saved to <out>/base_gaps_mesh.json.
QA view transform Standard (color_mgmt.apply_qa_view); workbench default (fast, deterministic).
Prints one line per image. bpy + numpy only.
"""
import json
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
_STAGED = os.path.normpath(os.path.join(HERE, "..", "..", "360-staged-modelling", "scripts"))
if _STAGED not in sys.path:
    sys.path.insert(0, _STAGED)
import color_mgmt  # noqa: E402


def parse(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    a = {"terrain": None, "buildings": "", "bases": "", "building": "", "out": "qa",
         "res": "960x600", "res_top": "720x720", "engine": "workbench", "samples": 16,
         "cam_dist": 6.0, "eye": 1.6, "wall_in": 0.25}
    i = 0
    while i < len(rest):
        k = rest[i].lstrip("-").replace("-", "_")
        if k in a:
            a[k] = rest[i + 1] if k != "terrain" else rest[i + 1]
            i += 2
        else:
            print(f"terrain_render: unknown option {rest[i]}")
            sys.exit(2)
    for k in ("cam_dist", "eye", "wall_in", "samples"):
        a[k] = float(a[k]) if k != "samples" else int(a[k])
    return a


def engine_id(name):
    want = {"workbench": ["BLENDER_WORKBENCH"], "eevee": ["BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"],
            "cycles": ["CYCLES"]}[name]
    r = bpy.context.scene.render
    old = r.engine
    try:
        for e in want:
            try:
                r.engine = e
                return e
            except TypeError:
                continue
    finally:
        r.engine = old
    raise SystemExit(f"terrain_render: engine {name} not available in Blender {bpy.app.version_string}")


def freestyle_red(sc):
    sc.render.use_freestyle = True
    vl = sc.view_layers[0]
    vl.use_freestyle = True
    fs = vl.freestyle_settings
    ls = fs.linesets[0] if fs.linesets else fs.linesets.new("red")
    ls.select_silhouette = True
    ls.select_border = True
    ls.select_crease = True
    style = bpy.data.linestyles.new("red_lines")
    style.color = (1.0, 0.0, 0.0)
    style.thickness = 2.0
    ls.linestyle = style


def aim(cam, loc, target, up="Y"):
    d = Vector(target) - Vector(loc)
    if d.length < 1e-6:
        d = Vector((0, 1, 0))
    cam.location = loc
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = d.to_track_quat("-Z", up)


def ground_z(sc, dg, x, y, z_top, obj=None):
    """Terrain height at (x, y): object-level raycast when obj is given (buildings never interfere)."""
    if obj is not None:
        inv = obj.matrix_world.inverted()
        o = inv @ Vector((x, y, z_top))
        d = (inv.to_3x3() @ Vector((0, 0, -1))).normalized()
        hit, loc, _, _ = obj.ray_cast(o, d, distance=10000.0)
        return float((obj.matrix_world @ loc).z) if hit else None
    hit = sc.ray_cast(dg, Vector((x, y, z_top)), Vector((0, 0, -1)))
    return float(hit[1].z) if hit[0] else None


def main():
    a = parse(sys.argv)
    if not a["terrain"]:
        print("terrain_render: --terrain FILE required")
        sys.exit(2)
    bpy.ops.wm.open_mainfile(filepath=os.path.abspath(a["terrain"]))
    sc = bpy.context.scene
    eng = engine_id(a["engine"])
    if eng == "cycles":
        sc.cycles.samples = int(a["samples"])
    elif eng.startswith("BLENDER_EEVEE"):
        with_attr = getattr(sc, "eevee", None)
        if with_attr is not None and hasattr(with_attr, "taa_render_samples"):
            with_attr.taa_render_samples = int(a["samples"])
    if not any(o.type == "LIGHT" for o in sc.objects):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.energy = 3.0
        sc.collection.objects.link(sun)
    appended = []
    if a["buildings"]:
        with bpy.data.libraries.load(os.path.abspath(a["buildings"]), link=False) as (src, dst):
            dst.objects = list(src.objects)
        appended = [ob for ob in dst.objects if ob is not None]
        for ob in appended:
            sc.collection.objects.link(ob)
        print(f"terrain_render: appended {len(appended)} objects from {a['buildings']}")

    dg = bpy.context.evaluated_depsgraph_get()
    terrain_obj = bpy.data.objects.get("Terrain")
    bb = [terrain_obj.matrix_world @ Vector(c) for c in terrain_obj.bound_box] if terrain_obj else []
    xs = [v.x for v in bb] or [0.0]
    ys = [v.y for v in bb] or [0.0]
    zs = [v.z for v in bb] or [0.0]
    tx0, tx1, ty0, ty1 = min(xs), max(xs), min(ys), max(ys)
    z_top = max(zs) + 50.0

    bases = []
    if a["bases"] and os.path.exists(a["bases"]):
        bases = json.load(open(a["bases"], encoding="utf-8"))["bases"]
    target = None
    if bases:
        cand = [b for b in bases if b.get("box")]
        if a["building"]:
            cand = [b for b in cand if b["id"] == a["building"]] or cand
        target = max(cand, key=lambda b: (b["box"][2] - b["box"][0]) * (b["box"][3] - b["box"][1]))

    # final-mesh base gap: wall line (box edge, --wall-in inside) vs base_z
    gaps = []
    for b in bases:
        bx0, by0, bx1, by1 = b["box"]
        w = a["wall_in"]
        pts = [((bx0 + bx1) / 2, by0 + w), ((bx0 + bx1) / 2, by1 - w),
               (bx0 + w, (by0 + by1) / 2), (bx1 - w, (by0 + by1) / 2)]
        gs = [abs(ground_z(sc, dg, px, py, z_top, terrain_obj) - b["base_z"]) for px, py in pts
              if ground_z(sc, dg, px, py, z_top, terrain_obj) is not None]
        if gs:
            gaps.append({"id": b["id"], "gap_max_m": round(max(gs), 3),
                         "gap_med_m": round(float(np.median(gs)), 3), "n": len(gs)})
    gaps.sort(key=lambda r: -r["gap_max_m"])
    # authoritative check for the rendered building: footprint from the appended meshes, base =
    # median of per-object lowest z (robust to one stray low part); terrain at the bbox edge
    # midpoints vs that base, raycast against the terrain object only
    bchk = None
    if appended:
        xs_b, ys_b, minz = [], [], []
        for ob in appended:
            if ob.type != "MESH":
                continue
            corners = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
            xs_b.extend(v.x for v in corners)
            ys_b.extend(v.y for v in corners)
            minz.append(min(v.z for v in corners))
        if xs_b and minz:
            fx0, fx1, fy0, fy1 = min(xs_b), max(xs_b), min(ys_b), max(ys_b)
            base = float(np.percentile(minz, 10))   # grounded parts; robust to roof/stray objects
            w = a["wall_in"]
            pts = [((fx0 + fx1) / 2, fy0 + w), ((fx0 + fx1) / 2, fy1 - w),
                   (fx0 + w, (fy0 + fy1) / 2), (fx1 - w, (fy0 + fy1) / 2)]
            gs = [abs(ground_z(sc, dg, px, py, z_top, terrain_obj) - base) for px, py in pts
                  if ground_z(sc, dg, px, py, z_top, terrain_obj) is not None]
            bchk = {"footprint": [round(v, 2) for v in (fx0, fy0, fx1, fy1)], "base_z": round(base, 3),
                    "gap_max_m": round(max(gs), 3) if gs else None,
                    "gap_med_m": round(float(np.median(gs)), 3) if gs else None, "n": len(gs)}
    os.makedirs(a["out"], exist_ok=True)
    with open(os.path.join(a["out"], "base_gaps_mesh.json"), "w", encoding="utf-8") as fh:
        json.dump({"wall_in_m": a["wall_in"], "building": bchk, "gaps": gaps}, fh, indent=1)
    over = [g["id"] for g in gaps if g["gap_max_m"] > 0.05]
    print(f"terrain_render: mesh base gaps > 0.05 m: {len(over)}/{len(gaps)}"
          + (f" ({', '.join(over[:8])})" if over else "")
          + f" -> {os.path.join(a['out'], 'base_gaps_mesh.json')}")
    if bchk:
        print(f"terrain_render: building base check: footprint {bchk['footprint']} base {bchk['base_z']} m, "
              f"terrain gap max {bchk['gap_max_m']} m med {bchk['gap_med_m']} m ({bchk['n']} edge points)")

    freestyle_red(sc)
    cam = bpy.data.objects.new("_tr_cam", bpy.data.cameras.new("_tr_cam"))
    sc.collection.objects.link(cam)
    old_cam, old_film = sc.camera, sc.render.film_transparent
    sc.camera = cam
    sc.render.image_settings.file_format = "PNG"
    sc.render.film_transparent = False
    view_before = color_mgmt.snapshot_view(sc)
    color_mgmt.apply_qa_view(sc)

    def render(name, w, h):
        sc.render.resolution_x, sc.render.resolution_y = int(w), int(h)
        sc.render.resolution_percentage = 100
        path = os.path.abspath(os.path.join(a["out"], name))
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)
        print(f"terrain_render: {path} ({w}x{h})")

    try:
        # top-down ortho over the terrain extent (or the target box + margin)
        if target:
            bx0, by0, bx1, by1 = target["box"]
            m = 0.15 * max(bx1 - bx0, by1 - by0)
            cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
            span = max(bx1 - bx0, by1 - by0) + 2 * m
        else:
            cx, cy = (tx0 + tx1) / 2, (ty0 + ty1) / 2
            span = max(tx1 - tx0, ty1 - ty0) * 1.05
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = span
        cam.data.clip_start, cam.data.clip_end = 0.05, 10000.0
        aim(cam, (cx, cy, z_top), (cx, cy, 0.0), up="Y")
        tw, th = [int(t) for t in a["res_top"].lower().split("x")]
        render("terrain_top.png", tw, th)

        # 4 corner eye-level views of the target building's base
        if target:
            bx0, by0, bx1, by1 = target["box"]
            ccx, ccy = (bx0 + bx1) / 2, (by0 + by1) / 2
            corners = {"sw": (bx0, by0), "se": (bx1, by0), "ne": (bx1, by1), "nw": (bx0, by1)}
            rw, rh = [int(t) for t in a["res"].lower().split("x")]
            cam.data.type = "PERSP"
            cam.data.sensor_fit = "HORIZONTAL"
            cam.data.sensor_width = 36.0
            cam.data.lens = 35.0
            cam.data.clip_start, cam.data.clip_end = 0.05, 10000.0
            for name, (px, py) in corners.items():
                d = Vector((px - ccx, py - ccy, 0.0))
                d = d.normalized() * a["cam_dist"] if d.length > 1e-6 else Vector((0, -a["cam_dist"], 0))
                loc = (px + d.x, py + d.y, 0.0)
                gz = ground_z(sc, dg, loc[0], loc[1], z_top)
                loc = (loc[0], loc[1], (gz if gz is not None else target.get("base_z", 0.0)) + a["eye"])
                aim(cam, loc, (ccx, ccy, target.get("base_z", 0.0)))
                render(f"terrain_corner_{name}.png", rw, rh)
        else:
            print("terrain_render: no --bases/--building: corner views skipped (terrain extent only)")
    finally:
        color_mgmt.restore_view(sc, view_before)
        sc.camera, sc.render.film_transparent = old_cam, old_film
        bpy.data.objects.remove(cam, do_unlink=True)
    return 0


if __name__ == "__main__":
    main()