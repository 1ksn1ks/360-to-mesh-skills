#!/usr/bin/env python3
"""grid.py - project a numbered 1 m x 1 m metric grid for a wall plane onto an ORIGINAL photo.

Usage:
  grid.py --frames frames.json --frame f0042 --wall wall_south.json --out qa/grid_south_f0042.jpg
          [--step 1.0] [--image PATH]

wall.json: {"origin":[x,y,z], "u":[..], "v":[..], "width":m, "height":m}
Numbers along the left and bottom edges are metres from the wall origin (u horizontal, v up).
The source photo is never modified; the overlay is written to --out. Requires numpy, Pillow.
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import load_frames, project  # noqa: E402


def draw_grid(img, f, wall, step=1.0):
    o = np.array(wall["origin"], float)
    u = np.array(wall["u"], float)
    v = np.array(wall["v"], float)
    u /= np.linalg.norm(u)
    v /= np.linalg.norm(v)
    W, H = float(wall["width"]), float(wall["height"])
    d = ImageDraw.Draw(img, "RGBA")
    lw = max(2, img.width // 900)
    fs = None

    def P(a, b):
        px, z = project(f, [o + u * a + v * b])
        return (float(px[0][0]), float(px[0][1])), float(z[0])

    def line(p, q, col):
        (a, za), (b, zb) = p, q
        if za > 0.05 and zb > 0.05:
            d.line([a, b], fill=col, width=lw)

    n_u = int(round(W / step))
    n_v = int(round(H / step))
    for i in range(n_u + 1):
        line(P(i * step, 0), P(i * step, H), (255, 255, 0, 200))
    for j in range(n_v + 1):
        line(P(0, j * step), P(W, j * step), (0, 255, 255, 200))
    # outline of the wall in red
    for a, b in (((0, 0), (W, 0)), ((W, 0), (W, H)), ((W, H), (0, H)), ((0, H), (0, 0))):
        line(P(*a), P(*b), (255, 0, 0, 255))
    # labels: u along the bottom, v along the left
    for i in range(n_u + 1):
        (x, y), z = P(i * step, 0)
        if z > 0.05:
            d.text((x + 3, y + 3), f"u{i * step:g}", fill=(255, 255, 0, 255), font=fs)
    for j in range(n_v + 1):
        (x, y), z = P(0, j * step)
        if z > 0.05:
            d.text((x + 3, y - 12), f"v{j * step:g}", fill=(0, 255, 255, 255), font=fs)
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--frame", required=True, help="frame name in frames.json")
    ap.add_argument("--wall", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--step", type=float, default=1.0, help="grid pitch in metres (default 1.0)")
    ap.add_argument("--image", help="override the photo path")
    a = ap.parse_args()
    frames = load_frames(a.frames)
    f = frames[a.frame]
    with open(a.wall, "r", encoding="utf-8") as fh:
        wall = json.load(fh)
    img = Image.open(a.image or f["file"]).convert("RGB")
    out = draw_grid(img, f, wall, a.step)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    out.save(a.out, quality=92)
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
