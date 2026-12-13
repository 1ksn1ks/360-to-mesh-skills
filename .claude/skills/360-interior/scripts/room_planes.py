#!/usr/bin/env python3
"""room_planes.py - inward floor, ceiling and wall planes from a dense interior cloud.

    room_planes.py --points room.npz --out wiki/r01/planes.json
                   [--frames wiki/r01/frames_metric.json] [--up z|cameras|X,Y,Z] [--seed 0] [--json]

RANSAC planes (the same family as Open3D PointCloud.segment_plane; this file is the numpy fallback
so a scene does not need Open3D). Near-coplanar fragments of one wall are merged.

Up. Without GPS the SfM frame has no gravity, so "z is up" is an assumption. --up z (default) trusts
it. Better: level the model first with `colmap model_orientation_aligner`, or pass --up cameras
(the mean camera up of upright frames, OpenCV c2w: up = -y column) or an explicit vector. The
points are rotated so up is +z and every output is in that levelled frame (R_level is recorded).

Inward. Normals face the room: floor up, ceiling down, walls toward the cameras when --frames is
given (camera centres are inside the room), else toward the side of the wall the floor points are on,
else toward the cloud centroid.

Floor polygon. Each wall's inliers are cut into segments along the wall (a gap > --gap splits it).
Segments are ordered by angle around the room (camera centres, else the floor centroid) and
consecutive segments are intersected. That works for convex and L / U-shaped rooms seen from inside.
The polygon is closed only when every corner lies within --corner-tol of a segment end on both
walls, no two consecutive walls are parallel (a missing wall), and the outline does not cross itself.

Needs review: no floor, no ceiling, a polygon that does not close, tilted planes (the cloud is not
levelled), or a ceiling height outside --min-height..--max-height metres (scale not applied, or a
table / shelf taken for the floor). Do not invent the missing plane.
Exit 0 when nothing needs review, 1 otherwise, 2 usage. numpy.
"""
import argparse
import json
import math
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
    pts = np.asarray(pts, float)
    return pts[:, :3].reshape(-1, 3) if pts.ndim == 2 else pts.reshape(-1, 3)


def load_cameras(path):
    """-> (centres (N,3), c2w rotations (N,3,3)) from a frames.json (OpenCV c2w) or nerfstudio transforms."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    cs, rs = [], []
    for fr in data.get("frames") or []:
        if "c2w" in fr:
            m = np.asarray(fr["c2w"], float)
        elif "transform_matrix" in fr:  # OpenGL -> OpenCV
            m = np.asarray(fr["transform_matrix"], float).copy()
            m[:3, 1:3] *= -1.0
        else:
            continue
        cs.append(m[:3, 3])
        rs.append(m[:3, :3])
    return np.asarray(cs, float).reshape(-1, 3), np.asarray(rs, float).reshape(-1, 3, 3)


def rotation_to_z(up):
    """Rotation matrix taking unit vector `up` onto +z (Rodrigues)."""
    u = np.asarray(up, float)
    u = u / (np.linalg.norm(u) or 1.0)
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(u, z)
    s, c = float(np.linalg.norm(v)), float(np.dot(u, z))
    if s < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]]) / s
    return np.eye(3) + s * k + (1 - c) * (k @ k)


def up_from_cameras(rotations):
    """Mean camera up of upright frames. OpenCV: y points down in the image, so up = -c2w[:, 1]."""
    if len(rotations) == 0:
        raise ValueError("--up cameras needs --frames with camera rotations")
    ups = -rotations[:, :, 1]
    m = ups.mean(axis=0)
    n = float(np.linalg.norm(m))
    if n < 0.5:
        raise ValueError("camera up vectors disagree (frames are not upright); level the model or pass --up X,Y,Z")
    return m / n


def fit_plane(pts):
    c = pts.mean(axis=0)
    _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
    n = vt[-1]
    n = n / (np.linalg.norm(n) or 1.0)
    return n, float(-np.dot(n, c)), c


def ransac_planes(points, iterations=400, thresh=0.02, min_inliers=80, seed=0):
    """Largest leftover plane, repeatedly. Normals are not oriented yet. Each plane keeps its inliers."""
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
        planes.append({"normal": nrm, "d": d, "centroid": inl.mean(0), "inliers": int(len(inl)), "points": inl})
        left = left[~keep]
    return planes


def merge_coplanar(planes, angle_deg=5.0, offset=0.06):
    """Join fragments of one surface (noisy walls split into parallel slabs by a tight threshold)."""
    cos_t = math.cos(math.radians(angle_deg))
    out = []
    for p in sorted(planes, key=lambda q: -q["inliers"]):
        for q in out:
            dot = float(np.dot(p["normal"], q["normal"]))
            if abs(dot) < cos_t:
                continue
            # distance of p's centroid to q's plane, and of q's centroid to p's plane
            if abs(float(np.dot(q["normal"], p["centroid"]) + q["d"])) > offset:
                continue
            if abs(float(np.dot(p["normal"], q["centroid"]) + p["d"])) > offset:
                continue
            pts = np.vstack([q["points"], p["points"]])
            n, d, c = fit_plane(pts)
            q.update(normal=n, d=d, centroid=pts.mean(0), inliers=int(len(pts)), points=pts)
            break
        else:
            out.append(dict(p))
    return out


def _flip(p):
    q = dict(p)
    q["normal"] = -p["normal"]
    q["d"] = -p["d"]
    return q


def orient_inward(planes, centroid, cameras=None, floor_xy=None):
    """Floor/ceiling-like planes face the centroid. Walls face the cameras, else the floor side, else the centroid."""
    out = []
    for p in planes:
        n, c = p["normal"], p["centroid"]
        vertical = abs(float(n[2])) <= 0.35
        side = None
        if vertical and cameras is not None and len(cameras):
            s = cameras @ n + p["d"]
            side = float(np.median(s))
        elif vertical and floor_xy is not None and len(floor_xy):
            n2 = np.asarray(n[:2], float)
            n2 = n2 / (np.linalg.norm(n2) or 1.0)
            t2 = np.array([-n2[1], n2[0]])
            along = (p["points"][:, :2] - c[:2]) @ t2
            lo, hi = float(along.min()), float(along.max())
            rel = floor_xy - c[:2]
            a, s = rel @ t2, rel @ n2
            near = (a >= lo) & (a <= hi) & (np.abs(s) < 1.0) & (np.abs(s) > 0.05)
            if int(near.sum()) >= 10:
                side = float(np.sign(s[near]).sum())
        if side is None or side == 0:
            side = float(np.dot(n, centroid - c))
        out.append(_flip(p) if side < 0 else dict(p))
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
    floor = ceiling = None
    if horiz:
        big = max(h["inliers"] for h in horiz)
        main = sorted((h for h in horiz if h["inliers"] >= 0.25 * big), key=lambda p: float(p["centroid"][2]))
        floor = main[0]
        ceiling = main[-1] if len(main) >= 2 else None
    # floor faces up, ceiling faces down, whatever the centroid said
    if floor is not None and floor["normal"][2] < 0:
        floor = _flip(floor)
    if ceiling is not None and ceiling["normal"][2] > 0:
        ceiling = _flip(ceiling)
    return floor, ceiling, walls, other


def _plane_json(p, role):
    n = [round(float(x), 6) for x in p["normal"]]
    return {"role": role, "normal": n, "d": round(float(p["d"]), 6),
            "centroid": [round(float(x), 4) for x in p["centroid"]], "inliers": p["inliers"]}


def wall_segments(walls, gap=0.5, min_len=0.3):
    """Cut each wall's inliers into runs along the wall. -> list of dicts (wall index, line, endpoints)."""
    segs = []
    for wi, w in enumerate(walls):
        n2 = np.asarray(w["normal"][:2], float)
        ln = float(np.linalg.norm(n2))
        if ln < 1e-6:
            continue
        n2 = n2 / ln
        t2 = np.array([-n2[1], n2[0]])
        c2 = np.asarray(w["centroid"][:2], float)
        off = float(np.dot(n2, c2))
        a = np.sort((w["points"][:, :2] - c2) @ t2)
        if len(a) == 0:
            continue
        cuts = np.where(np.diff(a) > gap)[0]
        starts = np.concatenate([[0], cuts + 1])
        ends = np.concatenate([cuts, [len(a) - 1]])
        for s, e in zip(starts, ends):
            lo, hi = float(a[s]), float(a[e])
            if hi - lo < min_len:
                continue
            p0, p1 = c2 + lo * t2, c2 + hi * t2
            segs.append({"wall": wi, "n": n2, "off": off, "p0": p0, "p1": p1, "mid": (p0 + p1) / 2.0})
    return segs


def _cross_intersect(a0, a1, b0, b1):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2 = orient(b0, b1, a0), orient(b0, b1, a1)
    d3, d4 = orient(a0, a1, b0), orient(a0, a1, b1)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def _self_intersects(verts):
    n = len(verts)
    for i in range(n):
        a0, a1 = verts[i], verts[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _cross_intersect(a0, a1, verts[j], verts[(j + 1) % n]):
                return True
    return False


def floor_polygon(walls, ref_xy, gap=0.5, corner_tol=0.5, min_len=0.3):
    """-> (vertices, closed, reasons). Non-convex rooms are fine as long as every wall is seen from ref_xy."""
    reasons = []
    segs = wall_segments(walls, gap=gap, min_len=min_len)
    if len(segs) < 3:
        return [], False, ["fewer than 3 wall segments"]
    ref = np.asarray(ref_xy, float)
    segs.sort(key=lambda s: math.atan2(s["mid"][1] - ref[1], s["mid"][0] - ref[0]))
    # consecutive runs of one plane (a doorway gap in the cloud) are one side of the room
    merged = []
    for s in segs:
        if merged and merged[-1]["wall"] == s["wall"]:
            m = merged[-1]
            t2 = np.array([-m["n"][1], m["n"][0]])
            pts = [m["p0"], m["p1"], s["p0"], s["p1"]]
            ts = [float(np.dot(p, t2)) for p in pts]
            m["p0"], m["p1"] = pts[int(np.argmin(ts))], pts[int(np.argmax(ts))]
            m["mid"] = (m["p0"] + m["p1"]) / 2.0
        else:
            merged.append(dict(s))
    if len(merged) > 1 and merged[0]["wall"] == merged[-1]["wall"]:
        last = merged.pop()
        m = merged[0]
        t2 = np.array([-m["n"][1], m["n"][0]])
        pts = [m["p0"], m["p1"], last["p0"], last["p1"]]
        ts = [float(np.dot(p, t2)) for p in pts]
        m["p0"], m["p1"] = pts[int(np.argmin(ts))], pts[int(np.argmax(ts))]
    if len(merged) < 3:
        return [], False, ["fewer than 3 wall sides"]
    verts = []
    ok = True
    n = len(merged)
    for i in range(n):
        a, b = merged[i], merged[(i + 1) % n]
        na, nb = a["n"], b["n"]
        det = float(na[0] * nb[1] - na[1] * nb[0])
        if abs(det) < 0.17:  # within ~10 deg of parallel: a wall between them was not found
            reasons.append("walls %d and %d are parallel neighbours (a wall between them is missing)" % (a["wall"], b["wall"]))
            ok = False
            continue
        x = (a["off"] * nb[1] - b["off"] * na[1]) / det
        y = (na[0] * b["off"] - nb[0] * a["off"]) / det
        v = np.array([x, y])
        for s in (a, b):
            gap_end = min(float(np.linalg.norm(v - s["p0"])), float(np.linalg.norm(v - s["p1"])))
            if gap_end > corner_tol:
                reasons.append("corner (%.2f, %.2f) is %.2f m from the end of wall %d (> %.2f)"
                               % (x, y, gap_end, s["wall"], corner_tol))
                ok = False
        verts.append([round(float(x), 4), round(float(y), 4)])
    if len(verts) < 3:
        ok = False
    elif ok and _self_intersects([np.asarray(v) for v in verts]):
        reasons.append("floor outline crosses itself")
        ok = False
    return verts, ok, reasons


def polygon_area(verts):
    if len(verts) < 3:
        return 0.0
    a = 0.0
    for i, (x, y) in enumerate(verts):
        x2, y2 = verts[(i + 1) % len(verts)]
        a += x * y2 - x2 * y
    return abs(a) * 0.5


def extract(points, iterations=400, thresh=0.02, min_inliers=80, seed=0, up=None, cameras=None,
            camera_rotations=None, gap=0.5, corner_tol=0.5, min_height=1.8, max_height=8.0):
    """up: None/'z', 'cameras', or a 3-vector. cameras: (N,3) centres in the same frame as points."""
    pts = np.asarray(points, float).reshape(-1, 3)
    cams = None if cameras is None or len(cameras) == 0 else np.asarray(cameras, float).reshape(-1, 3)
    if up is None or (isinstance(up, str) and up == "z"):
        up_vec = np.array([0.0, 0.0, 1.0])
    elif isinstance(up, str) and up == "cameras":
        up_vec = up_from_cameras(np.asarray(camera_rotations if camera_rotations is not None else [], float).reshape(-1, 3, 3))
    else:
        up_vec = np.asarray(up, float).reshape(3)
    R = rotation_to_z(up_vec)
    pts = pts @ R.T
    if cams is not None:
        cams = cams @ R.T

    raw = merge_coplanar(ransac_planes(pts, iterations=iterations, thresh=thresh, min_inliers=min_inliers, seed=seed),
                         offset=max(3 * thresh, 0.03))
    centroid = pts.mean(0)
    horiz = [p for p in raw if abs(float(p["normal"][2])) >= 0.75]
    floor_xy = None
    if horiz:
        lowest = min(horiz, key=lambda p: float(p["centroid"][2]))
        floor_xy = lowest["points"][:, :2]
    oriented = orient_inward(raw, centroid, cameras=cams, floor_xy=floor_xy)
    floor, ceiling, walls, other = classify_planes(oriented)
    if cams is not None:
        ref_xy = cams[:, :2].mean(0)
    elif floor is not None:
        ref_xy = floor["points"][:, :2].mean(0)
    else:
        ref_xy = centroid[:2]
    verts, closed, poly_reasons = floor_polygon(walls, ref_xy, gap=gap, corner_tol=corner_tol)
    height = None
    if floor is not None and ceiling is not None:
        height = float(ceiling["centroid"][2] - floor["centroid"][2])

    reasons = []
    if floor is None:
        reasons.append("no floor plane")
    if ceiling is None:
        reasons.append("no ceiling plane")
    if not closed:
        reasons.append("floor polygon did not close" + (" (" + "; ".join(poly_reasons[:4]) + ")" if poly_reasons else ""))
    if other:
        reasons.append("%d plane(s) are neither floor, ceiling nor wall" % len(other))
        big = sorted(raw, key=lambda p: -p["inliers"])[:3]
        if any(abs(float(p["normal"][2])) > 0.35 and abs(float(p["normal"][2])) < 0.75 for p in big):
            reasons.append("a large plane is tilted: the cloud is probably not levelled "
                           "(colmap model_orientation_aligner, or --up cameras / --up X,Y,Z)")
    if height is not None and not (min_height <= height <= max_height):
        reasons.append("ceiling height %.2f is outside %.1f..%.1f m (scale.json not applied, or furniture taken "
                       "for the floor or ceiling)" % (height, min_height, max_height))
    needs = bool(reasons)
    body = {
        "needs_review": needs,
        "reason": "; ".join(reasons) if reasons else "floor, ceiling and closed wall polygon",
        "up_input": [round(float(x), 6) for x in up_vec / (np.linalg.norm(up_vec) or 1.0)],
        "R_level": [[round(float(x), 6) for x in row] for row in R],
        "frame": "levelled: input points rotated by R_level so up is +z" if not np.allclose(R, np.eye(3)) else "input (z up)",
        "normals_from": "cameras" if cams is not None else ("floor side" if floor_xy is not None else "centroid"),
        "floor": _plane_json(floor, "floor") if floor else None,
        "ceiling": _plane_json(ceiling, "ceiling") if ceiling else None,
        "ceiling_height_m": round(height, 4) if height is not None else None,
        "walls": [_plane_json(w, "wall") for w in walls],
        "other": [_plane_json(w, "other") for w in other],
        "floor_polygon_xy": verts,
        "floor_polygon_closed": closed,
        "floor_area_m2": round(polygon_area(verts), 4) if closed else None,
    }
    return body


def parse_up(text):
    t = (text or "z").strip().lower()
    if t in ("z", "cameras"):
        return t
    vals = [float(x) for x in t.split(",")]
    if len(vals) != 3 or not any(vals):
        raise ValueError("--up is z, cameras or X,Y,Z")
    return vals


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", required=True)
    ap.add_argument("--out")
    ap.add_argument("--frames", help="frames.json in the same (scaled) frame as the points: cameras orient the walls")
    ap.add_argument("--up", default="z", help="z (default), cameras, or X,Y,Z")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--iterations", type=int, default=400)
    ap.add_argument("--thresh", type=float, default=0.02, help="plane inlier distance (m after scale_ref)")
    ap.add_argument("--min-inliers", type=int, default=80)
    ap.add_argument("--gap", type=float, default=0.5, help="a gap along a wall longer than this splits it (m)")
    ap.add_argument("--corner-tol", type=float, default=0.5, help="corner to wall-end distance (m)")
    ap.add_argument("--min-height", type=float, default=1.8)
    ap.add_argument("--max-height", type=float, default=8.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.out and "raw" in os.path.normpath(a.out).split(os.sep):
        print("room_planes: refusing to write under raw/", file=sys.stderr)
        return 2
    try:
        up = parse_up(a.up)
    except ValueError as exc:
        print("room_planes: %s" % exc, file=sys.stderr)
        return 2
    cams = rots = None
    if a.frames:
        cams, rots = load_cameras(a.frames)
    elif up == "cameras":
        print("room_planes: --up cameras needs --frames", file=sys.stderr)
        return 2
    try:
        body = extract(load_points(a.points), iterations=a.iterations, thresh=a.thresh, min_inliers=a.min_inliers,
                       seed=a.seed, up=up, cameras=cams, camera_rotations=rots, gap=a.gap, corner_tol=a.corner_tol,
                       min_height=a.min_height, max_height=a.max_height)
    except ValueError as exc:
        print("room_planes: %s" % exc, file=sys.stderr)
        return 2
    text = json.dumps(body, indent=1) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        area = body["floor_area_m2"]
        print("room_planes: %d walls, floor area %s m2, needs_review=%s -> %s"
              % (len(body["walls"]), "%.2f" % area if area is not None else "n/a", body["needs_review"], a.out))
    if a.json or not a.out:
        sys.stdout.write(text)
    return 1 if body["needs_review"] else 0


if __name__ == "__main__":
    sys.exit(main())
