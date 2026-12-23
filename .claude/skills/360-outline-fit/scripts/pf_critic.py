#!/usr/bin/env python3
"""pf_critic.py - critic sheet for the outline fit: photo crop | model overlay (faces filled per part, depth-sorted,
45 % alpha, with the model's edges in red where no face hides them), one row per frame. A frame whose photo cannot be
read, or that does not show the model, is named and the process exits 1. For judging COMPLETENESS, not the fit numbers
(those come from pf_fit.py).

    pf_critic.py --model model.py --params work/planefit/b01/params.json --frames raw/frames.json
                 --frame f0001 --frame f0002 ... --out wiki/b01/qa/fit_critic_1.jpg [--each-dir DIR] [--width 900]
    pf_critic.py ... --worst work/planefit/b01/metrics.json --n-worst 5 --n-random 3 --seed 1   (the SKILL's pick)

Part colours come from model.part_of(face name) (stable hash), with a legend. Look at every row and list what is
missing or wrong (an extension the model lacks, a porch it invented, a long photo edge without a red line) before refitting.
Requires numpy + opencv-python(-headless).
"""
import argparse
import colorsys
import json
import os
import random
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import ModelError, load_frames, load_model, load_params, proj  # noqa: E402
from metrics_file import frames_of  # noqa: E402

RED = (0, 0, 255)


def colour(part):
    h = (sum(map(ord, part)) * 0.137) % 1.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.65, 0.95)
    return int(b * 255), int(g * 255), int(r * 255)


def draw_edges(panel, edges, f, zinv, origin, s):
    """World edges in red on the panel (scale s). A point is hidden when every face within one pixel is nearer (1/z)."""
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
    """(row image, parts shown), or (None, why there is no row)."""
    F, E = M.build(P)
    R, T = M.pose(P)
    if hasattr(M, "view_edges"):                 # the outline of a round part depends on the camera
        E = list(E) + list(M.view_edges(P, (np.asarray(f["c2w"], float)[:3, 3] - T) @ R, f["fx"]))
    im = cv2.imread(f["file"])
    if im is None:
        return None, f"cannot read {f['file']}"
    H, W = im.shape[:2]
    polys, zs = [], {}
    for i, (fn, pts) in enumerate(F):
        Xw = np.asarray(pts, float) @ R.T + T
        uv, z = proj(f, Xw)
        if (z < 0.5).any() or len(uv) < 3:
            continue
        key = f"{fn}#{i}"
        zs[key] = z
        polys.append((key, M.part_of(fn), uv))
    if not polys:
        return None, "the model is not in view"
    allp = np.vstack([p[2] for p in polys])
    x0, y0 = np.maximum(allp.min(0) - 60, 0).astype(int)
    x1, y1 = np.minimum(allp.max(0) + 60, [W - 1, H - 1]).astype(int)
    if x1 <= x0 or y1 <= y0:
        return None, "the model is not in view"
    hh, ww = y1 - y0, x1 - x0
    zinv = np.zeros((hh, ww), np.float32)
    lay = im[y0:y1, x0:x1].copy()
    gu, gv = np.meshgrid(np.arange(ww) + x0, np.arange(hh) + y0)
    parts = set()
    for key, part, uv in polys:                  # z-buffer on inverse depth (affine in u, v for a planar face)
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
    a, b = im[y0:y1, x0:x1], ov[y0:y1, x0:x1]
    s = width / 2.0 / max(a.shape[1], 1)
    a = cv2.resize(a, None, fx=s, fy=s)
    b = cv2.resize(b, None, fx=s, fy=s)
    draw_edges(b, [np.array([e[2], e[3]], float) @ R.T + T for e in E], f, zinv, np.array([x0, y0]), s)
    row = np.hstack([a, np.full((a.shape[0], 6, 3), 255, np.uint8), b])
    cv2.rectangle(row, (0, 0), (8 + 11 * len(title), 26), (0, 0, 0), -1)
    cv2.putText(row, title, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)
    return row, parts


def pick(metrics_path, n_worst, n_random, seed, names):
    with open(metrics_path, "r", encoding="utf-8") as fh:
        res = frames_of(json.load(fh))
    def score(r):                                            # no masks (pf_fit --sil-dir): no IoU, the edges rank alone
        return (99 if r["edge_med"] is None else r["edge_med"]) / 4.0 + (0 if r["iou"] is None else (1 - r["iou"]) * 10)
    ranked = sorted(res, key=lambda k: -score(res[k]))
    worst = ranked[:n_worst]
    rest = [k for k in ranked if k not in worst and k in names]
    random.Random(seed).shuffle(rest)
    return worst + rest[:n_random]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--params", help="params.json from pf_fit.py (default: the model's initial values)")
    ap.add_argument("--frames", required=True)
    ap.add_argument("--frame", action="append", default=[], help="frame name (repeatable, or comma list)")
    ap.add_argument("--worst", help="metrics.json from pf_fit.py: pick the worst + random frames from it")
    ap.add_argument("--n-worst", type=int, default=5)
    ap.add_argument("--n-random", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--each-dir", help="also write critic_<frame>.jpg per frame here")
    ap.add_argument("--width", type=int, default=1200)
    a = ap.parse_args(argv)
    M = load_model(a.model)
    P = load_params(M, a.params)
    FR = load_frames(a.frames)
    names = [n for f in a.frame for n in f.split(",") if n]
    if a.worst:
        names = pick(a.worst, a.n_worst, a.n_random, a.seed, list(FR)) + [n for n in names if n]
    missing = [n for n in names if n not in FR]
    if missing or not names:
        print(f"pf_critic: unknown or no frames: {missing or 'none given'}"); return 2
    rows, parts, bad = {}, set(), []
    for n in dict.fromkeys(names):
        row, got = row_for(M, P, FR[n], n, a.width)
        if row is None:
            bad.append(f"{n} ({got})")
            continue
        parts |= got
        rows[n] = row
        if a.each_dir:
            os.makedirs(a.each_dir, exist_ok=True)
            cv2.imwrite(os.path.join(a.each_dir, f"critic_{n}.jpg"), row, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if bad:
        print("pf_critic: no row for " + ", ".join(bad))
    if not rows:
        return 1
    W = max(r.shape[1] for r in rows.values())
    legend = np.zeros((28, W, 3), np.uint8)
    x = 6
    for p in sorted(parts):
        cv2.rectangle(legend, (x, 7), (x + 14, 21), colour(p), -1)
        cv2.putText(legend, p, (x + 18, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 230), 1)
        x += 30 + 9 * len(p)
    cv2.putText(legend, "red = model edges", (x + 8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1, cv2.LINE_AA)
    sheet = np.vstack([legend] + [np.pad(r, ((0, 8), (0, W - r.shape[1]), (0, 0))) for r in rows.values()])
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    cv2.imwrite(a.out, sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    print(f"pf_critic: {a.out} {sheet.shape[1]}x{sheet.shape[0]} ({len(rows)} frames: {', '.join(rows)})")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ModelError as exc:   # a malformed model: the message and exit status 1 of a script error
        sys.exit(str(exc))
