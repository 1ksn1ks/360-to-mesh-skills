#!/usr/bin/env python3
"""views.py - emit camera rigs (JSON) for QA renders. Z-up world, metres, look-at cameras.

Modes
  walk   : 8 around at eye level + 2 from above + 1 low pass  (default, every exterior building)
  hero   : 24 views every 15 deg at eye level, plus rings up the facade, 45 deg, top-down, 0.3 m low pass
  room   : 24 eye-level looks from inside a room toward the walls, plus one at the ceiling and one at the floor
  closeup: straight-on eye-level views for a list of parts (--part name:x,y,z:nx,ny  = position + horizontal normal
           toward the camera: outward for an exterior wall, into the room for an interior wall)

Usage:
  views.py --center X,Y,Z --radius R [--height H] [--mode walk|hero|room] [--out rig.json]
  views.py --mode closeup --part door_a:4,0,1.0:0,-1 --part win_1:7,0,1.6:0,-1 [--dist 2.5] [--out rig.json]

Each camera: {"name","location":[x,y,z],"target":[x,y,z],"lens_mm":35}. Feed it to your renderer
(Blender: set camera location, point at target via a Track-To / quaternion, render to qa/walk_*.jpg or qa/closeup_*.jpg).
Stdlib only.
"""
import argparse
import json
import math
import sys


def ring(cx, cy, z, r, n, target, tag):
    cams = []
    for i in range(n):
        a = math.radians(i * 360.0 / n)
        cams.append({"name": f"{tag}_{i:02d}", "location": [cx + r * math.cos(a), cy + r * math.sin(a), z],
                     "target": target, "lens_mm": 35})
    return cams


def walk(c, r, h):
    cx, cy, cz = c
    cams = ring(cx, cy, 1.6, r, 8, [cx, cy, cz], "walk_eye")
    cams += ring(cx, cy, h * 2.2 + 3, r * 1.1, 2, [cx, cy, cz], "walk_above")
    cams.append({"name": "walk_low_00", "location": [cx + r, cy, 0.3], "target": [cx, cy, cz], "lens_mm": 28})
    return cams


def hero(c, r, h):
    cx, cy, cz = c
    cams = ring(cx, cy, 1.6, r, 24, [cx, cy, cz], "hero_eye")
    z = 7.0
    while z < h + 2:  # every ~7 m up the facade
        cams += ring(cx, cy, z, r, 8, [cx, cy, cz], f"hero_h{int(z)}")
        z += 7.0
    cams += ring(cx, cy, h + 0.5, r * 0.8, 8, [cx, cy, cz], "hero_eave")
    cams += ring(cx, cy, h + r * 0.8, r * 0.8, 8, [cx, cy, cz], "hero_45")
    cams.append({"name": "hero_top", "location": [cx, cy, h + r * 2.0], "target": [cx, cy, cz], "lens_mm": 35})
    cams += ring(cx, cy, 0.3, r, 8, [cx, cy, cz], "hero_low")
    cams += ring(cx, cy, 1.6, r * 0.4, 24, [cx, cy, cz], "hero_near")  # close along walls and roof edges
    return cams


def room(c, r, h, n=24):
    """Inside a room: cameras near the centre looking out at the walls. center z is the floor; height is the ceiling."""
    cx, cy, cz = c
    eye = 1.6 if h >= 2.0 else max(0.3, h * 0.5)
    cr = r * 0.35
    if cr < 0.3:
        cr = min(0.3, r * 0.5)
    if cr >= r:
        cr = r * 0.5
    cams = []
    for i in range(n):
        a = math.radians(i * 360.0 / n)
        cams.append({"name": "room_%02d" % i,
                     "location": [cx + cr * math.cos(a), cy + cr * math.sin(a), cz + eye],
                     "target": [cx + r * math.cos(a), cy + r * math.sin(a), cz + eye],
                     "lens_mm": 24})
    cams.append({"name": "room_ceiling", "location": [cx, cy, cz + eye], "target": [cx, cy, cz + h], "lens_mm": 24})
    cams.append({"name": "room_floor", "location": [cx, cy, cz + eye], "target": [cx, cy, cz], "lens_mm": 24})
    return cams


def closeup(parts, dist):
    cams = []
    for p in parts:
        name, pos, nrm = p.split(":")
        x, y, z = [float(t) for t in pos.split(",")]
        nx, ny = [float(t) for t in nrm.split(",")]
        L = math.hypot(nx, ny) or 1.0
        nx, ny = nx / L, ny / L
        cams.append({"name": f"closeup_{name}", "location": [x + nx * dist, y + ny * dist, 1.6],
                     "target": [x, y, z], "lens_mm": 50})
    return cams


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["walk", "hero", "room", "closeup"], default="walk")
    ap.add_argument("--center", default="0,0,0", help="building centre x,y,z")
    ap.add_argument("--radius", type=float, default=15.0)
    ap.add_argument("--height", type=float, default=6.0, help="building height (m)")
    ap.add_argument("--part", action="append", default=[], help="name:x,y,z:nx,ny (closeup mode)")
    ap.add_argument("--dist", type=float, default=2.5, help="closeup distance (m)")
    ap.add_argument("--out")
    a = ap.parse_args()
    c = [float(t) for t in a.center.split(",")]
    if a.mode == "closeup":
        cams = closeup(a.part, a.dist)
    elif a.mode == "hero":
        cams = hero(c, a.radius, a.height)
    elif a.mode == "room":
        cams = room(c, a.radius, a.height)
    else:
        cams = walk(c, a.radius, a.height)
    text = json.dumps({"cameras": cams}, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"wrote {a.out} ({len(cams)} cameras)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
