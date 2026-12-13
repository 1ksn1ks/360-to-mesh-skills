#!/usr/bin/env python3
"""contact_sheet.py - tile renders (walk-around, close-ups) into one labelled sheet for review and the QA report.

    contact_sheet.py OUT.jpg IMG [IMG ...] [--cols 4] [--width 1800] [--bg 30,30,30]
    contact_sheet.py qa/walk_sheet_v3.jpg qa/walk/walk_*.png

Images are fitted into equal cells (aspect kept), transparent pixels are composited on --bg, and every cell gets its
file name as a label. Requires Pillow.
"""
import argparse
import glob
import math
import os
import sys

from PIL import Image, ImageDraw


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("images", nargs="+")
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--width", type=int, default=1800)
    ap.add_argument("--bg", default="30,30,30")
    a = ap.parse_args(argv)
    paths = []
    for p in a.images:                                   # expand globs on shells that don't (Windows)
        paths += sorted(glob.glob(p)) if any(ch in p for ch in "*?[") else [p]
    if not paths:
        print("contact_sheet: no images", file=sys.stderr)
        return 2
    bg = tuple(int(t) for t in a.bg.split(","))
    ims = [Image.open(p).convert("RGBA") for p in paths]
    cols = max(1, min(a.cols, len(ims)))
    rows = math.ceil(len(ims) / cols)
    cw = a.width // cols
    ar = max(im.height / im.width for im in ims)
    ch = int(cw * ar) + 22
    sheet = Image.new("RGB", (cw * cols, ch * rows), bg)
    d = ImageDraw.Draw(sheet)
    for k, (im, p) in enumerate(zip(ims, paths)):
        r, c = divmod(k, cols)
        t = im.copy(); t.thumbnail((cw - 8, ch - 30))
        base = Image.new("RGBA", t.size, bg + (255,)); base.alpha_composite(t)
        x0 = c * cw + (cw - t.width) // 2; y0 = r * ch + 4
        sheet.paste(base.convert("RGB"), (x0, y0))
        d.text((c * cw + 6, r * ch + ch - 18), os.path.basename(p), fill=(230, 230, 230))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    sheet.save(a.out, quality=90)
    print(f"contact_sheet: {a.out} ({sheet.width}x{sheet.height}, {len(ims)} images)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
