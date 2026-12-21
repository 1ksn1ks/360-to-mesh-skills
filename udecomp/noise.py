"""Noise model (docs/research/universal-decomposition.md, section 2): measured, per source, with bias.

    kappa = calibrate_kappa(points, z, f, beta)["kappa"]
    sigma_i = point_sigma(z, f, beta, kappa, sigma_src)
    keep = poisson_thin(points, thinning_spacing(sigma_xy))
    model = fit_inverse_depth_bias(z_raw, xhat, yhat, z_anchor)

numpy + scipy only.
"""
import math

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

MAD_TO_SIGMA = 1.4826
RAYLEIGH_MEDIAN = math.sqrt(2 * math.log(2))      # median of a Rayleigh(1) variable
SIN_BETA_FLOOR = 0.1                              # section 2: max(sin beta, 0.1)
MIN_ANCHORS = 50                                  # section 2: weight 0 below 50 anchors per depth bin
SOURCE_MAX_RANGE = {"mapany": 20.0}               # section 2: MapAnything-Apache weight 0 beyond 20 m
HUBER_DELTA = 1.345                               # 95 % efficiency at the Gaussian (Huber 1981)
NORMAL_COS = 0.9                                  # CGAL Efficient RANSAC default normal_threshold (about 25.8 deg)


def robust_sigma(r, center=True):
    """1.4826 * MAD (median absolute deviation from the median, or from 0 with center=False)."""
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return float("nan")
    m = np.median(r) if center else 0.0
    return float(MAD_TO_SIGMA * np.median(np.abs(r - m)))


# ----------------------------------------------------------------------------- planes

def fit_plane(P, w=None):
    """Least-squares plane: unit normal n and offset d with n . x = d."""
    w = np.ones(len(P)) if w is None else np.asarray(w, float)
    c = (w[:, None] * P).sum(0) / w.sum()
    Q = (P - c) * np.sqrt(w)[:, None]
    _, _, Vt = np.linalg.svd(Q, full_matrices=False)
    n = Vt[-1]
    return n, float(n @ c)


def ransac_plane(P, thresh, rng, iters=300, normals=None, cos_min=NORMAL_COS):
    """RANSAC (Fischler and Bolles 1981) with a least-squares refit on the inliers. With normals, an inlier must
    also face the plane's way (|n_i . n| >= cos_min, Schnabel et al. 2007), so the edge band of a neighbouring
    face is not counted as noise of this one."""
    n_pts = len(P)

    def inliers(nv, d):
        ok = np.abs(P @ nv - d) <= thresh
        if normals is not None:
            ok &= np.abs(normals @ nv) >= cos_min
        return ok

    if n_pts < 3:
        return None
    best, best_cnt = None, 0
    for _ in range(iters):
        a, b, c = P[rng.choice(n_pts, 3, replace=False)]
        nv = np.cross(b - a, c - a)
        ln = np.linalg.norm(nv)
        if ln < 1e-12:
            continue
        nv /= ln
        cnt = int(inliers(nv, float(nv @ a)).sum())
        if cnt > best_cnt:
            best, best_cnt = (nv, float(nv @ a)), cnt
    if best is None:
        return None
    inl = inliers(*best)
    for _ in range(2):
        n, d = fit_plane(P[inl])
        inl = inliers(n, d)
    return n, d, inl


def extract_planes(P, rng, thresh=None, min_inliers=500, max_planes=8, iters=300, normals=None):
    """Greedy RANSAC planes. thresh defaults to 2 % of the bounding-box diagonal: a coarse support only, the
    per-point inlier test happens in calibrate_kappa. Returns [(normal, offset, point indices)]."""
    P = np.asarray(P, float)
    if thresh is None:
        thresh = 0.02 * float(np.linalg.norm(P.max(0) - P.min(0)))
    rest = np.arange(len(P))
    out = []
    while len(rest) >= min_inliers and len(out) < max_planes:
        r = ransac_plane(P[rest], thresh, rng, iters, None if normals is None else normals[rest])
        if r is None or r[2].sum() < min_inliers:
            break
        n, d, inl = r
        out.append((n, d, rest[inl]))
        rest = rest[~inl]
    return out


def range_factor(z, f, beta):
    """g_i = (z_i / f_i) / max(sin beta_i, 0.1): the pixel-to-metre factor of section 2."""
    return (np.asarray(z, float) / np.asarray(f, float)) / np.maximum(np.sin(np.asarray(beta, float)), SIN_BETA_FLOOR)


def point_sigma(z, f, beta, kappa, sigma_src=0.0):
    """sigma_i = max(sigma_src(z_i), kappa * g_i), metres."""
    return np.maximum(np.asarray(sigma_src, float), kappa * range_factor(z, f, beta))


def calibrate_kappa(P, z, f, beta, rng=None, thresh=None, min_inliers=500, max_planes=8, normals=None):
    """Matching precision kappa (pixels) from large planes.

    Section 2 asks for the kappa that makes the median predicted sigma on the planes equal 1.4826 MAD of the
    plane residuals. That rule is exact only when g_i is constant: the MAD of a mixture of Gaussians with
    different widths is not the median width. We therefore normalise each residual by its own g_i first:
    u_i = d_i / g_i ~ N(0, kappa^2), so kappa = 1.4826 MAD(u) on the plane inliers, and the inliers are
    re-selected per point (|u_i| <= 3 kappa) instead of with one metric threshold that clips far points.
    The section 2 rule is returned too, as kappa_median_rule, for comparison. Pass normals: without them the edge
    band of each neighbouring face counts as plane noise and kappa comes out high."""
    rng = np.random.default_rng(0) if rng is None else rng
    g = range_factor(z, f, beta)
    planes = extract_planes(P, rng, thresh=thresh, min_inliers=min_inliers, max_planes=max_planes, normals=normals)
    if not planes:
        return {"kappa": float("nan"), "n_planes": 0}
    idx, res = [], []
    for n, d, ii in planes:
        idx.append(ii)
        res.append(P[ii] @ n - d)
    idx, res = np.concatenate(idx), np.concatenate(res)
    u = res / g[idx]
    kappa = robust_sigma(u, center=False)
    for _ in range(3):
        inl = np.abs(u) <= 3 * kappa
        kappa = robust_sigma(u[inl], center=False) / _truncated_mad_factor(3.0)
    per_plane, sig_hat = [], []
    start = 0
    for n, d, ii in planes:
        uu = u[start:start + len(ii)]
        rr = res[start:start + len(ii)]
        start += len(ii)
        per_plane.append(robust_sigma(uu, center=False))
        sig_hat.append(robust_sigma(rr, center=False))
    kappa_median_rule = float(np.median([s / np.median(g[ii]) for s, (_, _, ii) in zip(sig_hat, planes)]))
    return {"kappa": float(kappa), "n_planes": len(planes), "per_plane": per_plane, "sigma_hat": sig_hat,
            "kappa_median_rule": kappa_median_rule, "n_points": int(len(idx))}


def _truncated_mad_factor(c):
    """MAD of N(0,1) truncated at +-c, relative to the untruncated MAD (0.6745). For c = 3 this is 0.996."""
    from scipy.stats import norm
    p = norm.cdf(c) - norm.cdf(-c)
    q = norm.ppf(0.5 + 0.25 * p)          # median of |x| under truncation
    return float(q / norm.ppf(0.75))


def calibrate_sigma_n(normals, plane_normal):
    """Normal noise per tangent axis from points on a plane. The angle between a noisy normal and the plane
    normal is Rayleigh(sigma_n) when each tangent axis has N(0, sigma_n^2) error, so sigma_n =
    median(angle) / sqrt(2 ln 2). (1.4826 MAD of the unsigned angle, as section 2 wrote it, is biased: it
    measures the spread of a Rayleigh variable, not its scale.)"""
    c = np.clip(np.abs(np.asarray(normals, float) @ np.asarray(plane_normal, float)), -1.0, 1.0)
    return float(np.median(np.arccos(c)) / RAYLEIGH_MEDIAN)


# ----------------------------------------------------------------------------- weights

def crease_weight(crease_dist, h):
    """2DGS normal down-weighting near creases (section 2): 1 / (1 + (2h / max(d, h/4))^2)."""
    d = np.maximum(np.asarray(crease_dist, float), h / 4.0)
    return 1.0 / (1.0 + (2.0 * h / d) ** 2)


def normal_weights(src, crease_dist, h, w_src=None):
    """Per-point weight for the kinematic classifier: source confidence times the 2DGS crease factor."""
    src = np.asarray(src)
    w = np.ones(len(src)) if w_src is None else np.asarray(w_src, float).copy()
    is_2dgs = src == "2dgs"
    w[is_2dgs] *= crease_weight(np.asarray(crease_dist, float)[is_2dgs], h)
    return w


# ----------------------------------------------------------------------------- thinning

def thinning_spacing(sigma_xy, h=None):
    """Spacing before any MDL term: h >= 2 sigma_xy (section 2). A smaller request is raised."""
    return max(float(h or 0.0), 2.0 * float(sigma_xy))


def poisson_thin(P, h, rng=None):
    """Greedy Poisson-disk thinning (dart throwing over the points in random order, Cook 1986): the kept
    points are at least h apart and every dropped point is within h of a kept one. Returns kept indices."""
    rng = np.random.default_rng(0) if rng is None else rng
    P = np.asarray(P, float)
    order = rng.permutation(len(P))
    tree = cKDTree(P)
    nbrs = tree.query_ball_point(P[order], h)
    dead = np.zeros(len(P), bool)
    keep = []
    for i, nb in zip(order, nbrs):
        if dead[i]:
            continue
        keep.append(i)
        dead[nb] = True
    return np.array(sorted(keep), dtype=int)


def estimate_normals(P, k=12):
    """PCA normals from the k nearest neighbours (Hoppe et al. 1992), oriented towards +z or away from the
    centroid when nearly horizontal."""
    P = np.asarray(P, float)
    _, nb = cKDTree(P).query(P, k=k)
    Q = P[nb] - P[nb].mean(1, keepdims=True)
    C = np.einsum("nki,nkj->nij", Q, Q)
    _, V = np.linalg.eigh(C)
    N = V[:, :, 0]
    out = P - P.mean(0)
    s = np.where(np.abs(N[:, 2]) > 0.3, np.sign(N[:, 2]), np.sign((N * out).sum(1)))
    return N * np.where(s == 0, 1.0, s)[:, None]


# ----------------------------------------------------------------------------- per-source bias

BIAS_TERMS = ("a", "b", "c", "d", "e")       # 1/z = a/z_raw + b + c x + d y + e r^2
BIAS_SETS = (("a", "b"), ("a", "b", "e"), ("a", "b", "c", "d"), ("a", "b", "c", "d", "e"))


def _bias_design(z_raw, x, y, terms):
    cols = {"a": 1.0 / z_raw, "b": np.ones_like(z_raw), "c": x, "d": y, "e": x * x + y * y}
    return np.column_stack([cols[t] for t in terms])


def fit_inverse_depth_bias(z_raw, x, y, z_anchor):
    """Low-order correction in inverse depth against anchors (section 2), Huber regression (scipy
    least_squares, loss='huber'). Term sets are nested; the kept set has the smallest description length:
    n/2 log2(sigma^2) of the robust residual scale plus 1/2 log2(n) bits per coefficient (two-part MDL,
    Rissanen 1978). Returns {terms, coef, sigma_inv, dl_bits: {set: bits}}."""
    z_raw, x, y, za = (np.asarray(v, float).ravel() for v in (z_raw, x, y, z_anchor))
    ok = np.isfinite(z_raw) & np.isfinite(za) & (z_raw > 0) & (za > 0)
    z_raw, x, y, target = z_raw[ok], x[ok], y[ok], 1.0 / za[ok]
    n = len(target)
    best, table = None, {}
    for terms in BIAS_SETS:
        A = _bias_design(z_raw, x, y, terms)
        c0, *_ = np.linalg.lstsq(A, target, rcond=None)
        s0 = max(robust_sigma(A @ c0 - target), 1e-12)
        sol = least_squares(lambda c: A @ c - target, c0, loss="huber", f_scale=HUBER_DELTA * s0)
        r = A @ sol.x - target
        s = max(robust_sigma(r), 1e-12)
        dl = 0.5 * n * math.log2(s * s) + 0.5 * len(terms) * math.log2(n)
        table["+".join(terms)] = dl
        if best is None or dl < best[0]:
            best = (dl, terms, sol.x, s)
    return {"terms": list(best[1]), "coef": best[2].tolist(), "sigma_inv": best[3], "dl_bits": table, "n": n}


def apply_inverse_depth_bias(z_raw, x, y, model):
    shape = np.shape(z_raw)
    A = _bias_design(*(np.asarray(v, float).ravel() for v in (z_raw, x, y)), model["terms"])
    inv = A @ np.asarray(model["coef"])
    with np.errstate(divide="ignore", invalid="ignore"):
        return (1.0 / inv).reshape(shape)


def source_confidence(z, z_anchor, edges, source=None, min_anchors=MIN_ANCHORS):
    """Per depth bin: sigma_s(z) = 1.4826 MAD of anchor residuals and weight w_s = 1 / sigma^2, set to 0 where
    fewer than min_anchors anchors support the bin, and beyond SOURCE_MAX_RANGE for capped sources."""
    z, za = np.asarray(z, float), np.asarray(z_anchor, float)
    edges = np.asarray(edges, float)
    nb = len(edges) - 1
    sig = np.full(nb, np.nan)
    w = np.zeros(nb)
    cnt = np.zeros(nb, int)
    b = np.searchsorted(edges, za, side="right") - 1
    cap = SOURCE_MAX_RANGE.get(source)
    for i in range(nb):
        sel = (b == i) & np.isfinite(z) & np.isfinite(za)
        cnt[i] = int(sel.sum())
        if cnt[i] < min_anchors:
            continue
        sig[i] = robust_sigma(z[sel] - za[sel])
        if cap is not None and edges[i] >= cap:
            continue
        if sig[i] > 0:
            w[i] = 1.0 / sig[i] ** 2
    return {"edges": edges, "sigma": sig, "weight": w, "count": cnt}


def weight_at(conf, z):
    """Look up a source's confidence weight for depths z (0 outside the bins)."""
    z = np.asarray(z, float)
    b = np.searchsorted(conf["edges"], z, side="right") - 1
    ok = (b >= 0) & (b < len(conf["weight"])) & np.isfinite(z)
    out = np.zeros(z.shape)
    out[ok] = conf["weight"][b[ok]]
    return out


def fuse_depths(depths, weights):
    """Per-pixel weighted median over sources (section 2). depths, weights: {source: array}. Returns
    (fused depth, index of the dominant source in sorted(depths)), NaN where no source has weight."""
    names = sorted(depths)
    D = np.stack([np.asarray(depths[s], float) for s in names])
    Wt = np.stack([np.where(np.isfinite(depths[s]), np.asarray(weights[s], float), 0.0) for s in names])
    D = np.where(Wt > 0, D, np.nan)
    order = np.argsort(np.where(np.isfinite(D), D, np.inf), axis=0)
    Ds = np.take_along_axis(D, order, 0)
    Ws = np.take_along_axis(Wt, order, 0)
    cw = np.cumsum(Ws, 0)
    tot = cw[-1]
    pick = np.argmax(cw >= 0.5 * tot, axis=0)
    fused = np.take_along_axis(Ds, pick[None], 0)[0]
    fused[tot <= 0] = np.nan
    dom = np.argmax(Wt, axis=0)
    dom = np.where(tot > 0, dom, -1)
    return fused, dom


def backproject(z, f, cx, cy):
    """Pixel-centre rays scaled by depth: camera-frame points (H, W, 3)."""
    H, W = z.shape
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    return np.stack([(u - cx) / f * z, (v - cy) / f * z, z], -1)
