# M1 as a diagnostic patch: plane-detection-rootcause-3.md section 3.1. Not repository code.
# Appended to a copy of planes_o3d.py, or exec'd into its namespace. A point takes the nearest
# in-band plane whose normal is within CORE_DEG of its own; a point no in-band plane agrees with
# falls back to the nearest in-band plane by |r|/band (today's rule).
_M1_COS = math.cos(math.radians(CORE_DEG))


def _m1_normals(o3d, X, up):
    """Each point takes the normal of its nearest detection point, computed as detect() computes it."""
    det = _detection_cloud(o3d, X, ROOF["voxel"])
    sig = noise_sigma(X, k=20)
    radius = float(np.clip(10.0 * sig, 3.0 * float(ROOF["voxel"]), float(ROOF["r_max"])))
    det.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=30))
    if up is not None:
        det.orient_normals_to_align_with_direction(np.asarray(up, dtype=np.float64))
    pts = np.asarray(det.points, dtype=np.float64)
    nrm = np.asarray(det.normals, dtype=np.float64)
    _d, nn = cKDTree(pts).query(X, k=1)
    return nrm[np.asarray(nn, dtype=np.int64)]


def _m1_assign(X, M, planes):
    if not planes:
        return np.full(len(X), -1, dtype=np.int64)
    ratio = np.column_stack([np.abs(X @ p["n"] + p["d"]) / float(p["band"]) for p in planes])
    agree = np.column_stack([np.abs(M @ p["n"]) >= _M1_COS for p in planes])
    inband = ratio <= 1.0
    comp = inband & agree
    use = np.where(comp.any(axis=1)[:, None],
                   np.where(comp, ratio, np.inf),
                   np.where(inband, ratio, np.inf))
    best = np.argmin(use, axis=1)
    ok = np.isfinite(use[np.arange(len(X)), best])
    return np.where(ok, best, -1).astype(np.int64)


def _reassign_and_refit(o3d, X, planes, up, eps, rounds=LABEL_ROUNDS):
    planes = [dict(p) for p in planes]
    if not planes:
        return [], True
    M = _m1_normals(o3d, X, up)
    lab = None
    settled = False
    for _ in range(int(rounds)):
        new = _m1_assign(X, M, planes)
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
