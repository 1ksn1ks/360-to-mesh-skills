#!/usr/bin/env python3
"""sbs.py - tight-framed side-by-side QA image: photo | model render | 50% blend.

Usage:
  sbs.py --photo ORIGINAL.jpg --model RENDER.png --out qa/sbs_south_v3.jpg
         [--bbox x0,y0,x1,y1] [--pad 0.08] [--height 900]  (panel height; capped so the sheet stays <= ~2400 px wide)

--bbox is the building's pixel box in the photo (the render must be from the same camera,
same size). Without --bbox the box is taken from the non-transparent/non-background pixels of
the render (alpha channel, else pixels differing from the corner colour). The crop is for
VIEWING only; the source photo is never modified and is never used as evidence once cropped.
A building that is a speck in a wide shot makes defects invisible, so always frame tightly.
Requires numpy, Pillow.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image


def auto_bbox(render):
    arr = np.asarray(render)
    if arr.shape[2] == 4 and arr[..., 3].min() < 255:
        mask = arr[..., 3] > 8
    else:
        rgb = arr[..., :3].astype(int)
        mask = np.abs(rgb - rgb[0, 0]).sum(axis=2) > 12
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return 0, 0, render.width, render.height
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photo", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--bbox", help="x0,y0,x1,y1 in pixels")
    ap.add_argument("--pad", type=float, default=0.08, help="padding as fraction of box size (default 0.08)")
    ap.add_argument("--height", type=int, default=900, help="output panel height in px (default 900)")
    a = ap.parse_args()

    photo = Image.open(a.photo).convert("RGB")
    render = Image.open(a.model).convert("RGBA")
    if render.size != photo.size:
        render = render.resize(photo.size, Image.LANCZOS)
    x0, y0, x1, y1 = [int(float(t)) for t in a.bbox.split(",")] if a.bbox else auto_bbox(render)
    pw, ph = int((x1 - x0) * a.pad), int((y1 - y0) * a.pad)
    box = (max(0, x0 - pw), max(0, y0 - ph), min(photo.width, x1 + pw), min(photo.height, y1 + ph))
    p = photo.crop(box)
    r_rgba = render.crop(box)
    bg = Image.new("RGB", r_rgba.size, (128, 128, 128))
    bg.paste(r_rgba, mask=r_rgba.split()[3])
    blend = Image.blend(p, bg, 0.5)
    height = min(a.height, int(2400 / 3.0 * p.height / p.width))  # keep the 3-panel sheet <= ~2400 px wide
    height = max(height, 200)
    scale = height / p.height
    size = (max(1, int(p.width * scale)), height)
    panels = [im.resize(size, Image.LANCZOS) for im in (p, bg, blend)]
    sheet = Image.new("RGB", (size[0] * 3 + 8, height), (20, 20, 20))
    for i, im in enumerate(panels):
        sheet.paste(im, (i * (size[0] + 4), 0))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    sheet.save(a.out, quality=92)
    print("wrote", a.out, "crop", box)
    return 0


if __name__ == "__main__":
    sys.exit(main())
