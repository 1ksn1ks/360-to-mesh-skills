# M4 as a diagnostic patch: plane-detection-rootcause-3.md section 7.4. Not repository code.
# exec'd into planes_o3d's namespace after m1_patch.py. M4_COMPAT: a roof hypothesis takes out of the
# pool only the in-band points whose normal agrees with it, plus the disagreeing in-band points within
# one normal radius of those (blended normals). M4_CONTINUE: a rejected candidate's RANSAC inliers leave
# the pool and the search goes on (rootcause-2 section 3.2). Both False is today's detect (check C0).
M4_COMPAT = True
M4_CONTINUE = True
DETECT_TRACE = []


def _m4_normal_radius(pts, radius):
    """The neighbourhood a normal really used: min(radius, median distance to the 30th neighbour)."""
    k = min(30, len(pts))
    dist, _i = cKDTree(pts).query(pts, k=k)
    dist = np.asarray(dist)
    far = dist[:, -1] if dist.ndim == 2 else dist
    return float(min(float(radius), float(np.median(far))))


def _m4_candidate(o3d, X, pts, normals, nearest, remaining, inl, n, d, up, cos_t, eps, r_n, min_edge,
                  compat, row):
    nrm = normals[inl]
    ok = np.isfinite(nrm).all(1) & (np.abs(nrm @ n) >= cos_t)
    core = inl[ok]
    row["core"] = int(len(core))
    if len(core) < 3:
        return "core", None
    n, d = _fit_svd(pts[core], up)
    row["tilt"] = round(float(np.degrees(np.arccos(min(1.0, abs(float(n[2])))))), 1)
    b_p = max(3.0 * _robust_sigma(pts[core] @ n + d), BAND_FLOOR)
    row["b_p"] = round(float(b_p), 3)
    inband = remaining[np.abs(pts[remaining] @ n + d) <= b_p]
    if compat:
        nb = normals[inband]
        agree = np.isfinite(nb).all(1) & (np.abs(nb @ n) >= cos_t)
        members, other = inband[agree], inband[~agree]
    else:
        members, other = inband, inband[:0]
    if len(members) < 3:
        return "members", None
    if eps:
        labels = np.asarray(_cloud(o3d, pts[members]).cluster_dbscan(
            eps=float(eps), min_points=3, print_progress=False))
        lab = _best_cluster(labels, members, core)
        if lab is None:
            return "dbscan", None
        members = members[labels == lab]
        if len(members) < 3:
            return "dbscan", None
    row["kept_out"] = 0
    if len(other):
        dist, _i = cKDTree(pts[members]).query(pts[other], k=1)
        near = other[np.asarray(dist) <= r_n]
        row["kept_out"] = int(len(other) - len(near))
        members = np.union1d(members, near).astype(np.int64)
    row["members"] = int(len(members))
    row["xyz"] = pts[members]
    n_full = int(np.count_nonzero(
        nearest_isin(nearest, members, len(pts)) & (np.abs(X @ n + d) <= b_p)))
    ext = _smaller_extent(pts[members], n)
    row["extent"] = round(float(ext), 2)
    row["n_full"] = n_full
    if ext < float(min_edge):
        return "min_edge", None
    if n_full < MIN_PLANE_PTS:
        return "points", None
    return "", {"n": np.asarray(n, float), "d": float(d), "members": np.asarray(members, np.int64),
                "b_p": float(b_p)}


def detect(X, mode, split_deg=None, seed=0):
    """Today's detect with M4 (section 7.4) behind M4_COMPAT and M4_CONTINUE. Roof mode only."""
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
    compat = bool(M4_COMPAT) and mode == "roof"
    go_on = bool(M4_CONTINUE) and mode == "roof"
    r_n = _m4_normal_radius(pts, radius) if compat else 0.0
    floor = MIN_PLANE_PTS if go_on else 3
    kept, attempts = [], 0
    DETECT_TRACE.clear()
    while len(kept) < MAX_PLANES and len(remaining) >= floor:
        if not go_on and attempts >= MAX_PLANES:
            break
        attempts += 1
        o3d.utility.random.seed(int(seed))
        model, inliers = _cloud(o3d, pts[remaining]).segment_plane(
            float(band0), 3, int(k_iter), probability=1.0)
        inliers = np.asarray(inliers, dtype=np.int64)
        if len(inliers) < floor:
            break
        raw = np.asarray(model, dtype=np.float64).reshape(4)
        scale = float(np.linalg.norm(raw[:3])) or 1.0
        n = raw[:3] / scale
        d = float(raw[3] / scale)
        if up is not None and float(n @ up) < 0.0:
            n = -n
            d = -d
        inl = remaining[inliers]
        row = {"attempt": attempts, "inliers": int(len(inl))}
        why, hyp = _m4_candidate(o3d, X, pts, normals, nearest, remaining, inl, n, d, up, cos_t, eps,
                                 r_n, cfg["min_edge"], compat, row)
        row["verdict"] = why or "kept"
        DETECT_TRACE.append(row)
        drop = np.zeros(len(pts), dtype=bool)
        if hyp is None:
            if not go_on:
                break
            drop[inl] = True
        else:
            kept.append(hyp)
            drop[hyp["members"]] = True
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
