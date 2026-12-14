#!/usr/bin/env python3
"""planes_o3d.py - one plane finder for roofs and rooms (Open3D detect_planar_patches).

Used by structure_card.py (mode "roof") and room_planes.py (mode "room"). The detector is
Araújo & Oliveira 2020 as shipped by Open3D (MIT). No numpy RANSAC and no silent fallback:
if Open3D is not installed, require_open3d() exits 2 with "pip install open3d".

Steps and every number are in docs/research/plane-detection-open3d.md. Inliers always come
from the full cloud passed in; the voxel grid and the outlier filter are for detection only.
"""
import os
import sys

import numpy as np

# Roof: voxel 0.1 m, radius cap 1.2 m, min edge 1.0 m, DBSCAN 1.0 m, normals turned up.
# plane-detection-open3d.md threshold table (two cells, half of min_part_m2, 8-connected reach).
ROOF = dict(voxel=0.1, r_max=1.2, min_edge=1.0, eps=1.0, up=(0.0, 0.0, 1.0))
# Room: voxel 0.02 m (the old merge thresh), radius cap 0.25 m, min edge 0.3 m, no split, normals left as estimated.
# plane-detection-open3d.md threshold table (wall_segments min_len, half of --gap).
ROOM = dict(voxel=0.02, r_max=0.25, min_edge=0.3, eps=None, up=None)

_MODES = {"roof": ROOF, "room": ROOM}


def require_open3d():
    """Import Open3D, or exit 2 with the install line. One thread so two runs on one cloud agree."""
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    try:
        import open3d as o3d
    except ImportError:
        print("pip install open3d", file=sys.stderr)
        raise SystemExit(2)
    o3d.utility.set_verbosity_level(o3d.utility.VerbosityLevel.Error)
    return o3d


def _cloud(o3d, X):
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(np.ascontiguousarray(X, dtype=np.float64))
    return pcd


def noise_sigma(X, k=20):
    """Median of sqrt(lambda_min) of the k-NN covariance (Pauly, Gross & Kobbelt 2002), in metres."""
    o3d = require_open3d()
    X = np.asarray(X, np.float64)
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


def _as3(v):
    return np.asarray(v, dtype=np.float64).reshape(3)


def detect(X, mode):
    """Planes in X. Each item is {n, d, idx, sigma, band}; idx is int64 into X.

    mode "roof" orients normals up and splits each plane with DBSCAN. mode "room" does neither:
    room_planes.orient_inward and wall_segments do that work.
    """
    if mode not in _MODES:
        raise ValueError("mode is 'roof' or 'room'")
    o3d = require_open3d()
    cfg = _MODES[mode]
    X = np.asarray(X, np.float64)
    if len(X) < 3:
        return []
    full = _cloud(o3d, X)
    det = full.voxel_down_sample(float(cfg["voxel"]))
    if len(det.points) < 3:
        det = full
    if len(det.points) >= 20:
        cleaned, _ind = det.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
        if len(cleaned.points) >= 3:
            det = cleaned
    if len(det.points) < 3:
        return []
    sigma_hat = noise_sigma(np.asarray(det.points), k=20)
    r = float(np.clip(10.0 * sigma_hat, 3.0 * float(cfg["voxel"]), float(cfg["r_max"])))
    det.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=r, max_nn=30))
    up = cfg["up"]
    if up is not None:
        det.orient_normals_to_align_with_direction(np.asarray(up, dtype=np.float64))
    patches = det.detect_planar_patches(
        60, 75, 0.75, float(cfg["min_edge"]), 0, o3d.geometry.KDTreeSearchParamKNN(30))

    raw = []
    for obb in patches:
        R = np.asarray(obb.R, dtype=np.float64)
        n = R[:, 2].copy()
        n = n / (np.linalg.norm(n) or 1.0)
        if up is not None and float(n @ np.asarray(up, float)) < 0.0:
            n = -n
        center = _as3(obb.center)
        d0 = -float(n @ center)
        # Open3D 0.18+: this method is on the box and takes the point vector.
        idx0 = np.asarray(obb.get_point_indices_within_bounding_box(full.points), dtype=np.int64)
        if len(idx0) < 3:
            continue
        sigma_p = _robust_sigma(X[idx0] @ n + d0)
        band = 3.0 * sigma_p
        extent = _as3(obb.extent)
        extent = extent.copy()
        extent[2] = max(float(extent[2]), 6.0 * sigma_p)
        wide = o3d.geometry.OrientedBoundingBox(center, R, extent)
        idx = np.asarray(wide.get_point_indices_within_bounding_box(full.points), dtype=np.int64)
        if len(idx) == 0:
            continue
        # numerical dust only: a perfect plane has band 0 and distances of ~1e-15
        limit = band if band > 0.0 else 1e-8
        idx = idx[np.abs(X[idx] @ n + d0) <= limit]
        if len(idx) < 3:
            continue
        n, d = _fit_svd(X[idx], up)
        dist = np.abs(X[idx] @ n + d)
        idx = idx[dist <= limit]
        if len(idx) < 3:
            continue
        raw.append({"n": n, "d": float(d), "idx": idx, "sigma": float(sigma_p), "band": float(band),
                    "dist": dist[dist <= limit]})

    # a point claimed by two patches goes to the nearer plane
    owner = {}
    for i, p in enumerate(raw):
        for j, pt in enumerate(p["idx"]):
            dist = float(p["dist"][j])
            pt = int(pt)
            prev = owner.get(pt)
            if prev is None or dist < prev[0] - 1e-15 or (abs(dist - prev[0]) <= 1e-15 and i < prev[1]):
                owner[pt] = (dist, i)
    grouped = [[] for _ in raw]
    for pt, (_dist, i) in owner.items():
        grouped[i].append(pt)

    out = []
    eps = cfg["eps"]
    for i, p in enumerate(raw):
        idx = np.asarray(sorted(grouped[i]), dtype=np.int64)
        if len(idx) < 3:
            continue
        if eps:
            labels = np.asarray(_cloud(o3d, X[idx]).cluster_dbscan(eps=float(eps), min_points=3, print_progress=False))
            if labels.size == 0 or not (labels >= 0).any():
                continue
            counts = np.bincount(labels[labels >= 0])
            idx = idx[labels == int(counts.argmax())]
            if len(idx) < 3:
                continue
            n, d = _fit_svd(X[idx], up)
        else:
            n, d = p["n"], p["d"]
        out.append({"n": np.asarray(n, float), "d": float(d), "idx": np.asarray(idx, np.int64),
                    "sigma": float(p["sigma"]), "band": float(p["band"])})
    out.sort(key=lambda p: (round(float(X[p["idx"]].mean(0)[0]), 4),
                            round(float(X[p["idx"]].mean(0)[1]), 4),
                            round(float(X[p["idx"]].mean(0)[2]), 4),
                            -int(len(p["idx"]))))
    return out
