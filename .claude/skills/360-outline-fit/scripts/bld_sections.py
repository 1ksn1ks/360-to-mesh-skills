#!/usr/bin/env python3
"""bld_sections.py - point-cloud cross-sections of ONE building, in its own axis frame, for measuring before fitting.

    bld_sections.py --points cloud.ply --center X,Y --yaw DEG --out qa/section_b01.jpg
                    [--half-u 10] [--half-v 6] [--ground ground.json] [--hmax 8] [--scale 1]
                    [--v-band -1,1] [--u-band -1,1]

Local frame: u along --yaw (degrees from world +x, counter-clockwise; use the ridge / long-wall direction), v to its
left, z world up. Three panels, 1 m grid, labelled in metres:
  1 top view: height above the local ground per point (blue 0 -> green -> red --hmax), highest point wins
  2 v-z section across the building: points with |u| in the middle third (or --u-band lo,hi)
  3 u-z section along the building: all points with |v| < half-v (or --v-band lo,hi)
Read wall positions, ridge height and pitch, eave height, steps and overhangs from it, then lock them (HANDOFF field 3).
Height above ground uses ground.json from ground.py (else z). --scale 2 doubles the pixels per metre.
numpy + Pillow.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import ground_z, load_ground, load_points  # noqa: E402


def grid(im, r1, r2, S, title=None):
    d = ImageDraw.Draw(im)
    for x in np.arange(np.ceil(r1[0]), r1[1], 1):
        X = (x - r1[0]) * S
        d.line([(X, 0), (X, im.height)], fill=(0, 70, 120))
        d.text((X + 1, 1), f"{x:g}", fill=(255, 255, 0))
    for y in np.arange(np.ceil(r2[0]), r2[1], 1):
        Y = (r2[1] - y) * S
        d.line([(0, Y), (im.width, Y)], fill=(0, 70, 120))
        d.text((1, Y + 1), f"{y:g}", fill=(255, 255, 0))
    if title:
        d.rectangle([0, im.height - 14, 8 + 6 * len(title), im.height], fill=(0, 0, 0))
        d.text((4, im.height - 13), title, fill=(255, 255, 255))
    return im


def section(a, b, r1, r2, S, title):
    W_, H_ = max(1, int((r1[1] - r1[0]) * S)), max(1, int((r2[1] - r2[0]) * S))
    Hh = np.zeros((H_, W_))
    i = ((a - r1[0]) * S).astype(int)
    j = ((r2[1] - b) * S).astype(int)
    k = (i >= 0) & (i < W_) & (j >= 0) & (j < H_)
    np.add.at(Hh, (j[k], i[k]), 1)
    ref = max(1.0, np.percentile(Hh[Hh > 0], 90)) if (Hh > 0).any() else 1.0
    im = Image.fromarray((np.clip(Hh / ref, 0, 1) * 255).astype(np.uint8)).convert("RGB")
    return grid(im, r1, r2, S, title)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", required=True)
    ap.add_argument("--center", required=True, help="x,y (world)")
    ap.add_argument("--yaw", type=float, default=0.0, help="u axis direction, degrees from world +x (CCW)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--half-u", type=float, default=10.0)
    ap.add_argument("--half-v", type=float, default=6.0)
    ap.add_argument("--ground", help="ground.json from ground.py (height colours + z range)")
    ap.add_argument("--hmax", type=float, default=8.0, help="height for the red end of the colour scale (m)")
    ap.add_argument("--scale", type=float, default=float(os.environ.get("BS_K", "1")), help="pixel scale factor")
    ap.add_argument("--u-band", help="lo,hi: u range for the v-z section (default: middle third)")
    ap.add_argument("--v-band", help="lo,hi: v range for the u-z section (default: all |v| < half-v)")
    a = ap.parse_args(argv)
    cx, cy = [float(t) for t in a.center.split(",")]
    hu, hv, K = a.half_u, a.half_v, a.scale
    A = load_points(a.points)
    A = A[(np.abs(A[:, 0] - cx) < hu + hv + 5) & (np.abs(A[:, 1] - cy) < hu + hv + 5)]
    G = load_ground(a.ground)
    c, s = np.cos(np.radians(a.yaw)), np.sin(np.radians(a.yaw))
    dx, dy = A[:, 0] - cx, A[:, 1] - cy
    u, v, z = c * dx + s * dy, -s * dx + c * dy, A[:, 2]
    h = z - ground_z(G, A[:, 0], A[:, 1]) if G is not None else z

    S = int(round(20 * K))
    img = np.zeros((int(2 * hv * S), int(2 * hu * S), 3), np.uint8)
    m = (np.abs(u) < hu) & (np.abs(v) < hv)
    if not m.any():
        print("bld_sections: no points inside the window; check --center/--half-u/--half-v"); return 1
    iu = ((u[m] + hu) * S).astype(int)
    iv = ((hv - v[m]) * S).astype(int)
    o = np.argsort(h[m])
    hh = h[m][o]
    H8 = a.hmax
    col = np.clip(np.c_[hh / H8 * 255, 255 - np.abs(hh - H8 / 2) / (H8 / 2) * 255, (H8 - hh) / H8 * 255], 0, 255).astype(np.uint8)
    img[np.clip(iv[o], 0, img.shape[0] - 1), np.clip(iu[o], 0, img.shape[1] - 1)] = col
    top = grid(Image.fromarray(img), (-hu, hu), (-hv, hv), S,
               f"top: u right, v up (yaw {a.yaw:g}); colour = height above {'local ground' if G else 'z=0'} 0..{H8:g} m")

    zg = float(ground_z(G, cx, cy)) if G is not None else float(np.percentile(z[m], 2))
    zlo, zhi = zg - 1.0, float(np.percentile(z[m], 99.5)) + 0.7
    ub = [float(t) for t in a.u_band.split(",")] if a.u_band else [-hu / 3, hu / 3]
    vb = [float(t) for t in a.v_band.split(",")] if a.v_band else [-hv, hv]
    k1 = (u > ub[0]) & (u < ub[1]) & (np.abs(v) < hv)
    k2 = (v > vb[0]) & (v < vb[1]) & (np.abs(u) < hu)
    p1 = section(v[k1], z[k1], (-hv, hv), (zlo, zhi), int(round(25 * K)), f"across: v (right) vs z, u in [{ub[0]:.1f}, {ub[1]:.1f}]")
    p2 = section(u[k2], z[k2], (-hu, hu), (zlo, zhi), int(round(18 * K)), f"along: u (right) vs z, v in [{vb[0]:.1f}, {vb[1]:.1f}]")
    Wd = max(top.width, p1.width, p2.width)
    out = Image.new("RGB", (Wd, top.height + p1.height + p2.height + 8))
    out.paste(top, (0, 0))
    out.paste(p1, (0, top.height + 4))
    out.paste(p2, (0, top.height + p1.height + 8))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    out.save(a.out, quality=90)
    print(f"bld_sections: {a.out} {out.size} ({int(m.sum())} points in window, ground {zg:+.2f} m)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
