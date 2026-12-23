#!/usr/bin/env python3
"""line_edges.py - model edges and photo lines on every critic view.

Photo lines are 3D lines: LIMAP segments seen in at least two views (a file under raw/reconstruction/) or, failing
that, straight photo lines found at LINE_PX_M per pixel and intersected across the solved cameras. The detector is
OpenCV's LineSegmentDetector in imgproc (restored in 4.5.4; the NFA code is MIT, OpenCV is Apache-2.0), or
cv2.ximgproc.createFastLineDetector when only the contrib module has one. LIMAP is not shipped; only its file is read.

A line needs MIN_SUPPORT camera positions and at most one expected chance match; every photo line votes for one 3D line
only. It counts for the object when it touches the model or a chain of lines that does, so a missing part counts and a
neighbour that stands apart does not. It is unexplained when, over the shortest length that counts, it follows no model
edge, lies in no model face (tile courses, siding, wall shadows) and is not on the ground, and is more than 4 px from
the model edges in the median camera.

PASS needs no unexplained line AND photo lines along MIN_CONFIRMED of the model's own edges. With fewer, a missing part
could stay unseen too: "not tested" (lines_ok None), never a pass (docs/research/honest-checks.md B3). edge_gate_mode
warn records lines and "not tested" and does not fail the gate; block does. A missing camera, photo or overlay image is
always "no edge overlay".
An outline-fit model, params or camera file that will not load is an infra_error
(docs/research/model-load-infra-error.md): the report carries the reason, the gate cannot pass, and the caller must not
send the building to repair or change its status.

Dense captures: at most view_budget.VIEW_BUDGET (24) views are audited, spread over 30 deg azimuth sectors;
frames that cannot see the model are dropped before any image is read; pairs with no baseline are not
triangulated. The report records views_total and views_budget (docs/research/line-edges-view-budget.md).

    line_edges.py --building wiki/b01 [--mode warn|block] [--limap FILE]
Exit 0 when the gate does not fail, 1 on a hard fail or a block-mode miss, 2 on usage.
"""
import json
import math
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import ground_z, load_frames, load_model, load_params, proj  # noqa: E402
import view_budget  # noqa: E402

NO_OVERLAY = "no edge overlay"
INFRA_ERROR = "infra_error"
NOT_TESTED = "line check not tested"
DEM_NOT_RUN = "line-edge dem: roof-height check not run (no usable height cloud: survey/dem.npz)"
DEM_MIN_POINTS = 10
CREASE_DEG = 25.0
FACE_TOL = 0.20          # metres: on a face, with room for a few centimetres of triangulation noise
NEAR_M = 0.30            # gutters / fascias parallel to an edge
MIN_LENGTH_M = 1.0
LENGTH_FRAC = 0.10
PX_SLACK = 4.0           # outline-fit tolerance: 4 px is not a new edge
BBOX_MARGIN = 0.5
PARALLEL_DEG = 15.0
GROUND_M = 0.40          # a level line this close to the ground is on it: kerbs, grass, the plane of ground.json
DEM_STEP_M = 0.5
DEM_AREA_M2 = 4.0
MIN_SUPPORT = 4          # camera positions that must show a triangulated line (LIMAP's rule, view_budget.py)
LINE_PX_M = NEAR_M / 3   # metres per pixel the photo lines are looked for at: tile ends and leaves cut a sharper edge up
SEG_PX = 10.0            # shortest photo line: MIN_LENGTH_M at that scale
ON_PX = 1.5              # a photo line runs along an edge when it stays this close: half of NEAR_M at that scale
PARTNERS = 10            # views each view is intersected with: 75 deg to each side with 24 around, a level edge needs 60
BOX_EDGES = 5            # edges a missing part shows at least: a box against a wall, 3 on top and 2 upright
MIN_CONFIRMED = 1.0 - 0.05 ** (1.0 / BOX_EDGES)      # 0.45: then one of them is found with 95 % probability
RED, CYAN, MAGENTA = (0, 0, 255), (255, 255, 0), (255, 0, 255)


def log_view(view, log=print):
    """One line per view: whether the overlay was drawn, and the three line counts."""
    name = view.get("frame") or "-"
    if view.get("overlay") != "drawn":
        log(f"line_edges: {name} overlay=missing model=0 photo=0 unmatched=0 {NO_OVERLAY}")
        return
    log(f"line_edges: {name} overlay=drawn model={int(view.get('model_lines') or 0)} "
        f"photo={int(view.get('photo_lines') or 0)} unmatched={int(view.get('unmatched_lines') or 0)}")


# ----------------------------------------------------------------------------- geometry
def _normal(poly):
    p = np.asarray(poly, float)
    if len(p) < 3:
        return None
    n = np.cross(p, np.roll(p, -1, axis=0)).sum(0)
    L = np.linalg.norm(n)
    if L < 1e-10:
        return None
    return n / L


def feature_edges(faces, crease_deg=CREASE_DEG):
    """Boundary edges, plus edges whose faces meet by more than crease_deg. Coplanar splits drop out."""
    buckets = {}
    for name, poly in faces:
        p = np.asarray(poly, float)
        n = _normal(p)
        if n is None:
            continue
        for i in range(len(p)):
            a, b = p[i], p[(i + 1) % len(p)]
            ka, kb = tuple(np.round(a, 3)), tuple(np.round(b, 3))
            if ka == kb:
                continue
            key = (ka, kb) if ka < kb else (kb, ka)
            buckets.setdefault(key, []).append((n, a, b))
    out = []
    for i, uses in enumerate(buckets.values()):
        if len(uses) == 1:
            out.append((uses[0][1], uses[0][2]))
            continue
        keep = False
        for j in range(len(uses)):
            for k in range(j + 1, len(uses)):
                ang = np.degrees(np.arccos(np.clip(abs(np.dot(uses[j][0], uses[k][0])), 0.0, 1.0)))
                # abs(dot) makes a flipped winding still coplanar at 0
                if ang >= crease_deg:
                    keep = True
        if keep:
            out.append((uses[0][1], uses[0][2]))
    return out


def _plane(poly):
    n = _normal(poly)
    if n is None:
        return None
    p = np.asarray(poly, float)
    return n, float(np.dot(n, p[0])), p


def _in_poly(point, poly, normal, tol):
    axis = int(np.argmax(np.abs(normal)))
    dims = [i for i in range(3) if i != axis]
    contour = np.asarray(poly[:, dims], np.float32)
    pt = (float(point[dims[0]]), float(point[dims[1]]))
    return cv2.pointPolygonTest(contour, pt, True) >= -tol


def planes_of(polys):
    """The faces as on_face wants them: computed once for many lines."""
    return [q for q in map(_plane, polys) if q is not None]


def on_face(A, B, planes, tol=FACE_TOL, inside=-FACE_TOL):
    """True when the segment lies in a model face (tile course, siding, shadow on a wall). planes: planes_of(...).
    `inside`: how far from the rim of the face its middle must be."""
    middle = (A + B) * 0.5
    ends = np.array([A, B])                                  # the middle of a line is never farther out than its ends
    return any(np.abs(ends @ n - d).max() <= tol and _in_poly(middle, p, n, -inside) for n, d, p in planes)


def _pts_seg_dist(P, S):
    """Points P (n, 2) against 2D segments S (m, 4) -> (n, m) distances. Same rule as _seg_dist_point."""
    P = np.asarray(P, float).reshape(-1, 2)
    S = np.asarray(S, float).reshape(-1, 4)
    a, ab = S[:, :2], S[:, 2:] - S[:, :2]
    L2 = np.einsum("ij,ij->i", ab, ab)
    ap = P[:, None, :] - a[None, :, :]
    t = np.einsum("nmj,mj->nm", ap, ab) / np.where(L2 > 1e-12, L2, 1.0)
    t = np.where(L2[None, :] > 1e-12, np.clip(t, 0.0, 1.0), 0.0)
    near = a[None, :, :] + t[..., None] * ab[None, :, :]
    return np.linalg.norm(P[:, None, :] - near, axis=2)


def _edge_proj(edges, frame):
    """Model edges with both ends at depth >= 0.3 in this camera, as (m, 4) pixel segments."""
    if not edges:
        return np.zeros((0, 4))
    E = np.asarray([[np.asarray(C, float), np.asarray(D, float)] for C, D in edges], float).reshape(-1, 2, 3)
    uv, z = proj(frame, E.reshape(-1, 3))
    uv, z = np.asarray(uv).reshape(-1, 2, 2), np.asarray(z).reshape(-1, 2)
    ok = (z >= 0.3).all(axis=1)
    return uv[ok].reshape(-1, 4)


def _seg_dist_point(p, A, B):
    ab = B - A
    L2 = float(np.dot(ab, ab))
    if L2 < 1e-12:
        return float(np.linalg.norm(p - A)), 0.0
    t = float(np.clip(np.dot(p - A, ab) / L2, 0.0, 1.0))
    return float(np.linalg.norm(p - (A + t * ab))), t


def edge_relation(A, B, edges):
    """(metres to the nearest model edge, True if some edge is parallel and within NEAR_M)."""
    if not edges:
        return 1e9, False
    direction = B - A
    L = np.linalg.norm(direction) + 1e-12
    u = direction / L
    samples = [A, (A + B) * 0.5, B]
    best, parallel = 1e9, False
    for C, D in edges:
        e = D - C
        el = np.linalg.norm(e) + 1e-12
        ang = np.degrees(np.arccos(np.clip(abs(float(np.dot(u, e / el))), 0.0, 1.0)))
        dist = min(_seg_dist_point(s, C, D)[0] for s in samples)
        # also the edge's samples against this line, so a short gutter sees a long eave
        dist = min(dist, min(_seg_dist_point(C, A, B)[0], _seg_dist_point(D, A, B)[0],
                             _seg_dist_point((C + D) * 0.5, A, B)[0]))
        best = min(best, dist)
        if ang <= PARALLEL_DEG and dist <= NEAR_M:
            parallel = True
    return best, parallel


def _explained(A, B, edges, planes, near, n=21):
    """bool per sample of the line: a parallel model edge within `near`, or a model face, is at this place."""
    P = A + (B - A) * ((np.arange(n) + 0.5) / n)[:, None]
    u = (B - A) / max(np.linalg.norm(B - A), 1e-12)
    ok = np.zeros(n, bool)
    for C, D in edges:
        C, e = np.asarray(C, float), np.asarray(D, float) - np.asarray(C, float)
        L = max(float(np.linalg.norm(e)), 1e-12)
        if np.degrees(np.arccos(np.clip(abs(float(u @ e)) / L, 0.0, 1.0))) <= PARALLEL_DEG:
            t = np.clip((P - C) @ e / L ** 2, 0.0, 1.0)[:, None]
            ok |= np.linalg.norm(P - (C + t * e), axis=1) <= near
    h = u * 0.5 * np.linalg.norm(B - A) / n
    for i in np.flatnonzero(~ok):
        ok[i] = on_face(P[i] - h, P[i] + h, planes)
    return ok


def _ground_at(ground, p):
    """Height of the ground under the point p. ground: one height, or the plane of ground.json."""
    return float(ground_z(ground, p[0], p[1]) if isinstance(ground, dict) else ground)


def on_terrain(A, B, ground, edges):
    """A line that lies on the ground and does not run along the model: a path, a kerb, a cast shadow. A shadow starts
    at the foot of the object that casts it and a path at its door, so most of the line counts, not its nearest end."""
    A, B = np.asarray(A, float), np.asarray(B, float)
    over = [float(p[2]) - _ground_at(ground, p) for p in (A, B)]
    if max(abs(over[0]), abs(over[1])) > GROUND_M or abs(over[0] - over[1]) > 0.35:
        return False
    gap = [min((_seg_dist_point(p, C, D)[0] for C, D in edges), default=1e9)
           for p in A + (B - A) * np.linspace(0.0, 1.0, 9)[:, None]]
    return float(np.median(gap)) >= NEAR_M


def inside_volume(A, B, bb0, bb1, margin=BBOX_MARGIN):
    """The whole segment, not just its middle. A fence or a wire in front sticks out."""
    A, B = np.asarray(A, float), np.asarray(B, float)
    lo, hi = bb0 - margin, bb1 + margin
    for p in (A, B, (A + B) * 0.5):
        if not (np.all(p >= lo) and np.all(p <= hi)):
            return False
    return True


def object_lines(lines, faces, ground=None, edges=(), reach=BBOX_MARGIN):
    """bool per line: it belongs to the object. Inside the model's box or above it (a tower), or joined to the model:
    within `reach` of a model face or of a line that is already joined. So a whole missing volume counts (its lines
    touch the model or each other), and a neighbour that stands apart does not. Ground lines join nothing."""
    from scipy.spatial import cKDTree
    from sil_ref import surface_samples
    n = len(lines)
    ok = np.zeros(n, bool)
    if not n:
        return ok
    bb0, bb1 = building_bounds(faces)
    t = np.linspace(0.0, 1.0, 9)[:, None]
    P = [np.asarray(ln["a"], float) * (1 - t) + np.asarray(ln["b"], float) * t for ln in lines]
    low = np.array([ground is not None and on_terrain(ln["a"], ln["b"], ground, edges) for ln in lines])
    ok = np.array([inside_volume(ln["a"], ln["b"], bb0, np.r_[bb1[:2], np.inf]) for ln in lines])
    surf = cKDTree(surface_samples(faces, 0.2 * reach))
    ok |= ~low & np.array([surf.query(p)[0].min() <= reach for p in P])
    todo = [i for i in np.flatnonzero(ok) if not low[i]]
    while todo:
        i = todo.pop()
        A, B = P[i][0], P[i][-1]
        ab = B - A
        L2 = max(float(ab @ ab), 1e-12)
        for j in np.flatnonzero(~ok & ~low):
            s = np.clip((P[j] - A) @ ab / L2, 0.0, 1.0)[:, None]
            if np.linalg.norm(P[j] - (A + s * ab), axis=1).min() <= reach:
                ok[j] = True
                todo.append(j)
    return ok


def building_bounds(faces):
    pts = np.vstack([np.asarray(p, float) for _n, p in faces])
    return pts.min(0), pts.max(0)


def unexplained(lines, edges, faces, ground, gsd, frames=None):
    """lines: list of {a, b, frames?, px?}. ground: a height or the plane of ground.json. Returns those that fail the
    metric tests."""
    bb0, bb1 = building_bounds(faces)
    longest = float(np.max(bb1 - bb0))
    length_cut = max(MIN_LENGTH_M, LENGTH_FRAC * longest)
    dist_cut = max(NEAR_M, 2.0 * float(gsd))
    projected = [(f, _edge_proj(edges, f)) for f in frames] if frames else None
    bad = []
    mine = object_lines(lines, faces, ground, edges)
    planes = planes_of(p for _n, p in faces)
    for ln, own in zip(lines, mine):
        ln["_own"] = bool(own)
        if not own:
            continue
        A, B = np.asarray(ln["a"], float), np.asarray(ln["b"], float)
        if on_terrain(A, B, ground, edges):
            continue
        length = float(np.linalg.norm(B - A))
        if length < length_cut or on_face(A, B, planes):
            continue
        seen = [q for q in projected or [] if not ln.get("frames") or q[0].get("name") in ln["frames"]] or projected
        if frames and _pixel_gap(A, B, edges, frames, seen) <= PX_SLACK:
            continue
        # only the length that runs along a model edge or in a model face is explained: touching one is not enough
        new = length * float(np.mean(~_explained(A, B, edges, planes, dist_cut)))
        if new < length_cut:
            continue
        dist, _parallel = edge_relation(A, B, edges)
        ln["_bad"] = True
        item = {k: v for k, v in ln.items() if k not in ("_bad", "_own")}
        item.update(a=[round(float(x), 3) for x in A], b=[round(float(x), 3) for x in B],
                    length_m=round(length, 2), dist_m=round(dist, 2))
        bad.append(item)
    return bad


def _pixel_gap(A, B, edges, frames, projected=None):
    """Median image distance to the nearest model edge, median over the cameras that show the line.

    One sample kissing a corner is not a 4 px alignment of the whole line, and one camera is not either: an edge
    that is off along the viewing direction of one camera has no gap there. `projected` is
    [(frame, _edge_proj(edges, frame))], computed once per frame by the caller.
    """
    gaps = []
    A, B = np.asarray(A, float), np.asarray(B, float)
    samples = np.vstack([A * (1.0 - t) + B * t for t in (0.2, 0.5, 0.8)])
    if projected is None:
        projected = [(f, _edge_proj(edges, f)) for f in frames or []]
    for f, segs in projected:
        uv, z = proj(f, samples)
        if np.any(np.asarray(z).reshape(-1) < 0.3):
            continue
        if len(segs):
            near = _pts_seg_dist(np.asarray(uv).reshape(-1, 2), segs).min(axis=1)
        else:
            near = np.full(3, 1e9)
        gaps.append(float(np.median(near)))
    return float(np.median(gaps)) if gaps else 1e9


def line_message(ln):
    frames = ",".join(str(x) for x in (ln.get("frames") or []) if x) or str(ln.get("frame") or "")
    a, b = ln["a"], ln["b"]
    px = ""
    if ln.get("px"):
        x1, y1, x2, y2 = ln["px"]
        px = f" photo px ({x1:.0f},{y1:.0f})-({x2:.0f},{y2:.0f})"
    return (f"line-edge {frames}: unexplained ({a[0]:.2f},{a[1]:.2f},{a[2]:.2f})-"
            f"({b[0]:.2f},{b[1]:.2f},{b[2]:.2f}) length {ln['length_m']:.2f} m, "
            f"{ln['dist_m']:.2f} m from the model.{px} Explain with geometry "
            f"(roof step, parapet, second volume, dormer) or state why it is not geometry "
            f"(shadow, stain, open door).")


# ----------------------------------------------------------------------------- cameras, detect, triangulate
def _gsd(frame, depth):
    return float(depth) / max(float(frame["fx"]), 1e-6)


def detect_segments(gray):
    """(detector name, Nx4 float x1,y1,x2,y2). LSD, else FastLineDetector. No detector -> none."""
    raw, name = None, "none"
    if hasattr(cv2, "createLineSegmentDetector"):
        det = cv2.createLineSegmentDetector(getattr(cv2, "LSD_REFINE_STD", 1))
        got = det.detect(gray)
        raw = got[0] if isinstance(got, tuple) else got
        name = "opencv-lsd"
    elif hasattr(cv2, "ximgproc") and hasattr(cv2.ximgproc, "createFastLineDetector"):
        raw = cv2.ximgproc.createFastLineDetector().detect(gray)
        name = "opencv-fld"
    if raw is None:
        return name, np.zeros((0, 4))
    return name, np.asarray(raw, float).reshape(-1, 4)


def line_picture(gray, cam, gsd, box):
    """The photo around the object at LINE_PX_M per pixel (never enlarged), and the camera of that picture."""
    x0, y0, x1, y1 = box
    pic = gray[y0:y1, x0:x1]
    s = min(1.0, gsd / LINE_PX_M)
    if s < 1.0:
        pic = cv2.resize(pic, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    sx, sy = pic.shape[1] / (x1 - x0), pic.shape[0] / (y1 - y0)
    return pic, dict(cam, fx=cam["fx"] * sx, fy=cam["fy"] * sy, W=pic.shape[1], H=pic.shape[0],
                     cx=(cam["cx"] - x0 + 0.5) * sx - 0.5, cy=(cam["cy"] - y0 + 0.5) * sy - 0.5)


def _px_len(segs):
    return np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])


def photo_segments(pic, min_px=SEG_PX):
    """(detector name, the straight photo lines of at least min_px). The pieces of one edge are joined first."""
    name, segs = detect_segments(pic)
    segs = _join_pieces(segs[_px_len(segs) >= 0.5 * SEG_PX], min_px)
    return name, segs[_px_len(segs) >= min_px]


def _join_pieces(segs, gap_px):
    """A detector cuts one straight edge into pieces, at other places in every photo. Pieces on one straight line
    (both ends within ON_PX of it) with a gap under the shortest line that counts become one, longest first."""
    S = np.asarray(segs, float).reshape(-1, 4).copy()
    alive = np.ones(len(S), bool)
    for i in np.argsort(-_px_len(S), kind="stable"):
        while alive[i]:
            a = S[i]
            L = float(np.hypot(*(a[2:] - a[:2])))
            d = (a[2:] - a[:2]) / max(L, 1e-9)
            P = S.reshape(-1, 2, 2) - a[:2]
            t = P @ d
            gap = np.maximum(t.min(1) - L, -t.max(1))
            gap[~alive | (np.abs(P @ np.array([-d[1], d[0]])).max(1) > ON_PX)] = np.inf
            gap[i] = np.inf
            k = int(gap.argmin())
            if gap[k] > gap_px:
                break
            ends = np.vstack([a.reshape(2, 2), S[k].reshape(2, 2)])
            q = (ends - a[:2]) @ d
            S[i] = np.r_[ends[q.argmin()], ends[q.argmax()]]
            alive[k] = False
    return S[alive]


def _centre(frame):
    if frame.get("c2w") is not None:
        return np.asarray(frame["c2w"], float)[:3, 3]
    w2c = np.asarray(frame["w2c"], float)
    return -w2c[:3, :3].T @ w2c[:3, 3]


def _planes(view):
    """Camera centre, the rays through both ends of every photo line, and the normal of the plane they span."""
    segs = np.asarray(view["segs"], float).reshape(-1, 4)
    r1, r2 = _ray(view["frame"], segs[:, :2]), _ray(view["frame"], segs[:, 2:])
    n = np.cross(r1, r2)
    return _centre(view["frame"]), r1, r2, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def _pair_lines(a, b, lo, hi, cut_m):
    """3D lines two views allow: a photo line and its camera span a plane, and two planes meet in a line. The ends of a
    photo line are not matched (a detector cuts an edge elsewhere in every photo): the stretch that both show counts,
    when it is at least half of the shorter one. Of it, the part inside lo..hi, at least half of the shortest line that
    counts. -> (A, B, index in a, index in b)."""
    (Ca, a1, a2, na), (Cb, b1, b2, nb) = a, b
    d = np.cross(na[:, None], nb[None])
    sin = np.linalg.norm(d, axis=2)
    i, j = np.nonzero(sin >= math.sin(math.radians(PARALLEL_DEG)))
    d = d[i, j] / sin[i, j][:, None]
    m = np.cross(d, na[i])                                   # in plane a, across the line
    X = Ca + (nb[j] @ (Cb - Ca) / np.einsum("ij,ij->i", nb[j], m))[:, None] * m

    def on_line(C, r):                                       # where the ray C + s r meets the line X + t d
        w = C - X
        rd, wr, wd = (np.einsum("ij,ij->i", p, q) for p, q in ((r, d), (w, r), (w, d)))
        s = (rd * wd - wr) / np.maximum(1.0 - rd ** 2, 1e-9)
        return wd + s * rd, s
    (p1, s1), (p2, s2) = on_line(Ca, a1[i]), on_line(Ca, a2[i])
    (q1, s3), (q2, s4) = on_line(Cb, b1[j]), on_line(Cb, b2[j])
    t0 = np.maximum(np.minimum(p1, p2), np.minimum(q1, q2))
    t1 = np.minimum(np.maximum(p1, p2), np.maximum(q1, q2))
    ok = (t1 - t0 >= 0.5 * np.minimum(np.abs(p1 - p2), np.abs(q1 - q2))) \
        & (np.minimum(np.minimum(s1, s2), np.minimum(s3, s4)) > 0.3)
    step = np.where(np.abs(d) < 1e-9, 1e-9, d)
    e0, e1 = (lo - X) / step, (hi - X) / step
    t0, t1 = np.maximum(t0, np.minimum(e0, e1).max(1)), np.minimum(t1, np.maximum(e0, e1).min(1))
    ok &= t1 - t0 >= 0.5 * cut_m
    return (X + t0[:, None] * d)[ok], (X + t1[:, None] * d)[ok], i[ok], j[ok]


def _places(cams):
    """Camera position of every view, as a number. The views of one panorama share one."""
    out, spots = [], []
    for f in cams:
        C = _centre(f)
        k = next((k for k, D in enumerate(spots) if np.linalg.norm(C - D) < view_budget.SAME_CENTRE_M), len(spots))
        if k == len(spots):
            spots.append(C)
        out.append(k)
    return np.array(out, int)


def _partners(centres, target):
    """Pairs of views: every view with the PARTNERS views nearest in direction that are not in the same direction."""
    u = np.array([c - target for c in centres])
    u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-9)
    ang = np.degrees(np.arccos(np.clip(u @ u.T, -1.0, 1.0)))
    ang[ang < 0.5 * PARALLEL_DEG] = np.inf
    return sorted({(min(i, int(j)), max(i, int(j))) for i, row in enumerate(ang)
                   for j in np.argsort(row, kind="stable")[:PARTNERS] if np.isfinite(row[j])})


def triangulate_matches(per_view, lo, hi, cut_m=MIN_LENGTH_M):
    """Photo lines -> 3D lines that MIN_SUPPORT camera positions show, inside the box lo..hi.
    per_view: [{name, frame, segs Nx4}].

    Every pair of photo lines of two views gives a candidate (_pair_lines); _vote keeps the ones enough cameras show.
    Views of one panorama share a centre: no depth between them, and one position. Fewer positions than MIN_SUPPORT
    can verify nothing: no lines.
    """
    place = _places([v["frame"] for v in per_view])
    if len(set(place)) < MIN_SUPPORT:
        return []
    planes = [_planes(v) for v in per_view]
    A, B, own = [], [], []
    for i, j in _partners([p[0] for p in planes], 0.5 * (np.asarray(lo, float) + np.asarray(hi, float))):
        if place[i] == place[j] or not len(per_view[i]["segs"]) or not len(per_view[j]["segs"]):
            continue
        a, b, s, t = _pair_lines(planes[i], planes[j], lo, hi, cut_m)
        A.append(a)
        B.append(b)
        own.append(np.stack([np.full(len(s), i), s, np.full(len(s), j), t], 1))
    if not A or not sum(map(len, A)):
        return []
    return _vote(np.vstack(A), np.vstack(B), np.vstack(own), per_view, place)


def _vote(A, B, own, per_view, place):
    """The candidates that enough cameras show. Every photo line votes for ONE 3D line: the candidate with the most
    camera positions takes its photo lines first. The two photo lines a candidate comes from always agree, so only the
    others are evidence: a line stays when at most one line of all candidates would get that many votes by luck. The
    same line comes from many pairs of its photo lines: it counts once."""
    n = len(A)
    seg, seen = np.array([_photo_line(A, B, v) for v in per_view]).transpose(1, 2, 0)
    pairs = set(map(tuple, own.tolist()))

    def positions(row):
        return len(set(place[row]))
    order = np.lexsort((-np.linalg.norm(B - A, axis=1), -(seg >= 0).sum(1)))         # most cameras, then the longest
    used = [np.zeros(len(v["segs"]), bool) for v in per_view]
    out = []
    for c in order:
        row = seg[c].copy()
        if (row >= 0).sum() < MIN_SUPPORT:
            break
        for k in np.flatnonzero(row >= 0):
            if used[k][row[k]]:
                row[k] = -1
        k, N = positions(row >= 0), positions(seen[c] > 0)
        if k < MIN_SUPPORT:
            continue
        free = int(row[own[c, 0]] >= 0) + int(row[own[c, 2]] >= 0)
        mine = [(int(k), int(row[k])) for k in np.flatnonzero(row >= 0)]
        same = max(1, sum(a + b in pairs for i, a in enumerate(mine) for b in mine[i + 1:]))
        if n * _luck(k - free, N - free, 1.0 / (len(ASIDE_PX) * N + 1.0)) > same \
                or n * _luck(k - free, N - free, _chance(A[c], B[c], per_view)) > same:
            continue
        ks = np.flatnonzero(row >= 0)
        ends = _refit(A[c], B[c], [(per_view[k]["frame"], per_view[k]["segs"][row[k]]) for k in ks])
        if ends is None:
            continue
        ends = _extent(*ends, per_view, ks)
        for k in ks:                             # both edges of a painted stroke or a thin lath are this one line
            used[k] |= _along(ends[0], ends[1], per_view[k])
            used[k][row[k]] = True
        out.append({"a": ends[0], "b": ends[1], "frames": [per_view[k]["name"] for k in ks]})
    return out


def _luck(k, n, p):
    """Probability of k or more hits in n tries with chance p."""
    return sum(math.comb(n, j) * p ** j * (1 - p) ** (n - j) for j in range(max(k, 0), n + 1))


ASIDE_PX = np.array([-24, -20, -16, -12, -8, -4, 4, 8, 12, 16, 20, 24], float)


def _chance(A, B, per_view):
    """How often a camera shows a photo line at a place like this by luck: measured on copies of the line moved 4 to 24 px
    aside. Many parallel lines (planks, courses) raise it."""
    hits = tries = 0
    for v in per_view:
        ua, ub, ok = _image_line(A[None], B[None], v["frame"])
        if not ok[0]:
            continue
        d = (ub[0] - ua[0]) / np.linalg.norm(ub[0] - ua[0])
        off = ASIDE_PX[:, None] * np.array([-d[1], d[0]])
        hits += int((_along_segment(ua + off, ub + off, v["segs"]) >= 0).sum())
        tries += len(off)
    return (hits + 1.0) / (tries + 1.0)


def _image_line(A, B, frame):
    """Both ends of the 3D lines in the picture, and whether the camera can show them (in view, SEG_PX or longer)."""
    ua, za = proj(frame, A)
    ub, zb = proj(frame, B)
    uv, lim = np.stack([ua, ub], 1), np.array([frame["W"], frame["H"]], float)
    return ua, ub, (za > 0.3) & (zb > 0.3) & np.all((uv >= 2) & (uv <= lim - 2), axis=(1, 2)) \
        & (np.linalg.norm(ub - ua, axis=1) >= SEG_PX)


def _photo_line(A, B, view):
    """Per 3D line: (the photo line that runs along it or -1, 1 when the camera can show it)."""
    ua, ub, ok = _image_line(A, B, view["frame"])
    out = np.full(len(A), -1)
    out[ok] = _along_segment(ua[ok], ub[ok], view["segs"])
    return out, ok.astype(int)


def _along_segment(ua, ub, segs):
    """Per image line ua-ub: index of the nearest photo line that runs along at least half of it within ON_PX, or -1."""
    out = np.full(len(ua), -1)
    segs = np.asarray(segs, np.float32).reshape(-1, 4)
    if not len(segs) or not len(ua):
        return out
    d = (ub - ua).astype(np.float32)
    L = np.linalg.norm(d, axis=1)
    d /= L[:, None]
    e = segs[:, 2:] - segs[:, :2]
    size = np.linalg.norm(e, axis=1)
    turn = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
    seg_turn = np.degrees(np.arctan2(e[:, 1], e[:, 0])) % 180.0
    sector = np.minimum(turn // PARALLEL_DEG, 180.0 / PARALLEL_DEG - 1)
    for k in np.unique(sector):                              # only photo lines of about the same direction can match
        near = np.flatnonzero(np.abs((seg_turn - (k + 0.5) * PARALLEL_DEG + 90.0) % 180.0 - 90.0) <= 1.5 * PARALLEL_DEG)
        rows = np.flatnonzero(sector == k)
        for i in (rows[c:c + 4000] for c in range(0, len(rows) if len(near) else 0, 4000)):
            out[i] = _nearest_along(ua[i].astype(np.float32), d[i], L[i, None], segs[near], size[near], near)
    return out


def _nearest_along(a, d, L, segs, size, index):
    """_along_segment for lines (start a, unit direction d, length L) against these photo lines."""
    P, Q = segs[:, :2], segs[:, 2:]
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    ad, an = (a * d).sum(1, keepdims=True), (a * nrm).sum(1, keepdims=True)
    t1, t2, o1, o2 = d @ P.T - ad, d @ Q.T - ad, nrm @ P.T - an, nrm @ Q.T - an
    ok = np.abs(t2 - t1) >= math.cos(math.radians(PARALLEL_DEG)) * size
    lo, hi = np.maximum(np.minimum(t1, t2), 0.0), np.minimum(np.maximum(t1, t2), L)
    ok &= hi - lo >= 0.5 * L
    k = (o2 - o1) / np.where(ok, t2 - t1, 1.0)
    off = np.maximum(np.abs(o1 + k * (lo - t1)), np.abs(o1 + k * (hi - t1)))
    off[~ok | (off > ON_PX)] = np.inf
    best = off.argmin(1)
    return np.where(np.isfinite(off[np.arange(len(best)), best]), index[best], -1)


def _refit(A, B, votes, sigma_px=1.0):
    """The line that fits all its photo segments. A photo segment and its camera span a plane, and the line lies in all
    of them: least squares of the pixel distance, each end moved across the line only. None when the cameras cannot
    place it: two standard errors (at 1 px per photo line) are more than NEAR_M, so no offset could be told."""
    d = (B - A) / max(np.linalg.norm(B - A), 1e-9)
    u = np.cross(d, [0.0, 0.0, 1.0] if abs(d[2]) < 0.9 else [1.0, 0.0, 0.0])
    u /= np.linalg.norm(u)
    E = np.stack([u, np.cross(d, u)])
    out = []
    for X in (A, B):
        J, r = [], []
        for cam, s in votes:
            t = np.asarray(s[2:], float) - np.asarray(s[:2], float)
            nrm = np.array([-t[1], t[0]]) / max(np.linalg.norm(t), 1e-9)
            uv, _z = proj(cam, np.vstack([X, X + 0.01 * E[0], X + 0.01 * E[1]]))
            J.append(((uv[1:] - uv[0]) @ nrm) / 0.01)
            r.append((uv[0] - np.asarray(s[:2], float)) @ nrm)
        J = np.array(J)
        M = J.T @ J
        if np.linalg.eigvalsh(M)[0] < (2.0 * sigma_px / NEAR_M) ** 2:
            return None
        out.append(X - np.linalg.solve(M, J.T @ np.array(r)) @ E)
    return out


def _extent(A, B, per_view, ks):
    """The line as long as MIN_SUPPORT cameras show it: a detector cuts one edge at other places in every photo."""
    d = (B - A) / max(np.linalg.norm(B - A), 1e-9)
    L = float(np.linalg.norm(B - A))
    lo, hi = [0.0], [L]
    for k in ks:
        v = per_view[k]
        segs = np.asarray(v["segs"], float).reshape(-1, 4)[_along(A, B, v)]
        (ua, ub), _z = proj(v["frame"], np.vstack([A, B]))
        C = _centre(v["frame"])
        t = []
        for uv in segs.reshape(-1, 2):
            w = (ub - ua) @ (uv - ua) / max((ub - ua) @ (ub - ua), 1e-9)
            r = _ray(v["frame"], ua + w * (ub - ua))
            M = np.array([[1.0, -(d @ r)], [d @ r, -1.0]])
            if abs(np.linalg.det(M)) > 1e-6:
                t.append(float(np.linalg.solve(M, [(C - A) @ d, (C - A) @ r])[0]))
        if t:
            lo.append(min(t))
            hi.append(max(t))
    lo, hi = sorted(lo), sorted(hi)
    k = min(MIN_SUPPORT, len(lo))
    return [A + d * min(0.0, lo[k - 1]), A + d * max(L, hi[-k])]


def _ray(frame, uv):
    """Unit directions in the world of pixels (..., 2) (the inverse of proj)."""
    M = np.linalg.inv(np.asarray(frame["w2c"], float))[:3, :3] if frame.get("c2w") is None else \
        np.asarray(frame["c2w"], float)[:3, :3]
    uv = np.asarray(uv, float)
    r = np.stack([(uv[..., 0] - frame["cx"]) / frame["fx"], (uv[..., 1] - frame["cy"]) / frame["fy"],
                  np.ones(uv.shape[:-1])], -1) @ M.T
    return r / np.linalg.norm(r, axis=-1, keepdims=True)


def _along(A, B, view, px=ON_PX):
    """Mask of the view's photo lines that lie on the image of the line A-B and share half of the shorter one with it."""
    segs = np.asarray(view["segs"], float).reshape(-1, 4)
    uv, z = proj(view["frame"], np.vstack([A, B]))
    if not len(segs) or np.any(z < 0.3):
        return np.zeros(len(segs), bool)
    d = uv[1] - uv[0]
    L = max(float(np.linalg.norm(d)), 1e-9)
    n = np.array([-d[1], d[0]]) / L
    off = np.abs((segs.reshape(-1, 2, 2) - uv[0]) @ n).max(1)
    t = (segs.reshape(-1, 2, 2) - uv[0]) @ d / L
    shared = np.minimum(t.max(1), L) - np.maximum(t.min(1), 0.0)
    return (off <= 2 * px) & (shared >= 0.5 * np.minimum(L, np.ptp(t, axis=1)))


def load_limap(path):
    """3D segments. A views/n_views field below 2 is dropped; a bare segment list is kept
    (a LIMAP track file is already multi-view)."""
    path = str(path)
    if path.lower().endswith(".json"):
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data.get("lines", data) if isinstance(data, dict) else data
    else:
        rows = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.replace(",", " ").split()
                if len(parts) < 6:
                    continue
                nums = [float(x) for x in parts[:6]]
                rec = {"a": nums[:3], "b": nums[3:6]}
                if len(parts) >= 7:
                    rec["n_views"] = int(float(parts[6]))
                rows.append(rec)
    out = []
    for rec in rows:
        if not isinstance(rec, dict):
            if isinstance(rec, (list, tuple)) and len(rec) == 2:
                rec = {"a": rec[0], "b": rec[1]}
            else:
                continue
        n = rec.get("n_views")
        views = rec.get("views") or []
        if n is not None and int(n) < 2:
            continue
        if views and len(views) < 2:
            continue
        out.append({"a": np.asarray(rec["a"], float), "b": np.asarray(rec["b"], float),
                    "frames": [str(v) for v in views], "px": None, "source": "limap"})
    return out


# ----------------------------------------------------------------------------- raster, draw
def _crop_box(pts_uv, w, h, pad):
    if len(pts_uv) == 0:
        return 0, 0, w, h
    p = np.asarray(pts_uv, float)
    x0 = int(max(0, np.floor(p[:, 0].min()) - pad))
    y0 = int(max(0, np.floor(p[:, 1].min()) - pad))
    x1 = int(min(w, np.ceil(p[:, 0].max()) + pad))
    y1 = int(min(h, np.ceil(p[:, 1].max()) + pad))
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return 0, 0, w, h
    return x0, y0, x1, y1


def raster_model(faces, frame):
    """Inverse-depth buffer of the model and the crop origin. Empty -> None."""
    H, W = int(frame["H"]), int(frame["W"])
    clouds = []
    for _name, poly in faces:
        uv, z = proj(frame, poly)
        if np.any(z < 0.3):
            continue
        clouds.append(uv)
    if not clouds:
        return None
    depth = []
    for _name, poly in faces:
        _uv, z = proj(frame, poly)
        depth.extend(float(v) for v in np.asarray(z).reshape(-1) if v > 0.3)
    gsd = _gsd(frame, float(np.median(depth)) if depth else 10.0)
    pad = int(max(24, min(80, 1.2 / max(gsd, 1e-4))))
    x0, y0, x1, y1 = _crop_box(np.vstack(clouds), W, H, pad)
    hh, ww = y1 - y0, x1 - x0
    zinv = np.zeros((hh, ww), np.float32)
    for _name, poly in faces:
        p = np.asarray(poly, float)
        for t in range(1, len(p) - 1):
            tri = p[[0, t, t + 1]]
            uv, z = proj(frame, tri)
            if np.any(z < 0.3):
                continue
            coef = np.linalg.lstsq(np.c_[uv, np.ones(3)], 1.0 / z, rcond=None)[0]
            pts = np.round(uv - [x0, y0]).astype(np.int64)
            bx0, by0 = max(0, int(pts[:, 0].min())), max(0, int(pts[:, 1].min()))
            bx1, by1 = min(ww - 1, int(pts[:, 0].max())), min(hh - 1, int(pts[:, 1].max()))
            if bx1 < bx0 or by1 < by0:
                continue
            # the same pixels as filling the whole crop: an integer shift, clipped to the crop
            mask = np.zeros((by1 - by0 + 1, bx1 - bx0 + 1), np.uint8)
            cv2.fillConvexPoly(mask, (pts - [bx0, by0]).astype(np.int32), 1)
            ys, xs = np.nonzero(mask)
            if len(ys) == 0:
                continue
            ys, xs = ys + by0, xs + bx0
            zi = (coef[0] * (xs + x0) + coef[1] * (ys + y0) + coef[2]).astype(np.float32)
            closer = zi > zinv[ys, xs]
            zinv[ys[closer], xs[closer]] = zi[closer]
    if not np.any(zinv > 0):
        return None
    return {"zinv": zinv, "origin": (x0, y0), "gsd": gsd, "box": (x0, y0, x1, y1)}


def _visible(A, B, frame, near, x0, y0):
    """Pixels of points spread evenly along A-B, and which of them the depth picture `near` (origin x0, y0) shows."""
    A, B = np.asarray(A, float), np.asarray(B, float)
    uv, _z = proj(frame, np.vstack([A, B]))
    n = int(np.clip(float(np.linalg.norm(uv[1] - uv[0])) / 2.0, 8, 400))
    uv, z = proj(frame, A + (B - A) * np.linspace(0.0, 1.0, n)[:, None])
    pi = np.round(uv).astype(int)
    c, r = pi[:, 0] - x0, pi[:, 1] - y0
    idx = np.flatnonzero((z >= 0.3) & (c >= 0) & (r >= 0) & (c < near.shape[1]) & (r < near.shape[0]))
    vis = np.zeros(n, bool)
    zi = near[r[idx], c[idx]]
    vis[idx] = (zi > 0) & ((1.0 / z[idx]) >= zi * 0.985 - 1e-4)
    return uv, vis


def visible_segments(edges, frame, ras):
    """Model edges that pass the depth test against the model's own render."""
    if ras is None:
        return []
    zinv, (x0, y0) = ras["zinv"], ras["origin"]
    near = cv2.dilate(zinv, np.ones((3, 3), np.uint8))
    segs = []
    for A, B in edges:
        uv, vis = _visible(A, B, frame, near, x0, y0)
        n, i = len(vis), 0
        while i < n:
            if not vis[i]:
                i += 1
                continue
            j = i + 1
            while j < n and (vis[j] or (j + 1 < n and vis[j + 1])):
                j += 1
            if j - i >= 3:
                segs.append((uv[i], uv[j - 1]))
            i = j
    return segs


def search_box(box, W, H):
    """The model's crop grown by its own width and height on every side: where lines of a missing part are looked for."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    return max(0, x0 - w), max(0, y0 - h), min(W, x1 + w), min(H, y1 + h)


def paint(panel, model_segs, photo_segs, bad_segs, origin, scale, thickness=2):
    def conv(p):
        return (int(round((p[0] - origin[0]) * scale)), int(round((p[1] - origin[1]) * scale)))

    for a, b in model_segs:
        cv2.line(panel, conv(a), conv(b), RED, thickness, cv2.LINE_AA)
    for s in photo_segs:
        cv2.line(panel, conv(s[:2]), conv(s[2:]), CYAN, thickness, cv2.LINE_AA)
    for s in bad_segs:
        cv2.line(panel, conv(s[:2]), conv(s[2:]), MAGENTA, thickness, cv2.LINE_AA)


def render_sheet(image, ras, model_segs, photo_segs, bad_segs, title):
    """Photo crop | overlay. Returns a BGR image, or None when there is nothing to draw."""
    if image is None or ras is None:
        return None
    x0, y0, x1, y1 = ras["box"]
    photo = image[y0:y1, x0:x1]
    if photo.size == 0:
        return None
    over = photo.copy()
    lay = photo.copy()
    sil = (ras["zinv"] > 0).astype(np.uint8)
    tint = np.zeros_like(lay)
    tint[:] = (0, 220, 255)
    m = sil.astype(bool)
    if m.any():
        lay[m] = cv2.addWeighted(photo, 0.55, tint, 0.45, 0)[m]
    over = cv2.addWeighted(photo, 0.55, lay, 0.45, 0)
    paint(over, model_segs, photo_segs, bad_segs, (x0, y0), 1.0, 2)
    s = 520.0 / max(photo.shape[1], 1)
    a, b = cv2.resize(photo, None, fx=s, fy=s), cv2.resize(over, None, fx=s, fy=s)
    # redraw at 2 px on the saved panel so the lines survive the resize
    paint(b, model_segs, photo_segs, bad_segs, (x0, y0), s, 2)
    row = np.hstack([a, np.full((a.shape[0], 6, 3), 255, np.uint8), b])
    cv2.rectangle(row, (0, 0), (min(row.shape[1], 8 + 11 * len(title)), 26), (0, 0, 0), -1)
    cv2.putText(row, title[:80], (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, CYAN, 1, cv2.LINE_AA)
    return row


# ----------------------------------------------------------------------------- one building
def world_faces_edges(M, P):
    F, E = M.build(P)
    R, T = M.pose(P)
    faces = [(nm, np.asarray(v, float) @ R.T + T) for nm, v in F]
    edges = []
    for item in E:
        edges.append((np.asarray(item[2], float) @ R.T + T, np.asarray(item[3], float) @ R.T + T))
    edges.extend(feature_edges(faces))
    return faces, edges, R, T


def _view_edges(M, P, frame, R, T):
    if not hasattr(M, "view_edges"):
        return []
    C = (np.asarray(frame["c2w"], float)[:3, 3] - T) @ R
    out = []
    for item in M.view_edges(P, C, frame["fx"]):
        out.append((np.asarray(item[2], float) @ R.T + T, np.asarray(item[3], float) @ R.T + T))
    return out


def _camera_ok(frame):
    try:
        return (frame.get("c2w") is not None and float(frame.get("fx") or 0) > 1.0
                and int(frame.get("W") or frame.get("width") or 0) > 1)
    except (TypeError, ValueError):
        return False


def analyze(views, faces, edges, ground, limap_lines=None, stats=None):
    """Fill each pending view (overlay image, counts) and the unexplained-line list.

    Only 3D lines are judged (LIMAP, else triangulated LSD/FLD). With none, the 2D segments are drawn for the eye and
    counted nowhere. `views` items with an image are updated in place; their optional "edges" are the outline of the
    curved parts in that view. `stats` (a dict) gets the counts: lines (on the object), other (elsewhere), unmatched,
    edges (of the model, that enough cameras show) and confirmed (share of them with a photo line along them).
    """
    stats = {} if stats is None else stats
    stats.update(lines=0, other=0, unmatched=0, edges=0, confirmed=0.0)
    ready = [v for v in views if v.get("overlay") == "pending"]
    bb0, bb1 = building_bounds(faces)
    size = bb1 - bb0
    cut_m = max(MIN_LENGTH_M, LENGTH_FRAC * float(np.max(size)))
    detected = []
    detector = "none"
    for v in ready:
        cam, im = v["cam"], v["image"]
        if im.shape[0] != int(cam["H"]) or im.shape[1] != int(cam["W"]):
            im = cv2.resize(im, (int(cam["W"]), int(cam["H"])))
            v["image"] = im
        ras = raster_model(faces, cam)
        v["ras"] = ras
        if ras is None:
            v["overlay"] = "missing"
            v["reason"] = NO_OVERLAY
            continue
        box = search_box(ras["box"], int(cam["W"]), int(cam["H"]))
        pic, pic_cam = line_picture(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), cam, ras["gsd"], box)
        scale = pic_cam["fx"] / cam["fx"]
        # a line of the shortest length that counts, seen at up to 60 deg
        detector, segs = photo_segments(pic, max(SEG_PX, 0.5 * cut_m * scale / ras["gsd"]))
        detected.append({"name": v["frame"], "frame": pic_cam, "segs": segs})
        v["segs"] = (segs + 0.5) / scale - 0.5 + np.tile(box[:2], 2)
        v["detector"] = detector
    usable = [v for v in ready if v.get("overlay") == "pending" and v.get("ras") is not None]
    if not usable:
        return []
    gsd = float(np.median([v["ras"]["gsd"] for v in usable]))
    if limap_lines:
        lines3d = [dict(ln, source="limap") for ln in limap_lines]
        source = "limap"
    else:                                    # inside the model's box grown by its own size: search_box in space
        lines3d = triangulate_matches(detected, bb0 - [size[0], size[1], 1.0], bb1 + size, cut_m)
        source = "triangulated" if lines3d else "none"
    outline = [e for v in usable for e in v.get("edges") or []]
    cams = {v["frame"]: v["cam"] for v in usable}
    bad = unexplained(lines3d, list(edges) + outline, faces, ground, gsd, list(cams.values()))
    for ln in bad:                           # where to look: the line in the first photo that shows it
        if ln.get("frames") and ln["frames"][0] in cams:
            ln["px"] = [round(float(x), 1) for x in proj(cams[ln["frames"][0]], np.array([ln["a"], ln["b"]]))[0].ravel()]
    mine = [ln for ln in lines3d if ln.get("_own")]
    n_edges, confirmed = _confirmed(edges, mine, usable, faces, cut_m)
    stats.update(lines=len(mine), other=len(lines3d) - len(mine), unmatched=len(bad), edges=n_edges,
                 confirmed=round(confirmed, 3))
    for v in usable:
        cam, ras = v["cam"], v["ras"]
        model_segs = visible_segments(list(edges) + list(v.get("edges") or []), cam, ras)
        photo, magenta = _project_for_view(v, mine)
        n_photo = len(photo)
        if not mine:
            photo = list(v["segs"])
        v.update(overlay="drawn", model_lines=len(model_segs), photo_lines=n_photo,
                 unmatched_lines=len(magenta), model_segs=model_segs, photo_segs=photo,
                 bad_segs=magenta, gsd=round(gsd, 4), source=source, detector=v.get("detector") or detector)
        v["sheet"] = render_sheet(v["image"], ras, model_segs, photo, magenta, v["frame"])
        if v["sheet"] is None:
            v["overlay"] = "missing"
            v["reason"] = NO_OVERLAY
    return bad


def _base_line(A, B, uprights):
    """True for the level line where a wall ends below: the wall goes on above it and not under it."""
    up = np.array([0.0, 0.0, NEAR_M])
    level = abs(float(B[2] - A[2])) <= math.sin(math.radians(PARALLEL_DEG)) * np.linalg.norm(B - A)
    return level and on_face(A + up, B + up, uprights) and not on_face(A - up, B - up, uprights, inside=0.0)


def _confirmed(edges, lines, views, faces, cut_m):
    """(number of model edges that MIN_SUPPORT camera positions show, share of them with a photo line along them).

    It answers "would this check have seen a missing part?" on edges that are known to be there: the same length, the
    same cameras, the same photos. Not counted: an edge closer than NEAR_M to a counted one, an edge inside a face (a
    wall top under the roof shows nothing) and the foot of a wall (grass).
    """
    place = _places([v["cam"] for v in views])
    near = [(v["cam"], cv2.dilate(v["ras"]["zinv"], np.ones((3, 3), np.uint8)), *v["ras"]["origin"]) for v in views]
    pairs = [(ln["a"], ln["b"]) for ln in lines]
    planes = planes_of(p for _n, p in faces)
    uprights = [q for q in planes if abs(q[0][2]) < math.sin(math.radians(PARALLEL_DEG))]
    own, hits = [], 0
    for A, B in sorted(((np.asarray(C, float), np.asarray(D, float)) for C, D in edges),
                       key=lambda e: -np.linalg.norm(e[1] - e[0])):
        length = float(np.linalg.norm(B - A))
        if length < cut_m:
            break
        if np.mean(_explained(A, B, own, [], NEAR_M)) > 0.5 or on_face(A, B, planes, inside=NEAR_M) \
                or _base_line(A, B, uprights):
            continue
        shown = {k for k, n in zip(place, near) if length * float(np.mean(_visible(A, B, *n)[1])) >= cut_m}
        if len(shown) < MIN_SUPPORT:
            continue
        own.append((A, B))
        hits += length * float(np.mean(_explained(A, B, pairs, [], NEAR_M))) >= cut_m
    return len(own), hits / max(len(own), 1)


def _project_for_view(view, lines3d):
    cam = view["cam"]
    photo, magenta = [], []
    for ln in lines3d:
        frames = ln.get("frames") or []
        if frames and view["frame"] not in frames:
            continue
        uv, z = proj(cam, np.vstack([ln["a"], ln["b"]]))
        if np.any(z < 0.3):
            continue
        seg = np.array([uv[0, 0], uv[0, 1], uv[1, 0], uv[1, 1]], float)
        photo.append(seg)
        if ln.get("_bad"):
            magenta.append(seg)
    return photo, magenta


# ----------------------------------------------------------------------------- DEM (optional)
def load_dem(path):
    """World xyz from survey/dem.npz. None when the file is missing or not a point list / grid."""
    try:
        data = np.load(path)
    except Exception:
        return None
    try:
        if "xyz" in data.files:
            xyz = np.asarray(data["xyz"], float)
            return xyz.reshape(-1, 3) if xyz.size >= 3 else None
        if "z" in data.files and "origin" in data.files:
            z = np.asarray(data["z"], float)
            origin = np.asarray(data["origin"], float).reshape(-1)
            step = float(data["step"]) if "step" in data.files else 1.0
            if z.ndim != 2 or origin.size < 2:
                return None
            yy, xx = np.mgrid[0:z.shape[0], 0:z.shape[1]]
            return np.stack([origin[0] + xx * step, origin[1] + yy * step, z], -1).reshape(-1, 3)
    except Exception:
        return None
    return None


def dem_flag(faces, xyz, ground):
    """A roof-height step of > 0.5 m over several square metres that the model does not have.

    Returns a short sentence, or None. Never raises: an error is a sentence too.
    """
    try:
        xyz = np.asarray(xyz, float).reshape(-1, 3)
        xyz = xyz[np.isfinite(xyz).all(1)]
        if len(xyz) < DEM_MIN_POINTS:
            return None
        roofs = []
        for _name, poly in faces:
            plane = _plane(poly)
            if plane is None or abs(float(plane[0][2])) < 0.65:
                continue
            roofs.append(plane)
        if not roofs:
            return None
        bb0, bb1 = building_bounds(faces)
        step = 0.5
        xs = np.arange(bb0[0], bb1[0] + step, step)
        ys = np.arange(bb0[1], bb1[1] + step, step)
        bad = 0
        for x in xs:
            for y in ys:
                cell = xyz[(np.abs(xyz[:, 0] - x) <= step) & (np.abs(xyz[:, 1] - y) <= step)]
                if len(cell) == 0:
                    continue
                if float(np.percentile(cell[:, 2], 75) - np.percentile(cell[:, 2], 25)) > 0.4:
                    continue  # this cell straddles a real step; it is not a mismatch
                dem_z = float(np.median(cell[:, 2]))
                model_z = _roof_z(x, y, roofs)
                if model_z is None:
                    if dem_z - _ground_at(ground, (x, y)) > DEM_STEP_M:
                        bad += 1
                elif abs(dem_z - model_z) > DEM_STEP_M:
                    bad += 1
        area = bad * step * step
        if area < DEM_AREA_M2:
            return None
        return (f"line-edge dem: roof height differs from the height cloud by > {DEM_STEP_M:g} m "
                f"over {area:.0f} m2. A step between volumes may be missing from the model.")
    except Exception as exc:  # noqa: BLE001
        return f"line-edge dem: roof-height check not run ({exc.__class__.__name__}: {exc})"


def _roof_z(x, y, roofs):
    best = None
    for n, d, poly in roofs:
        if abs(float(n[2])) < 1e-6:
            continue
        # plane n·X = d, solve z at (x, y) if (x, y) is inside the footprint of the face
        z = (d - n[0] * x - n[1] * y) / n[2]
        if _in_poly(np.array([x, y, z]), poly, n, 0.3):
            best = z if best is None else max(best, z)
    return best


# ----------------------------------------------------------------------------- building folder
def scene_root(bdir):
    bdir = os.path.abspath(bdir)
    parent = os.path.dirname(bdir)
    if os.path.basename(parent).lower() == "wiki":
        return os.path.dirname(parent)
    return parent


def _planefit_dir(root, bid):
    """<root>/work/planefit/<ID> for this building. <ID> is matched case-insensitively: pf_fit writes
    the fit folders with one casing and the building folders may use another."""
    direct = os.path.join(root, "work", "planefit", bid)
    if os.path.isdir(direct):
        return direct
    pf = os.path.join(root, "work", "planefit")
    if os.path.isdir(pf):
        for name in sorted(os.listdir(pf)):
            if name.lower() == bid.lower():
                return os.path.join(pf, name)
    return None


def find_model(bdir):
    """model.py lookup, one documented order: (1) <building>/scripts/planefit/model.py, the skill's
    own layout; (2) <scene>/work/planefit/<ID>/model.py, where pf_fit.py --out-dir writes by default,
    <ID> matched case-insensitively; (3) any model.py under <building>/scripts."""
    scripts = os.path.join(bdir, "scripts")
    prefer = os.path.join(scripts, "planefit", "model.py")
    if os.path.isfile(prefer):
        return prefer
    pf = _planefit_dir(scene_root(bdir), os.path.basename(os.path.abspath(bdir)))
    if pf:
        model = os.path.join(pf, "model.py")
        if os.path.isfile(model):
            return model
    found = []
    if os.path.isdir(scripts):
        for root, _dirs, files in os.walk(scripts):
            if "model.py" in files:
                found.append(os.path.join(root, "model.py"))
    return sorted(found)[0] if found else None


def find_frames(bdir):
    root = scene_root(bdir)
    for path in (os.path.join(root, "raw", "frames.json"), os.path.join(root, "frames.json"),
                 os.path.join(bdir, "frames.json")):
        if os.path.isfile(path):
            return path
    return None


def find_params(bdir, model):
    root = scene_root(bdir)
    bid = os.path.basename(os.path.abspath(bdir))
    cands = []
    pf = _planefit_dir(root, bid)
    if pf:
        cands.append(os.path.join(pf, "params.json"))
    cands.append(os.path.join(root, "work", bid, "params.json"))
    if model:
        cands.append(os.path.join(os.path.dirname(model), "params.json"))
    for path in cands:
        if os.path.isfile(path):
            return path
    return None


def find_limap(bdir):
    rec = os.path.join(scene_root(bdir), "raw", "reconstruction")
    for name in ("limap_lines.json", "limap_lines.txt", "lines.json", "lines.txt"):
        path = os.path.join(rec, name)
        if os.path.isfile(path):
            return path
    return None


def find_dem(bdir):
    root = scene_root(bdir)
    for path in (os.path.join(root, "survey", "dem.npz"),
                 os.path.join(root, "raw", "survey", "dem.npz"),
                 os.path.join(root, "raw", "reconstruction", "dem.npz")):
        if os.path.isfile(path):
            return path
    return None


def find_metrics_names(bdir):
    root = scene_root(bdir)
    bid = os.path.basename(os.path.abspath(bdir))
    cands = []
    pf = _planefit_dir(root, bid)
    if pf:
        cands.append(os.path.join(pf, "metrics.json"))
    cands.append(os.path.join(root, "work", bid, "metrics.json"))
    cands.append(os.path.join(bdir, "fit", "metrics.json"))
    for path in cands:
        if not os.path.isfile(path):
            continue
        try:
            data = json.load(open(path, "r", encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data:
            keys = [k for k, rec in data.items() if isinstance(rec, dict) and not k.startswith("_")]
            if keys:
                return keys
    return None


def _triangles(faces):
    tris = []
    for _name, poly in faces:
        p = np.asarray(poly, float)
        for t in range(1, len(p) - 1):
            tris.append(p[[0, t, t + 1]])
    return np.asarray(tris, float).reshape(-1, 3, 3)


def view_size(faces, frame, tris=None):
    """Projected size (px, box diagonal inside the image) of the model in this camera, or None when the camera
    cannot see it. Necessary for raster_model to draw anything: some face wholly in front (depth >= 0.3) and some
    triangle wholly in front whose box meets the image. No image is read."""
    if not any(np.all(np.asarray(proj(frame, poly)[1]) >= 0.3) for _n, poly in faces):
        return None
    tris = _triangles(faces) if tris is None else tris
    if len(tris) == 0:
        return None
    uv, z = proj(frame, tris.reshape(-1, 3))
    uv, z = np.asarray(uv).reshape(-1, 3, 2), np.asarray(z).reshape(-1, 3)
    W, H = int(frame["W"]), int(frame["H"])
    lo, hi = uv.min(axis=1), uv.max(axis=1)
    ok = (z >= 0.3).all(axis=1) & (hi[:, 0] >= -1) & (lo[:, 0] <= W) & (hi[:, 1] >= -1) & (lo[:, 1] <= H)
    if not ok.any():
        return None
    lo = np.clip(lo[ok].min(axis=0), 0, [W, H])
    hi = np.clip(hi[ok].max(axis=0), 0, [W, H])
    return float(np.linalg.norm(hi - lo))


def budget_views(names, frames, faces, from_frames, log=print, budget=None):
    """(names to audit, views_total). A frame with no usable camera stays (it is a missing overlay). Without a
    metrics list, frames that cannot see the model are dropped first, before any image is read. Above the budget,
    view_budget.select keeps an azimuth-spread set (score: projected size)."""
    budget = view_budget.VIEW_BUDGET if budget is None else int(budget)
    tris = _triangles(faces)
    bb0, bb1 = building_bounds(faces) if faces else (np.zeros(3), np.zeros(3))
    mid = (bb0 + bb1) * 0.5
    broken, items = [], []
    for name in names:
        f = frames.get(name)
        if f is None or not _camera_ok(f):
            broken.append(name)
            continue
        size = view_size(faces, f, tris)
        if size is None and from_frames:
            continue
        C = _centre(f)
        items.append({"name": name, "az": view_budget.azimuth_deg(C[:2], mid[:2]), "score": size or 0.0,
                      "centre": [float(v) for v in C]})
    total = len(items) + len(broken)
    keep = {it["name"] for it in view_budget.select(items, budget)}
    if len(keep) < len(items):
        log(f"line_edges: view budget {len(keep)} of {len(items)} views "
            f"({view_budget.SECTOR_DEG:g} deg azimuth sectors)")
    out = [n for n in names if n in keep or n in broken]
    return out, total


def _read_image(frame):
    path = frame.get("file")
    if not path or not os.path.isfile(path):
        return None
    return cv2.imread(path)


def audit_arrays(views_in, faces, edges, ground, limap_lines=None, dem_xyz=None, log=print):
    """Run the check on already loaded cameras and images. Writes nothing."""
    stats = {}
    bad = analyze(views_in, faces, edges, ground, limap_lines, stats)
    for v in views_in:
        if v.get("overlay") != "missing":
            log_view(v, log)
        if v.get("overlay") == "drawn" and v.get("sheet") is None:
            v["overlay"] = "missing"
            v["reason"] = NO_OVERLAY
    overlay_ok = bool(views_in) and all(v.get("overlay") == "drawn" for v in views_in)
    # a view list that is empty is not a pass
    if not views_in:
        overlay_ok = False
    tested = stats["confirmed"] >= MIN_CONFIRMED
    messages = []
    if not overlay_ok:
        messages.append(NO_OVERLAY)
    else:
        messages.extend(line_message(ln) for ln in bad[:8])
        if not bad and not tested:
            messages.append(f"{NOT_TESTED}: {_seen(stats)}")
    dem_msg = dem_flag(faces, dem_xyz, ground) if dem_xyz is not None else None
    return {"overlay_ok": overlay_ok, "lines_ok": False if bad else (True if tested else None), "bad": bad,
            "messages": messages, "dem": dem_msg, "counts": stats, "views": [_public_view(v) for v in views_in]}


def _seen(c):
    """What the photo lines say about the model's own edges. c: the counts of analyze()."""
    if not c.get("edges"):
        return f"no straight model edge is shown by {MIN_SUPPORT} camera positions"
    return (f"photo lines confirm {round(c['confirmed'] * c['edges'])} of the {c['edges']} model edges that "
            f"{MIN_SUPPORT} camera positions show: a missing part would be seen with "
            f"{math.floor(100 * (1 - (1 - c['confirmed']) ** BOX_EDGES))} % probability, 95 % needed")


def _public_view(v):
    return {"frame": v.get("frame"), "overlay": "drawn" if v.get("overlay") == "drawn" else "missing",
            "reason": v.get("reason") if v.get("overlay") != "drawn" else "",
            "model_lines": int(v.get("model_lines") or 0), "photo_lines": int(v.get("photo_lines") or 0),
            "unmatched_lines": int(v.get("unmatched_lines") or 0),
            "detector": v.get("detector") or "", "source": v.get("source") or "",
            "gsd_m_per_px": v.get("gsd")}


def find_ground(model_path, faces):
    """The plane of the ground.json next to the model (ground.py); without a usable one the model's lowest point."""
    try:
        with open(os.path.join(os.path.dirname(model_path), "ground.json"), "r", encoding="utf-8") as fh:
            ground = json.load(fh)
        ground = ground if "center" in ground else float(ground["a"])
        if faces and np.isfinite(_ground_at(ground, building_bounds(faces)[0])):
            return ground
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return float(building_bounds(faces)[0][2]) if faces else 0.0


def audit_building(bdir, mode="warn", limap=None, log=print):
    """Photo-matched views for one building folder. Missing overlay -> overlay_ok False."""
    model_path, frames_path = find_model(bdir), find_frames(bdir)
    if not model_path or not frames_path:
        view = {"frame": "-", "overlay": "missing", "reason": NO_OVERLAY,
                "model_lines": 0, "photo_lines": 0, "unmatched_lines": 0}
        log_view(view, log)
        return {"overlay_ok": False, "lines_ok": False, "bad": [], "messages": [NO_OVERLAY],
                "dem": None, "views": [view], "mode": mode}
    try:
        M = load_model(model_path)
        P = load_params(M, find_params(bdir, model_path))
        frames = load_frames(frames_path)
    except Exception as exc:  # noqa: BLE001
        # a model, params or camera file that will not load is infrastructure, not a defect of the building
        reason = f"outline-fit model did not load ({exc.__class__.__name__}: {str(exc)[:300]})"
        view = {"frame": "-", "overlay": "missing", "reason": NO_OVERLAY}
        log_view(view, log)
        log(f"line_edges: {exc.__class__.__name__}")
        log(f"line_edges: {INFRA_ERROR}: {reason}")
        return {"overlay_ok": False, "lines_ok": False, "bad": [], "messages": [NO_OVERLAY],
                "dem": None, "views": [view], "mode": mode, INFRA_ERROR: reason}
    metrics_names = find_metrics_names(bdir)
    names = metrics_names or list(frames)
    faces, edges, R, T = world_faces_edges(M, P)
    names, views_total = budget_views(names, frames, faces, metrics_names is None, log)
    loaded = []
    for name in names:
        f = frames.get(name)
        if f is None or not _camera_ok(f):
            loaded.append({"frame": name, "overlay": "missing", "reason": NO_OVERLAY})
            continue
        im = _read_image(f)
        if im is None:
            loaded.append({"frame": name, "overlay": "missing", "reason": NO_OVERLAY})
            continue
        # without a metrics list, a camera that does not see the building is not photo-matched
        ras = raster_model(faces, f)
        if names and metrics_names is None and ras is None:
            continue
        loaded.append({"frame": name, "overlay": "pending", "cam": f, "image": im,
                       "edges": _view_edges(M, P, f, R, T)})
    if not loaded:
        view = {"frame": "-", "overlay": "missing", "reason": NO_OVERLAY}
        log_view(view, log)
        loaded = [view]
    ground = find_ground(model_path, faces)
    limap_lines = None
    limap_path = limap or find_limap(bdir)
    if limap_path and os.path.isfile(limap_path):
        try:
            limap_lines = load_limap(limap_path)
        except (OSError, ValueError):
            limap_lines = None
    dem_xyz = None
    dem_path = find_dem(bdir)
    if dem_path:
        dem_xyz = load_dem(dem_path)
        if dem_xyz is not None and np.isfinite(dem_xyz).all(1).sum() < DEM_MIN_POINTS:
            dem_xyz = None
        if dem_xyz is None:
            log("line_edges: dem check skipped (survey file is not a usable height cloud)")
    report = audit_arrays(loaded, faces, edges, ground, limap_lines, dem_xyz, log)
    report["dem_run"] = dem_xyz is not None
    report["mode"] = mode
    report["ground_z"] = ground["a"] if isinstance(ground, dict) else ground
    report["views_total"] = views_total
    report["views_budget"] = view_budget.VIEW_BUDGET
    _write_outputs(bdir, report, loaded)
    return report


def _write_outputs(bdir, report, loaded):
    qa = os.path.join(bdir, "qa")
    out = os.path.join(qa, "edge_overlay")
    try:
        os.makedirs(out, exist_ok=True)
    except OSError:
        for v in loaded:
            if v.get("overlay") == "drawn":
                v["overlay"] = "missing"
                v["reason"] = NO_OVERLAY
        report["overlay_ok"] = False
        report["messages"] = [NO_OVERLAY]
        report["views"] = [_public_view(v) for v in loaded]
        return
    for v in loaded:
        if v.get("overlay") != "drawn" or v.get("sheet") is None:
            continue
        path = os.path.join(out, f"critic_{v['frame']}.jpg")
        ok = cv2.imwrite(path, v["sheet"], [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok or not os.path.isfile(path) or os.path.getsize(path) < 32:
            v["overlay"] = "missing"
            v["reason"] = NO_OVERLAY
    if any(v.get("overlay") != "drawn" for v in loaded):
        report["overlay_ok"] = False
        report["messages"] = [NO_OVERLAY]
    report["views"] = [_public_view(v) for v in loaded]
    doc = {"mode": report.get("mode", "warn"), "overlay_ok": report["overlay_ok"],
           "lines_ok": report["lines_ok"] if report["overlay_ok"] else False,
           "counts": report.get("counts"), "dem": report.get("dem"), "dem_run": bool(report.get("dem_run")),
           "views_total": report.get("views_total"), "views_budget": report.get("views_budget"),
           "unexplained": [{k: ln.get(k) for k in ("a", "b", "length_m", "dist_m", "frames", "px")}
                           for ln in report.get("bad") or []],
           "views": report["views"]}
    try:
        with open(os.path.join(qa, "line_edges.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
    except OSError:
        pass


def apply_to_report(rep, bdir, mode="warn", log=print):
    """Warn records line and DEM notes. Block fails on them. Missing overlay always fails.

    A skip is not this function: callers must not change a queue status just because a
    different check had nothing to do.
    """
    mode = mode if mode in ("warn", "block") else "warn"
    try:
        report = audit_building(bdir, mode, log=log)
    except Exception as exc:  # noqa: BLE001
        # a check that crashed says nothing about the building (docs/research/honest-checks.md B1)
        reason = f"the line check did not finish ({exc.__class__.__name__}: {str(exc)[:300]})"
        log(f"line_edges: {INFRA_ERROR}: {reason}")
        report = {"overlay_ok": False, "lines_ok": None, "messages": [NO_OVERLAY], "dem": None, "views": [],
                  INFRA_ERROR: reason}
    rep["line_edges"] = {"mode": mode, "overlay_ok": report["overlay_ok"], "lines_ok": report.get("lines_ok"),
                         "counts": report.get("counts"), "views": report.get("views") or [],
                         "dem": report.get("dem")}
    checks = rep.setdefault("checks", {})
    if report.get(INFRA_ERROR):
        # not a verdict on the building: the gate cannot pass, and the caller keeps the status (no repair)
        rep["ok"] = False
        rep.setdefault("infra_errors", []).append("line_edges: " + report[INFRA_ERROR])
        rep.setdefault("missing", []).append(f"{INFRA_ERROR}: line_edges: {report[INFRA_ERROR]}")
        checks["line_edges"] = None
        return rep
    if not report.get("overlay_ok"):
        rep["ok"] = False
        rep.setdefault("missing", []).append(NO_OVERLAY)
        checks["line_edges"] = False
        return rep
    if report.get("dem_run") is False:                      # an optional input: named, never counted as a pass
        rep.setdefault("warnings", []).append(DEM_NOT_RUN)
    notes = list(report.get("messages") or [])
    if report.get("dem"):
        notes.append(report["dem"])
    if mode == "block" and notes:
        rep["ok"] = False
        rep.setdefault("missing", []).extend(notes)
        checks["line_edges"] = False
    else:
        if notes:
            rep.setdefault("warnings", []).extend(notes)
        checks["line_edges"] = True if report.get("lines_ok") is not None else None
    return rep


def summary(entry):
    """One line for a stage or gate log: the counts, or that nothing was tested. entry: rep["line_edges"]."""
    c = entry.get("counts") or {}
    if entry.get("lines_ok") is None:
        return f"edges: overlay drawn, {NOT_TESTED} ({_seen(c)})"
    return (f"edges: {'PASS' if entry['lines_ok'] else 'WARN'} ({c.get('lines', 0)} photo lines, "
            f"{c.get('unmatched', 0)} unexplained; {_seen(c)})")


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--building", required=True)
    ap.add_argument("--mode", choices=("warn", "block"), default="warn")
    ap.add_argument("--limap", help="optional 3D segments (json or x1 y1 z1 x2 y2 z2 text)")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.building):
        print(f"line_edges: {a.building} is not a directory")
        return 2
    report = audit_building(a.building, a.mode, a.limap, log=print)
    if report.get(INFRA_ERROR):
        print(f"{INFRA_ERROR}: {report[INFRA_ERROR]} (not a building failure: status unchanged, retry next run)")
        return 1
    if not report["overlay_ok"]:
        print(NO_OVERLAY)
        return 1
    if a.mode == "block" and (not report["lines_ok"] or report.get("dem")):
        for msg in report["messages"]:
            print(msg)
        if report.get("dem"):
            print(report["dem"])
        return 1
    for msg in report["messages"]:
        print("warn:", msg)
    if report.get("dem"):
        print("warn:", report["dem"])
    c = report["counts"]
    print(f"line_edges: {c['lines']} photo lines on the object, {c['unmatched']} unexplained, "
          f"{c['other']} lines elsewhere; {_seen(c)}")
    if report["lines_ok"] is None:
        print("line_edges: NOT TESTED")
    else:
        print("line_edges: PASS" if report["lines_ok"] and not report.get("dem") else "line_edges: WARN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
