#!/usr/bin/env python3
"""terrain_dtm.py - TERRAIN stage step 3: the height grid (DTM) from the ground cells.

    terrain_dtm.py --ground terrain/ground.npz [--footprints inventory.json] [--max-fill 10]
                   [--smooth 1.5] [--spike-dev 0.5] [--refine 2] [--dev-cons 0.6] [--ring 1.5]
                   [--ring-in 0.25] [--out terrain/dem.npz] [--bases terrain/bases.json]

Input is terrain_ground.py's ground.npz. The holdout cells are EXCLUDED from the fit (they become
holes, so terrain_check.py can score the DTM against ground it never saw). Holes - under buildings,
where trees were, no-data gaps - start at the nearest valid cell within --max-fill metres and are
relaxed to a smooth membrane (Laplacian, valid cells fixed); holes farther out stay empty and trim
the mesh (no invented terrain outside the data). Then a 3x3-median spike guard (--spike-dev) and a
normalised Gaussian (--smooth cells). Refinement (--refine, --dev-cons): a valid cell that
contradicts the finished membrane by more than dev_cons is vegetation or a stray, not ground - it is
dropped and the DTM rebuilt; the loop runs --refine times.

--footprints (optional): inventory-style boxes; for each, the median DTM height of the ring around
it (outside the box, inside box + --ring) is the building's base height -> --bases JSON, which
terrain_mesh.py can clamp under a footprint and terrain_check.py scores the base gap against.

Out: dem.npz {x0, y0, G, dem (float32, NaN outside the data), valid, covered, filled, holdout,
meta}. Exit 0 ok, 1 too few valid cells. numpy + scipy only.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage


def load_footprints(path, order="xyxy"):
    """boxes as [x0,y0,x1,y1] (order xyxy) or [x0,x1,y0,y1] (order xxyy, e.g. some inventories)."""
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    items = doc.get("buildings", doc) if isinstance(doc, dict) else doc
    out = []
    for it in items:
        b = it.get("box") if isinstance(it, dict) else it
        bid = it.get("id", "") if isinstance(it, dict) else ""
        if not b or len(b) != 4:
            continue
        v = (float(x) for x in b)
        if order == "xxyy":
            x0, x1, y0, y1 = v
        else:
            x0, y0, x1, y1 = v
        out.append((bid, min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    return out


def laplacian_fill(dem, fillable, iters=400, tol=1e-4):
    """relax the hole cells (started at the nearest valid value) to a smooth membrane: each
    iteration every hole cell takes the mean of its 8 neighbours, valid cells stay fixed.
    Jacobi, vectorised; converges when the largest hole-cell change is below tol."""
    out = dem.copy()
    for _ in range(iters):
        s = np.zeros_like(out)
        c = np.zeros_like(out)
        for dy, dx in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
            sh = np.roll(np.roll(out, dy, 0), dx, 1)
            fin = np.isfinite(sh)
            s += np.where(fin, sh, 0.0)
            c += fin
        mean = np.where(c > 0, s / np.maximum(c, 1), out)
        new = np.where(fillable, mean, out)
        change = float(np.max(np.abs(new[fillable] - out[fillable]))) if fillable.any() else 0.0
        out = new
        if change < tol:
            break
    return out


def slope_limit(dem, covered, max_slope_deg, G, iters=6):
    """pull any cell whose step to a 4-neighbour exceeds the slope limit halfway toward the
    slope-limited neighbour position; repeat until clean. Returns (dem, cells fixed)."""
    lim = np.tan(np.radians(max_slope_deg)) * G
    fixed = 0
    for _ in range(iters):
        corr = np.zeros_like(dem)
        cnt = np.zeros_like(dem)
        any_fix = False
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sh = np.roll(np.roll(dem, dy, 0), dx, 1)
            bad = covered & np.isfinite(sh) & np.isfinite(dem) & (np.abs(sh - dem) > lim)
            if bad.any():
                corr[bad] += np.sign(sh[bad] - dem[bad]) * lim
                cnt[bad] += 1
                any_fix = True
        if not any_fix:
            break
        dem = np.where(cnt > 0, dem + 0.5 * corr / np.maximum(cnt, 1), dem)
        fixed += int((cnt > 0).sum())
    return dem, fixed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ground", required=True)
    ap.add_argument("--footprints", default="")
    ap.add_argument("--box-order", default="xyxy", choices=["xyxy", "xxyy"],
                    help="footprint box format: [x0,y0,x1,y1] or [x0,x1,y0,y1]")
    ap.add_argument("--max-fill", type=float, default=10.0, help="max hole-fill distance (m)")
    ap.add_argument("--fill-iters", type=int, default=400, help="Laplacian hole-fill iterations")
    ap.add_argument("--smooth", type=float, default=1.5, help="Gaussian sigma in cells (0 = off)")
    ap.add_argument("--max-slope", type=float, default=45.0,
                    help="slope limit in degrees: steps steeper than this are pulled back (0 = off)")
    ap.add_argument("--spike-dev", type=float, default=0.5, help="3x3-median spike guard (m)")
    ap.add_argument("--refine", type=int, default=1,
                    help="refinement passes: drop valid cells contradicting the membrane, rebuild")
    ap.add_argument("--dev-cons", type=float, default=0.9,
                    help="refinement: |cell - membrane| above this = vegetation/stray (m); raise on steep sites")
    ap.add_argument("--ring", type=float, default=1.5, help="base ring: grow footprint boxes by this (m)")
    ap.add_argument("--ring-in", type=float, default=0.25, help="base ring: shrink footprint boxes by this (m)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--bases", default="")
    a = ap.parse_args(argv)

    g = np.load(a.ground, allow_pickle=True)
    x0, y0, G = float(g["x0"]), float(g["y0"]), float(g["G"])
    E = g["E"].astype(np.float64)
    hold = g["holdout"].astype(bool)
    valid = np.isfinite(E) & ~hold
    if valid.sum() < 100:
        print(f"terrain_dtm: only {int(valid.sum())} valid cells (ground minus holdout)")
        return 1

    def build(valid):
        """DTM from the valid cells: nearest-valid init + Laplacian membrane over the holes,
        spike guard, normalised Gaussian, slope limit. Returns (dem, covered, fillable, spikes, slope_fixed)."""
        dist, (iy, ix) = ndimage.distance_transform_edt(~valid, return_indices=True)
        filled = E[iy, ix]
        fillable = (~valid) & np.isfinite(filled) & (dist <= a.max_fill)
        dem = np.where(valid, E, np.where(fillable, filled, np.nan))
        dem = laplacian_fill(dem, fillable, iters=a.fill_iters)
        covered = valid | fillable
        ref = ndimage.median_filter(np.where(np.isfinite(dem), dem, np.nanmedian(dem[covered])), size=3)
        spikes = covered & np.isfinite(dem) & (np.abs(dem - ref) > a.spike_dev)
        dem = np.where(spikes, ref, dem)
        if a.smooth > 0:
            cm = covered.astype(np.float64)
            num = ndimage.gaussian_filter(np.where(covered, dem, 0.0), a.smooth)
            den = ndimage.gaussian_filter(cm, a.smooth)
            dem = np.where(covered & (den > 1e-6), num / np.maximum(den, 1e-9), np.nan)
        slope_fixed = 0
        if a.max_slope > 0:
            dem, slope_fixed = slope_limit(dem, covered, a.max_slope, G)
        return dem, covered, fillable, int(spikes.sum()), slope_fixed

    dem, covered, fillable, n_spikes, slope_fixed = build(valid)

    # refinement: a valid cell that contradicts the smooth ground membrane by more than dev_cons is
    # vegetation or a stray, not ground - drop it and rebuild (holdout cells are never touched)
    refined = []
    for _ in range(a.refine):
        suspect = valid & np.isfinite(dem) & (np.abs(E - dem) > a.dev_cons)
        if not suspect.any():
            break
        refined.append(int(suspect.sum()))
        valid = valid & ~suspect
        dem, covered, fillable, n_spikes, slope_fixed = build(valid)

    filled_frac = float(fillable.sum() / max(covered.sum(), 1))

    # slope stats: only where every neighbour is covered (the grid edge would fake cliffs)
    gy, gx = np.gradient(np.where(covered, dem, 0.0))
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    interior = ndimage.binary_erosion(covered, np.ones((3, 3), bool)) & np.isfinite(dem)
    sl = slope[interior]
    meta = {"cell_m": G, "valid_cells": int(valid.sum()), "filled_cells": int(fillable.sum()),
            "filled_frac": round(filled_frac, 3), "max_fill_m": a.max_fill, "smooth_cells": a.smooth,
            "spike_cells": n_spikes, "spike_dev_m": a.spike_dev, "max_slope_deg": a.max_slope,
            "slope_cells_fixed": slope_fixed, "refined_removed": refined, "dev_cons_m": a.dev_cons,
            "slope_deg_p50": round(float(np.percentile(sl, 50)), 2),
            "slope_deg_p95": round(float(np.percentile(sl, 95)), 2),
            "slope_deg_max": round(float(sl.max()), 2),
            "dem_range": [round(float(np.nanmin(dem)), 2), round(float(np.nanmax(dem)), 2)]}

    bases = []
    if a.footprints:
        xs = x0 + (np.arange(dem.shape[1]) + 0.5) * G
        ys = y0 + (np.arange(dem.shape[0]) + 0.5) * G
        XX, YY = np.meshgrid(xs, ys)
        for bid, bx0, by0, bx1, by1 in load_footprints(a.footprints, a.box_order):
            outer = (XX >= bx0 - a.ring) & (XX <= bx1 + a.ring) & (YY >= by0 - a.ring) & (YY <= by1 + a.ring)
            inner = (XX >= bx0 + a.ring_in) & (XX <= bx1 - a.ring_in) & (YY >= by0 + a.ring_in) & (YY <= by1 - a.ring_in)
            ring = outer & ~inner & covered & np.isfinite(dem)
            if ring.sum() >= 5:
                bases.append({"id": bid, "box": [bx0, by0, bx1, by1],
                              "base_z": round(float(np.median(dem[ring])), 3), "n_ring": int(ring.sum())})
        if a.bases:
            os.makedirs(os.path.dirname(os.path.abspath(a.bases)), exist_ok=True)
            with open(a.bases, "w", encoding="utf-8") as fh:
                json.dump({"ring_m": a.ring, "ring_in_m": a.ring_in, "bases": bases}, fh, indent=1)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x0=x0, y0=y0, G=G, dem=dem.astype(np.float32), valid=valid,
                        covered=covered, filled=fillable, holdout=hold, meta=np.array(json.dumps(meta)))
    print(f"terrain_dtm: {meta['valid_cells']} valid + {meta['filled_cells']} filled cells "
          f"({100 * filled_frac:.0f}% filled), {meta['spike_cells']} spikes guarded, "
          f"{meta['slope_cells_fixed']} cells slope-limited, "
          f"slope p50 {meta['slope_deg_p50']} deg p95 {meta['slope_deg_p95']} max {meta['slope_deg_max']} deg, "
          f"dem {meta['dem_range'][0]}..{meta['dem_range'][1]} m -> {a.out}")
    if bases:
        print(f"terrain_dtm: {len(bases)} footprint base heights -> {a.bases}")
    return 0


if __name__ == "__main__":
    sys.exit(main())