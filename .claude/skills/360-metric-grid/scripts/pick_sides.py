#!/usr/bin/env python3
"""pick_sides.py - rank the cameras that see a wall best.

Score = camera is on the wall's OUTWARD side, looks at the wall centre, within a distance band,
low angle of incidence (close to head-on), wall centre inside the image. Orientation comes from the
known 3D camera position - never from sunlight.

Usage: pick_sides.py --frames frames.json --wall wall.json [--top 5] [--min-dist 3] [--max-dist 25] [--json]
wall.json: {"origin":[..],"u":[..],"v":[..],"width":m,"height":m,"normal":[..] optional (outward)}
If "normal" is omitted it is u x v, so list u and v such that u x v points OUT of an exterior wall
(the side the camera is on). For a photo taken inside a room, set "normal" toward the room instead.
Requires numpy.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frame import camera_center, load_frames, look_dir, project  # noqa: E402


def score_frames(frames, wall, min_dist=3.0, max_dist=25.0):
    o = np.array(wall["origin"], float)
    u = np.array(wall["u"], float)
    v = np.array(wall["v"], float)
    n = np.array(wall["normal"], float) if "normal" in wall else np.cross(u, v)
    n /= np.linalg.norm(n)
    centre = o + u * wall["width"] / 2.0 + v * wall["height"] / 2.0
    out = []
    for name, f in frames.items():
        c = camera_center(f)
        to_cam = c - centre
        dist = float(np.linalg.norm(to_cam))
        if dist < 1e-6 or not (min_dist <= dist <= max_dist):
            continue
        facing = float(np.dot(to_cam / dist, n))  # 1 = straight in front of the wall
        if facing <= 0.15:
            continue
        aim = float(np.dot(look_dir(f), -to_cam / dist))  # 1 = looking at the centre
        if aim <= 0.5:
            continue
        px, z = project(f, [centre])
        inside = 0 <= px[0][0] < f["width"] and 0 <= px[0][1] < f["height"] and z[0] > 0
        if not inside:
            continue
        s = 0.5 * facing + 0.35 * aim + 0.15 * (1.0 - abs(dist - (min_dist + max_dist) / 3.0) / max_dist)
        out.append({"frame": name, "score": round(s, 4), "distance_m": round(dist, 2),
                    "facing": round(facing, 3), "aim": round(aim, 3)})
    return sorted(out, key=lambda r: -r["score"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--wall", required=True)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--min-dist", type=float, default=3.0)
    ap.add_argument("--max-dist", type=float, default=25.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    with open(a.wall, "r", encoding="utf-8") as fh:
        wall = json.load(fh)
    ranked = score_frames(load_frames(a.frames), wall, a.min_dist, a.max_dist)[: a.top]
    if a.json:
        print(json.dumps(ranked, indent=2))
    else:
        for r in ranked:
            print(f"{r['frame']:<24} score={r['score']:.3f} dist={r['distance_m']}m facing={r['facing']} aim={r['aim']}")
        if not ranked:
            print("no camera qualifies; widen --min-dist/--max-dist or check the wall normal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
