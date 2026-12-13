#!/usr/bin/env python3
"""make_room.py - a tiny synthetic interior (three frames, one room cloud) for the classify tests.

    python3 examples/synthetic_interior/make_room.py [out_dir]

Writes <out_dir>/raw (frames, frames.json, photo_index.json, room.npz) and <out_dir>/wiki
(queue with scene_type, scale.json, a one-room join spec). No place names, no GPS.
Default out_dir is examples/synthetic_interior/scene next to this file.
Pillow + numpy.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

SKY = (120, 180, 230)
CEIL = (232, 230, 226)
WALL = (186, 172, 154)
FLOOR = (100, 78, 58)
GREY = (140, 140, 140)


def paint(kind, size=(160, 120)):
    im = Image.new("RGB", size, WALL)
    dr = ImageDraw.Draw(im)
    w, h = size
    if kind == "exterior":
        dr.rectangle([0, 0, w, int(h * 0.45)], fill=SKY)
        dr.rectangle([0, int(h * 0.78), w, h], fill=(90, 80, 60))
    elif kind == "interior":
        dr.rectangle([0, 0, w, int(h * 0.28)], fill=CEIL)
        dr.rectangle([0, int(h * 0.72), w, h], fill=FLOOR)
    elif kind == "mixed":
        dr.rectangle([0, 0, w, int(h * 0.24)], fill=CEIL)
        dr.rectangle([0, int(h * 0.75), w, h], fill=FLOOR)
        dr.rectangle([int(w * 0.38), int(h * 0.32), int(w * 0.68), int(h * 0.78)], fill=SKY)
    else:
        dr.rectangle([0, 0, w, h], fill=GREY)
    return im


def room_points(n=400, seed=0):
    """Axis-aligned room, x 0..4, y 0..3, z 0..2.5, metres, with a few millimetres of noise."""
    rng = np.random.default_rng(seed)
    faces = []

    def sheet(xs, ys, zs):
        faces.append(np.stack([xs, ys, zs], axis=1))

    sheet(rng.uniform(0, 4, n), rng.uniform(0, 3, n), rng.normal(0.0, 0.004, n))
    sheet(rng.uniform(0, 4, n), rng.uniform(0, 3, n), rng.normal(2.5, 0.004, n))
    sheet(rng.normal(0.0, 0.004, n), rng.uniform(0, 3, n), rng.uniform(0, 2.5, n))
    sheet(rng.normal(4.0, 0.004, n), rng.uniform(0, 3, n), rng.uniform(0, 2.5, n))
    sheet(rng.uniform(0, 4, n), rng.normal(0.0, 0.004, n), rng.uniform(0, 2.5, n))
    sheet(rng.uniform(0, 4, n), rng.normal(3.0, 0.004, n), rng.uniform(0, 2.5, n))
    return np.vstack(faces)


def _c2w(x, y, z):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


def write_scene(out):
    raw = os.path.join(out, "raw")
    frames = os.path.join(raw, "frames")
    wiki = os.path.join(out, "wiki")
    os.makedirs(frames, exist_ok=True)
    os.makedirs(os.path.join(wiki, "r01"), exist_ok=True)
    shots = (("inside.png", "interior", "r01"), ("doorway.png", "mixed", "r02"), ("outside.png", "exterior", "r03"))
    docs = []
    index = {}
    centers = {"r01": (2.0, 1.5, 1.6), "r02": (0.2, 1.5, 1.6), "r03": (-6.0, 1.5, 2.0)}
    for name, kind, bid in shots:
        paint(kind).save(os.path.join(frames, name))
        x, y, z = centers[bid]
        docs.append({"name": name.split(".")[0], "file": "frames/" + name, "width": 160, "height": 120,
                     "fx": 140.0, "fy": 140.0, "cx": 80.0, "cy": 60.0, "c2w": _c2w(x, y, z)})
        part = {"r01": "r01/walls", "r02": "r02/door", "r03": "r03/walls"}[bid]
        index[name] = {part: [20.0, 20.0, 80.0, 80.0]}
    with open(os.path.join(raw, "frames.json"), "w", encoding="utf-8") as fh:
        json.dump({"frames": docs, "note": "synthetic interior example, metres, OpenCV c2w"}, fh, indent=1)
        fh.write("\n")
    with open(os.path.join(raw, "photo_index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=1)
        fh.write("\n")
    np.savez(os.path.join(raw, "room.npz"), points=room_points())
    queue = """# Queue

| # | id | name | kind | quality | photos | scene_type | status |
|---|----|------|------|---------|--------|------------|--------|
| 1 | r01 | room | room | synthetic | 1 |  | todo |
| 2 | r02 | doorway | opening | synthetic | 1 |  | todo |
| 3 | r03 | shell | house | synthetic | 1 |  | todo |
"""
    with open(os.path.join(wiki, "index.md"), "w", encoding="utf-8") as fh:
        fh.write(queue)
    scale = {"method": "door_height", "nominal_m": 2.03, "measured_units": 2.03,
             "source": "tape on the door frame, recorded in this file", "assumed": False}
    with open(os.path.join(wiki, "r01", "scale.json"), "w", encoding="utf-8") as fh:
        json.dump(scale, fh, indent=1)
        fh.write("\n")
    spec = {
        "id": "r01",
        "exterior_wall_thickness_m": 0.25,
        "rooms": {"room_a": {"walls": [
            {"id": "north", "role": "shell", "thickness_m": 0.25},
            {"id": "partition", "role": "partition", "thickness_m": 0.12},
        ]}},
        "doorways": [],
    }
    with open(os.path.join(wiki, "r01", "rooms.json"), "w", encoding="utf-8") as fh:
        json.dump(spec, fh, indent=1)
        fh.write("\n")
    for name, body in (
        ("log.md", "# Scene log\n\n## [2026-12-13] ingest | r01 | Synthetic interior\n\n"
         "- Three frames: one room, one doorway, one exterior shell. Scale is the door tape in r01/scale.json.\n"),
        ("materials.md", "# Materials\n\n| material | hex | how measured | metallic | roughness | owner-confirmed? |\n"
         "|---|---|---|---|---|---|\n| plaster | | median of 5 photos, not yet sampled | 0.0 | 0.7 | no |\n"),
        ("neighbors.md", "# Neighbours\n\n- r01 room shares the doorway r02 with the exterior shell r03.\n"
         "- Shell wall thickness 0.25 m is the number join_rooms checks.\n"),
    ):
        with open(os.path.join(wiki, name), "w", encoding="utf-8") as fh:
            fh.write(body)
    hand = """# r01 HANDOFF

## 1. Current version .blend

No blend yet. The room cloud is raw/room.npz (4 m by 3 m by 2.5 m).

## 2. Script rebuild order

1. examples/synthetic_interior/make_room.py writes the frames, the cloud and scale.json.
2. 360-scene-classify/scripts/classify_scene.py tags the frames and fills scene_type.
3. 360-interior/scripts/scale_ref.py then room_planes.py then join_rooms.py.

## 3. Locked parameters and why

- door height 2.03 m — tape recorded in scale.json, measured_units 2.03 because this cloud is already in metres.
- shell thickness 0.25 m — the exterior wall, so the interior shell can be checked against it.
- room box 4 x 3 x 2.5 m — the synthetic cloud, not a GPS measurement.

## 4. Exact next step

Run classify_scene.py --scene on this folder, then room_planes.py on raw/room.npz. Status: not built.

## 5. QA images

None yet. Interior QA uses views.py --mode room (24 looks plus ceiling and floor) once a blend exists.
"""
    with open(os.path.join(wiki, "r01", "HANDOFF.md"), "w", encoding="utf-8") as fh:
        fh.write(hand)
    return out


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "scene")
    write_scene(out)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
