#!/usr/bin/env python3
"""room_planes.py - inward floor, ceiling and wall planes from a dense interior cloud.

    room_planes.py --points room.npz --out wiki/r01/planes.json [--seed 0] [--json]

RANSAC planes (the same family as Open3D PointCloud.segment_plane; this file is the numpy fallback
so a scene does not need Open3D). Each plane's normal is flipped to face the cloud centroid, which
for a room is inside the room: floor points up, ceiling points down, walls point inward.
Vertical walls are intersected in inward-normal order to a 2D floor polygon.
A missing floor or ceiling, or a floor polygon that does not close, sets needs_review.
Exit 0 when floor and ceiling are both present, 1 otherwise, 2 usage. numpy.
"""
import argparse
import json
import os
import sys

import numpy as np


def load_points(path):
    if path.endswith(".npy"):
        pts = np.load(path)
    elif path.endswith(".npz"):
        z = np.load(path)
        pts = z["points"] if "points" in z.files else z[z.files[0]]
    else:
        rows = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                t = line.split()
                if len(t) >= 3:
                    try:
                        rows.append([float(t[0]), float(t[1]), float(t[2])])
                    except ValueError:
                        continue
        pts = np.asarray(rows, float)
    pts = np.asarray(pts, float).reshape(-1, 3)
    return pts


def fit_plane(pts):
    c = pts.mean(axis=0)
    _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
    n = vt[-1]
    n = n / (np.linalg.norm(n) or 1.0)
    return n, float(-np.dot(n, c)), c


def ransac_planes(points, iterations=400, thresh=0.02, min_inliers=80, seed=0):
    """Largest leftover plane, repeatedly. Normals are not oriented yet."""
    rng = np.random.default_rng(seed)
    left = np.asarray(points, float).copy()
    planes = []
    while len(left) >= min_inliers:
        best_n = best_mask = None
        best_count = 0
        n_pts = len(left)
        iters = iterations if n_pts < 20000 else max(iterations, 800)
        for _ in range(iters):
            idx = rng.choice(n_pts, 3, replace=False)
            tri = left[idx]
            nrm = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            ln = np.linalg.norm(nrm)
            if ln < 1e-8:
                continue
            nrm = nrm / ln
            d = float(-np.dot(nrm, tri[0]))
            dist = np.abs(left @ nrm + d)
            count = int((dist < thresh).sum())
            if count > best_count:
                best_count = count
                best_n = nrm
                best_mask = dist < thresh
        if best_n is None or best_count < min_inliers:
            break
        inl = left[best_mask]
        nrm, d, c = fit_plane(inl)
        dist = np.abs(left @ nrm + d)
        keep = dist < thresh
        if int(keep.sum()) < min_inliers:
            break
        inl = left[keep]
        nrm, d, c = fit_plane(inl)
        planes.append({"normal": nrm, "d": d, "centroid": inl.mean(0), "inliers": int(len(inl))})
        left = left[~keep]
    return planes


def orient_inward(planes, centroid):
    out = []
    for p in planes:
        n = p["normal"].copy()
        d = p["d"]
        c = p["centroid"]
        if float(np.dot(n, centroid - c)) < 0:
            n = -n
            d = -d
        q = dict(p)
        q["normal"] = n
        q["d"] = d
        out.append(q)
    return out


def classify_planes(planes):
    horiz, walls, other = [], [], []
    for p in planes:
        nz = abs(float(p["normal"][2]))
        if nz >= 0.75:
            horiz.append(p)
        elif nz <= 0.35:
            walls.append(p)
        else:
            other.append(p)
    horiz = sorted(horiz, key=lambda p: float(p["centroid"][2]))
    floor = horiz[0] if horiz else None
    ceiling = horiz[-1] if len(horiz) >= 2 else None
    if floor is not None and ceiling is floor:
        ceiling = None
    return floor, ceiling, walls, other


def _plane_json(p, role):
    n = [round(float(x), 6) for x in p["normal"]]
    return {"role": role, "normal": n, "d": round(float(p["d"]), 6),
            "centroid": [round(float(x), 4) for x in p["centroid"]], "inliers": p["inliers"]}


def floor_polygon(walls):
    """Intersect consecutive vertical walls ordered by inward-normal angle. -> (vertices, closed)."""
    if len(walls) < 3:
        return [], False
    ordered = sorted(walls, key=lambda p: float(np.arctan2(p["normal"][1], p["normal"][0])))
    verts = []
    n = len(ordered)
    for i in range(n):
        a, b = ordered[i], ordered[(i + 1) % n]
        na, nb = np.asarray(a["normal"][:2], float), np.asarray(b["normal"][:2], float)
        # na·x = pa on the floor plane (walls are vertical, so only xy of the inward normal).
        pa, pb = float(np.dot(na, a["centroid"][:2])), float(np.dot(nb, b["centroid"][:2]))
        det = float(na[0] * nb[1] - na[1] * nb[0])
        if abs(det) < 1e-6:
            continue
        x = (pa * nb[1] - pb * na[1]) / det
        y = (na[0] * pb - nb[0] * pa) / det
        verts.append([round(x, 4), round(y, 4)])
    closed = len(verts) >= 3
    return verts, closed


def polygon_area(verts):
    if len(verts) < 3:
        return 0.0
    a = 0.0
    for i, (x, y) in enumerate(verts):
        x2, y2 = verts[(i + 1) % len(verts)]
        a += x * y2 - x2 * y
    return abs(a) * 0.5


def extract(points, iterations=400, thresh=0.02, min_inliers=80, seed=0):
    pts = np.asarray(points, float).reshape(-1, 3)
    raw = ransac_planes(pts, iterations=iterations, thresh=thresh, min_inliers=min_inliers, seed=seed)
    oriented = orient_inward(raw, pts.mean(0))
    floor, ceiling, walls, other = classify_planes(oriented)
    verts, closed = floor_polygon(walls)
    needs = floor is None or ceiling is None or not closed or bool(other)
    reasons = []
    if floor is None:
        reasons.append("no floor plane")
    if ceiling is None:
        reasons.append("no ceiling plane")
    if not closed:
        reasons.append("floor polygon did not close")
    if other:
        reasons.append("%d plane(s) are neither floor, ceiling nor wall" % len(other))
    body = {
        "needs_review": needs,
        "reason": "; ".join(reasons) if reasons else "floor, ceiling and closed wall polygon",
        "floor": _plane_json(floor, "floor") if floor else None,
        "ceiling": _plane_json(ceiling, "ceiling") if ceiling else None,
        "walls": [_plane_json(w, "wall") for w in walls],
        "other": [_plane_json(w, "other") for w in other],
        "floor_polygon_xy": verts,
        "floor_area_m2": round(polygon_area(verts), 4),
    }
    return body


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", required=True)
    ap.add_argument("--out")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--iterations", type=int, default=400)
    ap.add_argument("--thresh", type=float, default=0.02)
    ap.add_argument("--min-inliers", type=int, default=80)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.out and "raw" in os.path.normpath(a.out).split(os.sep):
        print("room_planes: refusing to write under raw/", file=sys.stderr)
        return 2
    body = extract(load_points(a.points), iterations=a.iterations, thresh=a.thresh,
                   min_inliers=a.min_inliers, seed=a.seed)
    text = json.dumps(body, indent=1) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("room_planes: %d walls, floor area %.2f m2, needs_review=%s -> %s"
              % (len(body["walls"]), body["floor_area_m2"], body["needs_review"], a.out))
    if a.json or not a.out:
        sys.stdout.write(text)
    return 1 if body["needs_review"] else 0


if __name__ == "__main__":
    sys.exit(main())
