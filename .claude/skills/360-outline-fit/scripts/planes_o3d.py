#!/usr/bin/env python3
"""planes_o3d.py - one plane finder for roofs and rooms (Open3D segment_plane).

Used by structure_card.py (mode "roof") and room_planes.py (mode "room").
Sequential RANSAC, one plane at a time, seeded, with probability=1.0 so every
iteration runs. Each kept plane is a hypothesis: it leaves the sampling pool,
and that removal is not its final membership. On a roof, every point then goes
to the nearest hypothesis by |r|/band, the plane is refit, and that repeats
until the labels settle (cap 10). plane-detection-rootcause-2.md section 3.1.
Rooms keep distance membership. plane-detection-rootcause.md section 3.3.
No silent fallback: if Open3D is not installed, require_open3d() exits 2 with
"pip install open3d".
"""
import math
import os
import sys

import numpy as np
from scipy.spatial import cKDTree

# Roof: voxel 0.1 m, radius cap 1.2 m, min edge 1.0 m, DBSCAN 1.0 m, normals turned up.
# plane-detection-open3d.md threshold table (two cells, half of min_part_m2, 8-connected reach).
ROOF = dict(voxel=0.1, r_max=1.2, min_edge=1.0, eps=1.0, up=(0.0, 0.0, 1.0))
# Room: voxel 0.02 m (the old merge thresh), radius cap 0.25 m, min edge 0.3 m, no DBSCAN split.
# plane-detection-open3d.md threshold table (wall_segments min_len, half of --gap).
ROOM = dict(voxel=0.02, r_max=0.25, min_edge=0.3, eps=None, up=None)

_MODES = {"roof": ROOF, "room": ROOM}
# structure_card DEFAULTS. w = min_explained / max_planes = 0.6 / 12 in ransac_iterations.
MAX_PLANES = 12
MIN_PLANE_PTS = 40
# Gaussian 99.7% band, floored at the roof_logic ridge tolerance. Not tuned.
BAND_FLOOR = 0.02
CORE_DEG = 15.0
# k-planes round cap. Runtime bound only: hitting it cannot choose a kit.
# plane-detection-rootcause-2.md section 3.5.
LABEL_ROUNDS = 10


class _PlaneList(list):
    """A list of planes that can carry labels_unsettled.

    A built-in list has no instance dictionary, so the flag cannot sit on it.
    """


def require_open3d():
    """Import Open3D, or exit 2 with the install line. One thread so two runs on one cloud agree."""
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    try:
        import open3d as o3d
    except ImportError as exc:
        print(f"open3d: {exc}", file=sys.stderr)
        print("pip install open3d", file=sys.stderr)
        raise SystemExit(2)
    o3d.utility.set_verbosity_level(o3d.utility.VerbosityLevel.Error)
    return o3d


def _cloud(o3d, X):
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(np.ascontiguousarray(X, dtype=np.float64))
    return pcd


def ransac_iterations(p=0.99, w=0.05, s=3):
    """k = ln(1-p) / ln(1-w^s). Hartley & Zisserman 2004, section 4.7.1.

    w = min_explained / max_planes = 0.6 / 12. Returns 36840.
    """
    k = math.log(1.0 - p) / math.log(1.0 - w ** s)
    return int(math.ceil(k))


def noise_sigma(X, k=20):
    """Median of sqrt(lambda_min) of the k-NN covariance (Pauly, Gross & Kobbelt 2002), in metres.

    Above 200,000 points, every ceil(N/200,000)-th point. The stride is deterministic.
    """
    o3d = require_open3d()
    X = np.asarray(X, np.float64)
    if len(X) > 200_000:
        step = int(math.ceil(len(X) / 200_000.0))
        X = np.ascontiguousarray(X[::step])
    if len(X) < max(3, k):
        return 0.0
    pcd = _cloud(o3d, X)
    pcd.estimate_covariances(o3d.geometry.KDTreeSearchParamKNN(int(k)))
    cov = np.asarray(pcd.covariances)
    if cov.ndim != 3 or cov.shape[0] == 0:
        return 0.0
    ev = np.linalg.eigvalsh(cov)
    lam = np.sqrt(np.clip(ev[:, 0], 0.0, None))
    lam = lam[np.isfinite(lam)]
    if len(lam) == 0:
        return 0.0
    return float(np.median(lam))


def _fit_svd(Q, up):
    """Least-squares plane. Roofs flip so n points with `up`; rooms keep the SVD sign."""
    c = np.asarray(Q, float).mean(0)
    _, _, vt = np.linalg.svd(Q - c, full_matrices=False)
    n = np.asarray(vt[-1], float)
    n = n / (np.linalg.norm(n) or 1.0)
    if up is not None and float(n @ np.asarray(up, float)) < 0.0:
        n = -n
    return n, -float(n @ c)


def _robust_sigma(residual):
    """1.4826 * MAD (Rousseeuw & Leroy 1987). residual is signed plane distance."""
    med = float(np.median(residual))
    mad = float(np.median(np.abs(residual - med)))
    return 1.4826 * mad


def _plane_axes(n):
    n = np.asarray(n, float)
    n = n / (np.linalg.norm(n) or 1.0)
    tmp = np.array([1.0, 0.0, 0.0]) if abs(float(n[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    ax = np.cross(n, tmp)
    ax = ax / (np.linalg.norm(ax) or 1.0)
    ay = np.cross(n, ax)
    return ax, ay


def _smaller_extent(Q, n, lo=2.0, hi=98.0):
    """Smaller in-plane side after the uniform 2-98 correction. plane-detection-rootcause.md 3.2."""
    if len(Q) < 2:
        return 0.0
    ax, ay = _plane_axes(n)
    u, v = Q @ ax, Q @ ay
    scale = (hi - lo) / 100.0
    du = (float(np.percentile(u, hi)) - float(np.percentile(u, lo))) / scale
    dv = (float(np.percentile(v, hi)) - float(np.percentile(v, lo))) / scale
    return float(min(du, dv))


def _detection_cloud(o3d, X, voxel):
    full = _cloud(o3d, X)
    det = full.voxel_down_sample(float(voxel))
    if len(det.points) < 3:
        det = full
    if len(det.points) >= 20:
        cleaned, _ind = det.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
        if len(cleaned.points) >= 3:
            det = cleaned
    return det


def _largest_cluster(labels):
    """DBSCAN cluster with the most points. Noise (-1) is not a cluster.

    An equal count keeps the lower label. plane-detection-rootcause-2.md section 3.1.
    """
    labels = np.asarray(labels)
    good = labels[labels >= 0]
    if good.size == 0:
        return None
    return int(np.argmax(np.bincount(good.astype(np.int64))))


def _assign_nearest(X, planes):
    """Label of the nearest plane by |r|/band, or -1. The lower index wins a tie.

    A point is a candidate only where |r| <= band. Bradley and Mangasarian 2000.
    plane-detection-rootcause-2.md section 3.1.
    """
    if not planes:
        return np.full(len(X), -1, dtype=np.int64)
    ratio = np.column_stack([np.abs(X @ p["n"] + p["d"]) / float(p["band"]) for p in planes])
    nearest = np.argmin(ratio, axis=1)
    best = ratio[np.arange(len(X)), nearest]
    return np.where(best <= 1.0, nearest, -1).astype(np.int64)


def _refit_assigned(o3d, X, idx, up, eps):
    """SVD refit. DBSCAN (eps unchanged) keeps the component with the most points.

    Fewer than 3 points returns None. The caller keeps that slot's equation so
    plane indices stay fixed for the rest of the round.
    """
    idx = np.asarray(idx, np.int64)
    if eps and len(idx) >= 3:
        labels = np.asarray(_cloud(o3d, X[idx]).cluster_dbscan(
            eps=float(eps), min_points=3, print_progress=False))
        lab = _largest_cluster(labels)
        if lab is not None:
            idx = idx[labels == lab]
    if len(idx) < 3:
        return None
    n, d = _fit_svd(X[idx], up)
    residual = X[idx] @ n + d
    sigma = _robust_sigma(residual)
    band = max(3.0 * sigma, BAND_FLOOR)
    return {"n": np.asarray(n, float), "d": float(d), "idx": idx.astype(np.int64),
            "sigma": float(sigma), "band": float(band)}


def _reassign_and_refit(o3d, X, planes, up, eps, rounds=LABEL_ROUNDS):
    """k-planes on the full cloud. Returns (planes, settled).

    Assign every point, refit, and repeat until the labels match the previous
    round. The cap is LABEL_ROUNDS. Hitting it leaves settled false and does
    not choose a kit. Bradley and Mangasarian 2000.
    plane-detection-rootcause-2.md section 3.1.
    """
    planes = [dict(p) for p in planes]
    lab = None
    settled = False
    if not planes:
        return [], True
    for _ in range(int(rounds)):
        new = _assign_nearest(X, planes)
        if lab is not None and np.array_equal(new, lab):
            settled = True
            break
        lab = new
        for k in range(len(planes)):
            refit = _refit_assigned(o3d, X, np.flatnonzero(lab == k), up, eps)
            if refit is not None:
                planes[k] = refit
    out = []
    for k, p in enumerate(planes):
        if "idx" not in p or len(p["idx"]) < 3:
            continue
        if lab is not None and int(np.count_nonzero(lab == k)) < 3:
            continue
        out.append(p)
    return out, settled


def _order_hypotheses(X, kept, nearest, n_det):
    """Hypotheses sorted by the same centroid key as the detect output.

    Assignment ties use this order: the lower index wins.
    plane-detection-rootcause-2.md section 3.1.
    """
    owner = np.full(n_det, -1, dtype=np.int64)
    for i, p in enumerate(kept):
        owner[p["members"]] = i
    found = []
    for i, p in enumerate(kept):
        take = (owner[nearest] == i) & (np.abs(X @ p["n"] + p["d"]) <= p["b_p"])
        idx = np.flatnonzero(take).astype(np.int64)
        if len(idx) < 3:
            continue
        c = X[idx].mean(0)
        found.append((round(float(c[0]), 4), round(float(c[1]), 4), round(float(c[2]), 4),
                      -int(len(idx)),
                      {"n": np.asarray(p["n"], float), "d": float(p["d"]), "band": float(p["b_p"])}))
    found.sort(key=lambda row: row[:4])
    return [row[4] for row in found]


def _best_cluster(labels, members, core):
    """Label of the cluster that holds the most core points. Noise (-1) is not a cluster."""
    if labels.size == 0 or not np.any(labels >= 0):
        return None
    core_set = set(int(i) for i in core)
    best = None
    for lab in sorted(set(int(v) for v in labels if int(v) >= 0)):
        idx = members[labels == lab]
        n_core = sum(1 for i in idx if int(i) in core_set)
        n_pts = int(len(idx))
        # most core points, then most points, then the smaller label
        key = (n_core, n_pts, -lab)
        if best is None or key > best[0]:
            best = (key, lab)
    return None if best is None or best[0][0] == 0 else best[1]


def detect(X, mode, split_deg=None, seed=0):
    """Planes in X. Each item is {n, d, idx, sigma, band}; idx is int64 into X.

    mode "roof" orients normals up. The search keeps hypotheses only. Final roof
    membership is the k-planes loop (section 3.1 of plane-detection-rootcause-2.md).
    The returned list has labels_unsettled set when that loop hits its cap.
    mode "room" keeps distance membership. split_deg is the core normal angle
    (default 15, structure_card merge_deg). Callers that omit it are unchanged.
    """
    if mode not in _MODES:
        raise ValueError("mode is 'roof' or 'room'")
    if split_deg is None:
        split_deg = CORE_DEG
    o3d = require_open3d()
    cfg = _MODES[mode]
    X = np.asarray(X, np.float64)
    if len(X) < 3:
        return []
    det = _detection_cloud(o3d, X, cfg["voxel"])
    if len(det.points) < 3:
        return []
    sigma_hat = noise_sigma(X, k=20)
    band0 = max(3.0 * sigma_hat, BAND_FLOOR)
    radius = float(np.clip(10.0 * sigma_hat, 3.0 * float(cfg["voxel"]), float(cfg["r_max"])))
    det.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=30))
    up = None if cfg["up"] is None else np.asarray(cfg["up"], dtype=np.float64)
    if up is not None:
        det.orient_normals_to_align_with_direction(up)
    pts = np.asarray(det.points, dtype=np.float64)
    normals = np.asarray(det.normals, dtype=np.float64)
    if len(pts) < 3 or normals.shape[0] != len(pts):
        return []
    tree = cKDTree(pts)
    _dist, nearest = tree.query(X, k=1)
    nearest = np.asarray(nearest, dtype=np.int64)
    remaining = np.arange(len(pts), dtype=np.int64)
    cos_t = float(np.cos(np.deg2rad(float(split_deg))))
    k_iter = ransac_iterations()
    eps = cfg["eps"]
    kept = []
    for _ in range(MAX_PLANES):
        if len(remaining) < 3:
            break
        o3d.utility.random.seed(int(seed))
        model, inliers = _cloud(o3d, pts[remaining]).segment_plane(
            float(band0), 3, int(k_iter), probability=1.0)
        inliers = np.asarray(inliers, dtype=np.int64)
        if len(inliers) < 3:
            break
        raw = np.asarray(model, dtype=np.float64).reshape(4)
        scale = float(np.linalg.norm(raw[:3])) or 1.0
        n = raw[:3] / scale
        d = float(raw[3] / scale)
        if up is not None and float(n @ up) < 0.0:
            n = -n
            d = -d
        inl = remaining[inliers]
        nrm = normals[inl]
        ok = np.isfinite(nrm).all(1) & (np.abs(nrm @ n) >= cos_t)
        core = inl[ok]
        if len(core) < 3:
            break
        n, d = _fit_svd(pts[core], up)
        b_p = max(3.0 * _robust_sigma(pts[core] @ n + d), BAND_FLOOR)
        members = remaining[np.abs(pts[remaining] @ n + d) <= b_p]
        if len(members) < 3:
            break
        if eps:
            labels = np.asarray(_cloud(o3d, pts[members]).cluster_dbscan(
                eps=float(eps), min_points=3, print_progress=False))
            lab = _best_cluster(labels, members, core)
            if lab is None:
                break
            members = members[labels == lab]
            if len(members) < 3:
                break
        n_full = int(np.count_nonzero(
            nearest_isin(nearest, members, len(pts)) & (np.abs(X @ n + d) <= b_p)))
        if _smaller_extent(pts[members], n) < float(cfg["min_edge"]) or n_full < MIN_PLANE_PTS:
            break
        kept.append({"n": np.asarray(n, float), "d": float(d), "members": np.asarray(members, np.int64),
                     "b_p": float(b_p)})
        drop = np.zeros(len(pts), dtype=bool)
        drop[members] = True
        remaining = remaining[~drop[remaining]]

    if mode == "roof":
        hypotheses = _order_hypotheses(X, kept, nearest, len(pts))
        out, settled = _reassign_and_refit(o3d, X, hypotheses, up, eps)
        unsettled = not settled
    else:
        unsettled = False
        owner = np.full(len(pts), -1, dtype=np.int64)
        for i, p in enumerate(kept):
            owner[p["members"]] = i
        out = []
        for i, p in enumerate(kept):
            take = (owner[nearest] == i) & (np.abs(X @ p["n"] + p["d"]) <= p["b_p"])
            idx = np.flatnonzero(take).astype(np.int64)
            if len(idx) < 3:
                continue
            sigma = _robust_sigma(X[idx] @ p["n"] + p["d"])
            out.append({"n": np.asarray(p["n"], float), "d": float(p["d"]), "idx": idx,
                        "sigma": float(sigma), "band": float(p["b_p"])})
    out.sort(key=lambda p: (round(float(X[p["idx"]].mean(0)[0]), 4),
                            round(float(X[p["idx"]].mean(0)[1]), 4),
                            round(float(X[p["idx"]].mean(0)[2]), 4),
                            -int(len(p["idx"]))))
    flagged = _PlaneList(out)
    flagged.labels_unsettled = bool(unsettled)
    return flagged


def nearest_isin(nearest, members, n_det):
    """True where nearest is one of members. nearest is an index per full point.

    n_det is the detection-cloud length. A detection point that is nobody's nearest
    neighbour is still a valid member index, so the mark array is that long.
    """
    mark = np.zeros(int(n_det), dtype=bool)
    if len(members):
        mark[np.asarray(members, np.int64)] = True
    return mark[nearest] if len(nearest) else np.zeros(0, dtype=bool)
