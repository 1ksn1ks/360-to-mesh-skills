#!/usr/bin/env python3
"""Support contact: parts are seated on what holds them up, and a gap fails.

No Blender. Run: python tests/test_support.py
Research note: docs/research/contact-by-construction.md
Known-bad index: tests/known_bad/README.md
"""
import json
import math
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "360-build-factory", "scripts"))
sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "360-staged-modelling", "scripts"))

import artifact_gate  # noqa: E402
import factory_runner  # noqa: E402
import kit_checkers  # noqa: E402
import mesh_check  # noqa: E402
import support  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def box(x0, x1, y0, y1, z0, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 1, 2), (0, 2, 3), (4, 7, 6), (4, 6, 5),
         (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    return v, f


def part(name, verts, polys, **props):
    return {"name": name, "verts": verts, "polys": polys, "props": props}


def place(verts, cx, cy, z0):
    return [(x + cx, y + cy, z + z0) for x, y, z in verts]


def prism(profile, x0, x1):
    n = len(profile)
    v = [(x, y, z) for x in (x0, x1) for y, z in profile]
    f = [tuple(range(n)), tuple(range(2 * n - 1, n - 1, -1))]
    f += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    return v, f


def flat_dem(z, n=8):
    return support.Terrain({"x0": -20.0, "y0": -20.0, "G": 1.0, "dem": np.full((n, n), float(z))}, [])


def sloped_dem():
    g, n = 1.0, 30
    dem = np.empty((n, n))
    for j in range(n):
        for i in range(n):
            dem[j, i] = 0.2 * ((i + 0.5) * g)
    return support.Terrain({"x0": 0.0, "y0": 0.0, "G": g, "dem": dem}, [])


def has(fails, *bits):
    return any(all(b in f for b in bits) for f in fails)


def topdown():
    c2w = np.eye(4)
    c2w[:3, 2] = (0.0, 0.0, -1.0)
    c2w[:3, 3] = (0.0, 0.0, 40.0)
    return {"name": "top", "w2c": np.linalg.inv(c2w), "fx": 200.0, "fy": 200.0,
            "cx": 160.0, "cy": 120.0, "W": 320, "H": 240}


def upright(name):
    c2w = np.eye(4)
    c2w[:3, 0] = (1.0, 0.0, 0.0)
    c2w[:3, 1] = (0.0, 0.0, -1.0)
    c2w[:3, 2] = (0.0, 1.0, 0.0)
    c2w[:3, 3] = (0.0, -10.0, 1.5)
    return {"name": name, "w2c": np.linalg.inv(c2w), "fx": 500.0, "fy": 500.0,
            "cx": 320.0, "cy": 240.0, "W": 640, "H": 480}


def percent_box(frame, verts):
    pix, depth = support.project(frame, verts)
    p = pix[np.asarray(depth) > 0.0]
    return [float(p[:, 0].min()) / frame["W"] * 100.0, float(p[:, 1].min()) / frame["H"] * 100.0,
            float(p[:, 0].max()) / frame["W"] * 100.0, float(p[:, 1].max()) / frame["H"] * 100.0]


def test_formulas():
    k = (4.6 - 3.0) / 2.5
    pitch = math.degrees(math.atan(k))
    ze = support.eave_z(3.0, 0.30, pitch)
    zr = support.ridge_z(3.0, 2.5, pitch)
    check(abs(ze - (3.0 - 0.30 * k)) < 1e-9, "eave underside at the overhang is 2.808 m ({:.4f})".format(ze))
    check(abs(zr - 4.6) < 1e-9, "ridge underside is 4.6 m")
    check(abs(support.eave_z(3.0, 0.0, pitch) - 3.0) < 1e-9, "zero overhang meets the plate")
    keys = support.absolute_keys({"wall_h": 3, "pitch_deg": 30, "ground_z": 0})
    check(keys == [], "ground_z alone is the flat-site datum ({})".format(keys))
    check(support.absolute_keys({"eave_z": 1, "ground_z": 0}) == ["eave_z"], "a typed eave is rejected")
    check(support.absolute_keys({"ground_z": 0}, terrain=object()) == ["ground_z"],
          "ground_z is rejected once a terrain exists")
    check("z" in support.absolute_keys({"z": 1, "cx": 0}), "an absolute z is rejected")


def test_example_profile():
    """The synthetic house: underside at the wall line equals the eave, ridge equals 4.6."""
    ox, oy = 10.0, 5.0
    k = (4.6 - 3.0) / 2.5
    pitch = math.degrees(math.atan(k))
    ze = support.eave_z(3.0, 0.30, pitch)
    th = 0.15 / math.cos(math.atan(k))
    poly = [(-2.8, ze), (0.0, 4.6), (2.8, ze), (2.8, ze + th), (0.0, 4.6 + th), (-2.8, ze + th)]
    rv, rf = prism(poly, -4.3, 4.3)
    wv, wf = box(-4.0, 4.0, -2.5, 2.5, 0.0, 3.0)
    gv, gf = prism([(-2.5, 3.0), (2.5, 3.0), (0.0, 4.6)], -4.0, -3.75)
    parts = [part("B01_walls", place(wv, ox, oy, 0), wf),
             part("B01_gables", place(gv, ox, oy, 0), gf),
             part("B01_roof", place(rv, ox, oy, 0), rf),
             part("Site_ground", *box(-15, 15, -12, 12, -0.2, 0.0))]
    fails = support.contact_failures(parts, None, "b01", support.TOL_M)
    check(not fails, "example profile has no gap ({})".format(fails))
    raised = part("B01_roof", [(x, y, z + 0.2) for x, y, z in place(rv, ox, oy, 0)], rf)
    fails = support.contact_failures([parts[0], parts[1], raised], None, "b01", support.TOL_M)
    check(has(fails, "gap", "B01_roof", "B01_walls"), "a roof 0.2 m up fails even where a sample still meets ({})".format(fails))
    tiny = part("B01_roof", [(x, y, z + 0.01) for x, y, z in place(rv, ox, oy, 0)], rf)
    fails = support.contact_failures([parts[0], parts[1], tiny], None, "b01", support.TOL_M)
    check(not fails, "1 cm of clearance passes ({})".format(fails))


def test_slab_relations():
    wall = part("B01_walls", *box(-2, 2, -1, 1, 0, 3))
    sunk = part("B01_roof", *box(-2.2, 2.2, -1.2, 1.2, 2.8, 3.2))
    fails = support.contact_failures([wall, sunk], None, None, support.TOL_M)
    check(has(fails, "overlap"), "a support top inside the slab is an overlap ({})".format(fails))
    below = part("B01_roof", *box(-2.2, 2.2, -1.2, 1.2, 2.4, 2.7))
    fails = support.contact_failures([wall, below], None, None, support.TOL_M)
    check(has(fails, "gap"), "a roof entirely below the wall is a gap ({})".format(fails))


def test_terrain_seat():
    terrain = sloped_dem()
    cx, cy, length, width, wall_h, pitch, over = 10.0, 10.0, 4.0, 2.0, 3.0, 30.0, 0.3
    hl, hw = length / 2.0, width / 2.0
    bases = support.seat_bases(support.footprint_xy(cx, cy, length, width, 0), terrain, "b01")
    check(bases is not None and max(bases) - min(bases) > support.TOL_M, "the slope is sampled under the footprint")
    z0 = min(bases)
    local = [b - z0 for b in bases]
    plate = support.plate_z(bases, wall_h) - z0
    ze = support.eave_z(plate, over, pitch)
    zr = support.ridge_z(plate, hw, pitch)
    th = 0.12 / math.cos(math.radians(pitch))
    wy = hw + over
    wv, wf = support.seated_gable(hl, hw, local, plate, zr)
    rv, rf = prism([(-wy, ze), (0.0, zr), (wy, ze), (wy, ze + th), (0.0, zr + th), (-wy, ze + th)],
                   -(hl + 0.25), hl + 0.25)
    walls = part("B01_walls", place(wv, cx, cy, z0), wf)
    roof = part("B01_roof", place(rv, cx, cy, z0), rf)
    bot = min(walls["verts"], key=lambda p: p[2])
    check(abs(bot[2] - terrain.height(bot[0], bot[1], "b01")) < 1e-6, "the lowest wall corner sits on the terrain")
    fails = support.contact_failures([walls, roof], terrain, "b01", support.TOL_M)
    check(not fails, "seated walls and roof meet on a slope ({})".format(fails))
    px, py = cx, cy - hw
    pb, pt = support.post_span(px, py, terrain, z0 + plate, "b01")
    post = part("B01_post", *support.box_mesh(px - 0.01, px + 0.01, py - 0.01, py + 0.01, pb, pt))
    fails = support.contact_failures([walls, roof, post], terrain, "b01", support.TOL_M)
    check(not fails, "a post from the terrain to the plate meets the roof ({})".format(fails))
    raised = part("B01_walls", [(x, y, z + 0.4) for x, y, z in walls["verts"]], wf)
    fails = support.contact_failures([raised, roof], terrain, "b01", support.TOL_M)
    check(has(fails, "gap", "terrain"), "a base above the terrain fails ({})".format(fails))
    buried = part("B01_walls", [(x, y, z - 0.4) for x, y, z in walls["verts"]], wf)
    fails = support.contact_failures([buried], terrain, "b01", support.TOL_M)
    check(has(fails, "overlap", "terrain"), "a buried base fails ({})".format(fails))
    outside = part("B01_walls", *box(80, 84, 80, 82, 0, 3))
    fails = support.contact_failures([outside], terrain, "b01", support.TOL_M)
    check(has(fails, "no terrain under"), "no height under a part fails ({})".format(fails))
    try:
        support.post_span(80, 80, terrain, 3, "b01")
        check(False, "a post with no terrain raises")
    except ValueError as exc:
        check("no terrain under post" in str(exc), "a post with no terrain raises")
    try:
        support.post_span(cx, cy, terrain, 0.0, "b01")
        check(False, "a post top under the terrain raises")
    except ValueError as exc:
        check("below the terrain" in str(exc), "a post top under the terrain raises")


def test_float_pattern():
    """Walls and a post 0.4 m up, roof another 0.2 m up. One corner still touches. Both gaps fail."""
    terrain = flat_dem(0.0, 30)
    wall_v = [(-2, -1, 0.4), (2, -1, 0.4), (2, 1, 0.4), (-2, 1, 0.0),
              (-2, -1, 3.4), (2, -1, 3.4), (2, 1, 3.4), (-2, 1, 3.4)]
    wall_f = [(0, 1, 2), (0, 2, 3), (4, 5, 6, 7), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    high = box(-2, 2, -1, 0.5, 3.6, 3.8)
    touch = ([-2, 1, 3.4], [-2.2, 1, 3.4], [-2, 1.2, 3.4])
    roof_v = list(high[0]) + list(touch)
    roof_f = list(high[1]) + [(8, 9, 10)]
    post = part("B01_post", *support.box_mesh(-0.05, 0.05, -0.05, 0.05, 0.4, 3.4))
    parts = [part("B01_walls", wall_v, wall_f), part("B01_roof", roof_v, roof_f), post,
             part("Site_ground", *box(-8, 8, -8, 8, -0.2, 0.0))]
    fails = support.contact_failures(parts, terrain, "b01", support.TOL_M)
    check(has(fails, "gap", "terrain", "B01_walls"), "a base gap fails when one corner still touches ({})".format(fails))
    check(has(fails, "gap", "B01_roof"), "the eave gap fails on its own ({})".format(fails))
    check(not has(fails, "Site_ground"), "the ground mesh is not a base")
    check(not support.sits_on_terrain("B01_gables"), "a gable is not a terrain base")
    check(support.bears_on_roof("B01_gables"), "a gable bears on the roof")
    check(support.sits_on_terrain("B01_walls") and support.bears_on_roof("B01_walls"), "walls do both")
    check(support.sits_on_terrain("B01_posts") and support.bears_on_roof("B01_posts"), "posts do both")
    check(not support.is_base("Site_ground") and not support.bears_on_roof("Site_ground"), "site ground is neither")
    check(support.sits_on_terrain("Yard_fence") and not support.bears_on_roof("Yard_fence"), "a fence is ground only")
    check(support.sits_on_terrain("Yard_pole") and not support.bears_on_roof("Yard_pole"), "a pole is ground only")


def test_seated_gable_ridge_is_not_a_base_gap():
    """A seated gable passes. Its ridge is not a terrain gap.

    Research: docs/research/support-contact-fix.md
    The 0.20 m lift is the raise that already fails a roof, four times TOL_M.
    """
    terrain = sloped_dem()
    cx, cy, length, width, wall_h, pitch = 10.0, 10.0, 4.0, 2.0, 3.0, 30.0
    hl, hw = length / 2.0, width / 2.0
    bases = support.seat_bases(support.footprint_xy(cx, cy, length, width, 0), terrain, "b01")
    z0 = min(bases)
    local = [b - z0 for b in bases]
    plate = support.plate_z(bases, wall_h) - z0
    ridge = support.ridge_z(plate, hw, pitch)
    wv, wf = support.seated_gable(hl, hw, local, plate, ridge)
    walls = part("B01_walls", place(wv, cx, cy, z0), wf)
    samples = support.bottom_samples(walls["verts"], walls["polys"])
    check(len(samples) >= 4, "the underside has a sample at each base corner ({})".format(len(samples)))
    for x, y, z in samples:
        ground = terrain.height(x, y, "b01")
        check(ground is not None and abs(z - ground) <= support.TOL_M,
              "underside at ({:.2f}, {:.2f}) is the base ({:.3f} vs {:.3f})".format(
                  x, y, z, -1.0 if ground is None else ground))
    fails = support.contact_failures([walls], terrain, "b01", support.TOL_M)
    check(not fails, "a seated gable has no terrain gap from its ridge ({})".format(fails))
    check(not has(fails, "4.38"), "a seated gable does not report a 4.38 m gap ({})".format(fails))
    lifted = part("B01_walls", [(x, y, z + 0.20) for x, y, z in walls["verts"]], wf)
    fails = support.contact_failures([lifted], terrain, "b01", support.TOL_M)
    check(has(fails, "gap", "terrain", "0.20"),
          "the same gable lifted 0.20 m fails that lift ({})".format(fails))
    check(not has(fails, "4.38"), "the lift is not reported as a 4.38 m ridge gap ({})".format(fails))


def test_base_clear_of_its_support():
    """A whole base 0.20 m above the terrain fails. 0.20 m is four times TOL_M.

    Research: docs/research/support-contact-fix.md
    """
    terrain = flat_dem(0.0, 30)
    raised = part("B01_walls", *box(-2, 2, -1, 1, 0.20, 3.0))
    fails = support.contact_failures([raised], terrain, "b01", support.TOL_M)
    check(has(fails, "gap", "terrain", "B01_walls", "0.20"),
          "a base 0.20 m above its support fails ({})".format(fails))
    check(not has(fails, "3.00"), "the gap is the underside, not the top of the part ({})".format(fails))


def test_families_and_fence():
    terrain = flat_dem(0.0, 80)
    annex = part("B01_annex_walls", *box(6, 9, -1, 1, 0, 2.5))
    main_w = part("B01_walls", *box(-2, 2, -1, 1, 0, 3))
    main_r = part("B01_roof", *box(-2.4, 2.4, -1.4, 1.4, 3.0, 3.2))
    fails = support.contact_failures([annex, main_w, main_r], terrain, None, support.TOL_M)
    check(not fails, "an annex under the main roof, with no annex roof, is not a support gap ({})".format(fails))
    fence = part("Yard_fence", *box(20, 24, 0, 0.2, 0, 1.2))
    pole = part("Yard_pole", *support.box_mesh(25, 25.15, 1, 1.15, 0, 4))
    fails = support.contact_failures([fence, pole, main_r], terrain, None, support.TOL_M)
    check(not fails, "a fence and a pole do not have to meet a roof that misses them ({})".format(fails))
    floating = part("B01_walls", *box(0, 1, 0, 1, 0.4, 3), logic_exempt="support: the photos show it")
    fails, exempted, _notes = support.check_mesh([floating], terrain=terrain)
    check(not fails and exempted and exempted[0]["reason"].startswith("the photos"),
          "a support exemption skips the part ({}, {})".format(fails, exempted))


def test_cover_and_near():
    quad = [(0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0)]
    mid = np.array([[2.0, 2.0, 0.1]])
    check(bool(support.near_mask(mid, support.iter_tris(quad, [(0, 1, 2, 3)], False), 0.5)[0]),
          "a point on a quad face is near the triangle, not only a vertex")
    wall = part("B01_walls", *box(-2, 2, -2, 2, 0, 3))
    ground = part("Site_ground", *box(-6, 6, -6, 6, 0.5, 0.6))
    terrace = np.array([[3.2, 0.0, 0.7]] * 40)
    frame = topdown()
    fails, _ex, notes = support.check_mesh([wall, ground], terrain=None, frames=[frame], points=terrace,
                                           footprint=(-6, -6, 6, 6))
    check(not any("not covered" in f for f in fails),
          "points on the ground mesh are not unexplained structure ({}, {})".format(fails, notes))
    wing = np.array([(x, y, 3.0) for x in np.linspace(6.0, 14.0, 16) for y in np.linspace(-3.0, 3.0, 10)])
    fails, _ex, _notes = support.check_mesh(
        [wall], terrain=None, frames=[frame], points=wing, footprint=(-3, -4, 15, 4))
    check(has(fails, "photo structure not covered"), "a wing in the photos that the model misses fails ({})".format(fails))
    fringe = np.array([[2.16, y, 1.5] for y in np.linspace(-1, 1, 40)])
    fails, _ex, _notes = support.check_mesh([wall], terrain=None, frames=[frame], points=fringe)
    check(not any("not covered" in f for f in fails), "a 0.16 m fringe is within 0.5 m ({})".format(fails))
    on_wall = np.array([[0.0, -2.0, 2.0]] * 40)
    low = np.array([[0.0, 0.0, 0.0]] * 40)
    fails, _ex, _notes = support.check_mesh([wall], terrain=None, frames=[frame], points=np.vstack([on_wall, low]))
    check(not any("not covered" in f for f in fails), "ground-height points are not unexplained ({})".format(fails))


def test_evidence():
    frame = upright("shot_a")
    frame2 = upright("shot_b")
    verts = [(-0.4, 0.0, 1.1), (0.4, 0.0, 1.1), (0.4, 0.0, 1.9), (-0.4, 0.0, 1.9)]
    window = part("B01_windows", verts, [(0, 1, 2, 3)])
    win_box = percent_box(frame, verts)
    one = {"shot_a": [{"type": "window", "box": win_box}]}
    fails = support.evidence_failures([window], [frame], one, {})
    check(has(fails, "need 2"), "one photo is not enough ({})".format(fails))
    two = {"shot_a": [{"type": "window", "box": win_box}], "shot_b": [{"type": "window", "box": win_box}]}
    fails = support.evidence_failures([window], [frame, frame2], two, {})
    check(not fails, "two window photos pass ({})".format(fails))
    index = {"shot_a": {"b01/windows": win_box}, "shot_b": {"b01/windows": win_box}}
    fails = support.evidence_failures([window], [], {}, index)
    check(not fails, "a photo-index tail match counts ({})".format(fails))
    wall_v = [(-3, 0, 0), (3, 0, 0), (3, 0, 3), (-3, 0, 3)]
    wall = part("B01_walls", wall_v, [(0, 1, 2, 3)])
    wide = percent_box(frame, wall_v)
    span_x = (wide[2] - wide[0]) * 0.2
    span_y = (wide[3] - wide[1]) * 0.2
    opening = [wide[0] + span_x, wide[1] + span_y, wide[2] - span_x, wide[3] - span_y]
    opens = {"shot_a": [{"type": "opening", "box": opening}], "shot_b": [{"type": "opening", "box": opening}]}
    fails = support.evidence_failures([wall], [frame, frame2], opens, {})
    check(has(fails, "open front"), "an open front the model fills fails ({})".format(fails))
    door = part("B01_door", wall_v, [(0, 1, 2, 3)])
    doors = {"shot_a": [{"type": "door", "box": opening}], "shot_b": [{"type": "door", "box": opening}]}
    fails = support.evidence_failures([door], [frame, frame2], doors, {})
    check(not has(fails, "open front"), "a closed door overlapping a door box does not fail ({})".format(fails))
    gutter = part("B01_gutter", *box(-1, 1, -0.2, 0, 2.5, 2.7))
    fails, _ex, _notes = support.check_mesh([gutter, window], evidence=True)
    check(has(fails, "B01_windows", "0 photo"), "no openings file fails a window closed ({})".format(fails))
    check(not has(fails, "B01_gutter"), "a gutter is not evidence-gated ({})".format(fails))
    fails, _ex, _notes = support.check_mesh([window], evidence=False)
    check(not fails, "evidence off produces no evidence failure ({})".format(fails))


def test_factory_and_paths():
    template = os.path.join(ROOT, ".claude", "skills", "360-build-factory", "templates", "factory.config.json")
    doc = json.load(open(template, encoding="utf-8"))
    check(doc["gate"].get("support_evidence") is True, "the factory template turns evidence on")
    check("support_evidence" in factory_runner.GATE_KEYS, "the gate keeps the evidence flag")
    check(kit_checkers.REGISTRY["building"].get("support") == "support", "the building registry names support")
    check(kit_checkers.checker_for("building.gable")["rules"] == "roof_logic", "card and roof rules are unchanged")

    def cmd(gate):
        return factory_runner.gate_cmd({"gate": gate, "min_blends": 3, "min_qa_images": 12, "_queue": "q.md"}, "wiki/b01")

    on = cmd({"mesh_check": True})
    check("--mesh-check" in on and "--evidence" in on, "mesh check implies evidence when the key is omitted")
    off = cmd({"mesh_check": True, "support_evidence": False})
    check("--mesh-check" in off and "--evidence" not in off, "support_evidence false omits --evidence")
    check("--evidence" not in cmd({}), "no mesh check means no evidence flag")
    bare = mesh_check.parse(["blender", "-b", "a.blend", "--python", "mesh_check.py"])
    check(bare["support"] is False and bare["evidence"] is False, "a direct mesh_check does not turn support on")
    flagged = mesh_check.parse(["blender", "--", "--support", "--dem", "d.npz", "--evidence", "--support-tol", "0.05"])
    check(flagged["support"] and flagged["dem"] == "d.npz" and flagged["evidence"] and flagged["support_tol"] == 0.05,
          "the support flags parse")
    tmp = tempfile.mkdtemp()
    bdir = os.path.join(tmp, "wiki", "b01")
    os.makedirs(os.path.join(bdir, "scripts"))
    os.makedirs(os.path.join(tmp, "wiki", "scripts"))
    os.makedirs(os.path.join(tmp, "terrain"))
    os.makedirs(os.path.join(tmp, "raw", "reconstruction"))
    for path in (os.path.join(tmp, "terrain", "dem.npz"), os.path.join(tmp, "raw", "frames.json"),
                 os.path.join(tmp, "raw", "reconstruction", "points.npz"), os.path.join(tmp, "raw", "photo_index.json"),
                 os.path.join(bdir, "scripts", "opening_dets.json"), os.path.join(tmp, "wiki", "scripts", "opening_dets.json")):
        open(path, "wb").close()
    found = artifact_gate.support_paths(bdir)
    check(found["openings"] and os.path.basename(os.path.dirname(str(found["openings"]))) == "scripts"
          and str(found["openings"]).startswith(bdir), "openings come from the building folder, not its parent")
    tail = artifact_gate.mesh_check_tail(bdir, support=True, evidence=False)
    check("--support" in tail and "--dem" in tail and "--frames" in tail and "--points" in tail
          and "--evidence" not in tail and "--openings" not in tail, "support discovers the terrain and the cameras")
    tail = artifact_gate.mesh_check_tail(bdir, support=True, evidence=True)
    check("--evidence" in tail and "--openings" in tail and "--index" in tail, "evidence adds the opening files")


T_WALL = 0.3


def wall_with_opening(depth, x0=-0.5, x1=0.5, z0=1.0, z1=2.0):
    """A 6 x 0.3 x 3 m wall (front y=0, back y=0.3) with an opening in the front face.

    depth < 0.3: a recessed pocket with a back face at y=depth. depth = 0.3: a through opening. As a boolean cut
    leaves it, the faces around the hole are triangles to the outer corners, so the top face keeps its four corner
    vertices and nothing above the opening corners. Research: docs/research/shell-fit-and-infill-support.md (B3).
    """
    v = [(-3, 0, 0), (3, 0, 0), (3, 0, 3), (-3, 0, 3),
         (-3, T_WALL, 0), (3, T_WALL, 0), (3, T_WALL, 3), (-3, T_WALL, 3),
         (x0, 0, z0), (x1, 0, z0), (x1, 0, z1), (x0, 0, z1),
         (x0, depth, z0), (x1, depth, z0), (x1, depth, z1), (x0, depth, z1)]

    def holed(o, h):
        return [(o[0], o[1], h[1]), (o[0], h[1], h[0]), (o[1], o[2], h[2]), (o[1], h[2], h[1]),
                (o[2], o[3], h[3]), (o[2], h[3], h[2]), (o[3], o[0], h[0]), (o[3], h[0], h[3])]
    f = holed((0, 1, 2, 3), (8, 9, 10, 11))
    f += [(3, 2, 6, 7), (0, 4, 5, 1), (0, 3, 7, 4), (1, 5, 6, 2)]               # top, bottom, ends
    f += [(8, 9, 13, 12), (11, 10, 14, 15), (8, 12, 15, 11), (9, 10, 14, 13)]   # sill, head, reveals
    if depth < T_WALL:
        f += [(4, 5, 6, 7), (12, 13, 14, 15)]                                    # back face, pocket back
    else:
        f += holed((4, 5, 6, 7), (12, 13, 14, 15))
    return v, f


def test_opening_pockets_are_not_roof_gaps():
    """Known-good: a pocket head or a through opening below the plate is not a roof gap. Known-bad: a real gap fails."""
    roof = part("B01_roof", *box(-3.4, 3.4, -0.4, 0.7, 3.0, 3.2))
    pocket = part("B01_walls", *wall_with_opening(0.15))
    old = [z for x, y, z in support.envelope(pocket["verts"], "max") if abs(x + 0.5) < 1e-9]
    check(old and max(old) == 2.0, "the old vertex envelope read the pocket head (2.0) as the wall top ({})".format(old))
    tops = {round(z, 3) for x, y, z in support.top_samples(pocket["verts"], pocket["polys"])}
    check(tops == {3.0}, "top samples are the wall's top face only ({})".format(sorted(tops)))
    fails = support.contact_failures([pocket, roof], None, "b01", support.TOL_M)
    check(not fails, "a recessed pocket under a seated roof is not a gap ({})".format(fails))
    through = part("B01_walls", *wall_with_opening(T_WALL))
    fails = support.contact_failures([through, roof], None, "b01", support.TOL_M)
    check(not fails, "a through opening under a seated roof is not a gap ({})".format(fails))
    low = part("B01_walls", *box(-3, 3, 0, T_WALL, 0, 2.7))
    fails = support.contact_failures([low, roof], None, "b01", support.TOL_M)
    check(has(fails, "gap 0.30", "B01_roof", "B01_walls"), "a wall top 0.30 m under the roof still fails ({})".format(fails))
    lifted = part("B01_roof", *box(-3.4, 3.4, -0.4, 0.7, 3.3, 3.5))
    fails = support.contact_failures([pocket, lifted], None, "b01", support.TOL_M)
    check(has(fails, "gap 0.30"), "a pocket wall under a roof raised 0.30 m still fails ({})".format(fails))


def test_waiver_scope():
    """A support waiver skips only the contact test; on a detail it is invalid. Known-bad: the old waiver dropped
    the walls from the photo cover and skipped the two-photo rule."""
    walls = part("B01_walls", *box(-2, 2, -2, 2, 0, 3), logic_exempt="support: pocket heads read as gaps")
    roof = part("B01_roof", *box(-2.2, 2.2, -2.2, 2.2, 3.0, 3.2))
    door = part("B01_door", *box(-0.5, 0.5, -2.05, -2.0, 0, 2.1))
    face = np.array([(x, -2.0, z) for x in np.linspace(-1.8, 1.8, 12) for z in np.linspace(0.8, 2.6, 8)])
    fails, exempted, _notes = support.check_mesh([walls, roof, door], frames=[upright("side")], points=face)
    check(not has(fails, "not covered"), "a waived wall still covers its own photo points ({})".format(fails))
    check([e["name"] for e in exempted] == ["B01_walls"], "the wall waiver is applied ({})".format(exempted))
    frame = part("B01_door_frame", *box(-0.6, 0.6, -2.1, -2.0, 0, 2.2), logic_exempt="support: one photo only")
    panel = part("B01_door_panel", *box(-0.5, 0.5, -2.08, -2.02, 0, 2.1), logic_exempt="support: one photo only")
    fails, exempted, _notes = support.check_mesh([frame, panel], evidence=True)
    check(has(fails, "waiver on B01_door_frame is not allowed", "evidence rule cannot be waived")
          and has(fails, "waiver on B01_door_panel is not allowed"), "a detail waiver is invalid ({})".format(fails))
    check(has(fails, "B01_door_frame has evidence in 0 photo"), "the two-photo rule still runs on it ({})".format(fails))
    check(not exempted, "an invalid waiver is not listed as applied ({})".format(exempted))
    check(support.waiver_problem("B01_roof") is None and support.waiver_problem("B01_posts") is None,
          "roof and post waivers are valid")
    check(support.waiver_problem("B01_gutter") is not None, "a gutter has no contact test to waive")
    import exempt
    check("support" in exempt.RULES, "exempt.py sets support waivers with a reason")


def test_gate_line_names_the_failure_first():
    """Known-bad: the waiver came first and the 300-character stage log cut the FAIL off."""
    reason = "pocket heads sit below the plate and read as gaps to the roof underside " * 3
    out = ["EXEMPT support B01_walls: {} (applied, not a failure: contact test skipped)".format(reason),
           "FAIL support: photo structure not covered (31%, 900 px)", "mesh_check passed objects: B01_roof",
           "mesh_check: FAIL"]
    line = artifact_gate.mesh_line(out)
    check(line.startswith("FAIL support: photo structure not covered"), "the FAIL comes first ({})".format(line[:60]))
    check("photo structure not covered" in ("FAIL " + line)[:300], "the FAIL survives the stage log cut")
    check([x for x in line.split(" | ") if x.startswith("EXEMPT ")], "the waiver is still a gate warning")


class _Geo(object):
    def __init__(self, name, verts, polys):
        self.name, self.verts = name, np.asarray(verts, float)
        self.tris = support.iter_tris(verts, polys, False)
        self.lo = list(self.verts.min(0))
        self.hi = list(self.verts.max(0))

    def gap(self, other):
        d = [max(0.0, other.lo[k] - self.hi[k], self.lo[k] - other.hi[k]) for k in range(3)]
        return sum(x * x for x in d) ** 0.5


def _touch(a, b, tol):
    """numpy stand-in for mesh_check.touching: vertex-to-surface distance within tol, either way."""
    if a.gap(b) > tol:
        return False
    return bool(support.near_mask(a.verts, b.tris, tol).any() or support.near_mask(b.verts, a.tris, tol).any())


def test_contact_graph_recessed_vs_floating():
    """Known-good: a frame seated sideways into a pocket reaches the ground through its wall.
    Known-bad: a frame 0.30 m out from the wall and a panel hanging 0.20 m clear inside an opening float."""
    pocket = _Geo("B01_walls", *wall_with_opening(0.15))
    seated = _Geo("B01_window_frame", *box(-0.5, 0.5, 0.05, 0.15, 1.0, 2.0))
    out = _Geo("B01_window_frame", *box(-0.5, 0.5, -0.4, -0.3, 1.0, 2.0))
    found = mesh_check.floating_parts([pocket, seated], 0.0, 0.15, 0.10, touch=_touch)
    check(not found, "a frame seated in the pocket reveal is supported ({})".format(found))
    found = mesh_check.floating_parts([pocket, out], 0.0, 0.15, 0.10, touch=_touch)
    check([n for n, _h in found] == ["B01_window_frame"], "a frame 0.30 m out from the wall floats ({})".format(found))
    through = _Geo("B01_walls", *wall_with_opening(T_WALL))
    hanging = _Geo("B01_window_panel", *box(-0.3, 0.3, 0.1, 0.2, 1.2, 1.8))
    found = mesh_check.floating_parts([through, hanging], 0.0, 0.15, 0.10, touch=_touch)
    check([n for n, _h in found] == ["B01_window_panel"], "a panel 0.20 m clear of every reveal floats ({})".format(found))


if __name__ == "__main__":
    test_opening_pockets_are_not_roof_gaps()
    test_waiver_scope()
    test_gate_line_names_the_failure_first()
    test_contact_graph_recessed_vs_floating()
    test_formulas()
    test_example_profile()
    test_slab_relations()
    test_terrain_seat()
    test_float_pattern()
    test_seated_gable_ridge_is_not_a_base_gap()
    test_base_clear_of_its_support()
    test_families_and_fence()
    test_cover_and_near()
    test_evidence()
    test_factory_and_paths()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
