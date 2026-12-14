#!/usr/bin/env python3
"""terrain_color.py - TERRAIN stage step 5: the measured ground colour for the terrain material.

    terrain_color.py --frames data/transforms.json --dem terrain/dem.npz [--best 5]
                     [--max-depth 30] [--min-px 500] [--stride 4] [--footprints inventory.json]
                     [--out terrain/ground_material.json]

The materials rule: colour = median of whole-area averages over the 5 best-aligned close photos.
Here the "area" is the ground: every frame's cameras are raycast against the DTM (the terrain the
drone data produced), the pixels whose ray hits ground are the frame's ground area, and the
whole-area average RGB of those pixels is one measurement. The --best frames with the most ground
pixels (close, well-aligned frames see the most ground) give the median colour. Rays whose hit lies
inside a --footprints box are dropped (that pixel is a facade, not ground).

Out: ground_material.json {color_srgb (0..1), roughness, metallic, method, frames, params} - feed it
to terrain_mesh.py --color-json and add a row to the scene's wiki/materials.md. sRGB, as measured;
Blender assignment goes through color_mgmt.apply_measured_color. numpy + PIL only.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUTLINE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "360-outline-fit", "scripts")


def dem_sampler(dem_npz):
    """bilinear (x, y) -> z with a covered mask; NaN outside the data."""
    d = np.load(dem_npz, allow_pickle=True)
    x0, y0, G = float(d["x0"]), float(d["y0"]), float(d["G"])
    dem = d["dem"].astype(np.float64)
    cov = d["covered"].astype(bool) & np.isfinite(dem)

    def sample(x, y):
        fx = (x - x0) / G - 0.5
        fy = (y - y0) / G - 0.5
        i0 = np.floor(fy).astype(np.int64)
        j0 = np.floor(fx).astype(np.int64)
        ty = np.clip(fy - i0, 0.0, 1.0)
        tx = np.clip(fx - j0, 0.0, 1.0)
        i0c = np.clip(i0, 0, dem.shape[0] - 1)
        j0c = np.clip(j0, 0, dem.shape[1] - 1)
        i1c = np.clip(i0 + 1, 0, dem.shape[0] - 1)
        j1c = np.clip(j0 + 1, 0, dem.shape[1] - 1)
        z = (dem[i0c, j0c] * (1 - ty) * (1 - tx) + dem[i0c, j1c] * (1 - ty) * tx
             + dem[i1c, j0c] * ty * (1 - tx) + dem[i1c, j1c] * ty * tx)
        ok = cov[i0c, j0c] & cov[i1c, j1c] & cov[i0c, j1c] & cov[i1c, j0c]
        return np.where(ok, z, np.nan)

    return sample, (x0, y0, G)


def ground_pixels(frame, sample, stride, max_depth, foot_boxes, max_rays=6000):
    """(count, mean_rgb) of the frame's ground pixels: rays that hit the DTM."""
    c2w = frame["c2w"]
    R = c2w[:3, :3]                      # camera -> world rotation; camera centre = c2w translation
    C = c2w[:3, 3]
    fx, fy, cx, cy = frame["fx"], frame["fy"], frame["cx"], frame["cy"]
    W, H = frame["W"], frame["H"]
    stride = max(stride, int(math.ceil(math.sqrt(W * H / max_rays))))
    us = np.arange(0, W, stride)
    vs = np.arange(0, H, stride)
    UU, VV = np.meshgrid(us, vs)
    # camera ray [(u-cx)/fx, (v-cy)/fy, 1] (OpenCV) -> world: d = R @ d_cam
    dx = (UU - cx) / fx
    dy = (VV - cy) / fy
    dirs = np.stack([dx.ravel(), dy.ravel(), np.ones(dx.size)], 1) @ R.T
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
    img = np.asarray(Image.open(frame["file"]).convert("RGB"), np.float64) / 255.0
    n_t = 220
    ts = np.linspace(0.3, max_depth, n_t)
    P = C[None, None, :] + ts[None, :, None] * dirs[:, None, :]           # (rays, t, 3)
    zg = sample(P[..., 0], P[..., 1])
    crossed = np.isfinite(zg) & (P[..., 2] <= zg)
    any_hit = crossed.any(1)
    if not any_hit.any():
        return 0, None
    rays = np.nonzero(any_hit)[0]
    ti = np.argmax(crossed[rays], axis=1)                                 # first crossing sample
    # bisect between the sample above (ti-1) and the first crossing (ti)
    lo_t = ts[np.clip(ti - 1, 0, n_t - 1)]
    hi_t = ts[ti]
    for _ in range(6):
        mid = 0.5 * (lo_t + hi_t)
        Pm = C[None, :] + mid[:, None] * dirs[rays]
        zm = sample(Pm[:, 0], Pm[:, 1])
        below = np.isfinite(zm) & (Pm[:, 2] <= zm)
        hi_t = np.where(below, mid, hi_t)
        lo_t = np.where(below, lo_t, mid)
    t_hit = 0.5 * (lo_t + hi_t)
    hits = C[None, :] + t_hit[:, None] * dirs[rays]
    u, v = UU.ravel()[rays], VV.ravel()[rays]
    ok = np.ones(len(rays), bool)
    if foot_boxes:
        for bx0, by0, bx1, by1 in foot_boxes:
            ok &= ~((hits[:, 0] >= bx0) & (hits[:, 0] <= bx1)
                    & (hits[:, 1] >= by0) & (hits[:, 1] <= by1))
    if ok.sum() < 50:
        return 0, None
    rgb = img[v[ok], u[ok]].mean(0)
    return int(ok.sum()), rgb


def load_footprint_boxes(path, order="xyxy"):
    if not path:
        return []
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    items = doc.get("buildings", doc) if isinstance(doc, dict) else doc
    out = []
    for it in items:
        b = it.get("box") if isinstance(it, dict) else it
        if not b or len(b) != 4:
            continue
        v = (float(x) for x in b)
        if order == "xxyy":
            x0, x1, y0, y1 = v
        else:
            x0, y0, x1, y1 = v
        out.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--dem", required=True)
    ap.add_argument("--best", type=int, default=5)
    ap.add_argument("--max-depth", type=float, default=30.0)
    ap.add_argument("--min-px", type=int, default=500,
                    help="a frame counts only with at least this many ground pixels")
    ap.add_argument("--stride", type=int, default=4)
    ap.add_argument("--footprints", default="")
    ap.add_argument("--box-order", default="xyxy", choices=["xyxy", "xxyy"],
                    help="footprint box format: [x0,y0,x1,y1] or [x0,x1,y0,y1]")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    sys.path.insert(0, os.path.normpath(OUTLINE))
    from pflib import load_frames
    frames = load_frames(a.frames)
    sample, (x0, y0, G) = dem_sampler(a.dem)
    boxes = load_footprint_boxes(a.footprints, a.box_order)

    rows = []
    for name, f in sorted(frames.items()):
        if not os.path.exists(f.get("file", "")):
            continue
        n, rgb = ground_pixels(f, sample, a.stride, a.max_depth, boxes)
        if rgb is None:
            continue
        rows.append({"frame": os.path.basename(f["file"]), "ground_px": n,
                     "mean_rgb": [round(float(v), 4) for v in rgb]})
    rows.sort(key=lambda r: -r["ground_px"])
    rows = [r for r in rows if r["ground_px"] >= a.min_px][:a.best]
    if len(rows) < 3:
        print(f"terrain_color: only {len(rows)} frames with >= {a.min_px} ground pixels")
        return 1
    means = np.array([r["mean_rgb"] for r in rows])
    color = np.median(means, axis=0)
    out = {"color_srgb": [round(float(v), 4) for v in color],
           "roughness": 0.9, "metallic": 0.0,
           "method": "median of whole-area ground averages over the best frames (raycast on the DTM)",
           "frames": rows, "dem": os.path.basename(a.dem),
           "params": {"best": a.best, "max_depth": a.max_depth, "min_px": a.min_px, "stride": a.stride,
                      "footprints": bool(a.footprints)}}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    hexc = "#%02x%02x%02x" % tuple(int(round(v * 255)) for v in color)
    print(f"terrain_color: {len(rows)} frames (ground px {[r['ground_px'] for r in rows]}), "
          f"colour sRGB {out['color_srgb']} {hexc}, roughness 0.9 metallic 0 -> {a.out}")
    print(f"terrain_color: materials.md row: | Terrain ground | {hexc} | median of ground-area averages, "
          f"{len(rows)} best frames | 0.0 | 0.9 | no |")
    return 0


if __name__ == "__main__":
    sys.exit(main())