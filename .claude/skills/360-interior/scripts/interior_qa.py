#!/usr/bin/env python3
"""interior_qa.py - the recorded interior checklist, beside the two-question visual rule.

    interior_qa.py --check wiki/r01/interior_qa.json

The file is what the builder records after looking. This script checks the record is complete
and not contradictory. It does not look at images; 360-visual-qa still does that.

Required:
    doors_modelled_closed: true
    door_swing_recorded: true          (hinge side and in/out; the mesh is the closed door)
    ceiling_height_m: > 0
    ceiling_height_matches_scale: true (agrees with scale.json)
    rooms_connected: ["room_a", ...]   (every room in this building)
    wall_thickness_consistent: true    (shell walls vs the exterior shell, when both exist)
    shadows_as_geometry: false
    photo_projected_textures: false
    walk_views: >= 24                  (inside-room ring from views.py --mode room)
    eye_level_closeups: true
    median_colour_photos: >= 5
    lighting: "interior"               (practicals + light through openings; the interior
                                        equivalent of sun + sky. Not a flat studio.)

Exit 0 pass, 1 fail, 2 usage. Stdlib only.
"""
import argparse
import json
import sys


def check(rec):
    issues = []
    if not isinstance(rec, dict):
        return ["checklist is not an object"]
    if rec.get("doors_modelled_closed") is not True:
        issues.append("doors_modelled_closed must be true")
    if rec.get("door_swing_recorded") is not True:
        issues.append("door_swing_recorded must be true (swing is metadata; the mesh is closed)")
    try:
        h = float(rec.get("ceiling_height_m"))
    except (TypeError, ValueError):
        h = 0.0
    if h <= 0:
        issues.append("ceiling_height_m must be a positive number of metres")
    if rec.get("ceiling_height_matches_scale") is not True:
        issues.append("ceiling_height_matches_scale must be true")
    rooms = rec.get("rooms_connected")
    if not isinstance(rooms, list) or not rooms or not all(isinstance(r, str) and r.strip() for r in rooms):
        issues.append("rooms_connected must list every room id in this building")
    if rec.get("wall_thickness_consistent") is not True:
        issues.append("wall_thickness_consistent must be true where an exterior shell exists; record the thicknesses")
    if rec.get("shadows_as_geometry") is not False:
        issues.append("shadows_as_geometry must be false")
    if rec.get("photo_projected_textures") is not False:
        issues.append("photo_projected_textures must be false (measured PBR only)")
    try:
        views = int(rec.get("walk_views"))
    except (TypeError, ValueError):
        views = 0
    if views < 24:
        issues.append("walk_views must be >= 24 (views.py --mode room)")
    if rec.get("eye_level_closeups") is not True:
        issues.append("eye_level_closeups must be true")
    try:
        n = int(rec.get("median_colour_photos"))
    except (TypeError, ValueError):
        n = 0
    if n < 5:
        issues.append("median_colour_photos must be >= 5")
    if rec.get("lighting") != "interior":
        issues.append('lighting must be "interior" (practicals and light through openings, not flat studio light)')
    return issues


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", required=True)
    a = ap.parse_args(argv)
    with open(a.check, "r", encoding="utf-8") as fh:
        rec = json.load(fh)
    issues = check(rec)
    if issues:
        print("interior_qa: FAIL")
        for item in issues:
            print("  - " + item)
        return 1
    print("interior_qa: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
