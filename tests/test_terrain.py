#!/usr/bin/env python3
"""Terrain stage on a synthetic cloud (no Blender, no scene data).

A tilted ground plane (2 % slope) with a 10 x 8 x 6 m box building and a round tree canopy on top.
Known-good: the ground filter drops the roof and canopy cells, the DTM fits held-out ground within
5 cm, and terrain_check runs and reports the base gap of the building's footprint under 5 cm.
Known-bad: a DTM shifted by 0.5 m must show a holdout RMS above 0.4 m.
Run: python tests/test_terrain.py   (exit 0 = all pass)
"""
import json
import os
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = os.path.join(ROOT, ".claude", "skills", "360-terrain", "scripts")
FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def run(script, *args):
    r = subprocess.run([sys.executable, os.path.join(T, script), *args], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-2000:])
    return r.returncode


def ground_z(x, y):
    return 0.02 * x + 0.01 * y


def make_cloud(path, rng):
    n = 120000
    x = rng.uniform(0, 60, n)
    y = rng.uniform(0, 60, n)
    z = ground_z(x, y) + rng.normal(0, 0.02, n)
    bld = (x > 20) & (x < 30) & (y > 20) & (y < 28)
    z[bld] = ground_z(25, 24) + 6.0 + rng.normal(0, 0.02, bld.sum())
    tree = (x - 45) ** 2 + (y - 45) ** 2 < 16
    z[tree] = ground_z(x[tree], y[tree]) + rng.uniform(3, 7, tree.sum())
    np.savez(path, xyz=np.c_[x, y, z])


def main():
    rng = np.random.default_rng(0)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        cloud = os.path.join(d, "cloud.npz")
        make_cloud(cloud, rng)
        fp = os.path.join(d, "footprints.json")
        with open(fp, "w") as fh:
            json.dump({"buildings": [{"id": "B01", "box": [20, 20, 30, 28]}]}, fh)
        g, dem, bases, rep = (os.path.join(d, n) for n in ("ground.npz", "dem.npz", "bases.json", "check.json"))
        check(run("terrain_ground.py", "--cloud", cloud, "--out", g) == 0, "terrain_ground runs")
        with np.load(g, allow_pickle=True) as gz:
            x0, y0, G, E = float(gz["x0"]), float(gz["y0"]), float(gz["G"]), gz["E"]
        ny, nx = E.shape
        cx = x0 + (np.arange(nx) + 0.5) * G
        cy = y0 + (np.arange(ny) + 0.5) * G
        X, Y = np.meshgrid(cx, cy)
        inner_bld = (X > 21) & (X < 29) & (Y > 21) & (Y < 27)
        inner_tree = (X - 45) ** 2 + (Y - 45) ** 2 < 6
        kept_roof = np.isfinite(E[inner_bld]) & (E[inner_bld] > ground_z(X[inner_bld], Y[inner_bld]) + 1)
        check(kept_roof.sum() == 0, f"roof cells removed from ground (kept {int(kept_roof.sum())})")
        kept_tree = np.isfinite(E[inner_tree]) & (E[inner_tree] > ground_z(X[inner_tree], Y[inner_tree]) + 1)
        check(kept_tree.sum() == 0, f"canopy cells removed from ground (kept {int(kept_tree.sum())})")
        check(run("terrain_dtm.py", "--ground", g, "--footprints", fp, "--out", dem, "--bases", bases) == 0,
              "terrain_dtm runs")
        check(run("terrain_check.py", "--dem", dem, "--ground", g, "--bases", bases, "--out", rep) == 0,
              "terrain_check runs")
        r = json.load(open(rep))
        rms = r["holdout"]["rms_m"]
        check(rms is not None and rms < 0.05, f"holdout RMS < 0.05 m on the known-good cloud (got {rms})")
        gaps = r.get("base_gaps") or r.get("bases") or []
        worst = max((abs(b.get("gap_m", 0)) for b in gaps), default=None) if isinstance(gaps, list) else None
        if worst is not None:
            check(worst < 0.05, f"building base gap < 0.05 m (got {worst})")
        # known-bad: shift the DTM by 0.5 m -> the holdout must catch it
        with np.load(dem, allow_pickle=True) as f:
            dz = {k: f[k] for k in f.files}
        dz["dem"] = dz["dem"] + 0.5
        bad = os.path.join(d, "dem_bad.npz")
        np.savez(bad, **dz)
        rep2 = os.path.join(d, "check_bad.json")
        run("terrain_check.py", "--dem", bad, "--ground", g, "--out", rep2)
        rms2 = json.load(open(rep2))["holdout"]["rms_m"]
        check(rms2 is not None and rms2 > 0.4, f"shifted DTM fails the holdout (RMS {rms2} > 0.4)")
    print("test_terrain:", "PASS" if not FAILS else f"FAIL ({len(FAILS)})")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
