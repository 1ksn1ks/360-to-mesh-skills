#!/usr/bin/env python3
"""What holds a part, how large the model is and what it lacks: every check on a building and on objects that are none.

    python tests/test_contact_region.py [--blender /path/to/blender]

Contact: a gate, a vehicle, a statue, a bench, a furnished room and a house, made of a few blocks. Each is right on level
ground, on a slope and without a ground file, with and without its PARTS.md; each known-bad twin changes one thing.
Region: an L-shaped fence and an L-shaped house in a ring of photos, with a sparse cloud, a tree in the corner and boxes
drawn 5 % off. Size: the vehicle, the gate and the house, too short, too long, too low, and right in boxes 3 % off.
--blender: mesh_check.py on real files, a gate and a house, right and wrong.
Research notes: docs/research/022-universal-contact-region.md, 023-universal-sil-coverage.md. Known-bad index: tests/known_bad/README.md
"""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import test_honest_checks as hc  # noqa: E402  puts the skill scripts on the path
import artifact_gate as ag  # noqa: E402
import mesh_check  # noqa: E402
import metrics_file  # noqa: E402
import parts_gate as pg  # noqa: E402
import pf_fit  # noqa: E402
import pflib  # noqa: E402
import sil_ref  # noqa: E402
import factory_runner as ss  # noqa: E402

must = hc.must
BLENDER = None


# ----------------------------------------------------------------------------- objects: {name: (closed shells, held by)}
def pull(outline, y0, y1):
    """A closed solid: a convex outline of (x, z) pulled along y."""
    n = len(outline)
    V = np.array([(x, y, z) for y in (y0, y1) for x, z in outline], float)
    F = [(0, i, i + 1) for i in range(1, n - 1)] + [(n, n + i + 1, n + i) for i in range(1, n - 1)]
    F += [t for i in range(n) for j in [(i + 1) % n] for t in ((i, n + i, n + j), (i, n + j, j))]
    T = V[np.array(F)]
    return T if np.einsum("ij,ij->", T[:, 0], np.cross(T[:, 1], T[:, 2])) > 0 else T[:, ::-1]


def block(x0, y0, z0, x1, y1, z1):
    return pull([(x0, z0), (x1, z0), (x1, z1), (x0, z1)], y0, y1)


def sheet(a, b, c, d):
    return np.array([(a, b, c), (a, c, d)], float)


def wheel(x, y):
    a = np.arange(24) * np.pi / 12
    return pull(np.column_stack([x + 0.3 * np.cos(a), 0.3 + 0.3 * np.sin(a)]), y, y + 0.2)


# the front wall has a hole from 1 to 2 m with a 0.2 m reveal; the pane behind it is larger than the hole
HOLED = [block(0, 0, -0.4, 6, 4, 2.5)[2:]] + [
    sheet((x0, 0, z0), (x1, 0, z0), (x1, 0, z1), (x0, 0, z1)) for x0, z0, x1, z1 in
    ((0, -0.4, 1, 2.5), (2, -0.4, 6, 2.5), (1, -0.4, 2, 1), (1, 2, 2, 2.5))] + [
    sheet((a, 0, b), (c, 0, d), (c, 0.2, d), (a, 0.2, b)) for a, b, c, d in
    ((1, 1, 2, 1), (2, 1, 2, 2), (2, 2, 1, 2), (1, 2, 1, 1))]
OBJECTS = {
    "gate": {
        "post_L": ([block(0, 0, 0, 0.3, 0.3, 2.2)], "ground"), "post_R": ([block(3.3, 0, 0, 3.6, 0.3, 2.2)], "ground"),
        "lintel": ([block(0, 0, 2.2, 3.6, 0.3, 2.45)], "post"),
        "sill": ([block(0.3, 0, -0.21, 3.3, 0.3, 0.04)], "in ground"),                             # most of it is buried
        "hinge_01": ([block(0.3, 0.1, 0.4, 0.35, 0.16, 0.52)], "post"),
        "hinge_02": ([block(0.3, 0.1, 1.5, 0.35, 0.16, 1.62)], "post"),
        "leaf": ([block(0.35, 0.1, 0.1, 0.41, 0.16, 1.9), block(3.19, 0.1, 0.1, 3.25, 0.16, 1.9),
                  block(0.35, 0.1, 0.1, 3.25, 0.16, 0.16), block(0.35, 0.1, 1.84, 3.25, 0.16, 1.9)]
                 + [block(x, 0.12, 0.15, x + 0.03, 0.14, 1.85) for x in np.arange(0.6, 3.1, 0.2)], "the hinge (steel)")},
    "vehicle": {                                             # one row held by two others: each axle sits on one of them
        "front_1": ([wheel(0.6, 0)], "ground"), "front_2": ([wheel(0.6, 1.4)], "ground"),
        "back_1": ([wheel(2.6, 0)], "ground"), "back_2": ([wheel(2.6, 1.4)], "ground"),
        "axle_1": ([block(0.55, 0.2, 0.25, 0.65, 1.4, 0.35)], "front and back"),
        "axle_2": ([block(2.55, 0.2, 0.25, 2.65, 1.4, 0.35)], "front and back"),
        "body": ([block(0, 0.25, 0.35, 3.4, 1.35, 1.3)], "axle")},
    "statue": {                                              # a figure of overlapping shells; ivy: cards that touch nothing
        "plinth": ([block(0, 0, 0, 1, 1, 1)], "ground"),
        "figure": ([block(0.25, 0.35, 1, 0.45, 0.65, 1.8), block(0.55, 0.35, 1, 0.75, 0.65, 1.8),
                    block(0.2, 0.3, 1.7, 0.8, 0.7, 2.4), block(0.4, 0.4, 2.35, 0.6, 0.6, 2.7)], "on plinth"),
        "ivy": ([sheet((0.2, y, z), (0.4, y, z), (0.4, y, z + 0.2), (0.2, y, z + 0.2)) for y, z in
                 ((-0.01, 0.3), (-0.12, 0.5), (-0.15, 0.7))], "plinth")},
    "bench": {
        "leg_1": ([block(0, 0, 0, 0.1, 0.4, 0.42)], "ground"), "leg_2": ([block(1.3, 0, 0, 1.4, 0.4, 0.42)], "ground"),
        "seat": ([block(-0.1, -0.05, 0.42, 1.5, 0.45, 0.48)], "leg")},
    "room": {                                                # the air of a closed room is not inside its walls
        "shell": ([block(-0.2, -0.2, -0.2, 4.2, 3.2, 2.7), block(0, 0, 0, 4, 3, 2.5)[:, ::-1]], "in ground"),
        "table": ([block(1, 1, 0.7, 2.2, 1.8, 0.75)] + [block(x, y, 0, x + 0.06, y + 0.06, 0.72) for x in (1, 2.14)
                                                         for y in (1, 1.74)], "shell"),
        "lamp": ([block(2.095, 1.495, 1.9, 2.105, 1.505, 2.5), block(1.9, 1.3, 1.7, 2.3, 1.7, 1.92)], "shell")},   # 1 cm cable
    "house": {
        "walls": (HOLED, "in the ground"), "window": ([block(0.8, 0.2, 0.8, 2.2, 0.25, 2.2)], "in walls"),
        "step": ([block(3.6, -0.6, -0.21, 4.5, -0.05, 0.11)], "in ground"),
        "cross": ([block(2.988, 1, 4.23, 3.012, 1.024, 4.9), block(2.7, 1, 4.6, 3.3, 1.024, 4.624)], "in roof"),
        "roof": ([pull([(-0.4, 2.5), (6.4, 2.5), (3, 4.2)], -0.3, 4.3), block(2.8, -0.3, 4.1, 3.2, 4.3, 4.25)], "walls"),
        "chimney": ([block(4, 1.5, 2.9, 4.5, 2, 4.5)], "in roof"), "door": ([block(3.6, -0.05, 0, 4.5, 0, 2.05)], "walls")}}


def row_of(name):
    return re.sub(r"_(L|R|\d+)$", "", name)


def table(obj, cells=None):
    """The PARTS.md of an object; cells {row: another `held by`}."""
    rows = {row_of(n): held for n, (_s, held) in obj.items()}
    rows.update(cells or {})
    count = [row_of(n) for n in obj]
    return ("| id | noun | family | count | held by | proof frames | size source | status |\n|---|---|---|---|---|---|---|---|\n"
            + "".join(f"| {r} | {r} | {'organic' if r == 'ivy' else 'prism'} | {count.count(r)} | {held} | v00, v02 | ratio | "
                      "TODO |\n" for r, held in rows.items()))


def contact(obj, ground=0.0, move=None, cells=None, by_table=True, early=False):
    """(failures, notes) of an object. move {part, or "*" for all: (dx, dy, dz), or a function of its list of shells}."""
    move = move or {}
    meshes = {}
    for n, (shells, _held) in obj.items():
        m = move.get(n, move.get("*", (0, 0, 0)))
        meshes[n] = np.concatenate(m(shells) if callable(m) else [s + np.array(m, float) for s in shells])
    ground = None if ground is None else pflib.Terrain(ground)
    if not by_table:
        return mesh_check.contact(meshes, ground=ground)
    path = Path(tempfile.mkdtemp()) / "PARTS.md"
    path.write_text(table(obj, cells), encoding="utf-8")
    fails, held, organic = pg.joints(pg.read_parts(path)[0], meshes)
    more, notes = mesh_check.contact(meshes, held, organic, ground, early)
    return fails + more, notes


def slope(rise, dem=False):
    """A ground that rises along x, as ground.py (a plane) or terrain_dtm.py (a grid) writes it."""
    path = Path(tempfile.mkdtemp()) / ("dem.npz" if dem else "ground.json")
    if dem:
        np.savez(path, dem=np.tile(rise * (np.arange(-5, 15, 0.5) + 0.25), (40, 1)), G=0.5, x0=-5.0, y0=-5.0)
    else:
        path.write_text(json.dumps({"center": [0, 0], "a": 0.0, "bx": rise, "by": 0.0}), encoding="utf-8")
    return str(path)


def lean(at, sx, sy):
    """Tips a part: it rises by sx per metre along x and sy along y, counted from the point `at`."""
    return lambda shells: [s + ((s - np.array(at, float)) @ [sx, sy, 0])[..., None] * [0, 0, 1.0] for s in shells]


def last(*shift):
    """Moves the last shell of a part."""
    return lambda shells: shells[:-1] + [shells[-1] + np.array(shift, float)]


def test_known_good_objects_are_held():
    for name, obj in OBJECTS.items():
        for ground in (0.0, slope(0.03), slope(0.03, dem=True), None):
            tilt = {"*": lean((0, 0, 0), 0.03, 0)} if name == "vehicle" and isinstance(ground, str) else None
            for by_table in (True, False):
                if name == "statue" and not by_table:        # only the table says that the ivy is one organic part
                    continue
                fails, notes = contact(obj, ground, tilt, by_table=by_table)
                must(not fails, (name, ground, by_table, fails))
                must(any("height above the ground not checked" in n for n in notes) == (ground is None), (name, notes))


def test_known_bad_contact():
    """(object, moved parts, changed cells, what a line must say); every kind of fault on the house and on another object."""
    up = {"*": (0, 0, 0.3)}
    cases = [("gate", {"lintel": (0, 0, d)}, {}, r"'lintel' is 0\.\d\d m from 'post'") for d in (0.03, 0.05, 0.09)]
    cases += [("house", {"roof": (0, 0, d)}, {}, r"'roof' is 0\.\d\d m from 'walls'") for d in (0.03, 0.05, 0.09)]
    cases += [
        ("gate", {}, {"lintel": "leaf"}, "'lintel' is 0.30 m from 'leaf'"),                        # the wrong neighbour
        ("house", {}, {"chimney": "door"}, r"'chimney' is \d.\d\d m from 'door'"),
        ("gate", {}, {"lintel": "post, leaf"}, "'lintel' should also be held by 'leaf', but nothing touches it"),
        ("house", {}, {"door": "walls, roof"}, "'door' should also be held by 'roof', but nothing touches it"),
        ("gate", {"leaf": last(0, 0.1, 0)}, {}, r"a piece of 'leaf' .*1 of its 2 pieces are loose"),     # one loose piece
        ("house", {"roof": last(0, 0, 0.2)}, {}, r"a piece of 'roof' .*1 of its 2 pieces are loose"),
        ("statue", {"figure": lean((0.25, 0.35, 1), 0.3, 0.3)}, {}, "'figure' touches 'plinth' at one spot only"),
        ("house", {"roof": lean((0, 0, 2.5), 0.1, 0.1)}, {}, "'roof' touches 'walls' at one spot only"),
        ("statue", {"figure": (0, 0, -0.5)}, {}, "0.50 m of the 1.70 m of 'figure' is inside 'plinth'"),  # to the knees
        ("house", {}, {"chimney": "roof"}, r"0\.\d\d m of the 1.60 m of 'chimney' is inside 'roof'"),         # nobody said `in`
        ("vehicle", {"*": (0, 0, -0.2)}, {}, r"0\.1\d m of the 0.60 m of 'front_1' is inside the ground"),
        ("house", {"door": (0, 0, -0.5)}, {}, "0.50 m of the 2.05 m of 'door' is inside the ground"),
        ("gate", {"hinge_01": (-0.2, 0, 0)}, {"hinge": "in post"}, "nothing of 'hinge_01' shows: it is inside 'post'"),
        ("house", {"cross": (0, 0, -1.2)}, {}, "nothing of 'cross' shows: it is inside 'roof'"),
        ("gate", {"sill": (0, 0, -0.2)}, {}, "nothing of 'sill' shows: it is inside the ground"),
        ("house", {"step": (0, 0, -0.2)}, {}, "nothing of 'step' shows: it is inside the ground"),
        ("gate", up, {}, "'post_L' is 0.30 m from the ground"), ("house", {"*": (0, 0, 0.7)}, {}, "'walls' is 0.30 m from the ground")]
    for name, move, cells, want in cases:
        fails, _notes = contact(OBJECTS[name], move=move, cells=cells)
        must(any(re.search(want, f) for f in fails), (name, want, fails))
    steep = slope(0.1)
    for name, move, ground, want in (
            ("statue", up, slope(0.03), "'plinth' is 0.2[678] m from the ground"),
            ("house", {"*": (0, 0, 0.9)}, slope(0.03, dem=True), r"'walls' is 0.3\d m from the ground"),
            ("statue", {"*": (0, 0, 0.1)}, steep, r"'plinth' hangs: its lowest level is up to 0.10 m above the ground"),
            ("house", {"*": (0, 0, 1)}, steep, r"'walls' hangs: its lowest level is up to 0.60 m above the ground")):
        fails, _notes = contact(OBJECTS[name], ground, move)
        must(any(re.search(want, f) for f in fails), (name, want, fails))


def test_known_bad_contact_without_a_table():
    """Nothing says how a part is held: what is left are loose, lost and tipped parts."""
    for name, move, want in (
            ("gate", {"*": (0, 0, 0.3)}, "nothing joins 'hinge_01', 'hinge_02', 'leaf', 'lintel', 'post_L', 'post_R', 'sill' to the"),
            ("house", {"*": (0, 0, 0.7)}, "nothing joins 'chimney', 'cross', 'door', 'roof', 'step', 'walls', 'window' to the ground"),
            ("bench", {"seat": (0, 0, 0.05)}, "nothing joins 'seat' to the ground"),
            ("house", {"roof": last(0, 0, 0.4), "cross": (0, 0, 0.4)}, "nothing joins 'cross', 'roof' to the ground"),
            ("bench", {"seat": lean((0, 0, 0.42), 0.3, 0.3)}, "'seat' touches 'leg_1' at one spot only"),
            ("house", {"door": lean((3.6, 0, 0), 0.3, 0.3), "step": (0, 0, -0.2)}, "nothing of 'step' shows: it is inside the ground"),
            ("vehicle", {"*": (0, 0, -1.5)}, "nothing of 'front_1' shows: it is inside the ground"),
            ("house", {"*": (0, 0, -6)}, "nothing of 'walls' shows: it is inside the ground")):
        fails, _notes = contact(OBJECTS[name], move=move, by_table=False)
        must(any(want in f for f in fails), (name, want, fails))
    fails, _notes = contact({n: OBJECTS["house"][n] for n in ("walls", "roof")}, move={"roof": lean((0, 0, 2.5), 0.1, 0.1)},
                            by_table=False)
    must(any("'roof' touches 'walls' at one spot only" in f for f in fails), fails)


def test_known_bad_held_by_cells():
    """What holds a row is another row or the ground, down to the ground; each row has its objects."""
    for name, row, other in (("gate", "lintel", "post"), ("house", "roof", "walls")):
        for cells, want in (({row: ""}, f"row '{row}' has no `held by`"), ({row: "beam"}, "is held by 'beam', which is no other row"),
                            ({row: row}, f"is held by '{row}', which is no other row"),
                            ({other: row}, "hold each other and nothing joins them to the ground")):
            fails, _notes = contact(OBJECTS[name], cells=cells)
            must(any(want in f for f in fails), (name, cells, fails))
        less = {n: v for n, v in OBJECTS[name].items() if row_of(n) != other}
        for early in (False, True):                          # a holder that a later stage builds is a note until then
            lines = contact(less, cells={other: "ground"}, early=early)
            must([any(f"is held by '{other}', which has no object" in x for x in part) for part in lines] == [not early, early], lines)
        fails, _notes = mesh_check.contact({"x01_handle": block(0, 0, 0, 1, 1, 1)}, {}, (), pflib.Terrain(0.0))
        must("'x01_handle' has no PARTS.md row" in fails[0], fails)


# ----------------------------------------------------------------------------- which points are the object
ELLS = {"fence": ([block(0, 0, 0, 8, 0.2, 1.6)], [block(0, 0.2, 0, 0.2, 8, 1.6)], [block(3.5, 3.5, 0, 5.5, 5.5, 1.5)]),
        "house": ([block(0, 0, 0, 14, 4, 3)], [block(0, 4, 0, 4, 14, 3)], [block(9, 9, 0, 11, 11, 2.5)])}
EIGHT = [f"v{k:02d}" for k in range(8)]
PHOTOS = EIGHT[::2]                                          # straight onto the sides


def cloud(shells, n, rng):
    """n points spread over the surface, with 2 cm of noise."""
    T = np.concatenate(shells)
    w = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    t, u = T[rng.choice(len(T), n, p=w / w.sum())], np.sort(rng.random((n, 2)), axis=1)
    return t[:, 0] * u[:, :1] + t[:, 1] * (u[:, 1:] - u[:, :1]) + t[:, 2] * (1 - u[:, 1:]) + rng.normal(0, 0.02, (n, 3))


def draw(frames, shells, rng, photos=PHOTOS, off=0.05):
    """{photo: the box around a thing in % of the photo}, each side up to `off` of the box beside the right place."""
    out = {}
    for n in photos:
        f = frames[n]
        uv = pflib.proj(f, np.concatenate(shells).reshape(-1, 3))[0] / (f["W"] / 100, f["H"] / 100)
        box = np.r_[uv.min(0), uv.max(0)]
        out[n] = (box + rng.uniform(-off, off, 4) * np.tile(box[2:] - box[:2], 2)).round(2).tolist()
    return out


def region(sets, frames):
    path = Path(tempfile.mkdtemp()) / "region.json"
    path.write_text(json.dumps(sets), encoding="utf-8")
    return sil_ref.Region(str(path), frames)


def capture(name, n=8):
    """(first side, both sides, tree) as triangles, the frames, the cloud, the points above the cut, a random source."""
    one, two, tree = ELLS[name]
    rng = np.random.default_rng(4)
    frames = {f["name"]: f for f in hc.ring(n, (6, 6, 1), r=30, h=15)}
    ground = np.column_stack([rng.uniform(-6, 20, (1500, 2)), rng.normal(0, 0.02, 1500)])
    pts = np.concatenate([cloud(one + two, 1500, rng), cloud(tree, 300, rng), ground])
    return one, one + two, tree, frames, pts, pts[:, 2] > sil_ref.CUT_H, rng


def test_region_finds_the_object_and_what_the_model_lacks():
    for name in ELLS:
        one, both, tree, frames, pts, ok, rng = capture(name)
        mine, beside = draw(frames, both, rng), draw(frames, tree, rng)
        away = {f"a{k}": f for k, f in enumerate(hc.ring(8, (300, 0, 1), r=25, h=12))}         # the capture's first 8 photos
        named = region({"object": [mine], "not": [beside]}, dict(away, **frames))
        idx, _own, other = named.points(pts, ok)
        must(np.isin(np.nonzero(ok[:1500])[0], idx).mean() >= 0.9 and idx.max() < 1800, (name, "the object, not the ground"))
        must(other[idx >= 1500].mean() >= 0.9 and other[idx < 1500].mean() <= 0.1, (name, "the tree is known as the tree"))
        full, half = np.concatenate(both), np.concatenate(one)
        bad, line = named.coverage(pts, ok, full)
        must(not bad and "`not` boxes leave out" in line and "look whether it belongs" in line, (name, line))
        bad, line = named.coverage(pts, ok, half)            # known-bad: one side of the L is not modelled
        must(bad and "are not in the model: a group of" in line and "in photo v0" in line, (name, line))
        bad, line = region({"object": [mine]}, frames).coverage(pts, ok, full)
        must(bad and "goes under \"not\"" in line, (name, "a tree that nobody named", line))
        few = np.arange(len(pts)) % 60 == 0
        bad, line = named.coverage(pts, ok & few, half)
        must(not bad and line.startswith("coverage not run"), (name, line))
        excused = region({"object": [mine], "not": [beside, draw(frames, ELLS[name][1], rng)]}, frames)
        (short, size), (gap, line) = excused.against(pts, half)          # known-bad: a `not` box over the missing side
        must(short and "too short at its end" in size and not gap and "look whether it belongs" in line, (name, size, line))


# ----------------------------------------------------------------------------- is the model as large as its photos show
def around(obj):
    """(the shells of an object, 8 photos around it, a random source)"""
    shells = [s for part, _held in obj.values() for s in part]
    middle = np.concatenate(shells).reshape(-1, 3).mean(0)
    return shells, {f["name"]: f for f in hc.ring(8, middle, r=14, h=7)}, np.random.default_rng(6)


def size(boxes, frames, *triangles):
    """The size line of a model on level ground. boxes: one set per place."""
    return region({"object": list(boxes)}, frames).against(np.zeros((0, 3)), np.concatenate(triangles), pflib.Terrain(0.0))[0]


def test_a_model_of_the_right_size_passes():
    for name in ("vehicle", "gate", "house"):
        shells, frames, rng = around(OBJECTS[name])
        T = np.concatenate(shells)
        lo, hi = T.min((0, 1)) - 1, T.max((0, 1)) + 1
        flat = block(lo[0], lo[1], 0, hi[0], hi[1], 0.15)                # a terrace: the boxes may hold it or not
        for photos in (PHOTOS, EIGHT):
            for drawn, built in ((shells, [T]), (shells, [T, flat]), (shells + [flat], [T, flat])):
                bad, line = size([draw(frames, drawn, rng, photos, 0.03)], frames, *built)
                must(not bad and line.startswith(f"size: the model ends where its boxes in {len(photos)} photos"), (name, line))
        boxes = draw(frames, shells, rng, EIGHT, 0)
        left, top, right, bottom = boxes["v02"]
        for far in (1 / 3, 0.6):                                         # one box that is far too wide does not decide
            boxes["v02"] = [left, top, right + far * (right - left), bottom]
            bad, line = size([boxes], frames, T)
            must(not bad and line.startswith("size: the model ends"), (name, far, line))
        # the house fills more of the photo: its wide box ends outside, which makes that side open
        must(name == "house" or "only photo v02 puts its end at" in line, (name, line))
        hidden = {n: [b[0], 0, b[2], b[3]] for n, b in draw(frames, shells, rng, EIGHT, 0.03).items()}
        bad, line = size([hidden], frames, T)                            # 0: something hides the top in every photo
        must(not bad and line.startswith("size: the model ends") and "its top is not measured" in line, (name, line))


def test_known_bad_size():
    for name in ("vehicle", "gate", "house"):
        shells, frames, rng = around(OBJECTS[name])
        T, boxes = np.concatenate(shells), draw(frames, shells, rng, EIGHT, 0)
        for length, height, want in ((0.85, 1, "too short at its end"), (1.15, 1, "too long at its end"),
                                     (1, 0.75, "too low at its top")):
            low = T[..., 0].min()
            bad, line = size([boxes], frames, np.stack([low + (T[..., 0] - low) * length, T[..., 1], T[..., 2] * height], -1))
            must(bad and want in line and line.count(" m too ") == 1, (name, length, height, line))


def test_size_needs_every_set_of_the_object_in_a_photo():
    for name, (one, two, _tree) in ELLS.items():
        _one, _both, _tree, frames, _pts, _ok, rng = capture(name)
        sets = [draw(frames, side, rng, off=0.03) for side in (one, two)]
        bad, line = size(sets, frames, *one, *two)
        must(not bad and line.startswith("size: the model ends"), (name, line))
        sets[1] = draw(frames, two, rng, EIGHT[1::2])
        must(size(sets, frames, *one) == (False, sil_ref.NO_SIZE), (name, "sets in different photos"))


def test_known_bad_boxes():
    for name in ELLS:
        _one, both, _tree, frames, pts, ok, rng = capture(name, n=48)
        spread = [f"v{k:02d}" for k in (0, 12, 24, 36)]
        good = draw(frames, both, rng, spread)
        left, top, right, bottom = good["v12"]
        for what, sets, want in (
                ("a box on the next object", {"object": [dict(good, v12=[right, top, 2 * right - left, bottom])]}, "the box in 'v12' holds"),
                ("three photos", {"object": [{k: good[k] for k in spread[:3]}]}, "has 3 photo(s)"),
                ("one side", {"object": [draw(frames, both, rng, ["v00", "v01", "v02", "v03"])]}, "look from one side"),
                ("no such photo", {"object": [dict(good, v99=[1, 1, 2, 2])]}, "'v99' is 0 times"),
                ("not a box", {"object": [dict(good, v12=[right, top, left, bottom])]}, "is not [left, top, right, bottom]"),
                ("no object", {"not": [good]}, "has no \"object\" list"),
                ("a `not` box around the object", {"object": [good], "not": [good]}, "drawn around the object")):
            try:
                region(sets, frames).coverage(pts, ok, np.concatenate(both))
            except sil_ref.RegionError as exc:
                must(want in str(exc), (name, what, exc))
            else:
                raise AssertionError((name, what, "was accepted"))


# ----------------------------------------------------------------------------- files, stages, gate, Blender
def files(obj):
    """<tmp>/wiki/x01 with PARTS.md and region.json, raw/frames.json and points.ply -> the object's folder."""
    tmp = Path(tempfile.mkdtemp())
    b = tmp / "wiki" / "x01"
    for d in (b, tmp / "raw" / "reconstruction", tmp / "terrain"):
        d.mkdir(parents=True)
    shells, frames, rng = around(obj)
    keys = ("name", "file", "width", "height", "fx", "fy", "cx", "cy")
    (tmp / "raw" / "frames.json").write_text(json.dumps({"frames": [
        {**{k: f[k] for k in keys}, "c2w": f["c2w"].tolist()} for f in frames.values()]}), encoding="utf-8")
    pts = cloud(shells, 3000, rng)
    hc.write_ply(tmp / "raw" / "reconstruction" / "points.ply", pts[pts[:, 2] > -0.05])            # no photo shows the rest
    np.savez(tmp / "terrain" / "dem.npz", dem=np.zeros((40, 40)), G=0.5, x0=-5.0, y0=-5.0)
    (b / "PARTS.md").write_text(table(obj), encoding="utf-8")
    (b / "region.json").write_text(json.dumps({"object": [draw(frames, shells, rng, off=0.03)]}), encoding="utf-8")
    return b


def test_inventory_stage_and_gate_ask_for_the_region():
    for name in ("vehicle", "house"):
        b = files(OBJECTS[name])
        ok, line = ss.check_inventory(b, ag)
        must(ok and re.search(r"region: \d{3,} cloud points in the boxes", line), (name, line))
        doc = json.loads((b / "region.json").read_text(encoding="utf-8"))
        doc["object"][0].pop("v06")
        (b / "region.json").write_text(json.dumps(doc), encoding="utf-8")
        ok, line = ss.check_inventory(b, ag)
        must(ok is False and "has 3 photo(s)" in line, (name, line))
        (b / "region.json").unlink()
        ok, line = ss.check_inventory(b, ag)
        must(ok is False and "region: no region.json" in line, (name, line))
        for mode, asked in (("require", True), ("auto", False)):
            rep = hc.gate(b, objects={n: {"instances": 1} for n in OBJECTS[name]}, parts_check=mode)
            must(any("region: no region.json" in m for m in rep["missing"]) == asked, (name, mode, rep["missing"]))


def test_mesh_check_reads_the_files_of_the_gate():
    """The right object, then without some of its parts: the size line comes first, the coverage line second."""
    for name, gone, k, want in (("gate", ("leaf",), 1, "are not in the model"), ("vehicle", ("body",), 0, "too low at its top"),
                                ("house", ("roof",), 1, "are not in the model"),
                                ("house", ("roof", "cross", "chimney"), 0, "too low at its top")):
        b = files(OBJECTS[name])
        meshes = {n: np.concatenate(shells) for n, (shells, _held) in OBJECTS[name].items()}
        args, ground = mesh_check.parse(["--"] + ag.mesh_check_tail(b)), pflib.Terrain(0.0)
        got = mesh_check.photos(args, meshes, ground)
        must([bad for bad, _line in got] == [False, False] and got[0][1].startswith("size: the model ends")
             and got[1][1].startswith("coverage: the model covers"), (name, got))
        less = {n: t for n, t in meshes.items() if n not in gone}
        for early in (False, True):                          # a note while a later stage still builds
            bad, line = mesh_check.photos(dict(args, early=early), less, ground)[k]
            must(bad is not early and want in line, (name, early, line))
        got = mesh_check.photos(dict(args, region=None), less, ground)
        must(got == [(False, "size and coverage not run: no region.json")], (name, got))


def test_the_gate_gives_mesh_check_the_objects_own_files():
    """Known-bad: a PARTS.md, region.json or ground.json in the folder above belongs to another object."""
    b = files(OBJECTS["vehicle"])
    plane, dem = b / "ground.json", b.parents[1] / "terrain" / "dem.npz"
    plane.write_text("{}", encoding="utf-8")

    def found():
        got = mesh_check.parse(["--"] + ag.mesh_check_tail(b))
        return {k: got[k] and Path(got[k]).name for k in ("parts", "region", "ground", "frames", "points")}
    want = {"parts": "PARTS.md", "region": "region.json", "ground": "dem.npz", "frames": "frames.json", "points": "points.ply"}
    must(found() == want, found())                           # the terrain of the scene goes before the object's own plane
    dem.unlink()
    must(found() == dict(want, ground="ground.json"), found())
    for path in (plane, b / "PARTS.md", b / "region.json"):
        path.rename(b.parent / path.name)
    must(found() == dict(want, parts=None, region=None, ground=None), found())


def test_the_gate_line_names_the_failure_first():
    """Known-bad: a long note came first, and the 300 characters of the stage log cut the FAIL off."""
    out = ["NOTE fit: " + "a part that the photos do not place " * 10, "FAIL contact: 'x01_lintel' is 0.20 m from 'post'",
           "mesh_check passed objects: x01_post", "mesh_check: FAIL"]
    line = ag.mesh_line(out)
    must(line.startswith("FAIL contact: 'x01_lintel'") and ag.mesh_notes(line) == [out[0]], line)


def test_the_fit_names_what_the_model_lacks():
    """Edges cannot show a missing wing: the object's region does. A hint, not a verdict. No masks, so no IoU either."""
    for wing in (False, True):
        b = hc.scene_folder(tempfile.mkdtemp())
        tmp, pf = b.parents[1], b / "scripts" / "planefit"
        frames = pflib.load_frames(str(tmp / "raw" / "frames.json"))
        M = pflib.load_model(str(pf / "model.py"))
        body = list(hc.blend_parts(M.build(dict(zip(M.NAMES, M.X0)))[0]).values())
        real, rng = body + ([block(-4, 2.5, 0, 4, 6.5, 3)] if wing else []), np.random.default_rng(2)
        hc.write_ply(tmp / "raw" / "reconstruction" / "points.ply", cloud(real, 3000, rng))
        (b / "region.json").write_text(json.dumps({"object": [draw(frames, real, rng, ["v00", "v02", "v03", "v05"], 0.03)]}))
        out = tmp / "work" / "planefit" / "x01"
        with contextlib.redirect_stdout(io.StringIO()):
            pf_fit.main(["--model", str(pf / "model.py"), "--frames", str(tmp / "raw" / "frames.json"), "--points",
                         str(tmp / "raw" / "reconstruction" / "points.ply"), "--out-dir", str(out), "--min-sharp", "0",
                         "--eval-only"])
        rec = next(iter(metrics_file.frames_of(json.loads((out / "metrics.json").read_text(encoding="utf-8"))).values()))
        length, cover = rec["cloud"]
        must(rec["iou"] is None and length.startswith("size: the model ") and cover.startswith("coverage: "), rec)
        must(("too short at its end" in length, "are not in the model" in cover) == (wing, wing), (wing, length, cover))


BUILD = '''
import bpy, json, sys
src, out = sys.argv[-2:]
bpy.ops.wm.read_factory_settings(use_empty=True)
for name, shells in json.load(open(src)).items():
    me = bpy.data.meshes.new(name)
    me.from_pydata([v for s in shells for v in s[0]], [], [[i + sum(len(q[0]) for q in shells[:k]) for i in f]
                                                          for k, s in enumerate(shells) for f in s[1]])
    bpy.context.scene.collection.objects.link(bpy.data.objects.new(name, me))
bpy.ops.wm.save_as_mainfile(filepath=out)
'''


def test_real_blend_files():
    """The gate runs mesh_check.py in Blender on the finished files: right, and with several faults at once."""
    if not BLENDER:
        print("    (skipped: no --blender)")
        return
    house = {n: v for n, v in OBJECTS["house"].items() if n != "window"}
    house["walls"] = ([block(0, 0, -0.4, 6, 4, 2.5)], "in the ground")
    for name, obj, gone, move, want_bad in (
            ("gate", OBJECTS["gate"], ("leaf",), {"lintel": (0, 0, 0.05)}, ("'x01_lintel' is 0.0", "are not in the model")),
            ("house", house, ("roof", "cross", "chimney"), {"door": (0, 0, -0.5)},
             ("of 'x01_door' is inside the ground", "are not in the model", "too low at its top"))):
        b = files(obj)
        for good in (True, False):
            shells = {}
            for n, (part, _held) in obj.items():
                if good or n not in gone:
                    for s in part:
                        V, F = np.unique((s + np.array((0, 0, 0) if good else move.get(n, (0, 0, 0)))).reshape(-1, 3), axis=0,
                                         return_inverse=True)
                        shells.setdefault(f"x01_{n}", []).append([V.tolist(), F.reshape(-1, 3).tolist()])
            (b / "shells.json").write_text(json.dumps(shells), encoding="utf-8")
            (b / "build.py").write_text(BUILD, encoding="utf-8")
            subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(b / "build.py"), "--",
                            str(b / "shells.json"), str(b / f"x01_v{2 - good}.blend")], check=True, capture_output=True)
            rep = ag.check_building(b, mesh_check=True, blender=BLENDER, parts_check="require")
            text = " | ".join(rep["missing"] + rep["warnings"])
            must(rep["checks"]["mesh_check"] is good, (name, good, text))
            want = ("size: the model ends", "coverage: the model covers") if good else want_bad
            must(all(w in text for w in want), (name, good, text))


def main():
    global BLENDER
    if "--blender" in sys.argv:
        BLENDER = sys.argv[sys.argv.index("--blender") + 1]
    fails = 0
    for t in [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]:
        t0 = time.time()
        try:
            t()
            print(f"  ok    {t.__name__} ({time.time() - t0:.1f} s)", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {str(exc)[:900]}", flush=True)
    print(f"FAILED {fails}" if fails else "ALL PASSED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
