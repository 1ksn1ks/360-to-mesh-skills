#!/usr/bin/env python3
"""facade_grid.py - opening boxes on original photos -> openings.json and facade.json, in wall metres.

Detections are percent boxes on the original frames (facade_scout.py). This script only measures:
each box is a ray through the known camera (the inverse of frame.py's pinhole), intersected with
the wall plane, then regularised onto a row/column grid. Nothing is textured or baked.

Where the geometry comes from (no code copied):
  * Pascal Müller, Gang Zeng, Peter Wonka, Luc Van Gool, "Image-based Procedural Modeling of
    Facades", ACM TOG 2007. Facades repeat by floor and tile. Their mutual-information subdivision
    has no reusable licence, so the regularity prior here is 1D gap clustering of the centres.
  * Yitong Xia et al., "Enriching LoD2 Building Models with Façade Openings Using Oblique Imagery",
    ISPRS Annals X-4/W6-2025. Project opening boxes with the known intrinsics and extrinsics onto
    the facade plane, then give repeated openings one size. Their repository (YitongXia/LOD3-Model)
    publishes no licence, so none of it is copied. The ray-plane step is the inverse of frame.project.
  * Thommen Korah and Christopher Rasmussen (2008), as surveyed by Musialski et al. in "Image-based
    window detection: an overview" (Nottingham eprints 34763): windows sit on a lattice. The lattice
    here is the median row and column, not their MCMC search.
  * eesd-epfl/LOD3_buildings is GPL-3.0 and is not used.

u, v in openings.json are the bottom-left corner on the wall (origin, u along the wall, v up),
in metres. One parts_lib piece per type (window, door, arch, opening). An openings.json or
facade.json that is already there is left alone unless --force.

    facade_grid.py --dets opening_dets.json --frames raw/frames.json --walls wiki/b01/scripts/walls \
                   --out-dir wiki/b01/scripts [--force]
numpy. Python 3.8+.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

TYPES = {"window": "window", "windows": "window", "door": "door", "doors": "door", "arch": "arch",
         "arches": "arch", "arcade": "arch", "gate": "opening", "vent": "opening", "opening": "opening",
         "other": "opening", "hole": "opening"}
PARTS = {"window": "window", "door": "door", "arch": "arch", "opening": "opening"}


def normalise_type(value):
    key = str(value or "").strip().lower()
    return TYPES.get(key, "opening")


def _basis(wall):
    origin = np.asarray(wall["origin"], float)
    u = np.asarray(wall["u"], float)
    v = np.asarray(wall["v"], float)
    u = u / (np.linalg.norm(u) or 1.0)
    v = v / (np.linalg.norm(v) or 1.0)
    if wall.get("normal") is not None:
        n = np.asarray(wall["normal"], float)
    else:
        n = np.cross(u, v)
    n = n / (np.linalg.norm(n) or 1.0)
    return origin, u, v, n


def _ray(frame, px, py):
    """Camera centre and an un-normalised direction (camera z = 1) through pixel (px, py)."""
    c2w = np.asarray(frame["c2w"], float)
    direction = c2w[:3, :3] @ np.array([(px - frame["cx"]) / frame["fx"], (py - frame["cy"]) / frame["fy"], 1.0])
    return c2w[:3, 3], direction


def _hit(origin, direction, plane_origin, normal):
    denom = float(np.dot(direction, normal))
    if abs(denom) < 1e-8:
        return None
    t = float(np.dot(plane_origin - origin, normal) / denom)
    if t <= 0.05:                                    # t is the camera-frame depth
        return None
    return origin + t * direction


def _percent_box(box):
    vals = [float(v) for v in box]
    if len(vals) != 4:
        return None
    if max(vals) <= 1.5:                             # a 0-1 box, not a percent box
        vals = [v * 100.0 for v in vals]
    left, top, right, bottom = vals
    if right - left < 0.3 or bottom - top < 0.3:
        return None
    return [float(np.clip(left, 0, 100)), float(np.clip(top, 0, 100)),
            float(np.clip(right, 0, 100)), float(np.clip(bottom, 0, 100))]


def box_on_wall(frame, box_pct, wall, margin=0.4):
    """Percent box -> bottom-left (u, v) and size on this wall, or None when the box misses it.

    The camera must stand on the wall's normal side (outward for an exterior wall, into the room
    for an interior wall) and not look along the wall.
    """
    box = _percent_box(box_pct)
    if box is None:
        return None
    width_px, height_px = float(frame["width"]), float(frame["height"])
    if width_px < 2 or height_px < 2:
        return None
    left, top, right, bottom = box
    corners = ((left / 100.0 * width_px, top / 100.0 * height_px),
               (right / 100.0 * width_px, top / 100.0 * height_px),
               (right / 100.0 * width_px, bottom / 100.0 * height_px),
               (left / 100.0 * width_px, bottom / 100.0 * height_px))
    origin, u_axis, v_axis, normal = _basis(wall)
    centre, forward = _ray(frame, 0.5 * (corners[0][0] + corners[1][0]), 0.5 * (corners[0][1] + corners[2][1]))
    if float(np.dot(centre - origin, normal)) <= 0.15:
        return None
    forward_n = forward / (np.linalg.norm(forward) or 1.0)
    facing = abs(float(np.dot(forward_n, normal)))
    if facing < 0.2:
        return None
    uv = []
    for px, py in corners:
        cam, direction = _ray(frame, px, py)
        point = _hit(cam, direction, origin, normal)
        if point is None:
            return None
        uv.append((float(np.dot(point - origin, u_axis)), float(np.dot(point - origin, v_axis))))
    us = [p[0] for p in uv]
    vs = [p[1] for p in uv]
    u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
    w, h = u1 - u0, v1 - v0
    if not (0.15 <= w <= 8.0 and 0.15 <= h <= 8.0):
        return None
    wall_w, wall_h = float(wall["width"]), float(wall["height"])
    if u0 < -margin or v0 < -margin or u1 > wall_w + margin or v1 > wall_h + margin:
        return None
    return {"u": u0, "v": v0, "width": w, "height": h, "cu": 0.5 * (u0 + u1), "cv": 0.5 * (v0 + v1),
            "facing": round(facing, 4)}


def assign_wall(frame, box_pct, walls):
    """The wall this box lands on (most head-on valid hit), or None."""
    best, score = None, -1.0
    for name, wall in walls.items():
        hit = box_on_wall(frame, box_pct, wall)
        if hit is not None and hit["facing"] > score:
            best = dict(hit, wall=name)
            score = hit["facing"]
    return best


def _median(values):
    ys = sorted(float(v) for v in values)
    n = len(ys)
    if n == 0:
        return 0.0
    if n % 2:
        return ys[n // 2]
    return 0.5 * (ys[n // 2 - 1] + ys[n // 2])


def _cluster_hits(hits):
    """Greedy: same wall, same type, centres within about half a width of the seed."""
    order = sorted(range(len(hits)), key=lambda i: -float(hits[i].get("confidence") or 0))
    used = [False] * len(hits)
    groups = []
    for i in order:
        if used[i]:
            continue
        seed = hits[i]
        members = [seed]
        used[i] = True
        for j in order:
            if used[j]:
                continue
            other = hits[j]
            if other["wall"] != seed["wall"] or other["type"] != seed["type"]:
                continue
            limit = max(0.55, 0.45 * max(seed["width"], seed["height"], other["width"], other["height"]))
            if abs(other["cu"] - seed["cu"]) <= limit and abs(other["cv"] - seed["cv"]) <= limit:
                members.append(other)
                used[j] = True
        groups.append(members)
    merged = []
    for members in groups:
        merged.append({"wall": members[0]["wall"], "type": members[0]["type"],
                       "cu": _median(m["cu"] for m in members), "cv": _median(m["cv"] for m in members),
                       "width": _median(m["width"] for m in members), "height": _median(m["height"] for m in members),
                       "confidence": round(_median(m.get("confidence") or 0 for m in members), 3),
                       "views": len(members)})
    return merged


def _gap_groups(values, gap):
    order = sorted(range(len(values)), key=lambda i: values[i])
    groups = [[order[0]]] if order else []
    for i in order[1:]:
        if values[i] - values[groups[-1][-1]] <= gap:  # groups store indexes; values[] is the coordinate
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def snap_openings(merged):
    """Snap each type on each wall onto shared row heights, column positions and one size.

    One size per type is the parts_lib rule: every window of that type is the same piece.
    """
    by = {}
    for op in merged:
        by.setdefault((op["wall"], op["type"]), []).append(dict(op))
    out = []
    for ops in by.values():
        med_w = _median(o["width"] for o in ops)
        med_h = _median(o["height"] for o in ops)
        row_of = {}
        for group in _gap_groups([o["cv"] for o in ops], max(0.35, 0.45 * med_h)):
            med = _median(ops[i]["cv"] for i in group)
            for i in group:
                row_of[i] = med
        col_of = {}
        for group in _gap_groups([o["cu"] for o in ops], max(0.35, 0.45 * med_w)):
            med = _median(ops[i]["cu"] for i in group)
            for i in group:
                col_of[i] = med
        for i, op in enumerate(ops):
            cu, cv = col_of[i], row_of[i]
            op.update(cu=cu, cv=cv, width=med_w, height=med_h, u=cu - med_w / 2.0, v=cv - med_h / 2.0, snapped=True)
            out.append(op)
    return out


def _clamp(op, wall):
    w = min(float(op["width"]), float(wall["width"]))
    h = min(float(op["height"]), float(wall["height"]))
    u = min(max(0.0, float(op["u"])), max(0.0, float(wall["width"]) - w))
    v = min(max(0.0, float(op["v"])), max(0.0, float(wall["height"]) - h))
    op.update(u=round(u, 3), v=round(v, 3), width=round(w, 3), height=round(h, 3),
              cu=round(u + w / 2.0, 3), cv=round(v + h / 2.0, 3))
    return op


def build(detections, frames, walls):
    """detections: {frame file name: [{type, box, confidence}, ...]} -> (openings_doc, facade_doc)."""
    by_file = {}
    for name, frame in frames.items():
        key = os.path.basename(frame.get("file") or "") or name
        by_file.setdefault(key, frame)
        by_file.setdefault(name, frame)
    hits = []
    for frame_name, rows in (detections or {}).items():
        frame = by_file.get(frame_name) or by_file.get(os.path.basename(str(frame_name)))
        if frame is None:
            continue
        for row in rows or []:
            kind = normalise_type(row.get("type"))
            try:
                conf = float(row.get("confidence", 0.5))
            except (TypeError, ValueError):
                conf = 0.5
            if conf < 0.25:
                continue
            hit = assign_wall(frame, row.get("box"), walls)
            if hit is None:
                continue
            hit.update(type=kind, confidence=conf, frame=os.path.basename(str(frame_name)))
            hits.append(hit)
    snapped = snap_openings(_cluster_hits(hits))
    for op in snapped:
        _clamp(op, walls[op["wall"]])
    snapped.sort(key=lambda o: (o["wall"], o["v"], o["u"], o["type"]))
    counts = {}
    openings = []
    facade_walls = {}
    for op in snapped:
        counts[op["type"]] = counts.get(op["type"], 0) + 1
        ident = f"{op['type']}_{counts[op['type']] - 1}"
        openings.append({"id": ident, "wall": op["wall"], "type": op["type"], "part": PARTS[op["type"]],
                         "u": op["u"], "v": op["v"], "width": op["width"], "height": op["height"],
                         "confidence": op["confidence"], "views": op["views"]})
        wall_doc = facade_walls.setdefault(op["wall"], {"width": float(walls[op["wall"]]["width"]),
                                                        "height": float(walls[op["wall"]]["height"]),
                                                        "rows_v": [], "cols_u": [], "openings": []})
        if op["cv"] not in wall_doc["rows_v"]:
            wall_doc["rows_v"].append(op["cv"])
        if op["cu"] not in wall_doc["cols_u"]:
            wall_doc["cols_u"].append(op["cu"])
        wall_doc["openings"].append({"id": ident, "type": op["type"], "part": PARTS[op["type"]],
                                     "u": op["u"], "v": op["v"], "cu": op["cu"], "cv": op["cv"],
                                     "width": op["width"], "height": op["height"]})
    for wall_doc in facade_walls.values():
        wall_doc["rows_v"] = sorted(set(wall_doc["rows_v"]))
        wall_doc["cols_u"] = sorted(set(wall_doc["cols_u"]))
    openings_doc = {"units": "m", "origin": "bottom-left of the wall json (u along the wall, v up)",
                    "parts_lib": dict(PARTS),
                    "note": "One parts_lib function per part. Do not measure these again by hand.",
                    "openings": openings}
    facade_doc = {"units": "m", "rows_v": "row centre, metres up the wall", "cols_u": "column centre, metres along the wall",
                  "parts_lib": dict(PARTS), "walls": facade_walls}
    return openings_doc, facade_doc


def load_walls(path):
    path = Path(path)
    files = sorted(path.glob("wall_*.json")) if path.is_dir() else [path]
    walls = {}
    for f in files:
        if not f.is_file():
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        name = f.stem[5:] if f.stem.startswith("wall_") else f.stem
        name = str(doc.get("name") or name)
        walls[name] = doc
    return walls


def load_frames(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "360-metric-grid" / "scripts"))
    from frame import load_frames as _load
    return _load(str(path))


def detections_from_file(path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    frames = doc.get("frames") if isinstance(doc, dict) else None
    if isinstance(frames, dict):
        return {k: (v.get("openings") if isinstance(v, dict) else v) for k, v in frames.items()}
    if isinstance(doc, dict) and all(isinstance(v, list) for v in doc.values()):
        return doc
    return {}


def write_pair(out_dir, openings_doc, facade_doc, force=False):
    """Write openings.json and facade.json. Returns the paths that were written (existing files stay)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, doc in (("openings.json", openings_doc), ("facade.json", facade_doc)):
        dest = out / name
        if dest.is_file() and not force:
            continue
        dest.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        written.append(str(dest))
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dets", required=True, help="opening_dets.json from facade_scout.py")
    ap.add_argument("--frames", required=True, help="frames.json (original cameras)")
    ap.add_argument("--walls", required=True, help="a wall_*.json or a directory of them")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--force", action="store_true", help="overwrite openings.json / facade.json")
    a = ap.parse_args(argv)
    openings, facade = build(detections_from_file(a.dets), load_frames(a.frames), load_walls(a.walls))
    written = write_pair(a.out_dir, openings, facade, a.force)
    print(f"facade_grid: {len(openings['openings'])} opening(s); wrote {written or 'nothing (files already there)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
