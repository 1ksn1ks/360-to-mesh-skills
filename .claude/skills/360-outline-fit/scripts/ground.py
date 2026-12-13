#!/usr/bin/env python3
"""ground.py - per-building LOCAL ground plane from the point cloud: the densest height per grid cell, not the lowest.

    ground.py --points cloud.ply --center X,Y [--radius 20] [--cell 2.0] [--bin 0.05] [--exclude x0,y0,x1,y1 ...]
              [--out wiki/b01/scripts/planefit/ground.json] [--json]

Method: cells of --cell metres within --radius of the centre. Per cell (>= --min-pts points) take the histogram mode of z
(--bin metres; stray noise below the ground and walls/roofs above it lose to the dense ground sheet), refined by the
median of the points within one bin of the mode. Then a robust plane z = a + bx (x - cx) + by (y - cy) through the
cell heights (3 rounds, keep |r| < 3 MAD + 3 cm), so a flat roof or a parked car in one cell does not tilt it.
--exclude drops a world box (repeatable): pass the building's footprint box so its roof cells never vote.
Out: {"center":[cx,cy], "a", "bx", "by", "mad", "cells_used", "cells":[[x, y, z, n, used], ...]}. Read it with
pflib.ground_z(G, x, y); use it for wall bases and for the silhouette height cut-off (pf_fit.py --ground).
Exit 0 ok, 1 too few cells. numpy only.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import load_points  # noqa: E402


def cell_heights(P, cx, cy, radius, cell, binw, min_pts, excludes):
    k = (np.abs(P[:, 0] - cx) <= radius) & (np.abs(P[:, 1] - cy) <= radius)
    for x0, y0, x1, y1 in excludes:
        k &= ~((P[:, 0] >= x0) & (P[:, 0] <= x1) & (P[:, 1] >= y0) & (P[:, 1] <= y1))
    Q = P[k]
    ix = np.floor((Q[:, 0] - cx) / cell).astype(int)
    iy = np.floor((Q[:, 1] - cy) / cell).astype(int)
    cells = []
    order = np.lexsort((iy, ix))
    ix, iy, Q = ix[order], iy[order], Q[order]
    keys = ix * 100003 + iy
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    ends = np.r_[starts[1:], len(keys)]
    for s, e in zip(starts, ends):
        if e - s < min_pts:
            continue
        z = Q[s:e, 2]
        x_c, y_c = cx + (ix[s] + 0.5) * cell, cy + (iy[s] + 0.5) * cell
        if np.hypot(x_c - cx, y_c - cy) > radius:
            continue
        edges = np.arange(z.min() - binw, z.max() + 2 * binw, binw)
        h, ed = np.histogram(z, edges)
        z0 = ed[h.argmax()] + binw / 2
        near = z[np.abs(z - z0) <= binw]
        cells.append([x_c, y_c, float(np.median(near)), int(e - s)])
    return np.array(cells, float).reshape(-1, 4)


def robust_plane(C, cx, cy):
    keep = np.ones(len(C), bool)
    A = np.c_[np.ones(len(C)), C[:, 0] - cx, C[:, 1] - cy]
    mad = 0.0
    for _ in range(3):
        coef = np.linalg.lstsq(A[keep], C[keep, 2], rcond=None)[0]
        r = C[:, 2] - A @ coef
        mad = float(np.median(np.abs(r[keep]))) + 0.03
        keep = np.abs(r) < 3 * mad
    coef = np.linalg.lstsq(A[keep], C[keep, 2], rcond=None)[0]
    return coef, keep, mad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", required=True)
    ap.add_argument("--center", required=True, help="x,y (world)")
    ap.add_argument("--radius", type=float, default=20.0)
    ap.add_argument("--cell", type=float, default=2.0)
    ap.add_argument("--bin", type=float, default=0.05)
    ap.add_argument("--min-pts", type=int, default=20)
    ap.add_argument("--exclude", action="append", default=[], help="x0,y0,x1,y1 world box to ignore (repeatable)")
    ap.add_argument("--out")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    a = ap.parse_args(argv)
    cx, cy = [float(t) for t in a.center.split(",")]
    ex = [[float(t) for t in e.split(",")] for e in a.exclude]
    C = cell_heights(load_points(a.points), cx, cy, a.radius, a.cell, a.bin, a.min_pts, ex)
    if len(C) < 3:
        print(f"ground: only {len(C)} cells with >= {a.min_pts} points; widen --radius or lower --min-pts")
        return 1
    coef, keep, mad = robust_plane(C, cx, cy)
    out = {"center": [cx, cy], "a": round(float(coef[0]), 4), "bx": round(float(coef[1]), 5), "by": round(float(coef[2]), 5),
           "mad": round(mad, 3), "cells_used": int(keep.sum()), "cell": a.cell, "bin": a.bin,
           "cells": [[round(x, 2), round(y, 2), round(z, 3), int(n), bool(k)] for (x, y, z, n), k in zip(C, keep)],
           "note": "z = a + bx*(x-cx) + by*(y-cy); per-cell densest height (histogram mode + median), robust plane"}
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    if a.json:
        print(json.dumps(out))
    else:
        slope = np.degrees(np.arctan(np.hypot(coef[1], coef[2])))
        print(f"ground: z = {coef[0]:+.3f} at ({cx:g}, {cy:g}), slope {slope:.2f} deg, cells {int(keep.sum())}/{len(C)} "
              f"used, MAD {mad:.3f} m" + (f" -> {a.out}" if a.out else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
