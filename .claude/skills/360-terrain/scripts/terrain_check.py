#!/usr/bin/env python3
"""terrain_check.py - TERRAIN stage step 6: the numeric checks for the terrain, all generic.

    terrain_check.py --dem terrain/dem.npz --ground terrain/ground.npz [--bases terrain/bases.json]
                     [--spike-dev 0.5] [--gap-limit 0.05] [--out terrain/check.json]

1. Holdout: the DTM against the ground points it never saw (terrain_ground.py --holdout cells):
   RMS / percentiles / max error. This is the terrain-vs-data score.
2. Base gap per building: |median DTM inside the footprint box - base_z| where base_z is the
   ring median just outside the box (terrain_dtm.py --bases). The membrane under a building
   interpolates from the surroundings; if it drifts from the ring, the wall would float or bury.
   Target: under --gap-limit metres (5 cm). Listed per building, worst first.
3. Spikes: covered cells whose height contradicts the 3x3 median by more than --spike-dev
   (expect ~0 after the DTM's spike guard and smoothing).
4. Slope: percentiles over the covered interior (grid edge excluded, it fakes cliffs).
5. Coverage: covered / filled cells, filled fraction, height range.

Out: report.json + report.md next to it. Exit 0 = ran; exit 1 = no data. numpy + scipy only.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dem", required=True)
    ap.add_argument("--ground", required=True)
    ap.add_argument("--bases", default="")
    ap.add_argument("--spike-dev", type=float, default=0.5, help="spike threshold vs 3x3 median (m)")
    ap.add_argument("--gap-limit", type=float, default=0.05, help="base-gap target (m)")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)

    d = np.load(a.dem, allow_pickle=True)
    x0, y0, G = float(d["x0"]), float(d["y0"]), float(d["G"])
    dem = d["dem"].astype(np.float64)
    covered = d["covered"].astype(bool) & np.isfinite(dem)
    if covered.sum() < 100:
        print(f"terrain_check: {int(covered.sum())} covered cells - nothing to check")
        return 1

    # 1. holdout: DTM vs the ground points it never saw
    g = np.load(a.ground, allow_pickle=True)
    E = g["E"].astype(np.float64)
    hold = g["holdout"].astype(bool)
    score = hold & np.isfinite(E) & covered & np.isfinite(dem)
    err = dem[score] - E[score]
    ae = np.abs(err)
    holdout = {"n": int(score.sum()),
               "rms_m": round(float(np.sqrt(np.mean(err ** 2))), 3) if score.sum() else None,
               "median_m": round(float(np.median(ae)), 3) if score.sum() else None,
               "p95_m": round(float(np.percentile(ae, 95)), 3) if score.sum() else None,
               "max_m": round(float(ae.max()), 3) if score.sum() else None}

    # 2. base gap per building: membrane inside the box vs the ring median outside it
    gaps = []
    if a.bases and os.path.exists(a.bases):
        xs = x0 + (np.arange(dem.shape[1]) + 0.5) * G
        ys = y0 + (np.arange(dem.shape[0]) + 0.5) * G
        XX, YY = np.meshgrid(xs, ys)
        for b in json.load(open(a.bases, encoding="utf-8"))["bases"]:
            bx0, by0, bx1, by1 = b["box"]
            inside = covered & (XX >= bx0) & (XX <= bx1) & (YY >= by0) & (YY <= by1)
            if inside.sum() < 3:
                gaps.append({"id": b["id"], "box": b["box"], "base_z": b["base_z"],
                             "inside_median": None, "gap_m": None, "n": int(inside.sum())})
                continue
            med = float(np.median(dem[inside]))
            gaps.append({"id": b["id"], "box": b["box"], "base_z": b["base_z"],
                         "inside_median": round(med, 3), "gap_m": round(abs(med - b["base_z"]), 3),
                         "n": int(inside.sum())})
        gaps.sort(key=lambda r: -(r["gap_m"] if r["gap_m"] is not None else -1))

    # 3. spikes vs the 3x3 median (residual after the DTM's own guard/smoothing)
    ref = ndimage.median_filter(np.where(covered, dem, np.nanmedian(dem[covered])), size=3)
    spikes = covered & np.isfinite(ref) & (np.abs(dem - ref) > a.spike_dev)

    # 4. slope over the covered interior only (the grid edge would fake cliffs)
    gy, gx = np.gradient(np.where(covered, dem, 0.0))
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    interior = ndimage.binary_erosion(covered, np.ones((3, 3), bool)) & np.isfinite(dem)
    sl = slope[interior]

    rep = {"cell_m": G,
           "covered_cells": int(covered.sum()),
           "filled_cells": int(d["filled"].astype(bool).sum()),
           "filled_frac": round(float(d["filled"].astype(bool).sum() / max(covered.sum(), 1)), 3),
           "dem_range_m": [round(float(np.nanmin(dem[covered])), 2), round(float(np.nanmax(dem[covered])), 2)],
           "holdout": holdout,
           "spikes_over_dev_m": a.spike_dev, "spike_cells": int(spikes.sum()),
           "slope_deg": {"p50": round(float(np.percentile(sl, 50)), 2),
                         "p95": round(float(np.percentile(sl, 95)), 2),
                         "max": round(float(sl.max()), 2)},
           "gap_limit_m": a.gap_limit,
           "base_gaps": gaps,
           "base_gaps_over": [r["id"] for r in gaps
                              if r["gap_m"] is not None and r["gap_m"] > a.gap_limit]}
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.dem)), "check.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=1)
    md = out[:-5] + ".md" if out.endswith(".json") else out + ".md"
    lines = [f"# terrain_check {os.path.basename(a.dem)}",
             f"- covered {rep['covered_cells']} cells ({rep['filled_frac']:.0%} filled), "
             f"dem {rep['dem_range_m'][0]}..{rep['dem_range_m'][1]} m, cell {G} m",
             f"- holdout ({holdout['n']} pts): RMS {holdout['rms_m']} m, median {holdout['median_m']}, "
             f"p95 {holdout['p95_m']}, max {holdout['max_m']}",
             f"- spikes > {a.spike_dev} m: {rep['spike_cells']} cells",
             f"- slope: p50 {rep['slope_deg']['p50']} deg, p95 {rep['slope_deg']['p95']}, "
             f"max {rep['slope_deg']['max']}",
             f"- base gaps > {a.gap_limit} m: {len(rep['base_gaps_over'])} of {len(gaps)}"
             + (f" ({', '.join(rep['base_gaps_over'])})" if rep["base_gaps_over"] else ""),
             "", "| id | base_z | inside median | gap m |", "|---|---|---|---|"]
    for r in gaps[:20]:
        lines.append(f"| {r['id']} | {r['base_z']} | {r['inside_median']} | {r['gap_m']} |")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"terrain_check: holdout RMS {holdout['rms_m']} m max {holdout['max_m']} ({holdout['n']} pts); "
          f"spikes {rep['spike_cells']}; slope p95 {rep['slope_deg']['p95']} deg; "
          f"base gaps over {a.gap_limit} m: {len(rep['base_gaps_over'])}/{len(gaps)} -> {out} + {md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())