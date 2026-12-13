#!/usr/bin/env python3
"""join_rooms.py - one building from rooms connected by doorways.

    join_rooms.py --spec wiki/r01/rooms.json [--out wiki/r01/joined.json] [--tol 0.05]

rooms.json:
    {"id": "r01", "exterior_wall_thickness_m": 0.25,
     "rooms": {"room_a": {"walls": [{"id": "north", "role": "shell", "thickness_m": 0.25},
                                    {"id": "part", "role": "partition", "thickness_m": 0.12}]},
               "room_b": {"walls": [{"id": "south", "role": "shell", "thickness_m": 0.25}]}},
     "doorways": [{"id": "d1", "a": "room_a", "b": "room_b", "width_m": 0.9, "height_m": 2.03,
                   "swing": "in", "hinge": "left", "closed": true}]}

Shell walls (role shell, or role omitted) are compared to exterior_wall_thickness_m when that
number is present. Partitions are not. A doorway must name two known rooms, a positive size,
a swing (in|out) and a hinge (left|right), and closed true: the mesh is the closed door; swing
is metadata. Rooms with no doorway are allowed only when the building has a single room.
Exit 0 when the graph is connected and no issue is listed, 1 otherwise, 2 usage. Stdlib only.
"""
import argparse
import json
import os
import sys


def _issues(spec, tol):
    issues = []
    rooms = spec.get("rooms") or {}
    if not isinstance(rooms, dict) or not rooms:
        return ["no rooms"]
    doors = spec.get("doorways") or []
    if not isinstance(doors, list):
        return ["doorways must be a list"]
    graph = {name: set() for name in rooms}
    for i, door in enumerate(doors):
        if not isinstance(door, dict):
            issues.append("doorway %d is not an object" % i)
            continue
        did = door.get("id") or ("doorway-%d" % i)
        a, b = door.get("a"), door.get("b")
        if a not in rooms or b not in rooms or a == b:
            issues.append("%s must join two different known rooms" % did)
        else:
            graph[a].add(b)
            graph[b].add(a)
        try:
            w, h = float(door.get("width_m")), float(door.get("height_m"))
        except (TypeError, ValueError):
            w = h = 0.0
        if w <= 0 or h <= 0:
            issues.append("%s needs a positive width_m and height_m" % did)
        swing, hinge = str(door.get("swing") or ""), str(door.get("hinge") or "")
        if swing not in ("in", "out"):
            issues.append("%s needs swing in or out (recorded, the mesh stays closed)" % did)
        if hinge not in ("left", "right"):
            issues.append("%s needs hinge left or right" % did)
        if door.get("closed") is not True:
            issues.append("%s closed must be true: model the door closed" % did)
    if len(rooms) > 1:
        # walk from the first room; every room must be reached through doorways
        start = next(iter(rooms))
        stack, reach = [start], set()
        while stack:
            cur = stack.pop()
            if cur in reach:
                continue
            reach.add(cur)
            stack.extend(graph[cur] - reach)
        missing = [name for name in rooms if name not in reach]
        if missing:
            issues.append("not joined through a doorway: " + ", ".join(sorted(missing)))
    ext = spec.get("exterior_wall_thickness_m")
    if ext is not None:
        try:
            ext = float(ext)
        except (TypeError, ValueError):
            issues.append("exterior_wall_thickness_m is not a number")
            ext = None
    if ext is not None:
        for name, room in rooms.items():
            for wall in (room or {}).get("walls") or []:
                if not isinstance(wall, dict):
                    issues.append("%s has a wall that is not an object" % name)
                    continue
                if str(wall.get("role") or "shell") == "partition":
                    continue
                try:
                    thick = float(wall.get("thickness_m"))
                except (TypeError, ValueError):
                    issues.append("%s/%s has no thickness_m" % (name, wall.get("id")))
                    continue
                if abs(thick - ext) > tol:
                    issues.append("%s/%s thickness %.3f m differs from the exterior shell %.3f m by more than %.3f m"
                                  % (name, wall.get("id"), thick, ext, tol))
    elif spec.get("scene_type") == "mixed":
        issues.append("mixed building has no exterior_wall_thickness_m to check shell walls against")
    return issues


def join(spec, tol=0.05):
    issues = _issues(spec, tol)
    rooms = list((spec.get("rooms") or {}).keys())
    links = []
    for door in spec.get("doorways") or []:
        if isinstance(door, dict) and door.get("a") and door.get("b"):
            links.append([door.get("a"), door.get("b"), door.get("id")])
    return {"id": spec.get("id"), "rooms": rooms, "connections": links, "connected": not any(
            s.startswith("not joined") or s == "no rooms" for s in issues),
            "issues": issues, "ok": not issues}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out")
    ap.add_argument("--tol", type=float, default=0.05)
    a = ap.parse_args(argv)
    if a.out and "raw" in os.path.normpath(a.out).split(os.sep):
        print("join_rooms: refusing to write under raw/", file=sys.stderr)
        return 2
    with open(a.spec, "r", encoding="utf-8") as fh:
        spec = json.load(fh)
    body = join(spec, a.tol)
    text = json.dumps(body, indent=1) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    sys.stdout.write(text)
    if body["issues"]:
        print("join_rooms: %d issue(s)" % len(body["issues"]), file=sys.stderr)
    return 0 if body["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
