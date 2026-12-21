#!/usr/bin/env python3
"""Roof kit primitives (spec 010): pyramid, cone and dome kits from the cloud to the outline fit.

    python tests/test_roof_kit_primitives.py

No Blender: kit_shapes solids, synthetic clouds sampled from them (structure_card must name the kit and its
numbers), the outline model from a card (card_model.py), mixed-kit cards in sil_ref, and a multi-volume building
rendered with a small z-buffer on sloped ground: pf_fit passes the true card in every frame and fails a card with a
wrong tower height or a moved dome. The Blender side (roof_kit builds, mesh_check, card_check) is in
tests/test_build_hygiene.py and tests/test_structure_card.py --blender.
Research note: docs/research/roof-kit-primitives.md
Known-bad index: tests/known_bad/README.md
"""
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OF = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
ST = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
sys.path.insert(0, str(OF))
sys.path.append(str(ST))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import card_model  # noqa: E402
import card_outline  # noqa: E402
import fit_diag  # noqa: E402
import kit_shapes  # noqa: E402
import sil_ref  # noqa: E402
import structure_card as sc  # noqa: E402
from pflib import load_model, model_lint  # noqa: E402

FAILS = []
RNG = np.random.default_rng(10)


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


# ----------------------------------------------------------------------------- 1. kit_shapes
SHAPES = [
    ("pyramid", dict(length=9.0, width=6.0, wall_h=3.0, roof_h=3.0, eave_over=0.35, slab=0.15)),
    ("cone", dict(radius=3.0, sides=8, arc_deg=360.0, wall_h=4.0, roof_h=3.0, eave_over=0.3, slab=0.15)),
    ("cone", dict(radius=2.5, sides=8, arc_deg=180.0, wall_h=3.0, roof_h=2.0, eave_over=0.3, slab=0.15)),
    ("cone", dict(radius=2.5, sides=6, arc_deg=240.0, wall_h=3.0, roof_h=2.0, eave_over=0.3, slab=0.15)),
    ("cone", dict(radius=2.0, sides=0, arc_deg=360.0, wall_h=10.0, roof_h=5.0, eave_over=0.2, slab=0.15)),
    ("cone", dict(radius=2.0, sides=0, arc_deg=180.0, wall_h=4.0, roof_h=2.5, eave_over=0.2, slab=0.15)),
    ("dome", dict(radius=3.0, sides=0, wall_h=8.0, cap_h=3.0, bulge=1.0, eave_over=0.0)),
    ("dome", dict(radius=2.0, sides=8, wall_h=10.0, cap_h=3.5, bulge=1.4, eave_over=0.2)),
]


def test_kit_shapes():
    for kind, v in SHAPES:
        sh = kit_shapes.shapes(kind, v)
        tag = "{} {}".format(kind, {k: v[k] for k in ("sides", "arc_deg", "bulge") if k in v})
        wv, wf = sh["walls"]
        rv, rf = sh["roof"]
        check(kit_shapes.closed(wf) and kit_shapes.closed(rf), tag + ": walls and roof are closed solids")
        check(kit_shapes.signed_volume(wv, wf) > 0 and kit_shapes.signed_volume(rv, rf) > 0,
              tag + ": walls and roof wind outward (positive signed volume: normals point out of the solid)")
        zw = [p[2] for p in wv]
        check(abs(min(zw)) < 1e-9, tag + ": walls stand on the part's ground (z 0)")
        if kind == "dome":
            want = v["wall_h"] + v["cap_h"]
        else:
            rin = min(v["length"], v["width"]) / 2 if kind == "pyramid" else v["radius"]
            want = v["wall_h"] + v["roof_h"] + v["slab"] / math.cos(math.atan2(v["roof_h"], rin))
            eaves = [e for e in sh["edges"] if e[0].startswith("eave_bot_")]
            ze = v["wall_h"] - v["eave_over"] / rin * v["roof_h"]
            check(eaves and all(abs(e[2][2] - ze) < 1e-9 and abs(e[3][2] - ze) < 1e-9 for e in eaves),
                  tag + ": the eave is level at plate - (lam - 1) x rise")
            under = [p for p in rv if abs(p[2] - (v["wall_h"] + v["roof_h"])) < 1e-9]
            check(len(under) == 1 and math.hypot(under[0][0], under[0][1]) < 1e-9,
                  tag + ": one apex, above the axis, roof_h over the plate")
            if v.get("arc_deg", 360.0) < 360.0:
                top_w = max(zw)
                check(abs(top_w - (v["wall_h"] + v["roof_h"])) < 1e-9,
                      tag + ": the back wall rises to the apex like a gable (partial polygon)")
        check(abs(max(p[2] for p in rv) - want) < 1e-9, tag + ": top at {:.3f}".format(want))
    try:
        kit_shapes.wall_ring("cone", dict(radius=2.0, sides=8, arc_deg=100.0))
        ok = False
    except ValueError:
        ok = True
    check(ok, "an arc that is not a whole number of polygon sides is refused")
    sh = kit_shapes.shapes("pyramid", SHAPES[0][1])
    p = sorted(set(round(x, 3) for x in sh["pitch_deg"]))
    check(len(p) == 2 and abs(p[1] - math.degrees(math.atan2(3.0, 3.0))) < 1e-3,
          "pyramid on 9 x 6: two pitches, the steeper over the long walls (one apex, no ridge) {}".format(p))


# ----------------------------------------------------------------------------- 2. outline model from the card
def card_kits(gz=0.0):
    return {"id": "t1", "ground_z": gz, "review": {"status": "approved"}, "parts": [
        {"id": "t1_v1", "kit": "building.pyramid", "joint": "rigid", "symmetry": [],
         "params": {"cx": 0.0, "cy": 0.0, "yaw_deg": 15.0, "length": 5.0, "width": 4.0, "ground_z": gz,
                    "wall_h": 9.0, "roof_h": 3.0, "eave_over": 0.3}},
        {"id": "t1_v2", "kit": "building.cone", "joint": "rigid", "symmetry": [],
         "params": {"cx": 9.0, "cy": 0.0, "yaw_deg": 0.0, "radius": 2.0, "sides": 0, "arc_deg": 360.0,
                    "ground_z": gz, "wall_h": 7.0, "roof_h": 4.0, "eave_over": 0.2}},
        {"id": "t1_v3", "kit": "building.cone", "joint": "rigid", "symmetry": [],
         "params": {"cx": 0.0, "cy": 9.0, "yaw_deg": 90.0, "radius": 2.5, "sides": 8, "arc_deg": 180.0,
                    "ground_z": gz, "wall_h": 3.0, "roof_h": 2.0, "eave_over": 0.3}},
        {"id": "t1_v4", "kit": "building.dome", "joint": "rigid", "symmetry": [],
         "params": {"cx": -9.0, "cy": 0.0, "yaw_deg": 0.0, "radius": 2.0, "sides": 0, "ground_z": gz,
                    "wall_h": 8.0, "cap_h": 2.5, "bulge": 1.0, "eave_over": 0.0}}]}


def test_card_model_kits():
    card = card_kits(0.5)
    with tempfile.TemporaryDirectory() as d:
        cp, mp = Path(d) / "structure.json", Path(d) / "planefit" / "model.py"
        cp.write_text(json.dumps(card), encoding="utf-8")
        rc = card_model.main(["--card", str(cp), "--out", str(mp)])
        M = load_model(str(mp))
        P = M.todict(M.X0)
        check(rc == 0 and model_lint(M) == [] and all(lo <= x <= hi for x, lo, hi in zip(M.X0, M.LO, M.HI)),
              "card_model writes a pyramid / round cone / half-octagon / dome model that loads, lints and starts "
              "inside its bounds")
        check({"v1_rise", "v1_len", "v2_rad", "v2_rise", "v3_yaw", "v4_cap", "v4_rad"} <= set(P)
              and "v2_yaw" not in P and "v4_yaw" not in P,
              "free values: rise / radius / cap; no yaw for a whole round volume ({})".format(sorted(P)))
        F, E = M.build(P)
        for spec in card_outline.model_spec(card)[0]:
            v = card_outline._values(spec, P)
            sh = kit_shapes.shapes(v["kind"], v)
            Rm = card_outline._rot(v)
            T = np.array([v["cx"], v["cy"], v["ground_z"]])
            want = np.vstack([np.asarray(sh[k][0], float) for k in ("walls", "roof")]) @ Rm.T + T
            got = np.vstack([f for n, f in F if n.startswith(spec["tag"] + "_")])
            dmin = np.min(np.linalg.norm(got[:, None, :] - want[None], axis=2), axis=1)
            check(float(dmin.max()) < 1e-9, "{}: the outline faces are roof_kit's own vertices (kit_shapes)".format(
                spec["tag"]))
        check(abs(card_outline.part_top(card_outline.part_values(card["parts"][3], card)) - (0.5 + 8.0 + 2.5)) < 1e-9,
              "dome top = ground + wall_h + cap_h")
        check(set(M.VIEW_PREFIXES) == {"v2_walls_vsil", "v2_roof_vgen", "v4_walls_vsil"},
              "round parts (and only they) get camera-dependent edges ({})".format(M.VIEW_PREFIXES))
        C = np.array([9.0, -30.0, 6.0])
        ve = {n: (A, B) for n, g, A, B in M.view_edges(P, C, 800.0)}
        sil = [ve[n] for n in ve if n.startswith("v2_walls_vsil")]
        ok = len(sil) == 2
        for A, B in sil:
            r = np.hypot(A[0] - 9.0, A[1])
            tang = abs(np.dot(A[:2] - [9.0, 0.0], A[:2] - C[:2]))
            ok &= abs(r - 2.0) < 1e-6 and tang < 1e-6 and abs(A[0] - B[0]) < 1e-9
        check(ok, "a round shaft's outline edges are its vertical tangent lines seen from the camera")
        gen = [ve[n] for n in ve if n.startswith("v2_roof_vgen")]
        check(len(gen) == 2, "a round cone's outline: two generators from the apex ({})".format(sorted(ve)))
        bad = json.loads(cp.read_text(encoding="utf-8"))
        bad["parts"][2]["params"]["arc_deg"] = 100.0
        cp.write_text(json.dumps(bad), encoding="utf-8")
        check(card_model.main(["--card", str(cp), "--out", str(mp), "--force"]) == 2,
              "a cone whose arc is not whole polygon sides is refused")


def test_flat_matches_card():
    """known-bad (R3): roof_kit's flat defaults (0.25 slab + 0.6 parapet + 0.06 coping) stood 0.76 m above the roof
    top the card measured (plate + 0.15)."""
    part = {"id": "f_v1", "kit": "building.flat", "params": {"cx": 0, "cy": 0, "yaw_deg": 0, "length": 6, "width": 5,
                                                              "ground_z": 0.0, "wall_h": 3.0}}
    v = card_outline.part_values(part)
    check(abs(card_outline.part_top(v) - 3.15) < 1e-9 and card_outline.overhangs(v) == (0.0, 0.0),
          "a flat card part without slab/parapet numbers is plate + 0.15, no parapet, no coping")
    part["params"].update(slab=0.2, parapet_h=0.8)
    v = card_outline.part_values(part)
    check(abs(card_outline.part_top(v) - (3.0 + 0.2 + 0.8 + 0.06)) < 1e-9,
          "a reviewed parapet is built with its coping")
    src = (ST / "roof_kit.py").read_text(encoding="utf-8")
    check('slab=pr.get("slab", FLAT_SLAB)' in src and 'parapet_h=pr.get("parapet_h", 0.0)' in src,
          "roof_kit.from_card passes the card's slab and parapet to flat_house")


# ----------------------------------------------------------------------------- 3. mixed-kit cards in sil_ref
def test_mixed_card_regions():
    card = card_kits()
    card["parts"].append({"id": "t1_v5", "kit": None, "params": {},
                          "fit": {"needs_review": "valley", "outline": [[20, -2], [24, -2], [24, 2], [20, 2]],
                                  "z_top": 6.0}})
    card["parts"].append({"id": "t1_v6", "kit": None, "params": {}, "fit": {"needs_review": "valley"}})
    pr, why, skipped = sil_ref.card_prisms(card)
    check(len(pr) == 5 and why is None and skipped == ["t1_v6"],
          "known-bad fixed: kit null parts no longer drop the card: 4 kit regions + the recorded outline, "
          "one part skipped ({} regions, skipped {})".format(len(pr), skipped))
    pts = np.array([[22.0, 0.0, 3.0],                     # inside the recorded outline of a null part
                    [9.0 + 2.2 + 0.25, 0.0, 5.0],          # round cone: inside eave + MARGIN
                    [9.0 + 2.0, 2.0, 5.0],                 # round cone: corner of its bounding square, outside
                    [22.0, 0.0, 6.6]])                     # above the null part's top + TOP_MARGIN
    ins = sil_ref.in_card(pr, pts)
    check(list(ins) == [True, True, False, False],
          "regions follow each part's own plan outline (round, not its bounding square) {}".format(list(ins)))
    cloud = {"ref": "card+hull", "card": "structure.json", "skipped": ["t1_v6"], "outside": 0.0, "above": 0.0,
             "n": 100, "tol_m": 0.3, "outside_max_m": 0.0, "above_max_m": 0.0}
    lines = fit_diag.cloud_lines(cloud)
    check(len(lines) == 2 and lines[0].startswith("3D (") and "t1_v6" in lines[1],
          "fit_diag keeps the 3D audit and names the parts selected by the model's hull ({})".format(lines))


# ----------------------------------------------------------------------------- 4. the card from a cloud
def sample_faces(verts, faces, dens):
    out = []
    V = np.asarray(verts, float)
    for f in faces:
        P = V[list(f)]
        for i in range(1, len(P) - 1):
            a, b, c = P[0], P[i], P[i + 1]
            n = RNG.poisson(0.5 * np.linalg.norm(np.cross(b - a, c - a)) * dens)
            if not n:
                continue
            s, t = np.sqrt(RNG.random(n)), RNG.random(n)
            out.append((1 - s)[:, None] * a + (s * (1 - t))[:, None] * b + (s * t)[:, None] * c)
    return np.vstack(out) if out else np.zeros((0, 3))


def up_faces(verts, faces):
    """the faces of an outward-wound solid that a camera above can see: outward normal pointing up. A convex roof
    solid shows only these; its underside and fascias never reach the cloud (the slab is 0.15 m / cos(pitch) thick,
    more than the card's 0.12 m inlier band, so a sampled underside would be a second, parallel roof)."""
    V = np.asarray(verts, float)
    out = []
    for f in faces:
        P = V[list(f)]
        n = np.cross(P, np.roll(P, -1, 0)).sum(0)            # Newell normal
        if np.linalg.norm(n) > 1e-12 and n[2] / np.linalg.norm(n) > 0.05:
            out.append(f)
    return out


def from_above(Q, cell=0.1, band=0.05):
    """the roof as a drone sees it: per 0.1 m plan cell only the points near the cell's top (occlusion between
    volumes; within one solid up_faces already keeps only the visible skin)."""
    k = np.floor(Q[:, :2] / cell).astype(np.int64)
    _, inv = np.unique(k[:, 0] * 1_000_003 + k[:, 1], return_inverse=True)
    top = np.full(inv.max() + 1, -np.inf)
    np.maximum.at(top, inv, Q[:, 2])
    return Q[Q[:, 2] >= top[inv] - band]


def side_faces(verts, faces):
    V = np.asarray(verts, float)
    out = []
    for f in faces:
        P = V[list(f)]
        n = np.cross(P[1] - P[0], P[2] - P[0])
        if np.linalg.norm(n) > 1e-12 and abs(n[2]) / np.linalg.norm(n) < 0.1:
            out.append(f)
    return out


def volume(kind, cx, cy, yaw, v, ground=0.0, dens=60, skip_back=False):
    """cloud of one kit volume: wall sides (dens / 3) and the roof seen from above (dens), world frame."""
    sh = kit_shapes.shapes(kind, v)
    wv, wf = sh["walls"]
    sides = side_faces(wv, wf)
    if skip_back:                                        # the back of an apse stands against its parent
        sides = [f for f in sides if not all(abs(wv[i][0]) < 1e-6 for i in f)]
    W = sample_faces(wv, sides, dens / 3.0)
    rv, rf = sh["roof"]
    Rf = from_above(sample_faces(rv, up_faces(rv, rf), dens))
    y = math.radians(yaw)
    Rm = np.array([[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]])
    return np.vstack([W, Rf]) @ Rm.T + np.array([cx, cy, ground])


def scene(*vols, extent=44.0):
    g = np.c_[RNG.uniform(-extent / 2, extent / 2, (int(extent ** 2 * 8), 2)), np.zeros(int(extent ** 2 * 8))]
    P = np.concatenate([g] + list(vols))
    return P + RNG.normal(0, 0.02, P.shape)


def card_of(P):
    return sc.build_card(P, "b01", dict(sc.DEFAULTS))


def kits(card):
    return sorted(p["kit"] or "needs-review" for p in card["parts"])


def part(card, kit):
    return next((p for p in card["parts"] if p["kit"] == kit), None)


def ang_near(a, b, tol, period):
    d = (a - b) % period
    return min(d, period - d) <= tol


def test_card_pyramid():
    v = dict(length=9.0, width=6.0, wall_h=3.0, roof_h=3.0, eave_over=0.35, slab=0.15)
    c = card_of(scene(volume("pyramid", 1.0, -2.0, 20.0, v)))
    p = part(c, "building.pyramid")
    top = 3.0 + 3.0 + 0.15 / math.cos(math.atan2(3.0, 3.0))
    check(kits(c) == ["building.pyramid"],
          "known-bad fixed: four facets meeting at one apex are a pyramid, not a hip or kit null ({}; {})".format(
              kits(c), c["needs_review"]))
    if p:
        q = p["params"]
        check(abs(q["length"] - 9.0) <= 0.5 and abs(q["width"] - 6.0) <= 0.5 and ang_near(q["yaw_deg"], 20.0, 3.0, 180.0),
              "pyramid footprint {:.2f} x {:.2f} m at {:.1f} deg (9 x 6 at 20)".format(q["length"], q["width"],
                                                                                 q["yaw_deg"]))
        check(abs(q["roof_h"] - 3.0) <= 0.35 and abs(p["fit"]["ridge_z"] - top) <= 0.25
              and abs(q["wall_h"] - 3.0) <= 0.35,
              "pyramid rise {:.2f} (3.0), apex {:.2f} ({:.2f}), wall {:.2f} (3.0)".format(
                  q["roof_h"], p["fit"]["ridge_z"], top, q["wall_h"]))


def test_card_hip_stays_hip():
    import test_structure_card as tsc
    c = card_of(scene(tsc.house(0, 0, 15, 12, 7, 3.0, 30, kind="hip")))
    check(kits(c) == ["building.hip"],
          "a hip with a 5 m ridge stays a hip: its planes miss one common point by (l/4) sin(pitch) ({})".format(kits(c)))


def test_card_octagon_and_round():
    v = dict(radius=3.5, sides=8, arc_deg=360.0, wall_h=3.0, roof_h=3.0, eave_over=0.3, slab=0.15)
    c = card_of(scene(volume("cone", 0.0, 0.0, 10.0, v)))
    p = part(c, "building.cone")
    check(p is not None and p["params"]["sides"] == 8 and p["params"]["arc_deg"] == 360.0
          and abs(p["params"]["radius"] - 3.5) <= 0.3,
          "known-bad fixed: an octagonal roof is building.cone, 8 sides, radius 3.5 ({}; {})".format(
              p and p["params"], c["needs_review"]))
    v = dict(radius=2.5, sides=0, arc_deg=360.0, wall_h=8.0, roof_h=4.0, eave_over=0.3, slab=0.15)
    c = card_of(scene(volume("cone", 2.0, 1.0, 0.0, v)))
    p = part(c, "building.cone")
    check(p is not None and p["params"]["sides"] == 0 and abs(p["params"]["radius"] - 2.5) <= 0.3
          and abs(p["fit"]["ridge_z"] - (8.0 + 4.0 + 0.15 / math.cos(math.atan2(4.0, 2.5)))) <= 0.3,
          "known-bad fixed: a round tower's cone is building.cone, sides 0, radius 2.5 ({}; {})".format(
              p and p["params"], kits(c)))


def test_card_apse_on_a_gable():
    import test_structure_card as tsc
    nave = tsc.house(0.0, 0.0, 0.0, 12.0, 7.0, 4.0, 40)
    v = dict(radius=3.0, sides=8, arc_deg=180.0, wall_h=3.0, roof_h=2.0, eave_over=0.3, slab=0.15)
    c = card_of(scene(nave, volume("cone", 6.0, 0.0, 0.0, v, skip_back=True)))
    p = part(c, "building.cone")
    check("building.gable" in kits(c) and p is not None and p["params"]["arc_deg"] == 180.0
          and p["params"]["sides"] == 8 and ang_near(p["params"]["yaw_deg"], 0.0, 6.0, 360.0),
          "known-bad fixed: a half-octagon apse on a gable end is a partial building.cone (arc 180) ({}; {})".format(
              kits(c), p and p["params"]))


def test_card_dome_tower():
    v = dict(radius=3.0, sides=0, wall_h=8.0, cap_h=3.0, bulge=1.0, eave_over=0.0)
    c = card_of(scene(volume("dome", 0.0, 0.0, 0.0, v)))
    p = part(c, "building.dome")
    check(p is not None and abs(p["params"]["radius"] - 3.0) <= 0.3 and abs(p["params"]["cap_h"] - 3.0) <= 0.4
          and abs(p["params"]["wall_h"] - 8.0) <= 0.4,
          "known-bad fixed: a dome on a round tower is building.dome ({}; {}; {})".format(
              kits(c), p and p["params"], [q["fit"].get("revolution") for q in c["parts"]]))


# ----------------------------------------------------------------------------- 5. pf_fit on a multi-volume building
SLOPE = {"a": 10.0, "bx": 0.04, "by": 0.02, "center": [0.0, 0.0]}


def gz(x, y):
    return SLOPE["a"] + SLOPE["bx"] * x + SLOPE["by"] * y


def multi_card():
    """a gable nave, a half-octagon apse at its east end, a square tower with a pyramid cap at its west end, a round
    dome tower and a round cone tower beside it, on ground rising 4 % east and 2 % north."""
    def base(x, y, r):                    # walls start at the lowest ground under the part (z-buffer hides the rest)
        return round(gz(x, y) - (abs(SLOPE["bx"]) + abs(SLOPE["by"])) * r, 3)
    parts = [
        ("b01_v1", "building.gable", dict(cx=0.0, cy=0.0, yaw_deg=0.0, length=14.0, width=8.0, wall_h=5.0, pitch_deg=40.0,
                                          eave_over=0.3, gable_over=0.25), 8.0),
        ("b01_v2", "building.cone", dict(cx=7.0, cy=0.0, yaw_deg=0.0, radius=3.2, sides=8, arc_deg=180.0, wall_h=4.0,
                                         roof_h=2.5, eave_over=0.3), 3.5),
        ("b01_v3", "building.pyramid", dict(cx=-9.5, cy=0.0, yaw_deg=0.0, length=4.0, width=4.0, wall_h=12.0,
                                            roof_h=4.0, eave_over=0.3), 2.5),
        ("b01_v4", "building.dome", dict(cx=2.0, cy=7.5, yaw_deg=0.0, radius=2.0, sides=0, wall_h=9.0, cap_h=2.5,
                                         bulge=1.0, eave_over=0.0), 2.0),
        ("b01_v5", "building.cone", dict(cx=-2.0, cy=-7.0, yaw_deg=0.0, radius=1.5, sides=0, arc_deg=360.0, wall_h=7.0,
                                         roof_h=4.0, eave_over=0.2), 1.7)]
    out = []
    for pid, kit, pr, r in parts:
        pr = dict(pr, ground_z=base(pr["cx"], pr["cy"], r))
        out.append({"id": pid, "kit": kit, "params": pr, "parent": None, "joint": "rigid", "symmetry": []})
    return {"schema": "structure-card/1", "domain": "building", "id": "b01", "ground_z": round(gz(0, 0), 3),
            "review": {"status": "approved", "by": "test", "at": None}, "parts": out}


def look(loc, target):
    f = np.asarray(target, float) - loc
    f /= np.linalg.norm(f)
    r = np.cross(f, [0.0, 0.0, 1.0])
    r /= np.linalg.norm(r)
    d = np.cross(f, r)
    c2w = np.eye(4)
    c2w[:3, :3] = np.stack([r, d, f], 1)
    c2w[:3, 3] = loc
    return c2w


WI, HI, FX = 960, 640, 760.0
LIGHT = np.array([0.45, -0.35, 0.82]) / np.linalg.norm([0.45, -0.35, 0.82])
SKY, GROUND = 255.0, 0.0
# grey offset per 45 deg sector of a face's plan normal: sectors 1, 2 and 4 apart get different levels, so the
# corners of a box (90 deg), an octagon (45 deg) and opposite roof planes show a photo edge (Canny 30 / 80)
SECTOR = (-40.0, -20.0, 0.0, 20.0, 40.0, -40.0, -20.0, 0.0)


def shade(name, n, rnd):
    """grey level of a face with camera-facing unit normal n: walls 125..225, roofs 40..110, round parts smooth."""
    if name == "ground":
        return GROUND
    nl = float(n @ LIGHT)
    wall = "_walls_" in name
    h = math.hypot(n[0], n[1])
    if rnd:
        return (175.0 + 40.0 * nl) if wall else (75.0 + 30.0 * nl)
    # 45 deg sectors starting at 10 deg: a face whose direction is a multiple of 7.5 deg (any regular polygon up to
    # 24 sides at such a yaw) never sits on a sector boundary. Sectors centred on the axes put an octagon's faces at
    # +-22.5 deg on the boundary, where round() (half to even) gave two neighbouring faces one shade and no edge.
    off = SECTOR[int(math.floor((math.degrees(math.atan2(n[1], n[0])) - 10.0) / 45.0)) % 8] if h > 0.2 else 0.0
    return (175.0 + 10.0 * nl + off) if wall else (75.0 + 5.0 * nl + 0.75 * off)


def render(faces, c2w, edges=()):
    """grey image of world faces [(name, N x 3, round)] by a z-buffer: per pixel, the depth of the face's plane
    along the pixel ray (camera frame, OpenCV; pixel u = fx x / z + cx as in pflib.proj). Faces are clipped at
    0.5 m in front of the camera. edges: [(A, B)] world creases drawn where the z-buffer shows them (crease())."""
    w2c = np.linalg.inv(c2w)
    C = c2w[:3, 3]
    img = np.full((HI, WI), SKY)
    zb = np.full((HI, WI), np.inf)
    uu, vv = np.meshgrid(np.arange(WI, dtype=float), np.arange(HI, dtype=float))
    rays = np.stack([(uu - WI / 2) / FX, (vv - HI / 2) / FX, np.ones_like(uu)], -1)
    for name, P, rnd in faces:
        P = np.asarray(P, float)
        nw = np.cross(P, np.roll(P, -1, 0)).sum(0)            # Newell normal (any planar polygon)
        if np.linalg.norm(nw) < 1e-9:
            continue
        nw /= np.linalg.norm(nw)
        if nw @ (C - P[0]) < 0:
            nw = -nw
        pc = sil_ref.clip_plane(P @ w2c[:3, :3].T + w2c[:3, 3], [0.0, 0.0, 1.0], -0.5)
        if len(pc) < 3:
            continue
        nc = w2c[:3, :3] @ nw
        uv = np.stack([FX * pc[:, 0] / pc[:, 2] + WI / 2, FX * pc[:, 1] / pc[:, 2] + HI / 2], 1)
        x0, y0 = np.floor(np.clip(uv.min(0), 0, [WI - 1, HI - 1])).astype(int)
        x1, y1 = np.ceil(np.clip(uv.max(0), 0, [WI - 1, HI - 1])).astype(int)
        if x1 <= x0 or y1 <= y0:
            continue
        mk = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.uint8)
        cv2.fillPoly(mk, [np.round((uv - [x0, y0]) * 16).astype(np.int32)], 1, cv2.LINE_8, 4)
        m = mk > 0
        if not m.any():
            continue
        den = rays[y0:y1 + 1, x0:x1 + 1][m] @ nc
        ok = np.abs(den) > 1e-9
        t = np.where(ok, float(pc[0] @ nc) / np.where(ok, den, 1.0), np.inf)   # camera z of the plane hit
        z = zb[y0:y1 + 1, x0:x1 + 1]
        cur = z[m]
        win = (t > 0.5) & (t < cur)
        im = img[y0:y1 + 1, x0:x1 + 1]
        vals = im[m]
        vals[win] = shade(name, nw, rnd)
        cur[win] = t[win]
        im[m] = vals
        z[m] = cur
    crease(img, zb, edges, w2c)
    return np.clip(img, 0, 255).astype(np.uint8)


CREASE = 70.0       # grey step of a drawn crease: pf_fit's Canny (30 / 80 after a 1.2 px blur) needs >= ~37 on a
                    # vertical line (measured), and flat shading cannot give it everywhere: walls, fascias, roof
                    # facets, ground and sky would need ~10 levels 40 apart in 0..255 for every pair that can meet


def crease(img, zb, edges, w2c):
    """draw each visible model crease (a corner, eave, hip, verge or ridge) as a 1 px line CREASE levels off the
    face colour under it (darker on light faces, lighter on dark ones), the way trim, shadow lines and fascia
    boards show on a real building. A sample is visible when it is not behind the z-buffer by more than 2 % of
    its depth + 3 cm (the edge lies on its own faces' boundary, so it ties with them); hidden creases stay hidden,
    so a wrong card still fails on its own volumes."""
    for A, B in edges:
        a, b = w2c[:3, :3] @ np.asarray(A, float) + w2c[:3, 3], w2c[:3, :3] @ np.asarray(B, float) + w2c[:3, 3]
        if a[2] < 0.5 or b[2] < 0.5:
            continue
        ua = np.array([FX * a[0] / a[2] + WI / 2, FX * a[1] / a[2] + HI / 2])
        ub = np.array([FX * b[0] / b[2] + WI / 2, FX * b[1] / b[2] + HI / 2])
        n = int(np.ceil(np.linalg.norm(ub - ua) * 2)) + 2
        t = np.linspace(0.0, 1.0, n)
        X = a[None] + t[:, None] * (b - a)[None]
        u = np.round(FX * X[:, 0] / X[:, 2] + WI / 2).astype(int)
        v = np.round(FX * X[:, 1] / X[:, 2] + HI / 2).astype(int)
        ok = (u >= 0) & (u < WI) & (v >= 0) & (v < HI)
        u, v, d = u[ok], v[ok], X[ok, 2]
        vis = d <= zb[v, u] * 1.02 + 0.03
        u, v = u[vis], v[vis]
        img[v, u] = np.where(img[v, u] > 127.0, img[v, u] - CREASE, img[v, u] + CREASE)


def clip_ground(F):
    n = np.array([-SLOPE["bx"], -SLOPE["by"], 1.0])
    c = -SLOPE["a"]
    out = []
    for nm, P in F:
        Q = sil_ref.clip_plane(P, n, c)
        if len(Q) >= 3:
            out.append((nm, Q))
    return out


def make_scene(d, card):
    """frames.json + JPGs + points.npz + ground.json of the true card, ground sloped."""
    parts, params = card_outline.model_spec(card)
    P = {nm: x0 for nm, x0, lo, hi in params}
    F, E = card_outline.build_parts(parts, P)
    F = clip_ground(F)
    creases = [(A, B) for _nm, g, A, B in E if g != "ground"]     # the ground line is the wall / ground step
    rnd = {s["tag"] for s in parts if s["kind"] in ("cone", "dome") and int(s["const"].get("sides") or 0) < 3}
    Fr = [(nm, Q, nm.split("_", 1)[0] in rnd) for nm, Q in F]
    g = 40.0
    ground = [("ground", np.array([[-g, -g, gz(-g, -g)], [g, -g, gz(g, -g)], [g, g, gz(g, g)], [-g, g, gz(-g, g)]]), False)]
    frames = []
    (d / "frames").mkdir(parents=True, exist_ok=True)
    for i, az in enumerate(np.arange(0, 360, 40.0)):
        a = math.radians(az + 10.0)
        loc = np.array([34.0 * math.cos(a), 34.0 * math.sin(a), 0.0])
        loc[2] = gz(loc[0], loc[1]) + 11.0
        c2w = look(loc, [0.0, 0.0, gz(0, 0) + 5.0])
        img = render(ground + Fr, c2w, creases)
        name = "f{:04d}".format(i + 1)
        cv2.imwrite(str(d / "frames" / (name + ".jpg")), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        frames.append({"name": name, "file": "frames/{}.jpg".format(name), "width": WI, "height": HI, "fx": FX,
                       "fy": FX, "cx": WI / 2, "cy": HI / 2, "c2w": c2w.tolist()})
    (d / "frames.json").write_text(json.dumps({"frames": frames}, indent=1), encoding="utf-8")
    pts = [sample_faces(f, [tuple(range(len(f)))], 40.0) for _nm, f in F]
    gp = RNG.uniform(-g, g, (int((2 * g) ** 2 * 2), 2))
    pts.append(np.c_[gp, gz(gp[:, 0], gp[:, 1])])
    A = np.vstack(pts)
    A = A + RNG.normal(0, 0.02, A.shape)
    np.savez(d / "points.npz", xyz=A.astype(np.float32))
    (d / "ground.json").write_text(json.dumps(SLOPE), encoding="utf-8")


def run_fit(d, card, tag, init=True):
    sub = d / tag
    sub.mkdir()
    (sub / "structure.json").write_text(json.dumps(card), encoding="utf-8")
    rc = card_model.main(["--card", str(sub / "structure.json"), "--out", str(sub / "model.py")])
    if rc != 0:
        return None, "card_model exit {}".format(rc)
    cmd = [sys.executable, str(OF / "pf_fit.py"), "--model", str(sub / "model.py"), "--frames", str(d / "frames.json"),
           "--points", str(d / "points.npz"), "--ground", str(d / "ground.json"), "--out-dir", str(sub / "fit"),
           "--min-sharp", "0", "--tag", tag] + (["--init"] if init else ["--radii", "8,5,4"])
    r = subprocess.run(cmd, capture_output=True, text=True)
    mj = sub / "fit" / "metrics_{}.json".format(tag)
    if not mj.is_file():
        return None, (r.stdout + r.stderr)[-2500:]
    from metrics_file import frames_of
    return frames_of(json.loads(mj.read_text(encoding="utf-8"))), (r.stdout + r.stderr)[-2500:]


def test_pf_fit_multi_volume():
    card = multi_card()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        make_scene(d, card)
        fr, log = run_fit(d, card, "good")
        ok = bool(fr) and all(v.get("pass") for v in fr.values())
        refs = {(v.get("cloud") or {}).get("ref") for v in (fr or {}).values()}
        worst = max((v.get("edge_med") or 0) for v in fr.values()) if fr else None
        miou = min((v.get("iou") or 0) for v in fr.values()) if fr else None
        check(ok and refs == {"card"},
              "known-good: the true 5-volume card (gable, half-octagon apse, pyramid tower, dome tower, round cone "
              "tower; sloped ground) passes pf_fit in every frame (worst edge {} px, min IoU {}, ref {})".format(
                  worst, miou, refs))
        if not ok:
            print("\n".join(fit_diag.summary(fr or {})) or log)
        cl = next(iter(fr.values())).get("cloud", {}) if fr else {}
        check(cl.get("outside", 1) <= 0.05 and cl.get("above", 1) <= 0.05,
              "known-good: 3D audit {} outside, {} above".format(cl.get("outside"), cl.get("above")))
        low = multi_card()
        low["parts"][2]["params"]["wall_h"] -= 1.5
        fr, log = run_fit(d, low, "low")
        nbad = sum(1 for v in (fr or {}).values() if any(q[0] == "v3" for q in v.get("volumes_bad") or []))
        check(bool(fr) and nbad >= 1,
              "known-bad: a pyramid tower 1.5 m too low fails pf_fit on its own edges (volume v3 named in {} of {} frames)".format(nbad, len(fr or {})))
        moved = multi_card()
        moved["parts"][3]["params"]["cx"] += 1.5
        fr, log = run_fit(d, moved, "moved")
        nbad = sum(1 for v in (fr or {}).values() if any(q[0] == "v4" for q in v.get("volumes_bad") or []))
        check(bool(fr) and nbad >= 1,
              "known-bad: a dome tower 1.5 m sideways fails pf_fit on its own edges (volume v4 named in {} of {} frames)".format(nbad, len(fr or {})))
        near = multi_card()
        near["parts"][2]["params"]["wall_h"] -= 0.25
        near["parts"][3]["params"]["cx"] += 0.3
        near["parts"][1]["params"]["roof_h"] += 0.2
        fr, log = run_fit(d, near, "fit", init=False)
        ok = bool(fr) and all(v.get("pass") for v in fr.values())
        check(ok, "optimizable: from a card off by less than its resolution, pf_fit converges and every frame "
                  "passes ({} of {})".format(sum(1 for v in (fr or {}).values() if v.get("pass")), len(fr or {})))
        if not ok:
            print("\n".join(fit_diag.summary(fr or {})) or log)


if __name__ == "__main__":
    tests = [test_kit_shapes, test_card_model_kits, test_flat_matches_card, test_mixed_card_regions,
             test_card_pyramid, test_card_hip_stays_hip, test_card_octagon_and_round, test_card_apse_on_a_gable,
             test_card_dome_tower, test_pf_fit_multi_volume]
    only = [a for a in sys.argv[1:] if a.startswith("test_")]
    for t in tests:
        if only and t.__name__ not in only:
            continue
        print(t.__name__)
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, "{} raised {}: {}".format(t.__name__, type(exc).__name__, exc))
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
