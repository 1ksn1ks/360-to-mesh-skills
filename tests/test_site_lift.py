#!/usr/bin/env python3
"""Site-lift test (no Blender, no models): runs site/site_lift.py on the synthetic_site fixture and scores
the lift against truth.json - the method's step 2, proved on the known-truth scene.

  good              every truth object gets labeled support, every class stays on its truth footprint
                    (inside fraction >= 0.97), raised objects respect truth heights (+ splat offset + 0.5 m),
                    the fine grid is sane, unknown fraction stays bounded. The lift PASSES.
  shifted-road      road-labeled points fall off the truth ribbon (inside fraction < 0.97); only the road
                    check fails. FAILS.
  missing-curb      truth still lists site.curb but the lift finds no curb-labeled point (support 0);
                    only the curb check fails. FAILS.
  wrong-tree-height tree_2 labeled points pass the truth height cap (top ~10.9 m against truth 9.5 m +
                    splat offset + 0.5 m = 10.16 m); only that check fails. FAILS.

Run: python tests/test_site_lift.py   (exit 0 = all pass). numpy + Pillow only (site_lift: numpy/scipy/Pillow).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "examples", "synthetic_site")
LIFT = os.path.join(ROOT, "site", "site_lift.py")
VARIANTS = {"good": "scene", "shifted-road": "variants/shifted-road",
            "missing-curb": "variants/missing-curb", "wrong-tree-height": "variants/wrong-tree-height"}
INSIDE_MIN = 0.97          # labeled points of a class on its truth footprint (good ~0.99, shifted road ~0.95)
UNKNOWN_MAX = 0.65         # honest unknowns stay bounded on the good scene
FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def dist_poly(pts, poly):
    """Min distance from (N, 2) points to the polyline through (M, 2) vertices."""
    best = np.full(len(pts), np.inf)
    for a, b in zip(poly[:-1], poly[1:]):
        ab = np.array(b) - np.array(a)
        L2 = float(ab @ ab)
        tt = np.clip(((pts - np.array(a)) @ ab) / L2, 0.0, 1.0) if L2 > 0 else np.zeros(len(pts))
        best = np.minimum(best, np.linalg.norm(pts - (np.array(a) + tt[:, None] * ab), axis=1))
    return best


def run_lift(vdir, out):
    raw = os.path.join(SITE, vdir, "raw")
    r = subprocess.run([sys.executable, LIFT, "--raw", raw, "--out", out],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"site_lift failed on {vdir}:\n{r.stdout}\n{r.stderr}")
    with open(os.path.join(out, "lift.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    label = np.load(os.path.join(out, "points.npz"))["label"]
    grid = np.load(os.path.join(out, "grid.npz"))
    return meta, label, grid


def footprints(truth, pts):
    """Per truth object: (xy footprint, support mask) from truth numbers only. site_bounds is local,
    every other number is world: shift the bounds by the origin."""
    off = truth["splat_offset_m"]
    ox, oy = truth["origin"]
    sb = truth["site_bounds"]
    objs = {o["id"]: o for o in truth["objects"]}
    foot = {}
    road = objs["road"]
    m = np.zeros(len(pts), bool)
    for e in road["params"]["edges"]:
        m |= dist_poly(pts[:, :2], e["centerline"]) <= e["width"] / 2 + 0.15
    foot["road"] = (m, m & (pts[:, 2] <= road["params"]["surface_z"] + off + 0.35))
    curb = objs["curb"]
    m = np.zeros(len(pts), bool)
    for pl in curb["params"]["polylines"]:
        m |= dist_poly(pts[:, :2], pl) <= 0.45
    foot["curb"] = (m, m & (pts[:, 2] <= curb["params"]["top_z"] + off + 0.35))
    foot["lawn"] = (((pts[:, 0] > sb[0] + ox) & (pts[:, 0] < sb[2] + ox)
                     & (pts[:, 1] > sb[1] + oy) & (pts[:, 1] < sb[3] + oy)),
                    (pts[:, 2] <= 0.5))
    for o in truth["objects"]:
        p = o["params"]
        if o["kit"] == "site.tree":
            d = np.linalg.norm(pts[:, :2] - np.array(p["trunk_base"][:2]), axis=1)
            xy = d <= max(p["crown_radius_sectors"]) + 0.35
            foot[o["id"]] = (xy, xy & (pts[:, 2] >= p["crown_base_height"] - 0.5)
                             & (pts[:, 2] <= p["height"] + off + 0.6))
        elif o["kit"] == "site.hedge":
            xy = dist_poly(pts[:, :2], p["centerline"]) <= p["width"] / 2 + 0.35
            foot[o["id"]] = (xy, xy & (pts[:, 2] <= p["height"] + off + 0.6))
        elif o["kit"] == "site.fence":
            xy = dist_poly(pts[:, :2], p["polyline"]) <= 0.5
            foot[o["id"]] = (xy, xy & (pts[:, 2] <= p["height"] + off + 0.6))
        elif o["kit"] == "site.pole":
            d = np.linalg.norm(pts[:, :2] - np.array(p["base"][:2]), axis=1)
            xy = d <= p["arm_length"] / 2 + 0.5
            foot[o["id"]] = (xy, xy & (pts[:, 2] <= p["height"] + off + 0.6))
    return foot


def score(truth, pts, label, meta):
    """Score the lift against truth.json. Returns (failures, passes) as message lists."""
    fails, passes = [], []
    off = truth["splat_offset_m"]
    objs = {o["id"]: o for o in truth["objects"]}
    classes = meta["classes"]
    cidx = {c: i for i, c in enumerate(classes)}
    foot = footprints(truth, pts)

    # support: every truth object has labeled points of its class on its footprint
    for oid, (_, sup) in foot.items():
        ci = cidx[objs[oid]["class"]]
        n = int(((label == ci) & sup).sum())
        if n > 0:
            passes.append(f"{oid}: support {n}")
        else:
            fails.append(f"{oid}: support 0 (truth lists {objs[oid]['kit']}, no labeled points)")

    # position: each class stays on its truth footprint (union per class; trees share one class)
    for cls in classes:
        ci = cidx[cls]
        lab = label == ci
        if not lab.any():
            continue
        union = np.zeros(len(pts), bool)
        for oid, (xy, _) in foot.items():
            if objs[oid]["class"] == cls:
                union |= xy
        frac = float((lab & union).sum() / lab.sum())
        oids = ",".join(o["id"] for o in truth["objects"] if o["class"] == cls)
        if frac >= INSIDE_MIN:
            passes.append(f"{oids}: inside fraction {frac:.3f}")
        else:
            fails.append(f"{oids}: inside fraction {frac:.3f} < {INSIDE_MIN}")

    # heights: raised objects respect truth height + splat offset + 0.5 m
    for o in truth["objects"]:
        if o["kit"] not in ("site.tree", "site.hedge", "site.fence", "site.pole"):
            continue
        ci = cidx[o["class"]]
        xy = foot[o["id"]][0]
        sel = (label == ci) & xy
        if not sel.any():
            continue
        top = float(pts[sel][:, 2].max())
        cap = o["params"]["height"] + off + 0.5
        if top <= cap:
            passes.append(f"{o['id']}: top {top:.2f} <= {cap:.2f}")
        else:
            fails.append(f"{o['id']}: top {top:.2f} > {cap:.2f}")

    # unknowns bounded
    unk = float((label < 0).mean())
    if unk <= UNKNOWN_MAX:
        passes.append(f"unknown {unk:.3f}")
    else:
        fails.append(f"unknown {unk:.3f} > {UNKNOWN_MAX}")
    return fails, passes


def main():
    tmp = tempfile.mkdtemp(prefix="site_lift_")
    try:
        results = {}
        for name, vdir in VARIANTS.items():
            out = os.path.join(tmp, name)
            meta, label, grid = run_lift(vdir, out)
            with open(os.path.join(SITE, vdir, "raw", "truth.json"), encoding="utf-8") as fh:
                truth = json.load(fh)
            pts = np.load(os.path.join(SITE, vdir, "raw", "reconstruction", "points.npz"))["xyz"]
            fails, passes = score(truth, pts, label, meta)
            results[name] = (fails, passes, meta, grid)
            print(f"== {name}: {len(fails)} failure(s), {len(passes)} pass(es)")
            for f in fails:
                print("  FAIL  " + f)

        g_fails, g_pass, g_meta, g_grid = results["good"]
        check(not g_fails, f"good: lift passes every check ({len(g_pass)} passes)")
        cell = float(g_grid["cell"])
        check(0.1 <= cell <= 0.5, f"good: grid cell {cell:.3f} m in [0.1, 0.5]")
        classes = g_meta["classes"]
        n_road = int((g_grid["labels"] == classes.index("asphalt")).sum())
        n_grass = int((g_grid["labels"] == classes.index("grass")).sum())
        check(n_road > 0 and n_grass > 0,
              f"good: grid labels road ({n_road} cells) and grass ({n_grass} cells)")

        for name, must in (("shifted-road", "road"), ("missing-curb", "curb"),
                           ("wrong-tree-height", "tree_2")):
            fails, _, _, _ = results[name]
            check(bool(fails) and all(must in f for f in fails),
                  f"{name}: fails exactly its injected error ({must}): " + ("; ".join(fails) or "no failure"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("test_site_lift:", "PASS" if not FAILS else f"FAIL ({len(FAILS)})")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())