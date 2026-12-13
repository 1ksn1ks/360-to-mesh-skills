#!/usr/bin/env python3
"""scale_ref.py - metric scale from a recorded reference, for interiors (no GPS).

    scale_ref.py --ref wiki/r01/scale.json --points cloud.npz --out-points wiki/r01/cloud_metric.npz
                 [--frames raw/frames.json --out-frames wiki/r01/frames_metric.json] [--json]

scale.json, one reference:
    {"method": "door_height"|"tape"|"known_object", "nominal_m": 2.03, "measured_units": 1.41,
     "source": "tape on the door frame", "assumed": false}
or several (recommended: two or more independent distances, ideally in different directions):
    {"refs": [{...one reference...}, {...}], "max_spread": 0.03}
A reference may give the two cloud points instead of measured_units:
    "a_units": [x, y, z], "b_units": [x, y, z]      (measured_units = |a - b|)

factor = nominal_m / measured_units; with several references, the median. When the references
disagree by more than max_spread (default 3 %) the factor is still reported but the exit is 1
(needs review: a point was picked on the wrong edge, or the reconstruction bends). One reference has
no cross-check and is reported as such.
--expect-factor F (a mixed building whose cloud is already GPS-scaled: F = 1) exits 1 when the
measured factor differs from F by more than --tol (default 3 %). Points and camera translations (c2w column 3) are multiplied
by that factor about the origin, which is the similarity scale COLMAP leaves free when there is no
GPS (see the interior skill for the citations). Rotations are unchanged.

method "gps" is refused: GPS scale is the exterior path. assumed true is refused unless
--allow-assumed (a stock door height is not a measurement). Output paths under raw/ are refused.
Exit 0 ok, 1 needs review (spread or expect-factor), 2 usage or a reference that must not be applied. numpy.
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
        if ref.get("measured_units") is None and ref.get("a_units") is not None and ref.get("b_units") is not None:
            pa, pb = np.asarray(ref["a_units"], float).reshape(3), np.asarray(ref["b_units"], float).reshape(3)
            measured = float(np.linalg.norm(pa - pb))
        else:
            measured = float(ref["measured_units"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("nominal_m and measured_units (or a_units + b_units) must be positive numbers")
    if nominal <= 0 or measured <= 0:
        raise ValueError("nominal_m and measured_units must be positive numbers")
    note = "assumed reference, needs review" if ref.get("assumed") else "recorded reference"
    return nominal / measured, note


def combine(doc, allow_assumed=False):
    """-> report dict with factor, factors, spread, needs_review, note. Raises ValueError like factor_of."""
    if isinstance(doc, dict) and isinstance(doc.get("refs"), list):
        refs = doc["refs"]
        if not refs:
            raise ValueError("refs is empty")
        max_spread = float(doc.get("max_spread", 0.03))
    else:
        refs, max_spread = [doc], float((doc or {}).get("max_spread", 0.03)) if isinstance(doc, dict) else 0.03
    got = [factor_of(r, allow_assumed) for r in refs]
    factors = [f for f, _ in got]
    factor = float(np.median(factors))
    spread = (max(factors) - min(factors)) / factor if len(factors) > 1 else None
    assumed = any(isinstance(r, dict) and r.get("assumed") for r in refs)
    notes = []
    review = assumed
    if assumed:
        notes.append("assumed reference, needs review")
    if spread is None:
        notes.append("single recorded reference (no cross-check; record a second distance)")
    elif spread > max_spread:
        notes.append("references disagree by %.1f %% (> %.1f %%)" % (100 * spread, 100 * max_spread))
        review = True
    else:
        notes.append("%d recorded references agree within %.1f %%" % (len(factors), 100 * spread))
    return {"factor": factor, "factors": factors, "spread": spread, "needs_review": review, "note": "; ".join(notes)}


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
    ap.add_argument("--expect-factor", type=float,
                    help="mixed building, cloud already GPS-scaled: the factor that must come out (usually 1)")
    ap.add_argument("--tol", type=float, default=0.03, help="relative tolerance for --expect-factor")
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
        rep = combine(ref, a.allow_assumed)
    except ValueError as exc:
        print("scale_ref: %s" % exc, file=sys.stderr)
        return 2
    factor, note = rep["factor"], rep["note"]
    report = {"factor": factor, "factors": rep["factors"], "spread": rep["spread"],
              "method": ref.get("method") if "refs" not in ref else "refs",
              "nominal_m": ref.get("nominal_m"), "measured_units": ref.get("measured_units"),
              "note": note, "needs_review": rep["needs_review"]}
    if a.expect_factor:
        off = abs(factor / a.expect_factor - 1.0)
        report["expect_factor"] = a.expect_factor
        if off > a.tol:
            report["needs_review"] = True
            report["note"] += "; factor %.4f differs from the expected %.4f by %.1f %% (> %.1f %%)" % (
                factor, a.expect_factor, 100 * off, 100 * a.tol)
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
        print("scale_ref: factor %.6f (%s)" % (factor, report["note"]))
    return 1 if report["needs_review"] else 0


if __name__ == "__main__":
    sys.exit(main())
