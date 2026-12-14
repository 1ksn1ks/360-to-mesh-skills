#!/usr/bin/env python3
"""terrain_materials_selftest.py - the skill's own test: a generated patch with known ground classes.

    terrain_materials_selftest.py [--work DIR] [--tol 14]

Three cases on synthetic data (no Blender, no scene data):
  good     36x36 m patch, five class regions (grass, asphalt, concrete, gravel, soil) with known sRGB
           colours + noise, 10 synthetic pinhole frames with white-balance jitter. classify must recall
           >= 80 % of each class's interior cells, and measure must recover every class colour within
           --tol per channel from the photo rule (source: photos).
  swapped  the same patch with grass and asphalt colours exchanged. Recall on the two intended regions
           must collapse (that is how injected wrong colours are caught) while the other classes hold
           and every measured colour stays faithful within --tol.
  gray     every cell the same neutral grey. The classifier must refuse to guess: exit 1 ("every cluster
           stayed unclassified") or >= 50 % unclassified cells.
Exit 0 only if all three behave. numpy + Pillow only.
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CLASSES = ["grass", "asphalt", "concrete", "gravel", "soil"]
TRUTH = {"grass": (86, 122, 56), "asphalt": (52, 52, 55), "concrete": (168, 168, 162),
         "gravel": (138, 132, 120), "soil": (128, 96, 64)}
SIGMA = {"grass": 12.0, "asphalt": 6.0, "concrete": 6.0, "gravel": 25.0, "soil": 8.0}
N = 36                     # patch is N x N metres, 1 m regions
PPC = 8                    # points per axis per 1 m cell
WORK = "/tmp/terrain_materials_selftest"


def region_of(cx, cy):
    """2 columns x 3 rows of class regions; the sixth region repeats concrete for frame coverage."""
    col, row = cx * 2 // N, cy * 3 // N
    return ["grass", "asphalt", "concrete", "gravel", "soil", "concrete"][row * 2 + col]


def make_patch(path, mode, seed=0):
    rng = np.random.default_rng(seed)
    truth = dict(TRUTH)
    if mode == "swapped":
        truth["grass"], truth["asphalt"] = truth["asphalt"], truth["grass"]
    xs = np.arange(N)
    gx, gy = np.meshgrid(xs, xs, indexing="ij")
    regions = [region_of(int(a), int(b)) for a, b in zip(gx.ravel(), gy.ravel())]
    cols = np.array([truth[r] for r in regions], float)
    sig = np.array([3.0 if mode == "gray" else SIGMA[r] for r in regions], float)
    if mode == "gray":
        cols[:] = (100.0, 100.0, 100.0)
    off = (np.arange(PPC) + 0.5) / PPC
    ox, oy = np.meshgrid(off, off, indexing="ij")
    offsets = np.stack([ox.ravel(), oy.ravel()], 1)                     # (PPC*PPC, 2)
    ncell = N * N
    cellx = np.repeat(gx.ravel(), PPC * PPC)
    celly = np.repeat(gy.ravel(), PPC * PPC)
    tiled = np.tile(offsets, (ncell, 1))
    pts = np.column_stack([cellx + tiled[:, 0], celly + tiled[:, 1], 0.01 * cellx])
    rgb = np.clip(np.repeat(cols, PPC * PPC, 0)
                  + rng.normal(0, np.repeat(sig, PPC * PPC)[:, None]), 0, 255)
    np.savez_compressed(path, xyz=pts, rgb=rgb)
    return pts, rgb


def make_frames(dirpath, pts, rgb, seed=1):
    """10 pinhole cameras over the patch, per-frame white-balance jitter; images + frames.json."""
    from PIL import Image
    rng = np.random.default_rng(seed)
    W = H = 800
    fx = fy = 600.0
    frames = []
    for k in range(10):
        h = 7.0 + k * 1.0
        cxw, cyw = 4.0 + (k * 7) % 28, 4.0 + (k * 11) % 28
        yaw = rng.uniform(0, 2 * np.pi)
        ex = np.array([np.cos(yaw), np.sin(yaw), 0.0])
        ey = np.array([np.sin(yaw), -np.cos(yaw), 0.0])
        ez = np.array([0.0, 0.0, -1.0])
        c2w = np.eye(4)
        c2w[:3, 0], c2w[:3, 1], c2w[:3, 2] = ex, ey, ez
        c2w[:3, 3] = (cxw, cyw, h)
        w2c = np.linalg.inv(c2w)
        cam = (w2c[:3, :3] @ pts.T).T + w2c[:3, 3]
        z = cam[:, 2]
        ok = z > 0.1
        u = np.round(fx * cam[ok, 0] / z[ok] + W / 2).astype(int)
        v = np.round(fy * cam[ok, 1] / z[ok] + H / 2).astype(int)
        inb = (u >= 0) & (u < W) & (v >= 0) & (v < H)
        u, v, zo = u[inb], v[inb], z[ok][inb]
        img = np.zeros((H, W, 3), np.uint8)
        order = np.argsort(-zo)                     # far to near: the nearest write wins per pixel
        img[v[order], u[order]] = rgb[ok][inb][order].astype(np.uint8)
        gain = rng.uniform(0.96, 1.04, 3)
        img = np.clip(img * gain + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
        name = f"frame_{k:02d}"
        Image.fromarray(img).save(os.path.join(dirpath, f"{name}.png"))
        frames.append({"name": name, "file": f"{name}.png", "width": W, "height": H,
                       "fx": fx, "fy": fy, "cx": W / 2, "cy": H / 2, "c2w": c2w.tolist()})
    with open(os.path.join(dirpath, "frames.json"), "w", encoding="utf-8") as fh:
        json.dump({"frames": frames}, fh)


def run_case(tag, tol):
    import terrain_materials_classify as tmc
    import terrain_materials_measure as tmm
    cloud = os.path.join(WORK, f"patch_{tag}.npz")
    zones = os.path.join(WORK, f"zones_{tag}.npz")
    mats = os.path.join(WORK, f"materials_{tag}.json")
    rc = tmc.main(["--cloud", cloud, "--out", zones, "--json", os.path.join(WORK, f"zones_{tag}.json")])
    if rc != 0:
        return rc, None
    rm = tmm.main(["--zones", zones, "--cloud", cloud, "--frames", os.path.join(WORK, "frames.json"),
                   "--min-px", "100", "--out", mats])
    return rm, json.loads(open(mats, encoding="utf-8").read())


def check(tag, results, tol):
    """recall on the label grid + measured colours vs ground truth.

    good: every class recalls >= 0.8 of its intended region and every measured colour is within tol.
    swapped: the injected colours move the grass/asphalt regions away from their intended labels, so
    recall on those two intended regions must collapse (< 0.8) - that is how wrong colours are caught -
    while the other classes keep their recall and all measured colours stay faithful (within tol).
    """
    out = []
    z = np.load(os.path.join(WORK, f"zones_{tag}.npz"))
    labels, x0, y0, G = z["labels"], float(z["x0"]), float(z["y0"]), float(z["G"])
    cls = json.loads(open(os.path.join(WORK, f"zones_{tag}.json"), encoding="utf-8").read())["classes"]

    def label_at(cx, cy):
        ix = int((cx + 0.5 - x0) // G)
        iy = int((cy + 0.5 - y0) // G)
        if 0 <= iy < labels.shape[0] and 0 <= ix < labels.shape[1]:
            return labels[iy, ix]
        return -1

    for name in CLASSES:
        cells = [(cx, cy) for cx in range(1, N - 1) for cy in range(1, N - 1) if region_of(cx, cy) == name]
        hit = sum(1 for c in cells if 0 <= label_at(*c) < len(cls) and cls[label_at(*c)] == name)
        recall = hit / max(len(cells), 1)
        if tag == "swapped":
            want = recall < 0.8 if name in ("grass", "asphalt") else recall >= 0.8
            out.append((f"swapped recall {name} {'collapses' if name in ('grass', 'asphalt') else 'holds'} "
                        f"(got {recall:.2f})", want))
        else:
            out.append((f"good recall {name} >= 0.8 (got {recall:.2f})", recall >= 0.8))
    if results is None:
        return out + [(f"{tag} measured colours", False)]
    for name in CLASSES:
        e = results.get(name)
        if e is None or e["source"] != "photos":
            out.append((f"{tag} {name} source photos", False))
            continue
        d = max(abs(a - b) for a, b in zip(e["srgb"], TRUTH[name]))
        out.append((f"{tag} {name} colour within {tol} (got {e['srgb']} vs {TRUTH[name]})", d <= tol))
    return out


def main(argv=None):
    global WORK
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=WORK)
    ap.add_argument("--tol", type=float, default=14.0)
    a = ap.parse_args(argv)
    WORK = a.work
    os.makedirs(WORK, exist_ok=True)
    checks = []
    for tag in ("good", "swapped"):
        pts, rgb = make_patch(os.path.join(WORK, f"patch_{tag}.npz"), tag)
        make_frames(WORK, pts, rgb)
        rc, res = run_case(tag, a.tol)
        checks += check(tag, res, a.tol)
    make_patch(os.path.join(WORK, "patch_gray.npz"), "gray")
    import terrain_materials_classify as tmc
    rc = tmc.main(["--cloud", os.path.join(WORK, "patch_gray.npz"), "--out", os.path.join(WORK, "zones_gray.npz"),
                   "--json", os.path.join(WORK, "zones_gray.json")])
    gray_ok = rc != 0
    if rc == 0:
        zl = np.load(os.path.join(WORK, "zones_gray.npz"))["labels"]
        gray_ok = float((zl < 0).mean()) >= 0.5
    checks.append(("gray patch refuses to guess", gray_ok))
    ok = all(c[1] for c in checks)
    for name, passed in checks:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    print(f"terrain_materials_selftest: {'PASS' if ok else 'FAIL'} ({sum(c[1] for c in checks)}/{len(checks)})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())