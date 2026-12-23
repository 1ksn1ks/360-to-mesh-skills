#!/usr/bin/env python3
"""Heights by construction, photo coverage, two-photo evidence, and parts that hang free.

No Blender. Run: python tests/test_support.py
Research notes: docs/research/contact-by-construction.md, docs/research/repo-cleanup.md (section 5)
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


def test_terrain_seat():
    """The kit seats a gabled wall on a slope: its four lowest corners are the terrain, its plate is level."""
    terrain, cx, cy = sloped_dem(), 10.0, 10.0
    bases = support.seat_bases(support.footprint_xy(cx, cy, 4.0, 2.0, 0), terrain, "b01")
    check(bases is not None and max(bases) - min(bases) > support.TOL_M, "the slope is sampled under the footprint")
    z0 = min(bases)
    plate = support.plate_z(bases, 3.0) - z0
    verts, _faces = support.seated_gable(2.0, 1.0, [b - z0 for b in bases], plate, support.ridge_z(plate, 1.0, 30.0))
    verts = place(verts, cx, cy, z0)
    off = max(abs(z - terrain.height(x, y, "b01")) for x, y, z in verts[:4])
    check(off < 1e-6, "the lowest wall corners sit on the terrain ({:.6f} m off)".format(off))
    check(max(abs(z - z0 - plate) for _x, _y, z in verts[4:8]) < 1e-9, "the plate is level")


def test_cover_and_near():
    quad = [(0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0)]
    mid = np.array([[2.0, 2.0, 0.1]])
    check(bool(support.near_mask(mid, support.iter_tris(quad, [(0, 1, 2, 3)], False), 0.5)[0]),
          "a point on a quad face is near the triangle, not only a vertex")
    wall = part("B01_walls", *box(-2, 2, -2, 2, 0, 3))
    ground = part("Site_ground", *box(-6, 6, -6, 6, 0.5, 0.6))
    terrace = np.array([[3.2, 0.0, 0.7]] * 40)
    frame = topdown()
    fails, notes = support.check_mesh([wall, ground], frames=[frame], points=terrace, footprint=(-6, -6, 6, 6))
    check(not any("not covered" in f for f in fails),
          "points on the ground mesh are not unexplained structure ({}, {})".format(fails, notes))
    wing = np.array([(x, y, 3.0) for x in np.linspace(6.0, 14.0, 16) for y in np.linspace(-3.0, 3.0, 10)])
    fails, _notes = support.check_mesh([wall], frames=[frame], points=wing, footprint=(-3, -4, 15, 4))
    check(has(fails, "photo structure not covered"), "a wing in the photos that the model misses fails ({})".format(fails))
    fringe = np.array([[2.16, y, 1.5] for y in np.linspace(-1, 1, 40)])
    fails, _notes = support.check_mesh([wall], frames=[frame], points=fringe)
    check(not any("not covered" in f for f in fails), "a 0.16 m fringe is within 0.5 m ({})".format(fails))
    on_wall = np.array([[0.0, -2.0, 2.0]] * 40)
    low = np.array([[0.0, 0.0, 0.0]] * 40)
    fails, _notes = support.check_mesh([wall], frames=[frame], points=np.vstack([on_wall, low]))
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
    fails, _notes = support.check_mesh([gutter, window], evidence=True)
    check(has(fails, "B01_windows", "0 photo"), "no openings file fails a window closed ({})".format(fails))
    check(not has(fails, "B01_gutter"), "a gutter is not evidence-gated ({})".format(fails))
    fails, _notes = support.check_mesh([window], evidence=False)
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
    flagged = mesh_check.parse(["blender", "--", "--support", "--frames", "f.json", "--evidence"])
    check(flagged["support"] and flagged["frames"] == "f.json" and flagged["evidence"], "the support flags parse")
    tmp = tempfile.mkdtemp()
    bdir = os.path.join(tmp, "wiki", "b01")
    os.makedirs(os.path.join(bdir, "scripts"))
    os.makedirs(os.path.join(tmp, "wiki", "scripts"))
    os.makedirs(os.path.join(tmp, "raw", "reconstruction"))
    for path in (os.path.join(tmp, "raw", "frames.json"),
                 os.path.join(tmp, "raw", "reconstruction", "points.npz"), os.path.join(tmp, "raw", "photo_index.json"),
                 os.path.join(bdir, "scripts", "opening_dets.json"), os.path.join(tmp, "wiki", "scripts", "opening_dets.json")):
        open(path, "wb").close()
    found = artifact_gate.support_paths(bdir)
    check(found["openings"] and os.path.basename(os.path.dirname(str(found["openings"]))) == "scripts"
          and str(found["openings"]).startswith(bdir), "openings come from the building folder, not its parent")
    tail = artifact_gate.mesh_check_tail(bdir, support=True, evidence=False)
    check("--support" in tail and "--frames" in tail and "--points" in tail
          and "--evidence" not in tail and "--openings" not in tail, "support discovers the cameras and the cloud")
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


def test_waiver_scope():
    """The contact test is gone, so a support waiver on a wall is only a note. On a detail it is invalid. Known-bad: the
    old waiver dropped the walls from the photo cover and skipped the two-photo rule."""
    walls = part("B01_walls", *box(-2, 2, -2, 2, 0, 3), logic_exempt="support: pocket heads read as gaps")
    roof = part("B01_roof", *box(-2.2, 2.2, -2.2, 2.2, 3.0, 3.2))
    door = part("B01_door", *box(-0.5, 0.5, -2.05, -2.0, 0, 2.1))
    face = np.array([(x, -2.0, z) for x in np.linspace(-1.8, 1.8, 12) for z in np.linspace(0.8, 2.6, 8)])
    fails, notes = support.check_mesh([walls, roof, door], frames=[upright("side")], points=face)
    check(not fails, "a wall with a waiver still covers its own photo points ({})".format(fails))
    check(has(notes, "waiver on B01_walls skips nothing"), "the old waiver is named, never silent ({})".format(notes))
    frame = part("B01_door_frame", *box(-0.6, 0.6, -2.1, -2.0, 0, 2.2), logic_exempt="support: one photo only")
    panel = part("B01_door_panel", *box(-0.5, 0.5, -2.08, -2.02, 0, 2.1), logic_exempt="support: one photo only")
    fails, notes = support.check_mesh([frame, panel], evidence=True)
    check(has(fails, "waiver on B01_door_frame is not allowed", "evidence rule cannot be waived")
          and has(fails, "waiver on B01_door_panel is not allowed"), "a detail waiver is invalid ({})".format(fails))
    check(has(fails, "B01_door_frame has evidence in 0 photo"), "the two-photo rule still runs on it ({})".format(fails))


def test_gate_line_names_the_failure_first():
    """Known-bad: the waiver came first and the 300-character stage log cut the FAIL off."""
    reason = "the ridge is broken off and the photos show it from every side " * 3
    out = ["EXEMPT ridge_height B01_roof: {} (would fail: ridge 0.40 m low)".format(reason),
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


def geos(shift=0.0, **shapes):
    """Named boxes (or ready (verts, polys)) for floating_parts; the last one is raised by shift."""
    out = []
    for name, shape in shapes.items():
        verts, polys = shape if len(shape) == 2 else box(*shape)
        out.append(_Geo(name, [(x, y, z + shift * (name == list(shapes)[-1])) for x, y, z in verts], polys))
    return out


def test_a_part_is_held_by_what_it_touches():
    """Known-good: shapes that the old roof and ground contact rules refused (docs/research/repo-cleanup.md, section 5),
    and an object that is no building. Known-bad: the same objects with the held part 0.20 m clear of its support."""
    plumb = box(-2, 2, -1, 1, 0, 3)
    leaning = ([(x, y + 0.2 * z, z) for x, y, z in plumb[0]], plumb[1])
    beam = box(-2, 2, -1.6, -1.0, 1.4, 1.6)
    carrying = (plumb[0] + beam[0], plumb[1] + [tuple(i + 8 for i in f) for f in beam[1]])
    top = (-2.4, 2.4, -1.4, 2.0, 3.0, 3.2)
    cases = {"plumb wall": dict(wall=plumb, roof=top), "leaning wall": dict(wall=leaning, roof=top),
             "wall with a beam": dict(wall=carrying, roof=top),
             "wall on a plinth": dict(plinth=(-2.2, 2.2, -1.2, 1.2, 0, 0.4), wall=(-2, 2, -1, 1, 0.4, 3), roof=top),
             "street lamp": dict(pole=(0, 0.1, 0, 0.1, 0, 4), arm=(0.1, 1.2, 0, 0.1, 3.8, 3.9), lamp=(0.9, 1.2, 0, 0.1, 3.9, 4.1))}
    for label, shapes in cases.items():
        found = mesh_check.floating_parts(geos(**shapes), 0.0, 0.15, 0.10, touch=_touch)
        check(not found, "{}: every part is held ({})".format(label, found))
        parts = [part("B01_" + n, *(s if len(s) == 2 else box(*s))) for n, s in shapes.items()]
        check(support.check_mesh(parts)[0] == [], "{}: no failure".format(label))
        held = list(shapes)[-1]
        found = [n for n, _h in mesh_check.floating_parts(geos(0.20, **shapes), 0.0, 0.15, 0.10, touch=_touch)]
        check(found == [held], "{}: the {} 0.20 m clear floats ({})".format(label, held, found))


if __name__ == "__main__":
    test_a_part_is_held_by_what_it_touches()
    test_waiver_scope()
    test_gate_line_names_the_failure_first()
    test_contact_graph_recessed_vs_floating()
    test_formulas()
    test_terrain_seat()
    test_cover_and_near()
    test_evidence()
    test_factory_and_paths()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
