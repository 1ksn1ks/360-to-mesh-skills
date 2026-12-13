#!/usr/bin/env python3
"""scale_ref.py - metric scale from a recorded reference, for interiors (no GPS).

    scale_ref.py --ref wiki/r01/scale.json --points cloud.npz --out-points wiki/r01/cloud_metric.npz
                 [--frames raw/frames.json --out-frames wiki/r01/frames_metric.json] [--json]

scale.json:
    {"method": "door_height"|"tape"|"known_object", "nominal_m": 2.03, "measured_units": 1.41,
     "source": "tape on the door frame", "assumed": false}

factor = nominal_m / measured_units. Points and camera translations (c2w column 3) are multiplied
by that factor about the origin, which is the similarity scale COLMAP leaves free when there is no
GPS (see the interior skill for the citations). Rotations are unchanged.

method "gps" is refused: GPS scale is the exterior path. assumed true is refused unless
--allow-assumed (a stock door height is not a measurement). Output paths under raw/ are refused.
Exit 0 ok, 2 usage or a reference that must not be applied. numpy.
"""
import argparse
import json
import os
import sys

import numpy as np

METHODS = ("door_height", "tape", "known_object")


def under_raw(path):
    parts = os.path.normpath(path).split(os.sep)
    return "raw" in parts


def factor_of(ref, allow_assumed=False):
    """-> (factor, note). Raises ValueError when the reference must not be applied."""
    if not isinstance(ref, dict):
        raise ValueError("scale reference is not an object")
    method = str(ref.get("method") or "").strip().lower()
    if method == "gps":
        raise ValueError("method gps is the exterior scale path; interior scale comes from a recorded distance")
    if method not in METHODS:
        raise ValueError("method must be one of %s (got %r)" % (", ".join(METHODS), method))
    if ref.get("assumed") and not allow_assumed:
        raise ValueError("assumed reference is not a measurement; record nominal_m from a tape or a known object")
    try:
        nominal = float(ref["nominal_m"])
        measured = float(ref["measured_units"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("nominal_m and measured_units must be positive numbers")
    if nominal <= 0 or measured <= 0:
        raise ValueError("nominal_m and measured_units must be positive numbers")
    note = "assumed reference, needs review" if ref.get("assumed") else "recorded reference"
    return nominal / measured, note


def scale_points(points, factor):
    p = np.asarray(points, float)
    if p.ndim != 2 or p.shape[1] < 3:
        raise ValueError("points must have shape (N, 3)")
    out = p.copy()
    out[:, :3] *= factor
    return out


def scale_frames(data, factor):
    out = json.loads(json.dumps(data))
    for fr in out.get("frames") or []:
        c2w = fr.get("c2w")
        if not c2w:
            continue
        for row in c2w[:3]:
            if len(row) >= 4:
                row[3] = float(row[3]) * factor
    return out


def load_points(path):
    if path.endswith(".npy"):
        return np.load(path)
    if path.endswith(".npz"):
        z = np.load(path)
        key = "points" if "points" in z.files else z.files[0]
        return z[key]
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            t = line.split()
            if len(t) >= 3:
                try:
                    rows.append([float(t[0]), float(t[1]), float(t[2])])
                except ValueError:
                    continue
    return np.asarray(rows, float)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--points")
    ap.add_argument("--out-points")
    ap.add_argument("--frames")
    ap.add_argument("--out-frames")
    ap.add_argument("--allow-assumed", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    for p in (a.out_points, a.out_frames):
        if p and under_raw(p):
            print("scale_ref: refusing to write under raw/: %s" % p, file=sys.stderr)
            return 2
    if not os.path.isfile(a.ref):
        print("scale_ref: reference not found: %s" % a.ref, file=sys.stderr)
        return 2
    with open(a.ref, "r", encoding="utf-8") as fh:
        ref = json.load(fh)
    try:
        factor, note = factor_of(ref, a.allow_assumed)
    except ValueError as exc:
        print("scale_ref: %s" % exc, file=sys.stderr)
        return 2
    report = {"factor": factor, "method": ref.get("method"), "nominal_m": ref.get("nominal_m"),
              "measured_units": ref.get("measured_units"), "note": note, "needs_review": bool(ref.get("assumed"))}
    if a.points:
        if not a.out_points:
            print("scale_ref: --points needs --out-points", file=sys.stderr)
            return 2
        pts = scale_points(load_points(a.points), factor)
        os.makedirs(os.path.dirname(os.path.abspath(a.out_points)) or ".", exist_ok=True)
        np.savez(a.out_points, points=pts)
        report["points"] = int(len(pts))
    if a.frames:
        if not a.out_frames:
            print("scale_ref: --frames needs --out-frames", file=sys.stderr)
            return 2
        with open(a.frames, "r", encoding="utf-8") as fh:
            scaled = scale_frames(json.load(fh), factor)
        os.makedirs(os.path.dirname(os.path.abspath(a.out_frames)) or ".", exist_ok=True)
        with open(a.out_frames, "w", encoding="utf-8") as fh:
            json.dump(scaled, fh, indent=1)
            fh.write("\n")
        report["frames"] = len(scaled.get("frames") or [])
    if a.json:
        print(json.dumps(report))
    else:
        print("scale_ref: factor %.6f (%s)" % (factor, note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
