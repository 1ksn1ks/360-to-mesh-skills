#!/usr/bin/env python3
"""Shell fit root cause (spec 009): the photo-side silhouette is unbiased and model-independent, the cut follows the
ground, the 3D audit gives one direction, and model.py comes from the card.

    python tests/test_shell_fit_rootcause.py

No Blender, no photos: a pinhole camera, points sampled on boxes, synthetic cards.
Research note: docs/research/shell-fit-rootcause.md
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
sys.path.insert(0, str(OF))
import card_model  # noqa: E402
import card_outline  # noqa: E402
import fit_diag  # noqa: E402
import sil_ref  # noqa: E402
from pflib import load_model, model_lint  # noqa: E402

FAILS = []

# pinhole camera 40 m south of a box, at 1.5 m, looking north (OpenCV axes: x right, y down, z forward)
C = np.array([0.0, -40.0, 1.5])
RW = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
FX, W, H, CX, CY = 600.0, 800, 500, 400.0, 250.0
BOX = (-4.0, 4.0, -2.5, 2.5, 0.0, 3.0)
S = 0.5                                      # sample spacing on the box (m)


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def project(X):
    pc = (np.asarray(X, float) - C) @ RW.T
    return np.stack([FX * pc[:, 0] / pc[:, 2] + CX, FX * pc[:, 1] / pc[:, 2] + CY], 1), pc[:, 2]


def box_corners(b):
    x0, x1, y0, y1, z0, z1 = b
    return np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], float)


def model_mask(b):
    uv, _ = project(box_corners(b))
    pts = cv2.convexHull(np.round(uv * 16).astype(np.int32))
    mk = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(mk, pts, 1, cv2.LINE_8, 4)
    return mk > 0


def axis(lo, hi, inset):
    return np.arange(lo + S / 2, hi, S) if inset else np.arange(lo, hi + 1e-9, S)


def box_points(b, inset=False, faces=("x0", "x1", "y0", "y1", "z0", "z1")):
    """points on the box faces on an S grid: on the edges (feature points sit on corners and edges) or half a
    spacing in (uniform sampling)."""
    x0, x1, y0, y1, z0, z1 = b
    X, Y, Z = axis(x0, x1, inset), axis(y0, y1, inset), axis(z0, z1, inset)
    out = []
    grid = lambda a, c: [g.ravel() for g in np.meshgrid(a, c)]  # noqa: E731
    for f in faces:
        if f[0] == "x":
            a, c = grid(Y, Z)
            out.append(np.stack([np.full(a.size, x0 if f == "x0" else x1), a, c], 1))
        elif f[0] == "y":
            a, c = grid(X, Z)
            out.append(np.stack([a, np.full(a.size, y0 if f == "y0" else y1), c], 1))
        else:
            a, c = grid(X, Y)
            out.append(np.stack([a, c, np.full(a.size, z0 if f == "z0" else z1)], 1))
    return np.vstack(out)


def ref_mask(pts, legacy):
    uv, z = project(pts)
    return sil_ref.splat_silhouette(uv, z, W, H, S, 0.8 * S, FX, legacy=legacy)


def plain_iou(a, b):
    return float((a & b).sum() / max((a | b).sum(), 1))


# ----------------------------------------------------------------------------- R1 splat
def test_splat_growth():
    good = model_mask(BOX)
    pts = box_points(BOX)
    leg = ref_mask(pts, True)[0]
    new, bridge, grow = ref_mask(pts, False)
    d_leg = fit_diag.sil_diag(good, leg)
    iou_leg = plain_iou(good, leg)
    check(iou_leg < 0.9 and all(d_leg[k] < 0 for k in ("top", "bottom", "left", "right")),
          "known-bad: a correct model vs the pre-009 splat: every side negative, IoU {:.3f} < 0.9 ({})".format(
              iou_leg, {k: d_leg[k] for k in ("top", "bottom", "left", "right")}))
    iou_new, nband = sil_ref.band_iou(good, new, grow)
    check(0 < grow <= bridge and iou_new >= 0.9,
          "known-good: a correct model vs the new splat scores band IoU {:.3f} >= 0.9 (grow {} px, band {} px)".format(
              iou_new, grow, nband))
    short = model_mask(BOX[:5] + (2.0,))
    iou_short = sil_ref.band_iou(short, new, grow)[0]
    check(iou_short < 0.9, "known-bad: walls 1 m short still fail the band IoU ({:.3f} < 0.9)".format(iou_short))
    front = box_points(BOX, inset=True, faces=("y0",))
    new2, _, grow2 = ref_mask(front, False)
    iou2 = sil_ref.band_iou(good, new2, grow2)[0]
    check(iou2 >= 0.9, "known-good: samples half a spacing inside the edges also pass ({:.3f})".format(iou2))
    check(sil_ref.band_iou(good, good, 0)[0] == 1.0 and sil_ref.band_iou(good, new, 0)[0] == plain_iou(good, new),
          "band 0 is the plain IoU")


# ----------------------------------------------------------------------------- R3 slope cut
G = {"center": [0.0, 0.0], "a": 0.0, "bx": 0.2, "by": 0.0}


def test_slope_cut():
    gx, gy = np.meshgrid(np.arange(-5, 5.01, 0.25), np.arange(-3.5, 3.51, 0.25))
    ground = np.stack([gx.ravel(), gy.ravel(), 0.2 * gx.ravel()], 1)
    flat = sil_ref.make_cut(G, explicit_z=0.3)
    slope = sil_ref.make_cut(G)
    leak = int(sil_ref.keep(flat, ground).sum())
    check(flat.kind == "flat" and leak > 0,
          "known-bad: a flat cut at centre ground + 0.3 m keeps {} uphill ground points".format(leak))
    check(slope.kind == "slope" and not sil_ref.keep(slope, ground).any(),
          "known-good: the sloped cut keeps no ground point")
    wall = np.array([(-4, -2.5, -1.0), (4, -2.5, -1.0), (4, -2.5, 3.0), (-4, -2.5, 3.0)], float)
    cl = sil_ref.clip_plane(wall, slope.n, slope.c)
    lo_w = cl[np.isclose(cl[:, 0], -4)][:, 2].min()
    lo_e = cl[np.isclose(cl[:, 0], 4)][:, 2].min()
    check(abs(lo_w - (-0.5)) < 1e-6 and abs(lo_e - 1.1) < 1e-6 and (cl @ slope.n + slope.c >= -1e-9).all(),
          "a wall face is clipped along the sloped plane (bottom -0.5 m west, 1.1 m east)")
    rise = sil_ref.ground_rise(G, box_corners(BOX)[:, :2])
    check(abs(rise - 1.6) < 1e-9 and rise > sil_ref.CUT_H, "ground rise across the footprint: {:.2f} m".format(rise))
    check(math.isclose(sil_ref.make_cut(None, None, 1.0).z_centre, 1.3), "no ground.json: flat at the model base + 0.3 m")


# ----------------------------------------------------------------------------- R2 card selection, R5 audit
def card_two():
    return {"id": "b9", "ground_z": 0.0, "review": {"status": "approved"}, "parts": [
        {"id": "b9_v1", "kit": "building.gable", "joint": "rigid", "symmetry": [],
         "params": {"cx": 0.0, "cy": 0.0, "yaw_deg": 0.0, "length": 8.0, "width": 5.0, "ground_z": 0.0,
                    "wall_h": 3.0, "pitch_deg": 30.0, "eave_over": 0.3, "gable_over": 0.3}},
        {"id": "b9_v2", "kit": "building.flat", "joint": "rigid", "symmetry": [],
         "params": {"cx": 0.0, "cy": 4.5, "yaw_deg": 0.0, "length": 4.0, "width": 4.0, "ground_z": 0.0,
                    "wall_h": 2.5}}]}


def faces_of(card, keep=None):
    parts, params = card_outline.model_spec(card)
    P = {n: x0 for n, x0, lo, hi in params}
    if keep is not None:
        parts = [p for p in parts if p["tag"] in keep]
    return card_outline.build_parts(parts, P)[0]


def test_card_selection_and_audit():
    card = card_two()
    cloud_b = sil_ref.surface_samples(faces_of(card), S)
    wing = sil_ref.surface_samples(faces_of(card, {"v2"}), S)
    wing = wing[wing[:, 1] > 3.2]                      # clear of the main roof's eave
    neighbour = box_points((18.0, 24.0, -3.0, 3.0, 0.0, 4.0))
    prisms, why, skipped = sil_ref.card_prisms(card)
    check(len(prisms) == 2 and why is None and skipped == [], "card prisms: one per part")
    main_only = faces_of(card, {"v1"})
    allv = np.vstack([v for _, v in main_only])
    from pflib import convex_hull_2d, in_convex
    hull = convex_hull_2d(allv[:, :2])
    by_hull = in_convex(hull, wing[:, :2], sil_ref.MARGIN) & (wing[:, 2] <= allv[:, 2].max() + sil_ref.TOP_MARGIN)
    by_card = sil_ref.in_card(prisms, wing)
    check(by_hull.mean() == 0.0 and by_card.mean() == 1.0,
          "known-bad: a wing missing from the model is invisible to the model-hull reference ({:.0%} selected); "
          "the card selects all of it ({:.0%})".format(by_hull.mean(), by_card.mean()))
    check(not sil_ref.in_card(prisms, neighbour).any(), "a neighbour outside every card part is not selected")
    a_miss = sil_ref.cloud_audit(main_only, cloud_b)
    # the share the audit must report: the building's points beyond the main volume's plan edge + tol (the wing
    # stands north of it), with that edge moved one audit cell either way (the audit's grid). Not a fixed share:
    # the wing's surface, and so its share, follows the flat kit's numbers (roof-kit-primitives R3)
    ymax, tol, c = float(allv[:, 1].max()), a_miss["tol_m"], sil_ref.AUDIT_CELL
    lo_exp, hi_exp = (float((cloud_b[:, 1] > ymax + tol + c).mean()), float((cloud_b[:, 1] > ymax + tol - c).mean()))
    check(lo_exp > 0.05 and lo_exp - 0.001 <= a_miss["outside"] <= hi_exp + 0.001
          and a_miss.get("outside_dy", 0) > 2.0 and abs(a_miss.get("outside_dx", 9)) < 0.5,
          "known-bad: model one volume short: {:.1%} of the building's points outside (the wing beyond the main "
          "footprint + {} m: {:.1%}..{:.1%}), centre dy {:+.1f} m (the wing's side)".format(
              a_miss["outside"], tol, lo_exp, hi_exp, a_miss.get("outside_dy", 0)))
    a_ok = sil_ref.cloud_audit(faces_of(card), cloud_b)
    check(a_ok["outside"] <= 0.01 and a_ok["above"] <= 0.01,
          "known-good: the full card model explains its points (outside {}, above {})".format(
              a_ok["outside"], a_ok["above"]))
    low = card_two()
    low["parts"][0]["params"]["wall_h"] = 2.0
    a_low = sil_ref.cloud_audit(faces_of(low), cloud_b)
    check(a_low["above"] > 0.05 and a_low["above_max_m"] >= 0.9,
          "known-bad: a model 1 m too low leaves {:.0%} of the points above it (up to {} m)".format(
              a_low["above"], a_low["above_max_m"]))
    nul = card_two()
    nul["parts"][1].update(kit=None, params={}, fit={"needs_review": "valley: L plan"})
    pr, why, skipped = sil_ref.card_prisms(nul)
    check(len(pr) == 1 and why is None and skipped == ["b9_v2"],
          "a card part without kit numbers and no outline is listed as skipped; the other part keeps its region "
          "(roof-kit-primitives R2) ({}, {})".format(len(pr), skipped))


def test_find_card():
    with tempfile.TemporaryDirectory() as d:
        b = Path(d) / "wiki" / "b9"
        (b / "scripts" / "planefit").mkdir(parents=True)
        (b / "structure.json").write_text("{}", encoding="utf-8")
        m = b / "scripts" / "planefit" / "model.py"
        m.write_text("", encoding="utf-8")
        found = sil_ref.find_card(str(m))
        other = Path(d) / "elsewhere" / "model.py"
        other.parent.mkdir()
        other.write_text("", encoding="utf-8")

        class Mod:
            CARD = "../wiki/b9/structure.json"
        check(found is not None and Path(found).resolve() == (b / "structure.json").resolve()
              and sil_ref.find_card(str(other)) is None
              and Path(sil_ref.find_card(str(other), Mod)).resolve() == (b / "structure.json").resolve(),
              "find_card: the building folder, nothing elsewhere, the model's CARD")


# ----------------------------------------------------------------------------- R4 model from the card
def card_four():
    return {"id": "b7", "ground_z": 0.2, "review": {"status": "approved"}, "parts": [
        {"id": "b7_v1", "kit": "building.gable", "joint": "rigid",
         "symmetry": [{"param": "pitch_deg", "with": ["b7_v4"]}],
         "params": {"cx": 10.0, "cy": 5.0, "yaw_deg": 12.0, "length": 9.0, "width": 5.0, "ground_z": 0.2,
                    "wall_h": 3.0, "pitch_deg": 30.0, "eave_over": 0.3, "gable_over": 0.25}},
        {"id": "b7_v2", "kit": "building.outshot", "parent": "b7_v1", "joint": "contact", "symmetry": [],
         "params": {"cx": 10.6, "cy": 8.9, "yaw_deg": 12.0, "length": 6.0, "width": 2.5, "ground_z": 0.2,
                    "wall_h": 2.1, "pitch_deg": 15.0, "eave_over": 0.2}},
        {"id": "b7_v3", "kit": "building.flat", "joint": "rigid", "symmetry": [],
         "params": {"cx": 2.0, "cy": 5.0, "yaw_deg": 12.0, "length": 4.0, "width": 4.0, "ground_z": 0.2,
                    "wall_h": 2.6}},
        {"id": "b7_v4", "kit": "building.hip", "joint": "rigid", "symmetry": [{"param": "pitch_deg", "with": ["b7_v1"]}],
         "params": {"cx": 20.0, "cy": 5.0, "yaw_deg": 0.0, "length": 4.0, "width": 6.0, "ground_z": 0.2,
                    "wall_h": 2.8, "pitch_deg": 30.0, "eave_over": 0.4}}]}


def zmax(F, prefix):
    return max(float(v[:, 2].max()) for n, v in F if n.startswith(prefix))


def zmin(F, prefix):
    return min(float(v[:, 2].min()) for n, v in F if n.startswith(prefix))


def test_card_model():
    with tempfile.TemporaryDirectory() as d:
        cp, mp = Path(d) / "structure.json", Path(d) / "planefit" / "model.py"
        cp.write_text(json.dumps(card_four()), encoding="utf-8")
        rc = card_model.main(["--card", str(cp), "--out", str(mp)])
        M = load_model(str(mp))
        P = M.todict(M.X0)
        check(rc == 0 and model_lint(M) == [] and getattr(M, "FROM_CARD", False) and M.CARD == "../structure.json",
              "card_model writes a model that loads, passes model_lint and points at its card")
        check(all(lo <= x <= hi for x, lo, hi in zip(M.X0, M.LO, M.HI)), "every initial value is inside its bounds")
        check(P["v1_cx"] == 10.0 and P["v1_len"] == 9.0 and P["v2_wall"] == 2.1 and P["v3_wid"] == 4.0,
              "initial values are the card's numbers")
        check("v4_pitch" not in P and "v1_pitch" in P, "the symmetry group shares one pitch parameter")
        check(P["v4_len"] == 6.0 and P["v4_wid"] == 4.0 and P["v4_yaw"] == 90.0,
              "a hip with length <= width is turned as roof_kit.from_card does")
        lo, hi = M.LO[M.NAMES.index("v1_cx")], M.HI[M.NAMES.index("v1_cx")]
        check(abs((hi - lo) / 2 - card_outline.CELL) < 1e-9, "centre bounds = +-1 card cell")
        F, E = M.build(P)
        t, th = math.tan(math.radians(30)), 0.15 / math.cos(math.radians(30))
        check(abs(zmax(F, "v1_roof") - (0.2 + 3.0 + 2.5 * t + th)) < 1e-6,
              "gable ridge top = ground + plate + half width x tan + slab (roof_kit)")
        check(abs(zmin(F, "v1_roof") - (0.2 + 3.0 - 0.3 * t)) < 1e-6, "gable eave underside = plate - overhang x tan")
        check(abs(zmax(F, "v3_roof") - (0.2 + 2.6 + 0.15)) < 1e-6,
              "flat top = plate + the card slab 0.15, no parapet (roof-kit-primitives R3)")
        check(abs(zmax(F, "v4_roof") - (0.2 + 2.8 + 2.0 * t + th)) < 1e-6, "hip ridge top uses the turned width")
        names = {e[0]: e[1] for e in E}
        check("v2_walls_corner_2" not in names and names.get("v2_roof_eave_high_top") == "roof_wall"
              and "v2_walls_corner_0" in names, "an outshot in contact has no corner edges or scored edge on its parent")
        check(M.part_of("v1_roof_ridge") == "v1_roof" and M.part_of("v1_walls_S") == "v1_walls", "parts per volume")
        check(card_model.main(["--card", str(cp), "--out", str(mp)]) == 2, "an existing model.py needs --force")
        pend = card_four()
        pend["review"]["status"] = "pending"
        cp.write_text(json.dumps(pend), encoding="utf-8")
        check(card_model.main(["--card", str(cp), "--out", str(mp), "--force"]) == 2, "a pending card is refused")
        nul = card_four()
        nul["parts"][2].update(kit=None, params={}, fit={"needs_review": "valley: L plan"})
        cp.write_text(json.dumps(nul), encoding="utf-8")
        r = subprocess.run([sys.executable, str(OF / "card_model.py"), "--card", str(cp), "--out", str(mp), "--force"],
                           capture_output=True, text=True)
        check(r.returncode == 2 and "valley: L plan" in r.stdout,
              "known-bad: a card part with kit null is refused with its reason")


# ----------------------------------------------------------------------------- R5 summary
def rec(iou, sil, cloud):
    r = {"edge_med": 6.0, "iou": iou, "sil": sil, "limits": [4.0, 0.9], "parts": {}, "cloud": cloud, "pass": False}
    r["why"] = fit_diag.frame_why(r)
    return r


def test_summary_3d_first():
    cloud = {"ref": "card", "card": "structure.json", "n": 900, "outside": 0.18, "outside_max_m": 3.9,
             "outside_dx": 0.1, "outside_dy": 4.2, "above": 0.02, "above_max_m": 0.6, "tol_m": 0.3, "cut": "slope",
             "rise_m": 0.4}
    a = {"top": 72, "bottom": -33, "left": -2, "right": -8, "dx": 3.0, "dy": -20.0, "area_ratio": 0.79,
         "model_px": 100, "ref_px": 120, "grow_px": 9, "band_px": 9, "iou_plain": 0.6}
    b = {"top": -13, "bottom": -8, "left": -5, "right": -26, "dx": -9.0, "dy": 2.0, "area_ratio": 0.6,
         "model_px": 100, "ref_px": 160, "grow_px": 9, "band_px": 9, "iou_plain": 0.55}
    frames = {"f1": rec(0.67, a, cloud), "f2": rec(0.66, dict(a, top=66), cloud), "f3": rec(0.77, b, cloud),
              "f4": rec(0.58, dict(b, right=-30), cloud)}
    lines = fit_diag.summary(frames)
    i3 = next((i for i, ln in enumerate(lines) if ln.startswith("3D (")), None)
    idir = next((i for i, ln in enumerate(lines) if ln.startswith("direction:")), len(lines))
    check(i3 is not None and i3 < idir and "18%" in lines[i3] and "y +4.2 m" in lines[i3],
          "known-bad: contradicting pixel directions; the summary states one 3D direction first ({})".format(
              lines[i3][:90] if i3 is not None else lines[:3]))
    check(any("grown 9 px" in ln and "band" in ln for ln in lines), "worst frames show the silhouette growth and band")
    warn = dict(cloud, ref="hull", why="no structure.json for this model", cut="flat", rise_m=1.2, ground_warn=True)
    lines = fit_diag.summary({"f1": rec(0.6, a, warn)})
    check(any(ln.startswith("ground:") and "1.2 m" in ln for ln in lines)
          and any(ln.startswith("3D: no audit") and "card_model.py" in ln for ln in lines),
          "known-bad: a flat cut over sloped ground and a model-hull reference are named")
    check(fit_diag.summary({"f1": dict(rec(0.95, a, cloud), edge_med=2.0, iou=0.95, **{"pass": True})}) == [],
          "a passing fit has no summary")


def test_legacy_flag_refused():
    ex = ROOT / "examples" / "synthetic_scene" / "scene"
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, str(OF / "pf_fit.py"), "--model",
                            str(ex / "wiki" / "b01" / "scripts" / "planefit" / "model.py"),
                            "--frames", str(ex / "raw" / "frames.json"), "--out-dir", d, "--sil-legacy"],
                           capture_output=True, text=True)
        check(r.returncode == 2 and "--sil-legacy" in r.stdout and not (Path(d) / "metrics.json").exists(),
              "--sil-legacy without --tag --eval-only is refused and writes no metrics.json")


if __name__ == "__main__":
    for t in (test_splat_growth, test_slope_cut, test_card_selection_and_audit, test_find_card, test_card_model,
              test_summary_3d_first, test_legacy_flag_refused):
        print(t.__name__)
        t()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
