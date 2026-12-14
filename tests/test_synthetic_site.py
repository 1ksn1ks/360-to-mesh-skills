#!/usr/bin/env python3
"""Synthetic site fixture test (no Blender): loads examples/synthetic_site and proves it is what the
site-objects method says it is, and that each broken variant carries exactly its injected error.

  good              every kit present with consistent numbers; 5 photos + known cameras; dense cloud with the
                    ~0.16 m splat offset; every object visible in every mask; road and curb masks land on the
                    truth ribbon/curb lines; cloud top heights match truth heights + splat offset.
  shifted-road      road mask pixels fall off the truth ribbon (outside fraction >= 0.05 where good is
                    <= 0.02) while curb, trees, hedge, fence and pole stay on truth (single-kit injection).
  missing-curb      truth still lists site.curb, but no frame has a single curb pixel.
  wrong-tree-height tree_2's cloud top is ~12.7 m against the truth's 9.5 m (+0.16 offset): > 1.5 m off,
                    while tree_1, road, curb and the rest stay on truth.

Run: python tests/test_synthetic_site.py   (exit 0 = all pass). numpy + Pillow only.
"""
import json
import os
import sys

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "examples", "synthetic_site")
VARIANTS = {"good": "scene", "shifted-road": "variants/shifted-road",
            "missing-curb": "variants/missing-curb", "wrong-tree-height": "variants/wrong-tree-height"}
FAILS = []
MASK_TOL = 24          # nearest palette colour within this /255 distance is that id


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def load(vdir):
    d = os.path.join(SITE, vdir)
    with open(os.path.join(d, "raw", "truth.json"), encoding="utf-8") as fh:
        truth = json.load(fh)
    with open(os.path.join(d, "raw", "frames.json"), encoding="utf-8") as fh:
        frames = json.load(fh)["frames"]
    with open(os.path.join(d, "raw", "masks", "index.json"), encoding="utf-8") as fh:
        index = json.load(fh)
    pts = np.load(os.path.join(d, "raw", "reconstruction", "points.npz"))["xyz"]
    masks = {}
    for f in frames:
        masks[f["name"]] = np.asarray(Image.open(os.path.join(d, "raw", "masks", f["name"] + ".png")).convert("RGB"))
    return dict(truth=truth, frames=frames, index=index, pts=pts, masks=masks, dir=d)


def decode(img, palette):
    """(H, W) int array of palette ids (-1 = background/unknown)."""
    out = np.full(img.shape[:2], -1, int)
    for k, p in enumerate(palette):
        d = np.abs(img.astype(int) - np.array(p["rgb"])).max(axis=2)
        out[d <= MASK_TOL] = k
    return out


def unproject(f, us, vs, zplane):
    """Pixel (u, v) rays from the camera, intersected with the horizontal plane z = zplane -> (N, 2) xy."""
    c2w = np.array(f["c2w"], float)
    R, t = c2w[:3, :3], c2w[:3, 3]
    d = np.stack([(us - f["cx"]) / f["fx"], (vs - f["cy"]) / f["fy"], np.ones_like(us, float)])
    world = R @ d
    s = (zplane - t[2]) / world[2]
    return (t[:2, None] + world[:2, :] * s).T


def dist_poly(pts, poly):
    """Min distance from (N, 2) points to the polyline through (M, 2) vertices."""
    best = np.full(len(pts), np.inf)
    for a, b in zip(poly[:-1], poly[1:]):
        ab = np.array(b) - np.array(a)
        L2 = float(ab @ ab)
        tt = np.clip(((pts - np.array(a)) @ ab) / L2, 0.0, 1.0) if L2 > 0 else np.zeros(len(pts))
        proj = np.array(a) + tt[:, None] * ab
        best = np.minimum(best, np.linalg.norm(pts - proj, axis=1))
    return best


def obj_by_id(truth, oid):
    return next(o for o in truth["objects"] if o["id"] == oid)


def cloud_top(pts, base_xy, radius):
    d = np.linalg.norm(pts[:, :2] - np.array(base_xy), axis=1)
    sel = pts[d <= radius]
    return float(sel[:, 2].max()) if len(sel) else -99.0


def main():
    G = load(VARIANTS["good"])
    truth, frames, pts = G["truth"], G["frames"], G["pts"]
    off = truth["splat_offset_m"]
    road = obj_by_id(truth, "road")
    curb = obj_by_id(truth, "curb")
    trees = {o["id"]: o for o in truth["objects"] if o["kit"] == "site.tree"}
    hedge, fence, pole = obj_by_id(truth, "hedge_1"), obj_by_id(truth, "fence_1"), obj_by_id(truth, "pole_1")
    edges = road["params"]["edges"]

    # ---- good: kits, numbers, files
    kits = sorted(o["kit"] for o in truth["objects"])
    check(kits == ["site.area", "site.curb", "site.fence", "site.hedge", "site.pole", "site.road",
                   "site.tree", "site.tree"], f"good: every kit present ({len(truth['objects'])} objects)")
    e1 = edges[0]["centerline"]
    a = np.array(e1[-1]) - np.array(e1[-2])
    b = np.array(e1[1]) - np.array(e1[0])
    bend = float(np.degrees(abs(np.arctan2(a[1], a[0]) - np.arctan2(b[1], b[0]))) % 360)
    bend = min(bend, 360.0 - bend)
    check(len(edges) >= 2 and road["params"]["junctions"], "good: road has a side edge and a junction")
    check(bend >= 15.0, f"good: main road bends {bend:.1f} deg (>= 15)")
    step = curb["params"]["step_above_road"]
    check(0.06 <= step <= 0.30, f"good: curb step {step:.2f} m in [0.06, 0.30]")
    check(len(trees) == 2 and trees["tree_1"]["params"]["profile"] == "round"
          and trees["tree_2"]["params"]["profile"] == "conical", "good: two trees, round + conical")
    ok_files = True
    for f in frames:
        p = os.path.join(G["dir"], "raw", f["file"])
        im = Image.open(p)
        ok_files &= im.size == (f["width"], f["height"]) and f["fx"] > 0 and np.array(f["c2w"]).shape == (4, 4)
    check(ok_files and len(frames) == 5, "good: 5 photos at the declared size, cameras well formed")
    check(len(pts) >= 120000, f"good: dense cloud ({len(pts)} points)")

    # ---- good: splat offset visible in the cloud (pure lawn band, world y -25..-20)
    band = pts[(pts[:, 1] > -25.0) & (pts[:, 1] < -20.0) & (pts[:, 0] > -19.0) & (pts[:, 0] < 37.0)]
    med = float(np.median(band[:, 2]))
    check(abs(med - off) <= 0.06 and float(np.std(band[:, 2])) <= 0.06,
          f"good: lawn cloud median z {med:.3f} = splat offset {off} +/- 0.06")

    # ---- good: every object in every mask; road/curb masks on truth
    pal = G["index"]["palette"]
    ids = {p["id"]: k for k, p in enumerate(pal)}
    vis = {oid: [] for oid in ids}
    road_out, curb_in = [], []
    for f in frames:
        m = decode(G["masks"][f["name"]], pal)
        for oid, k in ids.items():
            vis[oid].append(int((m == k).sum()))
        rp = np.argwhere(m == ids["road"])
        if len(rp):
            xy = unproject(f, rp[:, 1].astype(float), rp[:, 0].astype(float), road["params"]["surface_z"])
            inside = np.zeros(len(xy), bool)
            for e in edges:
                inside |= dist_poly(xy, e["centerline"]) <= e["width"] / 2 + 0.15
            road_out.append(float((~inside).mean()))
        cp = np.argwhere(m == ids["curb"])
        if len(cp):
            # thin curb: side faces unproject up to ~0.5 m off at shallow views, so the bar is 0.6 m,
            # enough to keep "curb on its line" apart from "curb missing" or "curb shifted"
            xy = unproject(f, cp[:, 1].astype(float), cp[:, 0].astype(float), curb["params"]["top_z"])
            d = np.min([dist_poly(xy, c) for c in curb["params"]["polylines"]], axis=0)
            curb_in.append(float((d <= 0.6).mean()))
    check(all(min(v) >= 40 for v in vis.values()),
          "good: every object visible in every frame (" + ", ".join(f"{k}={min(v)}px" for k, v in vis.items()) + ")")
    check(max(road_out) <= 0.02, f"good: road mask on truth ribbon (worst outside {max(road_out):.3f} <= 0.02)")
    check(min(curb_in) >= 0.95, f"good: curb mask on truth curb lines (worst frame {min(curb_in):.3f} >= 0.95)")

    # ---- good: cloud tops = truth heights + splat offset
    for tid, o in trees.items():
        p = o["params"]
        top = cloud_top(pts, p["trunk_base"][:2], max(p["crown_radius_sectors"]) + 0.5)
        check(abs(top - (p["height"] + off)) <= 0.4, f"good: {tid} cloud top {top:.2f} = height {p['height']} + offset")
    hb = np.array(hedge["params"]["centerline"])
    htop = cloud_top(pts, hb.mean(axis=0), float(np.linalg.norm(hb[1] - hb[0])) / 2 + hedge["params"]["width"] / 2 + 0.3)
    check(abs(htop - (hedge["params"]["height"] + off)) <= 0.15, f"good: hedge cloud top {htop:.2f}")
    fb = np.array(fence["params"]["polyline"])
    ftop = cloud_top(pts, fb.mean(axis=0), float(np.linalg.norm(fb[1] - fb[0])) / 2 + 0.6)
    check(abs(ftop - (fence["params"]["height"] + off)) <= 0.15, f"good: fence cloud top {ftop:.2f}")
    ptop = cloud_top(pts, pole["params"]["base"][:2], 0.7)
    check(abs(ptop - (pole["params"]["height"] + off)) <= 0.2, f"good: pole cloud top {ptop:.2f}")

    # ---- variants: cameras identical, then each injected error alone
    for name, vdir in VARIANTS.items():
        if name == "good":
            continue
        V = load(vdir)
        check(all(np.allclose(a["c2w"], b["c2w"], atol=1e-6) for a, b in zip(frames, V["frames"])),
              f"{name}: same cameras as good")
        pal = V["index"]["palette"]
        ids = {p["id"]: k for k, p in enumerate(pal)}
        road_out, curb_in = [], []
        curb_px = 0
        for f in V["frames"]:
            m = decode(V["masks"][f["name"]], pal)
            curb_px += int((m == ids["curb"]).sum())
            rp = np.argwhere(m == ids["road"])
            if len(rp):
                xy = unproject(f, rp[:, 1].astype(float), rp[:, 0].astype(float), road["params"]["surface_z"])
                inside = np.zeros(len(xy), bool)
                for e in edges:
                    inside |= dist_poly(xy, e["centerline"]) <= e["width"] / 2 + 0.15
                road_out.append(float((~inside).mean()))
            cp = np.argwhere(m == ids["curb"])
            if len(cp):
                xy = unproject(f, cp[:, 1].astype(float), cp[:, 0].astype(float), curb["params"]["top_z"])
                d = np.min([dist_poly(xy, c) for c in curb["params"]["polylines"]], axis=0)
                curb_in.append(float((d <= 0.6).mean()))
        vpts = V["pts"]
        t1 = cloud_top(vpts, trees["tree_1"]["params"]["trunk_base"][:2], 2.6)
        t2 = cloud_top(vpts, trees["tree_2"]["params"]["trunk_base"][:2], 2.4)
        hb2 = np.array(hedge["params"]["centerline"])
        h2 = cloud_top(vpts, hb2.mean(axis=0), float(np.linalg.norm(hb2[1] - hb2[0])) / 2 + 0.9)
        fb2 = np.array(fence["params"]["polyline"])
        f2 = cloud_top(vpts, fb2.mean(axis=0), float(np.linalg.norm(fb2[1] - fb2[0])) / 2 + 0.6)
        p2 = cloud_top(vpts, pole["params"]["base"][:2], 0.7)
        others_ok = (abs(t1 - (trees["tree_1"]["params"]["height"] + off)) <= 0.4
                     and abs(h2 - (hedge["params"]["height"] + off)) <= 0.15
                     and abs(f2 - (fence["params"]["height"] + off)) <= 0.15
                     and abs(p2 - (pole["params"]["height"] + off)) <= 0.2)
        if name == "shifted-road":
            check(max(road_out) >= 0.05, f"shifted-road: road mask off truth ribbon (worst outside {max(road_out):.3f} >= 0.05)")
            check(min(curb_in) >= 0.95 and others_ok, "shifted-road: curb, trees, hedge, fence, pole untouched")
        elif name == "missing-curb":
            check(any(o["kit"] == "site.curb" for o in V["truth"]["objects"]), "missing-curb: truth still lists the curb")
            check(curb_px == 0, f"missing-curb: no curb pixel in any frame ({curb_px})")
            check(max(road_out) <= 0.02 and others_ok, "missing-curb: road and the rest untouched")
        elif name == "wrong-tree-height":
            want = trees["tree_2"]["params"]["height"] + off
            check(abs(t2 - (want + 3.0)) <= 0.4 and abs(t2 - want) > 1.5,
                  f"wrong-tree-height: tree_2 cloud top {t2:.2f} vs truth {want:.2f} (> 1.5 m off)")
            check(abs(t1 - (trees["tree_1"]["params"]["height"] + off)) <= 0.4 and others_ok
                  and max(road_out) <= 0.02 and min(curb_in) >= 0.95,
                  "wrong-tree-height: tree_1, road, curb and the rest untouched")
    print("test_synthetic_site:", "PASS" if not FAILS else f"FAIL ({len(FAILS)})")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())