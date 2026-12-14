#!/usr/bin/env python3
"""terrain_ground.py - TERRAIN stage step 2: ground points from the scene's dense cloud.

    terrain_ground.py --cloud splat_full.ply [--align world_align.json] [--min-opacity 0.1]
                      [--footprints inventory.json] [--extent x0,y0,x1,y1]
                      [--pts-per-cell 8] [--cell-min 0.25] [--cell-max 2.0] [--bin 0.05]
                      [--min-pts 4] [--holdout 0.10] [--dev-spike 0.5] [--dev-regional 1.0]
                      [--regional-radius 15] [--footprint-pad 0.0] [--out terrain/ground.npz]

Method (see 360-terrain/HANDOFF.md for the research and the cited algorithms): per grid cell take the
DENSEST height (histogram mode + median, the same rule as 360-outline-fit/scripts/ground.py, which is
validated per building), then remove what is not ground in PMF/SMRF style: iterative median-deviation
passes (local spikes - cars, people, rocks, shrubs - then a wide regional pass for trees, roofs and any
other structure, then a low-side cut for stray deep noise). Removed cells become holes; terrain_dtm.py
interpolates them (under buildings and where trees were). --footprints masks whole boxes: opt-in, only
for TIGHT refit footprints - loose inventory boxes (buildings + yards) would mask real ground.
The grid cell size comes from the point density: G = clamp(sqrt(pts_per_cell / density), cell_min,
cell_max), and the choice is logged. --extent crops to a tile (per-tile runs); points are read through
a memmap, so RAM stays bounded.

--cloud: a 3DGS splat PLY (opacity is a logit; sigmoid(opacity) >= --min-opacity kept) or any cloud
pflib.load_points reads (.ply, .npz, .npy, .xyz, .csv). --align: JSON with a 4x4 "matrix"
(training frame -> mesh frame), e.g. the scene's world_align.json; leave it out for a world cloud.

Out: ground.npz {x0, y0, G, E (ny,nx float32, NaN = no ground), cnt (int32), footprint (bool),
holdout (bool), meta (json string)}. E at a ground cell is the densest height of that cell; terrain_dtm.py
rasterises the ground cells, fills the holes (footprints, holdout, no data) and removes spikes.
Holdout cells are excluded from the DTM fit so terrain_check.py can score the DTM against ground it
never saw. Exit 0 ok, 1 no ground cells. numpy + scipy only.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
MERGE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "360-scene-merge", "scripts")


def load_cloud(path, min_opacity, align_path):
    sys.path.insert(0, os.path.normpath(MERGE))
    from splat_check import read_cloud, load_align
    xyz, total = read_cloud(path, min_opacity)
    M = load_align(align_path)
    if M is not None:
        xyz = xyz @ M[:3, :3].T + M[:3, 3]
    return xyz, total


def load_footprints(path, pad):
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    items = doc.get("buildings", doc) if isinstance(doc, dict) else doc
    boxes = []
    for it in items:
        b = it.get("box") if isinstance(it, dict) else it
        if not b or len(b) != 4:
            continue
        x0, y0, x1, y1 = (float(v) for v in b)
        boxes.append((min(x0, x1) - pad, min(y0, y1) - pad, max(x0, x1) + pad, max(y0, y1) + pad))
    return boxes


def cell_heights(P, x0, y0, G, binw, min_pts, nx, ny):
    """Densest height per cell (ground.py's rule, whole-grid): histogram mode of z, median within one bin."""
    E = np.full((ny, nx), np.nan, np.float32)
    CNT = np.zeros((ny, nx), np.int32)
    ix = np.floor((P[:, 0] - x0) / G).astype(np.int64)
    iy = np.floor((P[:, 1] - y0) / G).astype(np.int64)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    ix, iy, P = ix[ok], iy[ok], P[ok]
    order = np.lexsort((iy, ix))
    ix, iy, z = ix[order], iy[order], P[order, 2]
    keys = ix * (ny + 2) + iy
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    ends = np.r_[starts[1:], len(keys)]
    for s, e in zip(starts, ends):
        if e - s < min_pts:
            continue
        zz = z[s:e]
        edges = np.arange(zz.min() - binw, zz.max() + 2 * binw, binw)
        h, ed = np.histogram(zz, edges)
        z0 = ed[h.argmax()] + binw / 2
        near = zz[np.abs(zz - z0) <= binw]
        E[iy[s], ix[s]] = float(np.median(near))
        CNT[iy[s], ix[s]] = e - s
    return E, CNT


def nearest_fill(E):
    """every NaN cell takes the nearest finite cell's height (a local reference, not a global one)."""
    fin = np.isfinite(E)
    if fin.all():
        return E.copy()
    if not fin.any():
        return np.zeros_like(E)
    _, (iy, ix) = ndimage.distance_transform_edt(~fin, return_indices=True)
    return E[iy, ix]


def deviation_pass(E, radius, dev, min_frac, dev_low=0.0):
    """cells whose height sits more than dev m above (or dev_low m below) the local median -> no ground
    (PMF-style). Only cells with at least min_frac of the window finite are judged (hole edges keep their ground)."""
    win = (2 * radius + 1) ** 2
    fin = np.isfinite(E)
    M = ndimage.median_filter(nearest_fill(E), size=2 * radius + 1)
    nfin = ndimage.uniform_filter(fin.astype(np.float32), size=2 * radius + 1) * win
    enough = nfin >= min_frac * win
    kill = fin & enough & ((E > M + dev) | (E < M - dev_low))
    out = E.copy()
    out[kill] = np.nan
    return out, int(kill.sum())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cloud", required=True)
    ap.add_argument("--align", default="", help="JSON with a 4x4 matrix (training frame -> mesh frame)")
    ap.add_argument("--min-opacity", type=float, default=0.1, help="3DGS splats: sigmoid(opacity) >= this")
    ap.add_argument("--footprints", default="",
                    help="inventory-style JSON: building boxes [x0,y0,x1,y1] to mask. Opt-in: only for TIGHT "
                         "refit footprints; loose inventory boxes (buildings + yards) would mask real ground. "
                         "Roof/tree cells become holes on their own via the deviation passes.")
    ap.add_argument("--footprint-pad", type=float, default=0.0, help="grow footprint boxes by this (m)")
    ap.add_argument("--extent", default="", help="crop tile x0,y0,x1,y1 (world m)")
    ap.add_argument("--pts-per-cell", type=float, default=8.0, help="target ground points per cell")
    ap.add_argument("--cell-min", type=float, default=0.25)
    ap.add_argument("--cell-max", type=float, default=2.0)
    ap.add_argument("--bin", type=float, default=0.05, help="z histogram bin for the densest height (m)")
    ap.add_argument("--min-pts", type=int, default=4, help="a cell needs at least this many points")
    ap.add_argument("--holdout", type=float, default=0.10, help="share of ground cells held out of the DTM fit")
    ap.add_argument("--dev-spike", type=float, default=0.5, help="local median-deviation cut (m)")
    ap.add_argument("--dev-regional", type=float, default=1.0, help="regional median-deviation cut (m)")
    ap.add_argument("--dev-low", type=float, default=3.0, help="stray points below the local median cut (m)")
    ap.add_argument("--range-k", type=float, default=8.0,
                    help="range-sanity guard: drop ground cells further than k*MAD from the median ground "
                         "height (capture-edge stray clusters); MAD floor 0.5 m")
    ap.add_argument("--regional-radius", type=int, default=15, help="regional pass window radius (cells)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    P, total = load_cloud(a.cloud, a.min_opacity, a.align)
    if a.extent:
        ex0, ey0, ex1, ey1 = (float(t) for t in a.extent.split(","))
        P = P[(P[:, 0] >= ex0) & (P[:, 0] <= ex1) & (P[:, 1] >= ey0) & (P[:, 1] <= ey1)]
    if len(P) < 1000:
        print(f"terrain_ground: only {len(P)} points after opacity/extent filters")
        return 1

    # robust extent (splat clouds carry stray sky/float points): 0.5..99.5 percentiles
    lo = np.percentile(P, 0.5, axis=0)
    hi = np.percentile(P, 99.5, axis=0)
    x0, y0 = float(lo[0]), float(lo[1])
    nx = int(np.ceil((hi[0] - x0) / a.cell_max)) + 1
    # cell size from density, then the grid
    area = max((hi[0] - lo[0]) * (hi[1] - lo[1]), 1.0)
    density = len(P) / area
    G = float(np.clip(np.sqrt(a.pts_per_cell / max(density, 1e-9)), a.cell_min, a.cell_max))
    nx = int(np.ceil((hi[0] - x0) / G)) + 1
    ny = int(np.ceil((hi[1] - y0) / G)) + 1
    print(f"terrain_ground: {len(P)} of {total} points, extent {nx}x{ny} cells of {G:.2f} m "
          f"(density {density:.1f} pts/m2, target {a.pts_per_cell:g}/cell)")

    E, CNT = cell_heights(P, x0, y0, G, a.bin, a.min_pts, nx, ny)
    ground = np.isfinite(E) & (CNT >= a.min_pts)
    if ground.sum() < 100:
        print(f"terrain_ground: only {int(ground.sum())} cells with ground; lower --min-pts or check --align")
        return 1

    footprint = np.zeros((ny, nx), bool)
    if a.footprints:
        xs = x0 + (np.arange(nx) + 0.5) * G
        ys = y0 + (np.arange(ny) + 0.5) * G
        XX, YY = np.meshgrid(xs, ys)
        for bx0, by0, bx1, by1 in load_footprints(a.footprints, a.footprint_pad):
            footprint |= (XX >= bx0) & (XX <= bx1) & (YY >= by0) & (YY <= by1)
        E[footprint] = np.nan
        print(f"terrain_ground: {int(footprint[ground].sum())} ground cells masked by footprints")

    passes = []
    # one local pass at radius 4 cells: distributed ground roughness does not deviate from the LOCAL
    # median (the whole neighbourhood is equally rough), only localised objects (cars, people, shrubs,
    # curbs) do - a narrow window would fragment real ground into holes
    for radius, dev, mf, dlow in ((4, a.dev_spike, 0.4, 0.0),
                                  (a.regional_radius, a.dev_regional, 0.25, 0.0),
                                  (4, 0.0, 0.4, a.dev_low)):
        E, killed = deviation_pass(E, radius, dev, mf, dlow)
        passes.append({"radius_cells": radius, "dev_m": dev, "dev_low_m": dlow, "min_frac": mf, "removed": killed})
        print(f"terrain_ground: pass r={radius} cells dev=+{dev:g}/-{dlow:g} m removed {killed} cells "
              f"({100 * killed / max(int(ground.sum()), 1):.0f}% of ground cells)")

    # range sanity: capture-edge stray clusters sit far below/above the ground bulk and are locally
    # coherent, so the deviation passes keep them; a robust median +/- k*MAD band drops them (the band
    # scales with the scene, so steep terrain keeps its real spread)
    kept0 = np.isfinite(E)
    if kept0.any() and a.range_k > 0:
        med = float(np.median(E[kept0]))
        mad = float(np.median(np.abs(E[kept0] - med)))
        tol = a.range_k * max(mad, 0.5)
        stray = kept0 & (np.abs(E - med) > tol)
        E[stray] = np.nan
        if stray.sum():
            print(f"terrain_ground: range guard dropped {int(stray.sum())} cells outside "
                  f"[{med - tol:.1f}, {med + tol:.1f}] m (median {med:.2f}, MAD {mad:.2f})")

    kept = np.isfinite(E)
    # deterministic holdout: stable hash of the cell index
    h = (np.arange(nx, dtype=np.uint64)[None, :] * np.uint64(2654435761)
         ^ np.arange(ny, dtype=np.uint64)[:, None] * np.uint64(40503))
    holdout = kept & ((h % np.uint64(100)) < np.uint64(int(round(a.holdout * 100))))

    meta = {"cell_m": G, "density_pts_m2": round(density, 2), "pts_per_cell_target": a.pts_per_cell,
            "bin": a.bin, "min_pts": a.min_pts, "min_opacity": a.min_opacity, "align": bool(a.align),
            "extent": [x0, y0, float(hi[0]), float(hi[1])], "passes": passes,
            "ground_cells": int(kept.sum()), "holdout_cells": int(holdout.sum()),
            "footprint_cells": int((footprint & ground).sum())}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x0=x0, y0=y0, G=G, E=E, CNT=CNT, footprint=footprint,
                        holdout=holdout, meta=np.array(json.dumps(meta)))
    print(f"terrain_ground: {meta['ground_cells']} ground cells, {meta['holdout_cells']} held out "
          f"({100 * meta['holdout_cells'] / max(meta['ground_cells'], 1):.0f}%) -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())