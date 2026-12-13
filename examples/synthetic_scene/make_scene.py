"""make_scene.py - build the synthetic example scene INSIDE Blender (run by run_example.py, or by hand):

    blender -b --factory-startup --python make_scene.py -- --out OUT_DIR [--engine workbench|cycles]

Creates a small gable house "B01" (8 x 5 m, eave 3.0 m, ridge 4.6 m, door + 3 windows) on a flat site, saved as three
staged versions (v1 shell, v2 infill, v3 roof) in OUT_DIR/wiki/b01/, plus the "drone" data a real scene would have:
  raw/frames/f000N.jpg   3 photos from known cameras (one with an off-centre principal point)
  raw/frames.json        toolkit camera format: fx, fy, cx, cy, width, height, c2w (OpenCV, camera -> world)
  raw/reconstruction/points.npz   surface point cloud (x, y, z; 1 cm noise) = what COLMAP/MVS would give
  raw/truth.json         ground truth: footprint, heights, every B01 vertex (world) for the renderer accuracy check
Photos are rendered with render_cams.setup_photo_camera (the same code the QA renders use); run_example.py then checks
the renders against frame.py's independent pinhole projection of the true vertices.
"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = os.path.normpath(os.path.join(HERE, "..", "..", ".claude", "skills"))
sys.path.insert(0, os.path.join(SKILLS, "360-visual-qa", "scripts"))
import render_cams  # noqa: E402

ORIGIN = (10.0, 5.0)                     # building centre in world x, y (not 0,0 on purpose)
X0, X1, Y0, Y1 = -4.0, 4.0, -2.5, 2.5    # footprint, local (x along the ridge, y across; south side = y0)
EAVE, RIDGE, OV, T = 3.0, 4.6, 0.30, 0.15
WALL_T = 0.25
CAMS = [  # name, location, fx, fy, cx, cy   (all 960 x 640, looking at the building centre)
    ("f0001", (22.0, -7.0, 5.0), 800.0, 800.0, 480.0, 320.0),
    ("f0002", (-3.0, -4.0, 3.0), 760.0, 760.0, 452.0, 343.0),
    ("f0003", (4.0, 19.0, 9.0), 900.0, 900.0, 495.0, 310.0),
]
W, H = 960, 640


def args():
    rest = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    a = {"out": os.path.join(HERE, "scene"), "engine": "workbench"}
    for i, t in enumerate(rest):
        if t == "--out":
            a["out"] = rest[i + 1]
        if t == "--engine":
            a["engine"] = rest[i + 1]
    return a


def w(x, y, z=0.0):
    return (ORIGIN[0] + x, ORIGIN[1] + y, z)


def mat(name, rgb, rough=0.7):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    m.diffuse_color = (*rgb, 1)
    return m


def coll(name):
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def obj(name, bm, material, c):
    me = bpy.data.meshes.new(name)
    bm.normal_update(); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(me); bm.free()
    me.materials.append(material)
    o = bpy.data.objects.new(name, me)
    c.objects.link(o)
    return o


def box(bm, a, b):
    """closed axis-aligned box between world corners a and b"""
    (x0, y0, z0), (x1, y1, z1) = a, b
    v = [bm.verts.new(p) for p in [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                   (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]]
    for f in [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]:
        bm.faces.new([v[i] for i in f])


def prism_x(bm, poly_yz, xa, xb):
    """closed prism: polygon in local (y, z) extruded along local x from xa to xb (world coords)"""
    A = [bm.verts.new(w(xa, y, z)) for y, z in poly_yz]
    B = [bm.verts.new(w(xb, y, z)) for y, z in poly_yz]
    bm.faces.new(A[::-1]); bm.faces.new(B)
    n = len(poly_yz)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((A[i], A[j], B[j], B[i]))


def build(stage, c, M):
    if stage == 1:                                            # shell: walls to the eave + two gable triangles
        bm = bmesh.new(); box(bm, w(X0, Y0, 0.0), w(X1, Y1, EAVE)); obj("B01_walls", bm, M["wall"], c)
        bm = bmesh.new(); yc = (Y0 + Y1) / 2
        prism_x(bm, [(Y0, EAVE), (Y1, EAVE), (yc, RIDGE)], X0, X0 + WALL_T)
        prism_x(bm, [(Y0, EAVE), (Y1, EAVE), (yc, RIDGE)], X1 - WALL_T, X1)
        obj("B01_gables", bm, M["wall"], c)
    if stage == 2:                                            # infill: door + windows, 3 cm proud of the wall
        bm = bmesh.new(); box(bm, w(-2.5, Y0 - 0.03, 0.0), w(-1.5, Y0 + 0.05, 2.1)); obj("B01_door", bm, M["door"], c)
        bm = bmesh.new()
        for xa in (0.0, 2.0):
            box(bm, w(xa, Y0 - 0.03, 0.9), w(xa + 1.2, Y0 + 0.05, 2.0))
        box(bm, w(X1 - 0.05, -0.6, 0.9), w(X1 + 0.03, 0.6, 2.0))
        obj("B01_windows", bm, M["glass"], c)
    if stage == 3:                                            # roof: one closed chevron slab with overhangs
        yc = (Y0 + Y1) / 2; k = (RIDGE - EAVE) / (yc - Y0); tz = T / math.cos(math.atan(k))
        ze = EAVE - OV * k
        poly = [(Y0 - OV, ze), (yc, RIDGE), (Y1 + OV, ze), (Y1 + OV, ze + tz), (yc, RIDGE + tz), (Y0 - OV, ze + tz)]
        bm = bmesh.new(); prism_x(bm, poly, X0 - OV, X1 + OV); obj("B01_roof", bm, M["roof"], c)


def look_c2w(loc, target):
    """OpenCV camera->world for a camera at loc looking at target, z up."""
    loc, target = np.array(loc, float), np.array(target, float)
    zc = target - loc; zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0]); xc /= np.linalg.norm(xc)
    yc = np.cross(zc, xc)
    M = np.eye(4); M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = xc, yc, zc, loc
    return M


def sample_points(objs, n, rng, up_only=False):
    """area-weighted surface samples; up_only keeps upward faces (the visible top of the ground slab)."""
    tris = []
    dg = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        ev = o.evaluated_get(dg); me = ev.to_mesh(); me.calc_loop_triangles()
        mw = o.matrix_world
        V = np.array([tuple(mw @ v.co) for v in me.vertices])
        for t in me.loop_triangles:
            T3 = V[list(t.vertices)]
            if up_only and np.cross(T3[1] - T3[0], T3[2] - T3[0])[2] <= 1e-9:
                continue
            tris.append(T3)
        ev.to_mesh_clear()
    tris = np.array(tris)
    area = 0.5 * np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    pick = rng.choice(len(tris), n, p=area / area.sum())
    r1, r2 = rng.random(n), rng.random(n); s = np.sqrt(r1)
    P = (1 - s)[:, None] * tris[pick, 0] + (s * (1 - r2))[:, None] * tris[pick, 1] + (s * r2)[:, None] * tris[pick, 2]
    return P + rng.normal(0, 0.01, P.shape)


def main():
    a = args()
    out = os.path.abspath(a["out"])
    bdir = os.path.join(out, "wiki", "b01"); raw = os.path.join(out, "raw")
    for d in (bdir, os.path.join(raw, "frames"), os.path.join(raw, "reconstruction")):
        os.makedirs(d, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    M = {"wall": mat("plaster_beige", (0.80, 0.72, 0.58)), "roof": mat("roof_tile_red", (0.55, 0.17, 0.10)),
         "door": mat("door_wood", (0.30, 0.17, 0.09)), "glass": mat("glass_dark", (0.10, 0.13, 0.17), 0.1),
         "ground": mat("grass", (0.30, 0.40, 0.20), 0.9)}
    site, b01 = coll("Site"), coll("B01")
    bm = bmesh.new(); box(bm, w(-15, -12, -0.2), w(15, 12, 0.0)); ground = obj("Site_ground", bm, M["ground"], site)
    world = bpy.data.worlds.new("sky"); sc.world = world
    world.color = (0.55, 0.68, 0.85)
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.68, 0.85, 1)
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); sun.data.energy = 3.0
    sun.rotation_euler = (math.radians(50), 0, math.radians(140)); site.objects.link(sun)
    for stage in (1, 2, 3):
        build(stage, b01, M)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(bdir, f"b01_v{stage}.blend"), compress=True, copy=True)
        print(f"make_scene: saved b01_v{stage}.blend")
    # photos from known cameras (opaque, whole site), with the same camera code the QA renders use
    sc.render.engine = render_cams.engine_id(a["engine"])
    if a["engine"] == "workbench":
        shd = sc.display.shading; shd.light, shd.color_type, shd.show_shadows, shd.show_cavity = "STUDIO", "MATERIAL", True, True
    else:
        sc.cycles.samples = 24
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "JPEG"; sc.render.image_settings.quality = 90
    cam = bpy.data.objects.new("photo_cam", bpy.data.cameras.new("photo_cam")); sc.collection.objects.link(cam); sc.camera = cam
    target = w(0, 0, 1.8)
    frames = []
    for name, loc, fx, fy, cx, cy in CAMS:
        c2w = look_c2w(loc, target)
        f = dict(name=name, w=W, h=H, fx=fx, fy=fy, cx=cx, cy=cy, c2w=c2w)
        render_cams.setup_photo_camera(cam, f, 1.0)
        sc.render.filepath = os.path.join(raw, "frames", f"{name}.jpg")
        bpy.ops.render.render(write_still=True)
        frames.append({"name": name, "file": f"frames/{name}.jpg", "width": W, "height": H, "fx": fx, "fy": fy,
                       "cx": cx, "cy": cy, "c2w": np.round(c2w, 6).tolist()})
        print(f"make_scene: photo {name}")
    with open(os.path.join(raw, "frames.json"), "w", encoding="utf-8") as fh:
        json.dump({"frames": frames, "note": "synthetic: camera->world, OpenCV (x right, y down, z forward), metres"}, fh, indent=1)
    rng = np.random.default_rng(7)
    bobjs = [o for o in b01.objects if o.type == "MESH"]
    P = np.vstack([sample_points(bobjs, 12000, rng), sample_points([ground], 4000, rng, up_only=True)]).astype(np.float32)
    np.savez_compressed(os.path.join(raw, "reconstruction", "points.npz"), xyz=P)
    dg = bpy.context.evaluated_depsgraph_get(); verts = []
    for o in bobjs:
        ev = o.evaluated_get(dg); me = ev.to_mesh()
        verts += [list(np.round(tuple(o.matrix_world @ v.co), 5)) for v in me.vertices]; ev.to_mesh_clear()
    truth = {"origin": ORIGIN, "footprint_local": [X0, X1, Y0, Y1], "eave_z": EAVE, "ridge_z": RIDGE, "overhang": OV,
             "ridge_axis": "x", "ground_z": 0.0, "collection": "B01", "b01_vertices": verts,
             "footprint_world": [list(w(X0, Y0)[:2]), list(w(X1, Y0)[:2]), list(w(X1, Y1)[:2]), list(w(X0, Y1)[:2])]}
    with open(os.path.join(raw, "truth.json"), "w", encoding="utf-8") as fh:
        json.dump(truth, fh, indent=1)
    print(f"make_scene: done -> {out} ({len(P)} points, {len(verts)} B01 vertices)")


if __name__ == "__main__":
    main()
