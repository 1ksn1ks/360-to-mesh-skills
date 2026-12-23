#!/usr/bin/env python3
"""Shell fit root cause (spec 009): the photo-side silhouette is unbiased, the cut follows the ground, and the summary
says in 3D what the photos show that the model does not cover.

    python tests/test_shell_fit_rootcause.py

No Blender, no photos: a pinhole camera and points sampled on boxes.
Research note: docs/research/shell-fit-rootcause.md
Known-bad index: tests/known_bad/README.md
"""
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
import fit_diag  # noqa: E402
import sil_ref  # noqa: E402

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


# ----------------------------------------------------------------------------- R5 summary
def rec(iou, sil, cloud):
    r = {"edge_med": 6.0, "iou": iou, "sil": sil, "limits": [4.0, 0.9], "parts": {}, "cloud": cloud, "pass": False}
    r["why"] = fit_diag.frame_why(r)
    return r


def test_summary_3d_first():
    cloud = {"coverage": "coverage: 18% of the object's 900 photo points are not in the model: a group of 3.9 x 4.2 x 2.5 m",
             "cut": "slope", "rise_m": 0.4}
    a = {"top": 72, "bottom": -33, "left": -2, "right": -8, "dx": 3.0, "dy": -20.0, "area_ratio": 0.79,
         "model_px": 100, "ref_px": 120, "grow_px": 9, "band_px": 9, "iou_plain": 0.6}
    b = {"top": -13, "bottom": -8, "left": -5, "right": -26, "dx": -9.0, "dy": 2.0, "area_ratio": 0.6,
         "model_px": 100, "ref_px": 160, "grow_px": 9, "band_px": 9, "iou_plain": 0.55}
    frames = {"f1": rec(0.67, a, cloud), "f2": rec(0.66, dict(a, top=66), cloud), "f3": rec(0.77, b, cloud),
              "f4": rec(0.58, dict(b, right=-30), cloud)}
    lines = fit_diag.summary(frames)
    i3 = next((i for i, ln in enumerate(lines) if ln.startswith("3D: ")), None)
    idir = next((i for i, ln in enumerate(lines) if ln.startswith("direction:")), len(lines))
    check(i3 is not None and i3 < idir and "18%" in lines[i3],
          "known-bad: contradicting pixel directions; the summary says first what is missing in 3D ({})".format(
              lines[i3][:90] if i3 is not None else lines[:3]))
    check(any("grown 9 px" in ln and "band" in ln for ln in lines), "worst frames show the silhouette growth and band")
    warn = {"no_coverage": "no region.json for this object", "cut": "flat", "rise_m": 1.2, "ground_warn": True}
    lines = fit_diag.summary({"f1": rec(0.6, a, warn)})
    check(any(ln.startswith("ground:") and "1.2 m" in ln for ln in lines)
          and any(ln.startswith("3D: no coverage (no region.json") for ln in lines),
          "known-bad: a flat cut over sloped ground and a silhouette without a coverage line are named")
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
    for t in (test_splat_growth, test_slope_cut, test_summary_3d_first, test_legacy_flag_refused):
        print(t.__name__)
        t()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
