#!/usr/bin/env python3
"""photo_index.py - which original frames show which part of a building, with a % box per part (SCHEMA.md
photo_index.json), plus the building's photo count for the queue (index.md "photos" column).

    photo_index.py --frames raw/frames.json --model wiki/b01/scripts/planefit/model.py --params work/planefit/b01/params.json
                   [--points raw/reconstruction/points.ply] --out raw/photo_index.json [--merge] [--prefix b01/]
    photo_index.py --frames raw/frames.json --parts parts.json --out ...      parts.json: {"door_a": [[x,y,z], ...], ...}

A part is listed for a frame when the frame sees it sharply enough: its ground sample distance there
(camera distance / focal length in px) is <= --max-gsd (default 0.10 m/px, the 10-20 cm build tolerance), its box spans
>= --min-px (24 px), it is in front of the camera, at least --min-inside (60 %) of its sample points land inside the
image and at least --min-vis (40 %) of them are not hidden (cloud z-buffer from --points; own-model self-occlusion is
ignored). --max-dist (m) is an optional extra cap. A fixed 25 m radius used to be the only rule: it left buildings
that the drone only passed 30-90 m away at photos = 0, although hundreds of frames showed them.
Box = [left, top, right, bottom] in % of the image, clipped. Parts from a model are model.part_of(face) groups, sampled
~every 0.25 m over the faces. --merge keeps the entries of other buildings already in --out; --prefix namespaces part
names ("b01/roof").
The summary line gives "photos" = frames that show any part of the building under those rules, and the best GSD seen.
photos = 0 with a best GSD above --max-gsd means the building is only seen from far away: build it as mass only
(fringe), or rerun with a larger --max-gsd.
numpy only.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import ModelError, load_frames, load_model, load_params, load_points, model_world, proj  # noqa: E402

ZS = 4


def sample_face(v, step):
    """points every ~step metres over a planar polygon (fan triangulation)."""
    out = [v]
    for i in range(1, len(v) - 1):
        a, b, c = v[0], v[i], v[i + 1]
        n = int(np.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - a)) / step)) + 1
        for s in range(n + 1):
            for t in range(n + 1 - s):
                out.append((a + (b - a) * s / n + (c - a) * t / n)[None])
    return np.vstack(out)


def zbuffer(f, cloud):
    W, H = f["W"], f["H"]
    zb = np.full((H // ZS + 1, W // ZS + 1), np.inf, np.float32)
    if cloud is None or not len(cloud):
        return zb
    uv, z = proj(f, cloud)
    ok = (z > 0.3) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
    np.minimum.at(zb, ((uv[ok, 1] // ZS).astype(int), (uv[ok, 0] // ZS).astype(int)), z[ok].astype(np.float32))
    return zb


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--model")
    ap.add_argument("--params")
    ap.add_argument("--parts", help="JSON {part: [[x,y,z], ...]} instead of a model")
    ap.add_argument("--points", help="point cloud for occlusion")
    ap.add_argument("--out", required=True)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--prefix", default="")
    ap.add_argument("--max-gsd", type=float, default=0.10, help="largest ground sample distance in m/px (default 0.10)")
    ap.add_argument("--min-px", type=float, default=24.0, help="smallest part box side in px (default 24)")
    ap.add_argument("--max-dist", type=float, default=None, help="optional extra cap on camera distance (m)")
    ap.add_argument("--min-inside", type=float, default=0.6)
    ap.add_argument("--min-vis", type=float, default=0.4)
    ap.add_argument("--step", type=float, default=0.25)
    a = ap.parse_args(argv)
    if bool(a.model) == bool(a.parts):
        print("photo_index: give --model (with --params) or --parts"); return 2
    if a.model:
        M = load_model(a.model)
        Fw, _, _, _ = model_world(M, load_params(M, a.params))
        parts = {}
        for nm, v in Fw:
            parts.setdefault(M.part_of(nm), []).append(sample_face(v, a.step))
        parts = {k: np.vstack(v) for k, v in parts.items()}
    else:
        with open(a.parts, "r", encoding="utf-8") as fh:
            parts = {k: np.asarray(v, float).reshape(-1, 3) for k, v in json.load(fh).items()}
    allp = np.vstack(list(parts.values()))
    cen = allp.mean(0)
    FR = load_frames(a.frames)
    reach = a.max_gsd * max(max(f["fx"], f["fy"]) for f in FR.values())
    if a.max_dist is not None:
        reach = min(reach, a.max_dist)
    cloud = None
    if a.points:
        cloud = load_points(a.points)
        cloud = cloud[np.linalg.norm(cloud[:, :2] - cen[:2], axis=1) < reach + 30]   # occluders for counted frames
    index = {}
    if a.merge and os.path.exists(a.out):
        with open(a.out, "r", encoding="utf-8") as fh:
            index = json.load(fh)
        for k in list(index):
            index[k] = {p: b for p, b in index[k].items() if not (a.prefix and p.startswith(a.prefix))}
    counts = {p: 0 for p in parts}
    photos = 0
    best = (np.inf, "")
    for name, f in FR.items():
        key = os.path.basename(f["file"]) or name
        C = f["c2w"][:3, 3]
        zb = None
        shown = {}
        for part, X in parts.items():
            dist = float(np.linalg.norm(X.mean(0) - C))
            if a.max_dist is not None and dist > a.max_dist:
                continue
            gsd = dist / max(f["fx"], f["fy"])
            uv, z = proj(f, X)
            if (z <= 0.3).mean() > 0.5:
                continue
            W, H = f["W"], f["H"]
            ins = (z > 0.3) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
            if ins.mean() < a.min_inside:
                continue
            q = uv[ins]
            if max(np.ptp(q[:, 0]), np.ptp(q[:, 1])) < a.min_px:
                continue
            best = min(best, (gsd, key))
            if gsd > a.max_gsd:
                continue
            if cloud is not None:
                zb = zbuffer(f, cloud) if zb is None else zb
                ii, jj = (uv[ins, 1] // ZS).astype(int), (uv[ins, 0] // ZS).astype(int)
                vis = zb[ii, jj] >= z[ins] - (0.3 + 0.01 * z[ins])
                if vis.mean() < a.min_vis:
                    continue
            box = [q[:, 0].min() / W, q[:, 1].min() / H, q[:, 0].max() / W, q[:, 1].max() / H]
            shown[a.prefix + part] = [round(float(np.clip(b, 0, 1)) * 100, 1) for b in box]
            counts[part] += 1
        if shown:
            photos += 1
            index.setdefault(key, {}).update(shown)
    index = {k: v for k, v in sorted(index.items()) if v}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=1)
    cap = f", <= {a.max_dist:g} m" if a.max_dist is not None else ""
    seen = f"best GSD {best[0]:.3f} m/px in {best[1]}" if best[1] else "no frame shows any part"
    print(f"photo_index: photos={photos} (frames with GSD <= {a.max_gsd:g} m/px{cap} showing any part; {seen}) -> {a.out}")
    if photos == 0 and best[1]:
        print(f"photo_index: seen only from far away ({seen}): build as mass only (fringe) or raise --max-gsd")
    for p, n in sorted(counts.items()):
        print(f"   {a.prefix}{p:20s} {n} frame(s)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ModelError as exc:   # a malformed model: the message and exit status 1 of a script error
        sys.exit(str(exc))
