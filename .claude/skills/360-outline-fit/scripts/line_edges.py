#!/usr/bin/env python3
"""line_edges.py - model edges and photo lines on every critic view.

Photo lines come from 3D tracks when those exist, and from OpenCV's line detector otherwise.
3D tracks are LIMAP segments seen in at least two views (a file under raw/reconstruction/) or,
failing that, LSD/FLD segments triangulated across the solved cameras. OpenCV
LineSegmentDetector lives in imgproc (restored in 4.5.4; the NFA code is MIT, OpenCV is
Apache-2.0). cv2.ximgproc.createFastLineDetector is the fallback when the contrib module is
present. DeepLSD (cvg/DeepLSD, MIT) is not bundled: it needs PyTorch and weight files.
LIMAP itself is not shipped; only a segments file is read. This module does not implement a
line detector.

A line is unexplained only when it is long, offset from the model, and not a gutter-parallel.
Lines on the ground, on a model face (tile courses, siding, wall shadows), outside the
building, or within 4 px of a projected edge are not counted. edge_gate_mode warn records
them and does not fail the gate; block does. A missing camera, photo or overlay image is
always "no edge overlay". An outline-fit model, params or camera file that will not load is an
infra_error (docs/research/model-load-infra-error.md): the report carries the reason, the gate cannot
pass, and the caller must not send the building to repair or change its status.

Dense captures: at most view_budget.VIEW_BUDGET (24) views are audited, spread over 30 deg azimuth sectors;
frames that cannot see the model are dropped before any image is read; pairs with no baseline are not
triangulated. The report records views_total and views_budget (docs/research/line-edges-view-budget.md).

    line_edges.py --building wiki/b01 [--mode warn|block] [--limap FILE]
Exit 0 when the gate does not fail, 1 on a hard fail or a block-mode miss, 2 on usage.
"""
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import load_frames, load_model, load_params, proj  # noqa: E402
import view_budget  # noqa: E402

NO_OVERLAY = "no edge overlay"
INFRA_ERROR = "infra_error"
CREASE_DEG = 25.0
FACE_TOL = 0.20          # metres: on a face, with room for a few centimetres of triangulation noise
NEAR_M = 0.30            # gutters / fascias parallel to an edge
MIN_LENGTH_M = 1.0
LENGTH_FRAC = 0.10
PX_SLACK = 4.0           # outline-fit tolerance: 4 px is not a new edge
BBOX_MARGIN = 0.5
PARALLEL_DEG = 15.0
DEM_STEP_M = 0.5
DEM_AREA_M2 = 4.0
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
    n = np.zeros(3)
    for i in range(len(p)):
        n += np.cross(p[i], p[(i + 1) % len(p)])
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


def on_face(A, B, faces, tol=FACE_TOL):
    """True when the segment lies in a model face (tile course, siding, shadow on a wall)."""
    samples = (A, (A + B) * 0.5, B)
    for poly in faces:
        plane = _plane(poly)
        if plane is None:
            continue
        n, d, p = plane
        if max(abs(float(np.dot(n, s) - d)) for s in samples) > tol:
            continue
        if _in_poly((A + B) * 0.5, p, n, tol):
            return True
    return False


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


def on_terrain(A, B, ground_z, edges):
    """A horizontal line on the ground, away from the wall base (a cast shadow, not an eave)."""
    if abs(float(A[2]) - ground_z) > 0.40 or abs(float(B[2]) - ground_z) > 0.40:
        return False
    if abs(float(A[2] - B[2])) > 0.35:
        return False
    dist, _par = edge_relation(A, B, edges)
    return dist >= NEAR_M


def inside_volume(A, B, bb0, bb1, margin=BBOX_MARGIN):
    """The whole segment, not just its middle. A fence or a wire in front sticks out."""
    A, B = np.asarray(A, float), np.asarray(B, float)
    lo, hi = bb0 - margin, bb1 + margin
    for p in (A, B, (A + B) * 0.5):
        if not (np.all(p >= lo) and np.all(p <= hi)):
            return False
    return True


def building_bounds(faces):
    pts = np.vstack([np.asarray(p, float) for _n, p in faces])
    return pts.min(0), pts.max(0)


def unexplained(lines, edges, faces, ground_z, gsd, frames=None):
    """lines: list of {a, b, frames?, px?}. Returns those that fail the metric tests."""
    bb0, bb1 = building_bounds(faces)
    longest = float(np.max(bb1 - bb0))
    length_cut = max(MIN_LENGTH_M, LENGTH_FRAC * longest)
    dist_cut = max(NEAR_M, 2.0 * float(gsd))
    projected = [(f, _edge_proj(edges, f)) for f in frames] if frames else None
    bad = []
    for ln in lines:
        A, B = np.asarray(ln["a"], float), np.asarray(ln["b"], float)
        if not inside_volume(A, B, bb0, bb1):
            continue
        if on_terrain(A, B, ground_z, edges):
            continue
        if on_face(A, B, [p for _n, p in faces]):
            continue
        length = float(np.linalg.norm(B - A))
        if length < length_cut:
            continue
        dist, parallel = edge_relation(A, B, edges)
        dist_px = _pixel_gap(A, B, edges, frames, projected) if frames else 1e9
        if dist < dist_cut or parallel or dist_px <= PX_SLACK:
            continue
        ln["_bad"] = True
        item = {k: v for k, v in ln.items() if k != "_bad"}
        item.update(a=[round(float(x), 3) for x in A], b=[round(float(x), 3) for x in B],
                    length_m=round(length, 2), dist_m=round(dist, 2))
        bad.append(item)
    return bad


def _pixel_gap(A, B, edges, frames, projected=None):
    """Median image distance to the nearest model edge, in the camera where that median is smallest.

    One sample kissing a corner is not a 4 px alignment of the whole line. `projected` is
    [(frame, _edge_proj(edges, frame))], computed once per frame by the caller.
    """
    best = 1e9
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
        best = min(best, float(np.median(near)))
    return best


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
def _K(f):
    return np.array([[f["fx"], 0.0, f["cx"]], [0.0, f["fy"], f["cy"]], [0.0, 0.0, 1.0]])


def _P(f):
    return _K(f) @ np.asarray(f["w2c"], float)[:3]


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


def _fundamental(f1, f2):
    R1, t1 = np.asarray(f1["w2c"], float)[:3, :3], np.asarray(f1["w2c"], float)[:3, 3]
    R2, t2 = np.asarray(f2["w2c"], float)[:3, :3], np.asarray(f2["w2c"], float)[:3, 3]
    R = R2 @ R1.T
    t = t2 - R @ t1
    E = np.array([[0, -t[2], t[1]], [t[2], 0, -t[0]], [-t[1], t[0], 0]], float) @ R
    return np.linalg.inv(_K(f2)).T @ E @ np.linalg.inv(_K(f1))


def _epi_dist(uv, F, other):
    x = np.array([uv[0], uv[1], 1.0])
    line = F @ x
    y = np.array([other[0], other[1], 1.0])
    return abs(float(y @ line)) / (np.hypot(line[0], line[1]) + 1e-9)


def _triangulate(uv1, f1, uv2, f2):
    X = cv2.triangulatePoints(_P(f1), _P(f2), np.asarray(uv1, float).reshape(2, 1),
                              np.asarray(uv2, float).reshape(2, 1))
    X = X[:3, 0] / (X[3, 0] + 1e-12)
    if not np.isfinite(X).all():
        return None
    return X


def _reproj(X, frame, uv):
    p, z = proj(frame, X)
    if float(np.asarray(z).reshape(-1)[0]) < 0.2:
        return 1e9
    return float(np.linalg.norm(np.asarray(p).reshape(-1)[:2] - np.asarray(uv, float)))


def _dir_ok(A, B, frame, p, q):
    """Projected 3D direction must follow the detected segment (rejects a crossed match)."""
    uv, z = proj(frame, np.vstack([A, B]))
    if np.any(z < 0.2):
        return False
    d3 = uv[1] - uv[0]
    d2 = np.asarray(q, float) - np.asarray(p, float)
    if np.linalg.norm(d3) < 1.0 or np.linalg.norm(d2) < 1.0:
        return False
    cos = abs(float(np.dot(d3, d2)) / (np.linalg.norm(d3) * np.linalg.norm(d2)))
    return cos >= 0.965  # about 15 degrees


def _epi_matrix(F, P, Q):
    """Distance of every point Q[j] to the epipolar line F @ P[i] -> (len P, len Q). Same rule as _epi_dist."""
    P = np.asarray(P, float).reshape(-1, 2)
    Q = np.asarray(Q, float).reshape(-1, 2)
    L = np.c_[P, np.ones(len(P))] @ np.asarray(F, float).T
    return np.abs(L @ np.c_[Q, np.ones(len(Q))].T) / (np.hypot(L[:, 0], L[:, 1])[:, None] + 1e-9)


def _centre(frame):
    if frame.get("c2w") is not None:
        return np.asarray(frame["c2w"], float)[:3, 3]
    w2c = np.asarray(frame["w2c"], float)
    return -w2c[:3, :3].T @ w2c[:3, 3]


def _pair_cost(F, sa, sb):
    """Symmetric epipolar error of every segment pair, and whether b's segment runs the other way."""
    S0, S1, T0, T1 = sa[:, :2], sa[:, 2:], sb[:, :2], sb[:, 2:]
    e = (_epi_matrix(F, S0, T0) + _epi_matrix(F, S1, T1)
         + _epi_matrix(F.T, T0, S0).T + _epi_matrix(F.T, T1, S1).T) / 4.0
    e2 = (_epi_matrix(F, S0, T1) + _epi_matrix(F, S1, T0)
          + _epi_matrix(F.T, T1, S0).T + _epi_matrix(F.T, T0, S1).T) / 4.0
    flip = e2 < e
    return np.minimum(e, e2), flip


def triangulate_matches(per_view, min_px=18.0, max_epi=2.2):
    """LSD segments seen in two cameras -> 3D segments. per_view: [{frame, segs Nx4}].

    Each segment of view a takes the unused segment of view b with the smallest symmetric epipolar error
    below max_epi (first index on a tie), as before; the errors are computed as one array per pair. A pair
    whose camera centres coincide (rig views of one panorama) has F = 0 and no depth: it is skipped.
    """
    lines = []
    for i in range(len(per_view)):
        for j in range(i + 1, len(per_view)):
            a, b = per_view[i], per_view[j]
            if len(a["segs"]) == 0 or len(b["segs"]) == 0:
                continue
            if np.linalg.norm(_centre(a["frame"]) - _centre(b["frame"])) < view_budget.SAME_CENTRE_M:
                continue
            F = _fundamental(a["frame"], b["frame"])
            sa = np.asarray(a["segs"], float).reshape(-1, 4)
            sb = np.asarray(b["segs"], float).reshape(-1, 4)
            ia = np.flatnonzero(np.hypot(sa[:, 2] - sa[:, 0], sa[:, 3] - sa[:, 1]) >= min_px)
            ib = np.flatnonzero(np.hypot(sb[:, 2] - sb[:, 0], sb[:, 3] - sb[:, 1]) >= min_px)
            if len(ia) == 0 or len(ib) == 0:
                continue
            cost, flips = _pair_cost(F, sa[ia], sb[ib])
            free = np.ones(len(ib), bool)
            for row, ai in enumerate(ia):
                s = sa[ai]
                cand = np.where(free, cost[row], np.inf)
                col = int(np.argmin(cand))
                if not cand[col] < max_epi:
                    continue
                best, best_flip = int(ib[col]), bool(flips[row, col])
                t = sb[best]
                p1, q1 = s[:2], s[2:]
                p2, q2 = (t[2:], t[:2]) if best_flip else (t[:2], t[2:])
                A, B = _triangulate(p1, a["frame"], p2, b["frame"]), _triangulate(q1, a["frame"], q2, b["frame"])
                if A is None or B is None:
                    continue
                err = max(_reproj(A, a["frame"], p1), _reproj(B, a["frame"], q1),
                          _reproj(A, b["frame"], p2), _reproj(B, b["frame"], q2))
                if err > 2.0 or not _dir_ok(A, B, a["frame"], p1, q1) or not _dir_ok(A, B, b["frame"], p2, q2):
                    continue
                length = float(np.linalg.norm(A - B))
                if length < 0.4 or length > 80.0:
                    continue
                if not all(_supported(A, B, other) for other in per_view):
                    continue
                free[col] = False
                lines.append({"a": A, "b": B, "frames": [a["name"], b["name"]],
                              "px": [float(p1[0]), float(p1[1]), float(q1[0]), float(q1[1])]})
    return _merge_lines(lines)


def _supported(A, B, view, px=3.0):
    """A third camera that sees this line must have a detected segment along it."""
    uv, z = proj(view["frame"], np.vstack([np.asarray(A, float), np.asarray(B, float)]))
    if np.any(np.asarray(z) < 0.3):
        return True
    H, W = int(view["frame"]["H"]), int(view["frame"]["W"])
    if np.any(uv[:, 0] < 8) or np.any(uv[:, 0] > W - 8) or np.any(uv[:, 1] < 8) or np.any(uv[:, 1] > H - 8):
        return True
    span = float(np.linalg.norm(uv[1] - uv[0]))
    if span < 28.0:
        return True
    segs = view.get("segs")
    if segs is None or len(segs) == 0:
        return False
    segs = np.asarray(segs, float).reshape(-1, 4)
    d3 = uv[1] - uv[0]
    d2 = segs[:, 2:] - segs[:, :2]
    n2 = np.linalg.norm(d2, axis=1)
    keep = n2 >= 8.0
    if not keep.any():
        return False
    cos = np.abs(d2[keep] @ d3) / (n2[keep] * np.linalg.norm(d3))
    near = segs[keep][cos >= 0.94]
    if len(near) == 0:
        return False
    pts = np.vstack([uv[0], uv[1], (uv[0] + uv[1]) * 0.5])
    return float(_pts_seg_dist(pts, near).mean(axis=0).min()) <= px


def _merge_lines(lines):
    kept = []
    for ln in lines:
        A, B = np.asarray(ln["a"], float), np.asarray(ln["b"], float)
        dup = False
        for prev in kept:
            C, D = np.asarray(prev["a"], float), np.asarray(prev["b"], float)
            if (np.linalg.norm((A + B) * 0.5 - (C + D) * 0.5) < 0.25
                    and abs(np.linalg.norm(A - B) - np.linalg.norm(C - D)) < 0.4):
                for name in ln.get("frames") or []:
                    if name not in prev["frames"]:
                        prev["frames"].append(name)
                dup = True
                break
        if not dup:
            kept.append({"a": np.asarray(A, float), "b": np.asarray(B, float),
                         "frames": list(ln.get("frames") or []), "px": ln.get("px")})
    return kept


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


def visible_segments(edges, frame, ras):
    """Model edges that pass the depth test against the model's own render."""
    if ras is None:
        return []
    zinv, (x0, y0) = ras["zinv"], ras["origin"]
    near = cv2.dilate(zinv, np.ones((3, 3), np.uint8))
    hh, ww = zinv.shape
    segs = []
    for A, B in edges:
        A, B = np.asarray(A, float), np.asarray(B, float)
        uv_e, z_e = proj(frame, np.vstack([A, B]))
        pix = float(np.linalg.norm(uv_e[1] - uv_e[0]))
        n = int(np.clip(pix / 2.0, 8, 400))
        ts = np.linspace(0.0, 1.0, n)
        pts = A + (B - A) * ts[:, None]
        uv, z = proj(frame, pts)
        pi = np.round(uv).astype(int)
        c, r = pi[:, 0] - x0, pi[:, 1] - y0
        idx = np.flatnonzero((z >= 0.3) & (c >= 0) & (r >= 0) & (c < ww) & (r < hh))
        vis = np.zeros(n, bool)
        zi = near[r[idx], c[idx]]
        vis[idx] = (zi > 0) & ((1.0 / z[idx]) >= zi * 0.985 - 1e-4)
        i = 0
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


def _mask_segments(segs, ras, gray):
    """Drop segments that leave the dilated building mask, and very short or flat ones."""
    if ras is None or len(segs) == 0:
        return np.zeros((0, 4))
    sil = (ras["zinv"] > 0).astype(np.uint8)
    sil = cv2.dilate(sil, np.ones((9, 9), np.uint8))
    x0, y0 = ras["origin"]
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    kept = []
    hh, ww = sil.shape
    H, W = gray.shape[:2]
    for s in np.asarray(segs, float).reshape(-1, 4):
        length = float(np.hypot(s[2] - s[0], s[3] - s[1]))
        if length < 14.0:
            continue
        ts = np.linspace(0.0, 1.0, 7)
        xs = s[0] + (s[2] - s[0]) * ts
        ys = s[1] + (s[3] - s[1]) * ts
        inside = 0
        grads = []
        for x, y in zip(xs, ys):
            c, r = int(round(x)) - x0, int(round(y)) - y0
            if 0 <= c < ww and 0 <= r < hh and sil[r, c]:
                inside += 1
            ri, ci = int(np.clip(round(y), 0, H - 1)), int(np.clip(round(x), 0, W - 1))
            grads.append(mag[ri, ci])
        if inside < 3 or float(np.median(grads)) < 8.0:
            continue
        kept.append(s)
    return np.asarray(kept, float).reshape(-1, 4) if kept else np.zeros((0, 4))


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


def prepare_views(frames, names, image_for):
    """Load each requested view. A missing photo or camera is a missing overlay, not a skip."""
    views = []
    for name in names:
        f = frames.get(name)
        if f is None or not _camera_ok(f):
            views.append({"frame": name, "overlay": "missing", "reason": NO_OVERLAY})
            continue
        im = image_for(f)
        if im is None:
            views.append({"frame": name, "overlay": "missing", "reason": NO_OVERLAY})
            continue
        views.append({"frame": name, "overlay": "pending", "cam": f, "image": im})
    return views


def analyze(views, faces, edges, ground_z, limap_lines=None):
    """Fill each pending view (overlay image, counts) and the unexplained-line list.

    3D lines (LIMAP, else triangulated LSD/FLD) are preferred. 2D segments are used only
    when no 3D line was recovered. `views` items with an image are updated in place.
    """
    ready = [v for v in views if v.get("overlay") == "pending"]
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
        gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        x0, y0, x1, y1 = ras["box"]
        detector, segs = detect_segments(gray[y0:y1, x0:x1])
        if len(segs):
            segs = segs.copy()
            segs[:, [0, 2]] += x0
            segs[:, [1, 3]] += y0
        segs = _mask_segments(segs, ras, gray)
        v["segs"] = segs
        v["detector"] = detector
        detected.append({"name": v["frame"], "frame": cam, "segs": segs})
    usable = [v for v in ready if v.get("overlay") == "pending" and v.get("ras") is not None]
    if not usable:
        return []
    gsd = float(np.median([v["ras"]["gsd"] for v in usable]))
    if limap_lines:
        lines3d = [dict(ln, source="limap") for ln in limap_lines]
        source = "limap"
    else:
        lines3d = triangulate_matches(detected)
        source = "triangulated" if lines3d else "2d"
    if source == "2d":
        lines3d = _lift_2d(usable, faces, edges, ground_z, gsd)
        bad = [ln for ln in lines3d if ln.get("unexplained")]
    else:
        bad = unexplained(lines3d, edges, faces, ground_z, gsd, [v["cam"] for v in usable])
    for v in usable:
        cam, ras = v["cam"], v["ras"]
        model_segs = visible_segments(edges, cam, ras)
        photo, magenta = _project_for_view(v, lines3d, source)
        v.update(overlay="drawn", model_lines=len(model_segs), photo_lines=len(photo),
                 unmatched_lines=len(magenta), model_segs=model_segs, photo_segs=photo,
                 bad_segs=magenta, gsd=round(gsd, 4), source=source, detector=v.get("detector") or detector)
        v["sheet"] = render_sheet(v["image"], ras, model_segs, photo, magenta, v["frame"])
        if v["sheet"] is None:
            v["overlay"] = "missing"
            v["reason"] = NO_OVERLAY
    return bad


def _project_for_view(view, lines3d, source):
    cam = view["cam"]
    photo, magenta = [], []
    if source == "2d":
        for ln in lines3d:
            if view["frame"] not in (ln.get("frames") or []):
                continue
            seg = np.asarray(ln["px"], float)
            photo.append(seg)
            if ln.get("_bad") or ln.get("unexplained"):
                magenta.append(seg)
        return photo, magenta
    for ln in lines3d:
        frames = ln.get("frames") or []
        if frames and view["frame"] not in frames:
            continue
        uv, z = proj(cam, np.vstack([ln["a"], ln["b"]]))
        if np.any(z < 0.3):
            continue
        seg = np.array([uv[0, 0], uv[0, 1], uv[1, 0], uv[1, 1]], float)
        photo.append(seg)
        if ln.get("_bad") or ln.get("unexplained"):
            magenta.append(seg)
    return photo, magenta


def _lift_2d(views, faces, edges, ground_z, gsd):
    """Single-view fallback. Metric tests only; a segment on one face and parallel to it is dropped."""
    bb0, bb1 = building_bounds(faces)
    longest = float(np.max(bb1 - bb0))
    length_cut = max(MIN_LENGTH_M, LENGTH_FRAC * longest)
    dist_cut = max(NEAR_M, 2.0 * gsd)
    out = []
    polys = [p for _n, p in faces]
    for v in views:
        projected = _edge_proj(edges, v["cam"])
        for s in v.get("segs") if v.get("segs") is not None else []:
            length_px = float(np.hypot(s[2] - s[0], s[3] - s[1]))
            length_m = length_px * gsd
            dist_px = _pixel_gap_2d(s, edges, v["cam"], projected)
            dist_m = dist_px * gsd
            A, B = _backproject_ends(s, v, ground_z)
            ln = {"a": A, "b": B, "frames": [v["frame"]],
                  "px": [float(s[0]), float(s[1]), float(s[2]), float(s[3])], "source": "2d"}
            drop = False
            if A is not None and on_terrain(A, B, ground_z, edges):
                drop = True
            if A is not None and on_face(A, B, polys):
                drop = True
            if A is not None and not inside_volume(A, B, bb0, bb1):
                drop = True
            _dist3, parallel = (edge_relation(A, B, edges) if A is not None else (dist_m, False))
            unexplained_2d = (not drop and length_m >= length_cut and dist_px > PX_SLACK
                              and dist_m >= dist_cut and not parallel)
            if A is None:
                # no 3D: still apply the pixel rules, and keep a stand-in segment for the message
                c = v["cam"]["c2w"][:3, 3]
                A = np.asarray(c, float)
                B = A + np.array([length_m, 0.0, 0.0])
                ln["a"], ln["b"] = A, B
                unexplained_2d = length_m >= length_cut and dist_px > PX_SLACK and dist_m >= dist_cut
            ln["unexplained"] = bool(unexplained_2d)
            if unexplained_2d:
                ln["length_m"] = round(length_m, 2)
                ln["dist_m"] = round(float(dist_m), 2)
            out.append(ln)
    return out


def _pixel_gap_2d(seg, edges, frame, projected=None):
    a, b = np.asarray(seg[:2], float), np.asarray(seg[2:], float)
    segs = _edge_proj(edges, frame) if projected is None else projected
    if len(segs) == 0:
        return 1e9
    return float(_pts_seg_dist(np.vstack([a, b, (a + b) * 0.5]), segs).min())


def _backproject_ends(seg, view, ground_z):
    """Hit the model depth buffer, else the ground plane. None if the ray never lands."""
    ras, cam = view["ras"], view["cam"]
    pts = []
    for uv in (seg[:2], seg[2:]):
        hit = _depth_point(uv, ras, cam)
        if hit is None:
            hit = _ground_point(uv, cam, ground_z)
        if hit is None:
            return None, None
        pts.append(hit)
    return pts[0], pts[1]


def _depth_point(uv, ras, frame):
    x0, y0 = ras["origin"]
    c, r = int(round(uv[0])) - x0, int(round(uv[1])) - y0
    zinv = ras["zinv"]
    if r < 0 or c < 0 or r >= zinv.shape[0] or c >= zinv.shape[1] or zinv[r, c] <= 0:
        return None
    depth = 1.0 / float(zinv[r, c])
    return _ray_at(uv, frame, depth)


def _ray_at(uv, frame, depth):
    x = (float(uv[0]) - frame["cx"]) / frame["fx"] * depth
    y = (float(uv[1]) - frame["cy"]) / frame["fy"] * depth
    pc = np.array([x, y, depth])
    R = np.asarray(frame["c2w"], float)[:3, :3]
    return R @ pc + np.asarray(frame["c2w"], float)[:3, 3]


def _ground_point(uv, frame, ground_z):
    origin = np.asarray(frame["c2w"], float)[:3, 3]
    direction = _ray_at(uv, frame, 1.0) - origin
    if abs(float(direction[2])) < 1e-8:
        return None
    t = (ground_z - float(origin[2])) / float(direction[2])
    if t < 0.2:
        return None
    return origin + t * direction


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


def dem_flag(faces, xyz, ground_z):
    """A roof-height step of > 0.5 m over several square metres that the model does not have.

    Returns a short sentence, or None. Never raises.
    """
    try:
        xyz = np.asarray(xyz, float).reshape(-1, 3)
        xyz = xyz[np.isfinite(xyz).all(1)]
        if len(xyz) < 10:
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
                    if dem_z - ground_z > DEM_STEP_M:
                        bad += 1
                elif abs(dem_z - model_z) > DEM_STEP_M:
                    bad += 1
        area = bad * step * step
        if area < DEM_AREA_M2:
            return None
        return (f"line-edge dem: roof height differs from the height cloud by > {DEM_STEP_M:g} m "
                f"over {area:.0f} m2. A step between volumes may be missing from the model.")
    except Exception:
        return None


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
            keys = [k for k, rec in data.items() if isinstance(rec, dict)]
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


def audit_arrays(views_in, faces, edges, ground_z, limap_lines=None, dem_xyz=None, log=print):
    """Run the check on already loaded cameras and images. Writes nothing."""
    bad = analyze(views_in, faces, edges, ground_z, limap_lines)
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
    messages = []
    if not overlay_ok:
        messages.append(NO_OVERLAY)
    else:
        messages.extend(line_message(ln) for ln in bad[:8])
    dem_msg = dem_flag(faces, dem_xyz, ground_z) if dem_xyz is not None else None
    return {"overlay_ok": overlay_ok, "lines_ok": not bad, "bad": bad, "messages": messages,
            "dem": dem_msg, "views": [_public_view(v) for v in views_in]}


def _public_view(v):
    return {"frame": v.get("frame"), "overlay": "drawn" if v.get("overlay") == "drawn" else "missing",
            "reason": v.get("reason") if v.get("overlay") != "drawn" else "",
            "model_lines": int(v.get("model_lines") or 0), "photo_lines": int(v.get("photo_lines") or 0),
            "unmatched_lines": int(v.get("unmatched_lines") or 0),
            "detector": v.get("detector") or "", "source": v.get("source") or "",
            "gsd_m_per_px": v.get("gsd")}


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
    visible_names = []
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
        loaded.append({"frame": name, "overlay": "pending", "cam": f, "image": im})
        visible_names.append(name)
        edges = edges + _view_edges(M, P, f, R, T)
    if not loaded:
        view = {"frame": "-", "overlay": "missing", "reason": NO_OVERLAY}
        log_view(view, log)
        loaded = [view]
    ground = float(building_bounds(faces)[0][2]) if faces else 0.0
    gpath = os.path.join(os.path.dirname(model_path), "ground.json")
    if os.path.isfile(gpath):
        try:
            ground = float(json.load(open(gpath, "r", encoding="utf-8")).get("a", ground))
        except (OSError, ValueError, TypeError):
            pass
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
        if dem_xyz is None:
            log("line_edges: dem check skipped (survey file is not a usable height cloud)")
    report = audit_arrays(loaded, faces, edges, ground, limap_lines, dem_xyz, log)
    report["mode"] = mode
    report["ground_z"] = ground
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
           "dem": report.get("dem"),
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
        log(f"line_edges: {exc.__class__.__name__}: {exc}")
        report = {"overlay_ok": False, "lines_ok": False, "messages": [NO_OVERLAY], "dem": None, "views": []}
    rep["line_edges"] = {"mode": mode, "overlay_ok": report["overlay_ok"], "lines_ok": report.get("lines_ok"),
                         "views": report.get("views") or [], "dem": report.get("dem")}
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
        checks["line_edges"] = True
    return rep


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
    print("line_edges: PASS" if report["lines_ok"] and not report.get("dem") else "line_edges: WARN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
