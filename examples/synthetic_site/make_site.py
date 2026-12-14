"""make_site.py - build the synthetic SITE fixture inside Blender (bridge or headless):

    blender_client.py make_site.py --port 9877 -- --out /abs/dir --variant good
    blender -b --factory-startup --python make_site.py -- --out /abs/dir --variant good [--engine cycles] [--samples 32]

Writes the whole evidence set of the site-objects method (first piece, before any perception/fitter/kit code):
  raw/frames/f000N.jpg        5 photos from known cameras (render_cams.setup_photo_camera, the QA camera code)
  raw/frames.json             toolkit camera format: fx, fy, cx, cy, width, height, c2w (OpenCV, camera -> world)
  raw/masks/f000N.png         per-frame object-ID masks: flat emission palette, 1-sample Cycles, Standard view
  raw/masks/index.json        palette RGB -> {id, kit, class, object}
  raw/reconstruction/points.npz  dense surface cloud (xyz float32) with the splat-like offset (+0.16 m along the
                             surface normal) and 3 cm noise, standing in for COLMAP/MVS + splat output
  raw/truth.json              ground truth, schema site-truth/1, domain site: every object's kit and numbers

Scene (local metres, z = 0 ground, world = local + ORIGIN): an asphalt road with one gentle bend and a T junction
(side road), a chamfered curb along both road edges (gap at the junction), lawn, two trees (one round broadleaf,
one conical conifer), a hedge, a post-and-rail fence, and a tapered utility pole with a crossarm.

Variants - each injects exactly ONE error; truth.json always carries the INTENDED (correct) numbers, the built
geometry, the photos, the masks and the cloud carry the injected error. Later steps score against this:
  good               nothing injected
  shifted-road       the whole road ribbon is built +0.8 m in y; curb, trees, hedge, fence, pole untouched
  missing-curb       the curb is not built at all; truth still lists it (a builder following truth would build
                     a curb no photo shows)
  wrong-tree-height  tree_2 is built 12.5 m tall; truth says 9.5 m

Licences: numpy (BSD-3-Clause) and Pillow (MIT-CMU) from requirements.txt; Blender is a GPL tool, its outputs
are not GPL. No third-party code, weights or assets are added by this script.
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
sys.path.insert(0, os.path.join(SKILLS, "360-staged-modelling", "scripts"))
import color_mgmt  # noqa: E402
import render_cams  # noqa: E402

ORIGIN = (10.0, -4.0)            # world offset of the site centre (not 0,0 on purpose)
SITE = (-30.0, -22.0, 30.0, 22.0)
ROAD_W, SIDE_W, ROAD_TOP = 6.0, 4.5, 0.05
CURB_W, CURB_H, CURB_CHAMFER = 0.25, 0.23, 0.05
JUNCTION_X = -8.0                # side road meets the main road at x = -8 (north edge)
W, H = 960, 640
SPLAT_OFFSET, SPLAT_SIGMA = 0.16, 0.03
SEED = 20261214

# measured-style sRGB colours (recorded in truth.json; photos are the evidence later steps sample)
MATS = {"asphalt": (58, 58, 62), "grass": (86, 122, 56), "curb": (168, 168, 162),
        "bark": (92, 64, 44), "foliage_broadleaf": (74, 110, 52), "foliage_conifer": (46, 84, 52),
        "hedge": (70, 104, 50), "fence_wood": (120, 86, 54), "pole_grey": (110, 112, 116)}
ROUGH = {"asphalt": 0.9, "grass": 0.95, "curb": 0.8, "bark": 0.85, "foliage_broadleaf": 0.8,
         "foliage_conifer": 0.8, "hedge": 0.85, "fence_wood": 0.8, "pole_grey": 0.6}

# object-ID palette (flat emission; decoded by nearest colour). id -> (kit, class, rgb)
PALETTE = {
    "road": ("site.road", "asphalt", (200, 60, 60)),
    "curb": ("site.curb", "curb", (230, 160, 40)),
    "lawn": ("site.area", "grass", (60, 180, 80)),
    "tree_1": ("site.tree", "tree", (40, 90, 200)),
    "tree_2": ("site.tree", "tree", (150, 60, 200)),
    "hedge_1": ("site.hedge", "hedge", (30, 150, 150)),
    "fence_1": ("site.fence", "fence", (230, 230, 70)),
    "pole_1": ("site.pole", "pole", (230, 90, 160)),
}

# cameras: name, location, target, fx, cx, cy (local; world = + ORIGIN). f0002/f0003 off-centre principal
# points. The ring + one near-nadir view cover every object in every frame (the CI test checks that).
CAMS = [
    ("f0001", (0.0, -30.0, 14.0), (0.0, 0.0, 1.0), 560.0, 480.0, 320.0),
    ("f0002", (-30.0, 10.0, 12.0), (-4.0, 2.0, 1.0), 620.0, 452.0, 343.0),
    ("f0003", (26.0, 14.0, 13.0), (2.0, 2.0, 1.0), 600.0, 495.0, 310.0),
    ("f0004", (28.0, -16.0, 9.0), (4.0, -2.0, 1.0), 640.0, 480.0, 320.0),
    ("f0005", (3.0, 2.0, 30.0), (0.0, 0.0, 0.0), 560.0, 480.0, 320.0),
]

TREES = [  # id, base (local xy), height, crown_base, crown_radius, profile, leaf, trunk radii, crown shape
    ("tree_1", (-18.0, 10.0), 7.2, 3.0, 2.1, "round", "broadleaf", (0.24, 0.16), "sphere"),
    ("tree_2", (14.0, -12.0), 9.5, 1.0, 2.0, "conical", "conifer", (0.26, 0.16), "cone"),
]
HEDGE = {"centerline": [(-4.0, -9.0), (5.0, -9.0)], "width": 1.2, "height": 1.6, "top": "flat"}
FENCE = {"polyline": [(2.0, 7.0), (12.0, 7.0)], "post_spacing": 2.0, "height": 1.3,
         "rail_heights": [0.65, 1.20], "post_width": 0.10, "type": "rail"}
POLE = {"base": (7.0, -6.5), "height": 6.5, "radius_base": 0.14, "radius_top": 0.09,
        "head": "crossarm", "head_z": 5.9, "arm_length": 1.4}


def w(p, z=0.0):
    """local (x, y[, z]) -> world (x, y, z)"""
    return (ORIGIN[0] + p[0], ORIGIN[1] + p[1], z if len(p) < 3 else p[2])


def wp(p):
    """local 2D -> world 2D"""
    return [ORIGIN[0] + p[0], ORIGIN[1] + p[1]]


# ----------------------------------------------------------------------------- road / curb centrelines
def main_centerline():
    """West edge -> east, one 40-degree bend (R = 14) turning north, exit at the east site edge."""
    pts = [(-30.0, 0.0), (JUNCTION_X - SIDE_W / 2, 0.0), (JUNCTION_X + SIDE_W / 2, 0.0), (2.0, 0.0)]
    for deg in range(2, 41, 2):
        t = math.radians(deg)
        pts.append((2.0 + 14.0 * math.sin(t), 14.0 * (1.0 - math.cos(t))))
    end = pts[-1]
    t40 = math.radians(40.0)
    run = (SITE[2] - end[0]) / math.cos(t40)
    pts.append((SITE[2], end[1] + run * math.sin(t40)))
    return pts


def side_centerline(built):
    """built: the ribbon starts at the main road's north edge (junction fill, no coplanar overlap).
    truth: the full edge from the main-road centreline."""
    y0 = ROAD_W / 2 if built else 0.0
    return [(JUNCTION_X, y0), (JUNCTION_X, SITE[3])]


def offset_polyline(pts, half):
    """Offset a polyline by `half` metres along its left normal (-ty, tx); mitre at vertices."""
    out = []
    n = len(pts)
    for i in range(n):
        a = pts[max(0, i - 1)]
        b = pts[min(n - 1, i + 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        out.append((pts[i][0] - dy / L * half, pts[i][1] + dx / L * half))
    return out


# ----------------------------------------------------------------------------- bmesh helpers
def add_face(bm, verts, mat_index=0):
    f = bm.faces.new(verts)
    f.material_index = mat_index
    return f


def add_box(bm, a, b, mat_index=0):
    (x0, y0, z0), (x1, y1, z1) = a, b
    v = [bm.verts.new(p) for p in [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                   (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]]
    for f in [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]:
        add_face(bm, [v[i] for i in f], mat_index)


def revolve(bm, cx, cy, profile, mat_index=0, segments=12):
    """Solid of revolution: profile = [(z, radius), ...] bottom to top; radius 0 = apex fan; caps closed ends."""
    rings = []
    for z, r in profile:
        if r < 1e-9:
            rings.append(("apex", bm.verts.new((cx, cy, z))))
        else:
            ring = [bm.verts.new((cx + r * math.cos(2 * math.pi * k / segments),
                                  cy + r * math.sin(2 * math.pi * k / segments), z)) for k in range(segments)]
            rings.append(("ring", ring))
    for (k0, a), (k1, b) in zip(rings[:-1], rings[1:]):
        if k0 == "ring" and k1 == "ring":
            for i in range(segments):
                j = (i + 1) % segments
                add_face(bm, [a[i], a[j], b[j], b[i]], mat_index)
        elif k0 == "ring":
            for i in range(segments):
                add_face(bm, [a[i], a[(i + 1) % segments], b], mat_index)
        else:
            for i in range(segments):
                add_face(bm, [a, b[(i + 1) % segments], b[i]], mat_index)
    if profile[0][1] >= 1e-9 and rings[0][0] == "ring":
        add_face(bm, rings[0][1][::-1], mat_index)
    if profile[-1][1] >= 1e-9 and rings[-1][0] == "ring":
        add_face(bm, rings[-1][1], mat_index)


def sweep_profile(bm, polyline, profile, mat_index=0):
    """Sweep a closed (u, v) profile along a 2D polyline (u across, v up); end caps as n-gons."""
    rings = []
    n = len(polyline)
    for i in range(n):
        a = polyline[max(0, i - 1)]
        b = polyline[min(n - 1, i + 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        nx, ny = -dy / L, dx / L
        rings.append([bm.verts.new((polyline[i][0] + nx * u, polyline[i][1] + ny * u, v)) for u, v in profile])
    m = len(profile)
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for i in range(m):
            j = (i + 1) % m
            add_face(bm, [r0[i], r0[j], r1[j], r1[i]], mat_index)
    add_face(bm, rings[0][::-1], mat_index)
    add_face(bm, rings[-1], mat_index)


def ribbon(bm, cl, width, z_top, z_bot, mat_index=0, shift=(0.0, 0.0)):
    """Closed road slab: top/bottom strips + sides + end caps along the offset centreline."""
    L = offset_polyline(cl, width / 2)
    R = offset_polyline(cl, -width / 2)
    Lt = [bm.verts.new((w((p[0] + shift[0], p[1] + shift[1]), z_top))) for p in L]
    Lb = [bm.verts.new((w((p[0] + shift[0], p[1] + shift[1]), z_bot))) for p in L]
    Rt = [bm.verts.new((w((p[0] + shift[0], p[1] + shift[1]), z_top))) for p in R]
    Rb = [bm.verts.new((w((p[0] + shift[0], p[1] + shift[1]), z_bot))) for p in R]
    n = len(cl)
    for i in range(n - 1):
        add_face(bm, [Lt[i], Lt[i + 1], Rt[i + 1], Rt[i]], mat_index)          # top
        add_face(bm, [Rb[i], Rb[i + 1], Lb[i + 1], Lb[i]], mat_index)          # bottom
        add_face(bm, [Lt[i], Lb[i], Lb[i + 1], Lt[i + 1]], mat_index)          # left side
        add_face(bm, [Rt[i], Rt[i + 1], Rb[i + 1], Rb[i]], mat_index)          # right side
    add_face(bm, [Lt[0], Rt[0], Rb[0], Lb[0]], mat_index)                      # end caps
    add_face(bm, [Lt[-1], Lb[-1], Rb[-1], Rt[-1]], mat_index)


def finish(bm, name, materials, collection):
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in materials:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob


# ----------------------------------------------------------------------------- scene build
def principled(name, srgb, rough):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    color_mgmt.apply_measured_color(m, srgb, 0.0, rough)
    return m


def emission(name, rgb):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for nd in list(nt.nodes):
        nt.nodes.remove(nd)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*color_mgmt.srgb_to_linear(rgb), 1.0)
    em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return m


def build_objects(variant, coll):
    """Build every fixture object; returns {id: object}. `variant` injects the error into geometry only."""
    objs = {}
    M = {k: principled(k, v, ROUGH[k]) for k, v in MATS.items()}
    shift = (0.0, 0.8) if variant == "shifted-road" else (0.0, 0.0)

    bm = bmesh.new()                                                     # lawn: ground slab, top at z = 0
    add_box(bm, w((SITE[0], SITE[1], -0.25)), w((SITE[2], SITE[3], 0.0)))
    objs["lawn"] = finish(bm, "site_lawn_1", [M["grass"]], coll)

    bm = bmesh.new()                                                     # road: main edge (bend) + side edge
    ribbon(bm, main_centerline(), ROAD_W, ROAD_TOP, 0.0, 0, shift)
    built_side = side_centerline(built=True)
    ribbon(bm, built_side, SIDE_W, ROAD_TOP, 0.0, 0, shift)
    objs["road"] = finish(bm, "site_road_1", [M["asphalt"]], coll)

    if variant != "missing-curb":                                        # curb: chamfered sweep, gap at junction
        off = ROAD_W / 2 + CURB_W / 2
        prof = [(-CURB_W / 2, 0.0), (CURB_W / 2, 0.0), (CURB_W / 2, CURB_H - CURB_CHAMFER),
                (CURB_W / 2 - CURB_CHAMFER, CURB_H), (-(CURB_W / 2 - CURB_CHAMFER), CURB_H),
                (-(CURB_W / 2), CURB_H - CURB_CHAMFER)]
        bm = bmesh.new()
        ml = main_centerline()
        sweep_profile(bm, [w(p) for p in offset_polyline(ml, -off)], prof)       # south, full length
        gap0, gap1 = JUNCTION_X - SIDE_W / 2, JUNCTION_X + SIDE_W / 2
        sweep_profile(bm, [w(p) for p in offset_polyline([p for p in ml if p[0] <= gap0], off)], prof)
        sweep_profile(bm, [w(p) for p in offset_polyline([p for p in ml if p[0] >= gap1], off)], prof)
        objs["curb"] = finish(bm, "site_curb_1", [M["curb"]], coll)

    for tid, base, height, cbase, crown, profile, leaf, radii, shape in TREES:   # trees: trunk + crown
        h = 12.5 if (variant == "wrong-tree-height" and tid == "tree_2") else height
        bm = bmesh.new()
        revolve(bm, w(base)[0], w(base)[1], [(0.0, radii[0]), (cbase + 0.4, radii[1])], 0)
        if shape == "sphere":
            cz, R = h - crown, crown
            prof = [(cz - R * math.sin(math.pi / 2 * (1 - 2 * k / 8)),
                     R * math.cos(math.pi / 2 * (1 - 2 * k / 8))) for k in range(9)]
        else:
            prof = [(cbase, crown), (h, 0.0)]
        revolve(bm, w(base)[0], w(base)[1], prof, 1)
        objs[tid] = finish(bm, f"site_{tid}", [M["bark"], M["foliage_" + leaf]], coll)

    bm = bmesh.new()                                                     # hedge: one box, flat top
    hl, ht = HEDGE["centerline"]
    add_box(bm, w((hl[0], hl[1] - HEDGE["width"] / 2, 0.0)), w((ht[0], hl[1] + HEDGE["width"] / 2, HEDGE["height"])))
    objs["hedge_1"] = finish(bm, "site_hedge_1", [M["hedge"]], coll)

    bm = bmesh.new()                                                     # fence: posts + two rails
    f0, f1 = FENCE["polyline"]
    pw = FENCE["post_width"] / 2
    x = f0[0]
    while x <= f1[0] + 1e-9:
        add_box(bm, w((x - pw, f0[1] - pw, 0.0)), w((x + pw, f0[1] + pw, FENCE["height"])))
        x += FENCE["post_spacing"]
    for rz in FENCE["rail_heights"]:
        add_box(bm, w((f0[0], f0[1] - 0.03, rz - 0.04)), w((f1[0], f0[1] + 0.03, rz + 0.04)))
    objs["fence_1"] = finish(bm, "site_fence_1", [M["fence_wood"]], coll)

    bm = bmesh.new()                                                     # pole: tapered cylinder + crossarm
    bx, by = POLE["base"]
    revolve(bm, w((bx, by))[0], w((bx, by))[1], [(0.0, POLE["radius_base"]), (POLE["height"], POLE["radius_top"])])
    hz = POLE["head_z"]
    add_box(bm, w((bx - POLE["arm_length"] / 2, by - 0.04, hz - 0.04)), w((bx + POLE["arm_length"] / 2, by + 0.04, hz + 0.04)))
    objs["pole_1"] = finish(bm, "site_pole_1", [M["pole_grey"]], coll)
    return objs, M


def build_truth(variant):
    """INTENDED numbers for every kit, world coordinates. Never carries the injected error."""
    ml = main_centerline()
    off = ROAD_W / 2 + CURB_W / 2
    gap0, gap1 = JUNCTION_X - SIDE_W / 2, JUNCTION_X + SIDE_W / 2
    curbs = [offset_polyline(ml, -off),
             offset_polyline([p for p in ml if p[0] <= gap0], off),
             offset_polyline([p for p in ml if p[0] >= gap1], off)]
    trees = []
    for tid, base, height, cbase, crown, profile, leaf, radii, _ in TREES:
        trees.append({"id": tid, "kit": "site.tree", "class": "tree", "object": f"site_{tid}",
                      "params": {"trunk_base": wp(base) + [0.0], "height": height, "crown_base_height": cbase,
                                 "crown_radius_sectors": [crown] * 8, "profile": profile, "leaf_type": leaf,
                                 "trunk_radii": list(radii)}})
    return {
        "schema": "site-truth/1", "domain": "site", "variant": variant,
        "origin": list(ORIGIN), "site_bounds": list(SITE), "ground_z": 0.0,
        "splat_offset_m": SPLAT_OFFSET, "splat_noise_sigma_m": SPLAT_SIGMA, "seed": SEED,
        "materials": {k: list(v) for k, v in MATS.items()},
        "objects": [
            {"id": "road", "kit": "site.road", "class": "asphalt", "object": "site_road_1",
             "params": {"edges": [{"id": "e1", "centerline": [wp(p) for p in ml], "width": ROAD_W},
                                  {"id": "e2", "centerline": [wp(p) for p in side_centerline(built=False)],
                                   "width": SIDE_W}],
                        "junctions": [{"at": wp((JUNCTION_X, 0.0)), "kind": "T", "width": SIDE_W}],
                        "surface_z": ROAD_TOP, "slab_z": 0.0, "camber": 0.0}},
            {"id": "curb", "kit": "site.curb", "class": "curb", "object": "site_curb_1",
             "params": {"polylines": [[wp(p) for p in c] for c in curbs], "width": CURB_W, "top_z": CURB_H,
                        "chamfer": CURB_CHAMFER, "step_above_road": CURB_H - ROAD_TOP, "gap_at_junction": True}},
            {"id": "lawn", "kit": "site.area", "class": "grass", "object": "site_lawn_1",
             "params": {"boundary": list(SITE), "surface_z": 0.0}},
        ] + trees + [
            {"id": "hedge_1", "kit": "site.hedge", "class": "hedge", "object": "site_hedge_1",
             "params": {"centerline": [wp(p) for p in HEDGE["centerline"]], "width": HEDGE["width"],
                        "height": HEDGE["height"], "top": HEDGE["top"]}},
            {"id": "fence_1", "kit": "site.fence", "class": "fence", "object": "site_fence_1",
             "params": {"polyline": [wp(p) for p in FENCE["polyline"]], "post_spacing": FENCE["post_spacing"],
                        "height": FENCE["height"], "rail_heights": FENCE["rail_heights"],
                        "post_width": FENCE["post_width"], "type": FENCE["type"]}},
            {"id": "pole_1", "kit": "site.pole", "class": "pole", "object": "site_pole_1",
             "params": {"base": wp(POLE["base"]) + [0.0], "height": POLE["height"],
                        "radius_base": POLE["radius_base"], "radius_top": POLE["radius_top"],
                        "head": POLE["head"], "head_z": POLE["head_z"], "arm_length": POLE["arm_length"]}},
        ],
    }


# ----------------------------------------------------------------------------- point cloud
def sample_cloud(objs, n_ground, n_obj, rng):
    """Area-weighted surface samples; ground slab keeps upward faces only (like make_scene.py)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ground_tris, obj_tris = [], []
    for oid, ob in objs.items():
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        V = np.array([tuple(ob.matrix_world @ v.co) for v in me.vertices])
        for t in me.loop_triangles:
            T3 = V[list(t.vertices)]
            cr = np.cross(T3[1] - T3[0], T3[2] - T3[0])
            n = np.linalg.norm(cr)
            if n < 1e-12:
                continue
            if oid == "lawn":
                if cr[2] <= 1e-9:                     # upward faces only: the slab underside is not ground
                    continue
                ground_tris.append((T3, cr / n))
            else:
                obj_tris.append((T3, cr / n))
        ev.to_mesh_clear()

    def pick(tris, n):
        T = np.array([t[0] for t in tris])
        N = np.array([t[1] for t in tris])
        area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
        idx = rng.choice(len(tris), n, p=area / area.sum())
        r1, r2 = rng.random(n), rng.random(n)
        s = np.sqrt(r1)
        P = (1 - s)[:, None] * T[idx, 0] + (s * (1 - r2))[:, None] * T[idx, 1] + (s * r2)[:, None] * T[idx, 2]
        return P, N[idx]

    Pg, Ng = pick(ground_tris, n_ground)
    Po, No = pick(obj_tris, n_obj)
    P = np.vstack([Pg, Po])
    N = np.vstack([Ng, No])
    P = P + N * SPLAT_OFFSET + rng.normal(0, SPLAT_SIGMA, P.shape)   # splat-like: centre offset + noise
    return P.astype(np.float32)


# ----------------------------------------------------------------------------- main
def args():
    rest = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    a = {"out": os.path.join(HERE, "scene"), "variant": "good", "engine": "cycles", "samples": 32,
         "points": 150000, "ground_points": 50000}
    for i, t in enumerate(rest):
        if t == "--out":
            a["out"] = rest[i + 1]
        elif t == "--variant":
            a["variant"] = rest[i + 1]
        elif t == "--engine":
            a["engine"] = rest[i + 1]
        elif t == "--samples":
            a["samples"] = int(rest[i + 1])
        elif t == "--points":
            a["points"] = int(rest[i + 1])
        elif t == "--ground-points":
            a["ground_points"] = int(rest[i + 1])
    if a["variant"] not in ("good", "shifted-road", "missing-curb", "wrong-tree-height"):
        raise SystemExit(f"make_site: unknown variant {a['variant']!r}")
    return a


def look_c2w(loc, target):
    """OpenCV camera->world for a camera at loc looking at target, z up (same as make_scene.py)."""
    loc, target = np.array(loc, float), np.array(target, float)
    zc = target - loc
    zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    yc = np.cross(zc, xc)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = xc, yc, zc, loc
    return M


def main():
    a = args()
    out = os.path.abspath(a["out"])
    raw = os.path.join(out, "raw")
    for d in (os.path.join(raw, "frames"), os.path.join(raw, "masks"), os.path.join(raw, "reconstruction")):
        os.makedirs(d, exist_ok=True)
    bpy.ops.wm.read_homefile(use_empty=True)      # empty scene (a factory reset would kill a live bridge)
    sc = bpy.context.scene
    coll = bpy.data.collections.new("Site")
    sc.collection.children.link(coll)

    objs, M = build_objects(a["variant"], coll)
    world = bpy.data.worlds.new("sky")
    sc.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.68, 0.85, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.6
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 2.2
    sun.rotation_euler = (math.radians(50), 0, math.radians(140))
    coll.objects.link(sun)

    cam = bpy.data.objects.new("photo_cam", bpy.data.cameras.new("photo_cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    color_mgmt.apply_qa_view(sc)                       # Standard: measured colours stay measured
    frames = []
    for name, loc, tgt, fx, cx, cy in CAMS:
        loc_w = (ORIGIN[0] + loc[0], ORIGIN[1] + loc[1], loc[2])
        tgt_w = (ORIGIN[0] + tgt[0], ORIGIN[1] + tgt[1], tgt[2])
        c2w = look_c2w(loc_w, tgt_w)
        f = dict(name=name, w=W, h=H, fx=fx, fy=fx, cx=cx, cy=cy, c2w=c2w)
        render_cams.setup_photo_camera(cam, f, 1.0)
        sc.render.engine = render_cams.engine_id(a["engine"])
        sc.cycles.samples = a["samples"]
        sc.cycles.use_denoising = True
        sc.render.film_transparent = False
        sc.render.image_settings.file_format = "JPEG"
        sc.render.image_settings.quality = 90
        sc.render.filepath = os.path.join(raw, "frames", f"{name}.jpg")
        bpy.ops.render.render(write_still=True)
        frames.append({"name": name, "file": f"frames/{name}.jpg", "width": W, "height": H, "fx": fx, "fy": fx,
                       "cx": cx, "cy": cy, "c2w": np.round(c2w, 6).tolist()})
        print(f"make_site: photo {name}")

    # object-ID masks: one flat emission colour per object, 1 sample, no denoise, tiny filter (hard edges)
    for oid, ob in objs.items():
        rgb = PALETTE[oid][2]
        ob.data.materials.clear()
        ob.data.materials.append(emission(f"mask_{oid}", rgb))
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 1.0
    sc.cycles.samples = 1
    sc.cycles.use_denoising = False
    sc.cycles.filter_width = 0.01
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    for f in frames:
        render_cams.setup_photo_camera(cam, dict(name=f["name"], w=W, h=H, fx=f["fx"], fy=f["fy"],
                                                 cx=f["cx"], cy=f["cy"],
                                                 c2w=np.array(f["c2w"])), 1.0)
        sc.render.filepath = os.path.join(raw, "masks", f"{f['name']}.png")
        bpy.ops.render.render(write_still=True)
        print(f"make_site: mask {f['name']}")
    with open(os.path.join(raw, "masks", "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"background": [0, 0, 0],
                   "palette": [{"rgb": list(PALETTE[oid][2]), "id": oid, "kit": PALETTE[oid][0],
                                "class": PALETTE[oid][1],
                                "object": objs[oid].name if oid in objs else None} for oid in PALETTE],
                   "note": "synthetic object-ID masks; nearest palette colour within 24/255 = that id, black = none"},
                  fh, indent=1)

    rng = np.random.default_rng(SEED)
    P = sample_cloud(objs, a["ground_points"], a["points"] - a["ground_points"], rng)
    np.savez_compressed(os.path.join(raw, "reconstruction", "points.npz"), xyz=P)
    with open(os.path.join(raw, "frames.json"), "w", encoding="utf-8") as fh:
        json.dump({"frames": frames, "note": "synthetic: camera->world, OpenCV (x right, y down, z forward), metres"},
                  fh, indent=1)
    truth = build_truth(a["variant"])
    truth["point_cloud"] = {"n_points": int(len(P)), "n_ground": a["ground_points"]}
    truth["cameras"] = {"n": len(frames), "engine": a["engine"], "photo_samples": a["samples"]}
    truth["masks"] = {"engine": "cycles", "samples": 1}
    with open(os.path.join(raw, "truth.json"), "w", encoding="utf-8") as fh:
        json.dump(truth, fh, indent=1)
    print(f"make_site: done variant={a['variant']} -> {out} ({len(P)} points, {len(objs)} objects)")


if __name__ == "__main__":
    main()