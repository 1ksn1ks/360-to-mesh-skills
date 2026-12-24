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


def compose_sheet(photo, render, bbox=None, pad=0.08, height=900):
    """photo | model on flat grey | 50% blend. PIL images in, an RGB sheet and the crop box out.

    The gate's judged sheets use this same layout (review_common.py). A tight crop is for viewing;
    callers that need the building's share of the frame measure it on the uncropped render.
    """
    photo = photo.convert("RGB")
    render = render.convert("RGBA")
    if render.size != photo.size:
        render = render.resize(photo.size, Image.LANCZOS)
    if bbox is None:
        x0, y0, x1, y1 = auto_bbox(render)
    else:
        x0, y0, x1, y1 = [int(float(t)) for t in bbox]
    pw, ph = int((x1 - x0) * pad), int((y1 - y0) * pad)
    box = (max(0, x0 - pw), max(0, y0 - ph), min(photo.width, x1 + pw), min(photo.height, y1 + ph))
    p = photo.crop(box)
    r_rgba = render.crop(box)
    bg = Image.new("RGB", r_rgba.size, (128, 128, 128))
    bg.paste(r_rgba, mask=r_rgba.split()[3])
    blend = Image.blend(p, bg, 0.5)
    height = min(int(height), int(2400 / 3.0 * p.height / max(p.width, 1)))
    height = max(height, 200)
    scale = height / p.height
    size = (max(1, int(p.width * scale)), height)
    panels = [im.resize(size, Image.LANCZOS) for im in (p, bg, blend)]
    sheet = Image.new("RGB", (size[0] * 3 + 8, height), (20, 20, 20))
    for i, im in enumerate(panels):
        sheet.paste(im, (i * (size[0] + 4), 0))
    return sheet, box


def _sbs_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photo", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--bbox", help="x0,y0,x1,y1 in pixels")
    ap.add_argument("--pad", type=float, default=0.08, help="padding as fraction of box size (default 0.08)")
    ap.add_argument("--height", type=int, default=900, help="output panel height in px (default 900)")
    a = ap.parse_args(argv)

    photo = Image.open(a.photo)
    render = Image.open(a.model)
    bbox = a.bbox.split(",") if a.bbox else None
    sheet, box = compose_sheet(photo, render, bbox, a.pad, a.height)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    sheet.save(a.out, quality=92)
    print("wrote", a.out, "crop", box)
    return 0




# --- contact sheet (was contact_sheet.py).
import glob
import math
from PIL import ImageDraw

def cs_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('images', nargs='+')
    ap.add_argument('--cols', type=int, default=4)
    ap.add_argument('--width', type=int, default=1800)
    ap.add_argument('--bg', default='30,30,30')
    a = ap.parse_args(argv)
    paths = []
    for p in a.images:
        paths += sorted(glob.glob(p)) if any((ch in p for ch in '*?[')) else [p]
    if not paths:
        print('contact_sheet: no images', file=sys.stderr)
        return 2
    bg = tuple((int(t) for t in a.bg.split(',')))
    ims = [Image.open(p).convert('RGBA') for p in paths]
    cols = max(1, min(a.cols, len(ims)))
    rows = math.ceil(len(ims) / cols)
    cw = a.width // cols
    ar = max((im.height / im.width for im in ims))
    ch = int(cw * ar) + 22
    sheet = Image.new('RGB', (cw * cols, ch * rows), bg)
    d = ImageDraw.Draw(sheet)
    for k, (im, p) in enumerate(zip(ims, paths)):
        r, c = divmod(k, cols)
        t = im.copy()
        t.thumbnail((cw - 8, ch - 30))
        base = Image.new('RGBA', t.size, bg + (255,))
        base.alpha_composite(t)
        x0 = c * cw + (cw - t.width) // 2
        y0 = r * ch + 4
        sheet.paste(base.convert('RGB'), (x0, y0))
        d.text((c * cw + 6, r * ch + ch - 18), os.path.basename(p), fill=(230, 230, 230))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    sheet.save(a.out, quality=90)
    print(f'contact_sheet: {a.out} ({sheet.width}x{sheet.height}, {len(ims)} images)')
    return 0

# --- critic sheet (was pf_critic.py). OpenCV loads only when a row is drawn.
import colorsys
import json
import random
RED = (0, 0, 255)

def colour(part):
    h = sum(map(ord, part)) * 0.137 % 1.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.65, 0.95)
    return (int(b * 255), int(g * 255), int(r * 255))

def draw_edges(panel, edges, f, zinv, origin, s):
    import cv2
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-outline-fit', 'scripts')))
    from pflib import proj
    'World edges in red on the panel (scale s). A point is hidden when every face within one pixel is nearer (1/z).'
    far = cv2.erode(zinv, np.ones((3, 3), np.uint8)) * 0.999
    for A, B in edges:
        n = int(np.clip(np.linalg.norm(np.diff(proj(f, np.array([A, B]))[0], axis=0)) / 2.0, 8, 400))
        uv, z = proj(f, A + (B - A) * np.linspace(0.0, 1.0, n)[:, None])
        c, r = (np.round(uv).astype(int) - origin).T
        ok = (z >= 0.3) & (c >= 0) & (r >= 0) & (c < far.shape[1]) & (r < far.shape[0])
        ok[ok] = 1.0 / z[ok] >= far[r[ok], c[ok]]
        for k in np.flatnonzero(ok[:-1] & ok[1:]):
            p, q = np.round((uv[k:k + 2] - origin) * s).astype(int).tolist()
            cv2.line(panel, p, q, RED, 2, cv2.LINE_AA)

def row_for(M, P, f, title, width):
    import cv2
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-outline-fit', 'scripts')))
    from pflib import proj
    '(row image, parts shown), or (None, why there is no row).'
    F, E = M.build(P)
    R, T = M.pose(P)
    if hasattr(M, 'view_edges'):
        E = list(E) + list(M.view_edges(P, (np.asarray(f['c2w'], float)[:3, 3] - T) @ R, f['fx']))
    im = cv2.imread(f['file'])
    if im is None:
        return (None, f"cannot read {f['file']}")
    H, W = im.shape[:2]
    polys, zs = ([], {})
    for i, (fn, pts) in enumerate(F):
        Xw = np.asarray(pts, float) @ R.T + T
        uv, z = proj(f, Xw)
        if (z < 0.5).any() or len(uv) < 3:
            continue
        key = f'{fn}#{i}'
        zs[key] = z
        polys.append((key, M.part_of(fn), uv))
    if not polys:
        return (None, 'the model is not in view')
    allp = np.vstack([p[2] for p in polys])
    x0, y0 = np.maximum(allp.min(0) - 60, 0).astype(int)
    x1, y1 = np.minimum(allp.max(0) + 60, [W - 1, H - 1]).astype(int)
    if x1 <= x0 or y1 <= y0:
        return (None, 'the model is not in view')
    hh, ww = (y1 - y0, x1 - x0)
    zinv = np.zeros((hh, ww), np.float32)
    lay = im[y0:y1, x0:x1].copy()
    gu, gv = np.meshgrid(np.arange(ww) + x0, np.arange(hh) + y0)
    parts = set()
    for key, part, uv in polys:
        coef = np.linalg.lstsq(np.c_[uv, np.ones(len(uv))], 1.0 / zs[key], rcond=None)[0]
        mk = np.zeros((hh, ww), np.uint8)
        cv2.fillPoly(mk, [np.round(uv - [x0, y0]).astype(np.int32)], 1)
        k = mk.astype(bool)
        if not k.any():
            continue
        zi = (coef[0] * gu[k] + coef[1] * gv[k] + coef[2]).astype(np.float32)
        closer = zi > zinv[k]
        idx = np.flatnonzero(k.ravel())[closer]
        zinv.ravel()[idx] = zi[closer]
        lay.reshape(-1, 3)[idx] = colour(part)
        parts.add(part)
    ov = im.copy()
    ov[y0:y1, x0:x1] = cv2.addWeighted(im[y0:y1, x0:x1], 0.55, lay, 0.45, 0)
    a, b = (im[y0:y1, x0:x1], ov[y0:y1, x0:x1])
    s = width / 2.0 / max(a.shape[1], 1)
    a = cv2.resize(a, None, fx=s, fy=s)
    b = cv2.resize(b, None, fx=s, fy=s)
    draw_edges(b, [np.array([e[2], e[3]], float) @ R.T + T for e in E], f, zinv, np.array([x0, y0]), s)
    row = np.hstack([a, np.full((a.shape[0], 6, 3), 255, np.uint8), b])
    cv2.rectangle(row, (0, 0), (8 + 11 * len(title), 26), (0, 0, 0), -1)
    cv2.putText(row, title, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)
    return (row, parts)

def pick(metrics_path, n_worst, n_random, seed, names):
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-outline-fit', 'scripts')))
    from metrics_file import frames_of
    with open(metrics_path, 'r', encoding='utf-8') as fh:
        res = frames_of(json.load(fh))

    def score(r):
        return (99 if r['edge_med'] is None else r['edge_med']) / 4.0 + (0 if r['iou'] is None else (1 - r['iou']) * 10)
    ranked = sorted(res, key=lambda k: -score(res[k]))
    worst = ranked[:n_worst]
    rest = [k for k in ranked if k not in worst and k in names]
    random.Random(seed).shuffle(rest)
    return worst + rest[:n_random]

def cr_main(argv=None):
    import cv2
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '360-outline-fit', 'scripts')))
    from pflib import load_frames, load_model, load_params
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--model', required=True)
    ap.add_argument('--params', help="params.json from pf_fit.py (default: the model's initial values)")
    ap.add_argument('--frames', required=True)
    ap.add_argument('--frame', action='append', default=[], help='frame name (repeatable, or comma list)')
    ap.add_argument('--worst', help='metrics.json from pf_fit.py: pick the worst + random frames from it')
    ap.add_argument('--n-worst', type=int, default=5)
    ap.add_argument('--n-random', type=int, default=3)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--out', required=True)
    ap.add_argument('--each-dir', help='also write critic_<frame>.jpg per frame here')
    ap.add_argument('--width', type=int, default=1200)
    a = ap.parse_args(argv)
    M = load_model(a.model)
    P = load_params(M, a.params)
    FR = load_frames(a.frames)
    names = [n for f in a.frame for n in f.split(',') if n]
    if a.worst:
        names = pick(a.worst, a.n_worst, a.n_random, a.seed, list(FR)) + [n for n in names if n]
    missing = [n for n in names if n not in FR]
    if missing or not names:
        print(f"pf_critic: unknown or no frames: {missing or 'none given'}")
        return 2
    rows, parts, bad = ({}, set(), [])
    for n in dict.fromkeys(names):
        row, got = row_for(M, P, FR[n], n, a.width)
        if row is None:
            bad.append(f'{n} ({got})')
            continue
        parts |= got
        rows[n] = row
        if a.each_dir:
            os.makedirs(a.each_dir, exist_ok=True)
            cv2.imwrite(os.path.join(a.each_dir, f'critic_{n}.jpg'), row, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if bad:
        print('pf_critic: no row for ' + ', '.join(bad))
    if not rows:
        return 1
    W = max((r.shape[1] for r in rows.values()))
    legend = np.zeros((28, W, 3), np.uint8)
    x = 6
    for p in sorted(parts):
        cv2.rectangle(legend, (x, 7), (x + 14, 21), colour(p), -1)
        cv2.putText(legend, p, (x + 18, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 230), 1)
        x += 30 + 9 * len(p)
    cv2.putText(legend, 'red = model edges', (x + 8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1, cv2.LINE_AA)
    sheet = np.vstack([legend] + [np.pad(r, ((0, 8), (0, W - r.shape[1]), (0, 0))) for r in rows.values()])
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    cv2.imwrite(a.out, sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    print(f"pf_critic: {a.out} {sheet.shape[1]}x{sheet.shape[0]} ({len(rows)} frames: {', '.join(rows)})")
    return 1 if bad else 0

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not str(argv[0]).startswith("-"):
        return cs_main(argv)
    if "--photo" in argv:
        return _sbs_main(argv)
    if any(flag in argv for flag in ("--params", "--frames", "--worst", "--frame")):
        return cr_main(argv)
    return _sbs_main(argv)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        if exc.__class__.__name__ == "ModelError":
            raise SystemExit(str(exc))
        raise
