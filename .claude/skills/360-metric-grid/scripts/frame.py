#!/usr/bin/env python3
"""frame.py - camera pose / intrinsics helpers for the 360-to-mesh starter toolkit.

Formats loaded by load_frames():
  * frames.json: {"frames":[{"name","file","width","height","fx","fy","cx","cy","c2w":4x4}]}
    c2w = camera->world, OpenCV convention (x right, y down, z forward), metres.
  * nerfstudio / instant-ngp transforms.json (OpenGL c2w, fl_x/fl_y/cx/cy/w/h): auto-converted.

Library use:   from frame import load_frames, project
CLI:           frame.py FRAMES.json [--frame NAME]     (prints camera centre / look direction)
Requires numpy.
"""
import argparse
import json
import os
import sys

import numpy as np


def _frame_from_dict(fr, top, base):
    f = {"name": fr.get("name") or os.path.splitext(os.path.basename(fr.get("file") or fr.get("file_path", "")))[0],
         "file": fr.get("file") or fr.get("file_path", "")}
    if f["file"] and not os.path.isabs(f["file"]):
        f["file"] = os.path.normpath(os.path.join(base, f["file"]))
    g = lambda k: fr.get(k, top.get(k))
    f["width"] = int(g("width") or g("w") or 0)
    f["height"] = int(g("height") or g("h") or 0)
    f["fx"] = float(g("fx") or g("fl_x"))
    f["fy"] = float(g("fy") or g("fl_y") or f["fx"])
    f["cx"] = float(g("cx") if g("cx") is not None else f["width"] / 2.0)
    f["cy"] = float(g("cy") if g("cy") is not None else f["height"] / 2.0)
    if "c2w" in fr:
        c2w = np.array(fr["c2w"], dtype=float)
    else:  # nerfstudio / OpenGL -> OpenCV
        c2w = np.array(fr["transform_matrix"], dtype=float)
        c2w[:3, 1:3] *= -1.0
    f["c2w"] = c2w
    return f


def load_frames(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    base = os.path.dirname(os.path.abspath(path))
    frames = [_frame_from_dict(fr, data, base) for fr in data["frames"]]
    # A repeated name used to replace the earlier frame without a word: the 12 views of one panorama
    # (pano_camera<k>/<same file>) collapsed to one (docs/research/pano-downstream.md, rows 2-3).
    names, bases = {}, {}
    for f in frames:
        names[f["name"]] = names.get(f["name"], 0) + 1
        b = os.path.basename(f["file"])
        if b:
            bases[b] = bases.get(b, 0) + 1
    dup = sorted(n for n, k in names.items() if k > 1)
    if dup:
        raise ValueError(f"{path}: {len(dup)} frame name(s) appear more than once, e.g. {dup[:3]}; each frame "
                         "needs its own name (sparse_to_frames.py writes unique names for panorama rig views)")
    shared = sorted(b for b, k in bases.items() if k > 1)
    if shared:
        print(f"frame.py: warning: {path}: {len(shared)} file basename(s) are shared by several frames, e.g. "
              f"{shared[:3]}; photo_index.json and the photo lookups key by basename", file=sys.stderr)
    return {f["name"]: f for f in frames}


def camera_center(f):
    return f["c2w"][:3, 3]


def look_dir(f):
    return f["c2w"][:3, 2] / np.linalg.norm(f["c2w"][:3, 2])


def project(f, pts):
    """World points (N,3) -> (N,2) pixels and (N,) depth. Pinhole, no distortion."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 3)
    w2c = np.linalg.inv(f["c2w"])
    cam = (w2c[:3, :3] @ pts.T).T + w2c[:3, 3]
    z = cam[:, 2]
    zs = np.where(np.abs(z) < 1e-9, 1e-9, z)
    u = f["fx"] * cam[:, 0] / zs + f["cx"]
    v = f["fy"] * cam[:, 1] / zs + f["cy"]
    return np.stack([u, v], axis=1), z


def main():
    ap = argparse.ArgumentParser(description="Inspect camera frames.")
    ap.add_argument("frames")
    ap.add_argument("--frame")
    a = ap.parse_args()
    fr = load_frames(a.frames)
    names = [a.frame] if a.frame else sorted(fr)
    for n in names:
        f = fr[n]
        print(n, "centre", np.round(camera_center(f), 3).tolist(), "look", np.round(look_dir(f), 3).tolist(),
              "size", f["width"], "x", f["height"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
