"""Stage 2: patch segmentation without a learned segmenter (research note sections 3 and 15.3).

    seg = segment(points, normals, sigma, sigma_n, lines=None, chroma=None)
    seg["labels"]          # patch id per point, -1 = unassigned (outliers, junctions)
    seg["kind"][p]         # "surface", "tube" or "cluster"
    seg["adjacency"]       # {(a, b): {"edges": n, "convex": median (n_i - n_j) . (p_i - p_j)}}

Surface patches: every edge i-j of the k = 12 nearest-neighbour graph (cut at 3 max(h_i, h_j), h per point from
tangent-plane neighbour distances, so normal noise does not inflate it and mixed densities keep their own scale)
gets the log-odds that both points lie on one smooth surface (Rabbani et al. 2006, rewritten as odds):

    log O = log LR_theta + log LR_delta + L_ij log(1 - beta) + C_ij log(1 - beta),   grow while log O >= 0
    LR_theta = Rayleigh(theta; s) / (sin theta / 2),   s^2 = sigma_n,i^2 + sigma_n,j^2
    LR_delta = N(delta; 0, sigma_i^2 + sigma_j^2) / (1 / 2 d_ij),   delta = (p_j - p_i) . n_mean

A 3D line within 2 h (L = 1) or a chromaticity jump (C = 1) halves the odds: a soft boundary, never a cut on its
own (B11). A second pass repeats the test on bilaterally filtered normals and robust local planes, so one noisy
point cannot bridge a crease or a step. Patches are connected components of accepted edges (order-free). A patch
needs >= 30 points, a span >= 6 sigma_bar in both in-plane directions, and must not be a strip: fewer than half
of its sampled points may have a local width below r / 2 in a window r = max(6 sigma_bar, 3 h) (strips along thin
tubes go back to the leftovers). What neither the surface nor the tube pass explains, but is denser than the
leftovers' own Poisson background, becomes a cluster (DBSCAN idea).

Tubes: thin parts (radius near the noise) have no usable normal neighbourhood. On the leftovers, a robust local
PCA within BAND_WINDOW sigma_bar (median perpendicular spread, axis refitted twice on the neighbours within
3 sigma of it, so a junction flips the axis sharply) marks linear points (a1D >= 0.5, Demantke et al. 2011);
linear neighbours join under the same odds on their axes, in two passes like the surfaces. The pass repeats on
what is left (peeling, as in Schnabel et al. 2007).

numpy + scipy only. No SAM, no weights.
"""
import math

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from scipy.stats import poisson

from .kinematic import BAND_WINDOW

K = 12                     # section 3: k-NN graph with k = 12
RADIUS_H = 3.0             # graph edges no longer than 3 h (12 neighbours fit within ~2 h at density 1 / h^2)
BETA = 0.5                 # section 3: a soft boundary halves the odds
LINE_H = 2.0               # section 3: an edge is near a 3D line within 2 h
CHROMA_K = 3.0             # section 3: chromaticity jump above 3 sigma_c (per point, so 3 sqrt(2) sigma_c per edge)
MIN_POINTS = 30            # section 8: fewer than 30 points is thin evidence
MIN_SPAN = 6.0             # sigma_bar; same rule as a planar mesh-proxy leaf (section 14.3)
LINEAR_A1D = 0.5           # a1D >= 0.5 makes "linear" the dimensionality argmax whatever the others are
MIN_PCA = 8                # points needed for a local PCA
AXIS_REFITS = 2            # robust axis: refit on the neighbours within 3 sigma of the axis line, twice
STRIP_QUERIES = 500        # sampled points per patch for the strip test (a share, so 500 samples give +-2 %)
PEEL_ROUNDS = 3
CONTACT_MIN = 5            # adjacency: >= 5 graph edges (a 3 h seam carries ~18)
NN_MEDIAN = math.sqrt(math.log(2) / math.pi)      # median nearest-neighbour distance / h at density 1 / h^2
MEDIAN_EFF = 1.2533                               # standard error of a median: 1.2533 sigma / sqrt(m)


def unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1.0, n)


def local_spacing(P, N, tree=None, k=K):
    """Per-point sampling spacing: the median, over a point's k nearest neighbours, of their nearest tangent-plane
    neighbour distance, divided by the Poisson median factor. Clouds mix densities (a far wall at 15 cm, close
    parts at 2 cm), so the graph radius 3 h is set per edge."""
    tree = cKDTree(P) if tree is None else tree
    _, j = tree.query(P, k=5)
    V = P[j[:, 1:]] - P[:, None, :]
    t = V - (V * N[:, None, :]).sum(2, keepdims=True) * N[:, None, :]
    d1 = np.linalg.norm(t, axis=2).min(1)
    _, jj = tree.query(P, k=min(k + 1, len(P)))
    return np.median(d1[jj], axis=1) / NN_MEDIAN


def spacing(P, N=None, tree=None):
    """Sampling spacing h from the median nearest-neighbour distance (Poisson sampling at density 1 / h^2). With
    normals, the distance is measured in each point's tangent plane, so noise along the normal does not inflate it."""
    tree = cKDTree(P) if tree is None else tree
    if N is None:
        d, _ = tree.query(P, k=2)
        return float(np.median(d[:, 1])) / NN_MEDIAN
    _, j = tree.query(P, k=5)
    V = P[j[:, 1:]] - P[:, None, :]
    t = V - (V * N[:, None, :]).sum(2, keepdims=True) * N[:, None, :]
    return float(np.median(np.linalg.norm(t, axis=2).min(1))) / NN_MEDIAN


def knn_edges(P, h, k=K, radius_h=RADIUS_H, tree=None):
    """Unique undirected edges (I < J) of the k-NN graph, no longer than radius_h max(h_i, h_j) (h a number or
    one spacing per point). Returns I, J, D."""
    tree = cKDTree(P) if tree is None else tree
    hp = np.broadcast_to(np.asarray(h, float), (len(P),))
    d, j = tree.query(P, k=min(k + 1, len(P)), distance_upper_bound=radius_h * float(hp.max()))
    i = np.repeat(np.arange(len(P)), d.shape[1]).reshape(len(P), d.shape[1])
    ok = np.isfinite(d) & (j != i) & (j < len(P))
    jj = np.where(ok, j, 0)
    ok &= d <= radius_h * np.maximum(hp[:, None], hp[jj])
    I, J = i[ok], j[ok]
    a, b = np.minimum(I, J), np.maximum(I, J)
    key = np.unique(a.astype(np.int64) * len(P) + b)
    I, J = (key // len(P)).astype(int), (key % len(P)).astype(int)
    return I, J, np.linalg.norm(P[I] - P[J], axis=1)


def _log_rayleigh_ratio(theta, s2, half=False):
    """log [Rayleigh(theta; s) / p_diff(theta)], p_diff = sin(theta) / 2 on [0, pi] (or sin(theta) on [0, pi/2])."""
    th = np.maximum(theta, 1e-9)
    ratio = np.where(th < 1e-6, 0.0, np.log(th / np.maximum(np.sin(th), 1e-12)))
    base = -np.log(s2) - th ** 2 / (2 * s2) + ratio
    return base if half else base + math.log(2.0)


def line_flags(P, I, J, lines, h):
    """L_ij = 1 when the edge midpoint lies within LINE_H h of a 3D line segment (lines: (L, 2, 3))."""
    if lines is None or len(lines) == 0:
        return np.zeros(len(I), bool)
    S = []
    for a, b in np.asarray(lines, float).reshape(-1, 2, 3):
        m = max(2, int(math.ceil(np.linalg.norm(b - a) / (0.5 * h))) + 1)
        S.append(a + np.linspace(0, 1, m)[:, None] * (b - a))
    d, _ = cKDTree(np.concatenate(S)).query(0.5 * (P[I] + P[J]), distance_upper_bound=LINE_H * h)
    return np.isfinite(d)


def chroma_flags(chroma, I, J, sigma_c=None):
    """C_ij = 1 when the chromaticity jump exceeds CHROMA_K sqrt(2) sigma_c. sigma_c from the median edge jump
    (Rayleigh in 2 channels: median |dc| = sqrt(2 ln 2) sqrt(2) sigma_c) when not given."""
    if chroma is None:
        return np.zeros(len(I), bool), None
    C = np.asarray(chroma, float).reshape(len(chroma), -1)
    dc = np.linalg.norm(C[I] - C[J], axis=1)
    if sigma_c is None:
        sigma_c = float(np.median(dc)) / (math.sqrt(2 * math.log(2)) * math.sqrt(2))
    return dc > CHROMA_K * math.sqrt(2) * max(sigma_c, 1e-12), sigma_c


def surface_log_odds(P, N, sigma, sigma_n, I, J, D, L=None, C=None):
    """Edge log-odds of one smooth surface (module docstring)."""
    cos = np.clip((N[I] * N[J]).sum(1), -1.0, 1.0)
    theta = np.arccos(cos)
    s2 = sigma_n[I] ** 2 + sigma_n[J] ** 2
    lo = _log_rayleigh_ratio(theta, s2)
    nm = unit(N[I] + N[J])
    delta = ((P[J] - P[I]) * nm).sum(1)
    v = sigma[I] ** 2 + sigma[J] ** 2
    lo += -delta ** 2 / (2 * v) - 0.5 * np.log(2 * math.pi * v) + np.log(2 * np.maximum(D, 1e-9))
    soft = math.log(1 - BETA)
    if L is not None:
        lo += L * soft
    if C is not None:
        lo += C * soft
    return lo


def _group_median(keys, vals, n):
    """Median of vals per key in [0, n) (0 where a key has no values) and the count per key."""
    order = np.lexsort((vals, keys))
    k, v = keys[order], vals[order]
    cnt = np.bincount(k, minlength=n)
    start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    out = np.zeros(n)
    has = cnt > 0
    out[has] = 0.5 * (v[(start + (cnt - 1) // 2)[has]] + v[(start + cnt // 2)[has]])
    return out, cnt


def filtered_log_odds(P, N, sigma, sigma_n, I, J, D, acc, L=None, C=None):
    """Second pass (bilateral filtering on the first pass's accepted neighbours, Jones et al. 2003): the mean
    normal of a point's accepted neighbourhood (m points, noise sigma_n / sqrt(m)), its robust local plane (median
    neighbour offset, noise 1.2533 sigma / sqrt(m)) and its curvature (median angle per metre between filtered
    normals along accepted edges). One noisy normal or position can no longer bridge a crease or a step, because
    the filtered values come from the majority of each side; the curvature term keeps curved surfaces growing."""
    n = len(P)
    a, b = I[acc], J[acc]
    A = sparse.coo_matrix((np.ones(2 * len(a)), (np.concatenate([a, b]), np.concatenate([b, a]))), shape=(n, n)).tocsr()
    m = 1.0 + np.asarray(A.sum(1)).ravel()
    Nf = unit(N + A @ N)
    keys = np.concatenate([a, b, np.arange(n)])
    nb = np.concatenate([b, a, np.arange(n)])
    off = ((P[nb] - P[keys]) * Nf[keys]).sum(1)
    med, _ = _group_median(keys, off, n)
    Cf = P + med[:, None] * Nf
    th_acc = np.arccos(np.clip((Nf[a] * Nf[b]).sum(1), -1.0, 1.0)) / np.maximum(D[acc], 1e-9)
    kap, _ = _group_median(np.concatenate([a, b]), np.concatenate([th_acc, th_acc]), n)
    kk = 0.5 * (kap[I] + kap[J]) * D
    cos = np.clip((Nf[I] * Nf[J]).sum(1), -1.0, 1.0)
    s2 = sigma_n[I] ** 2 / m[I] + sigma_n[J] ** 2 / m[J] + kk ** 2
    lo = _log_rayleigh_ratio(np.arccos(cos), s2)
    nm = unit(Nf[I] + Nf[J])
    delta = ((Cf[J] - Cf[I]) * nm).sum(1)
    v = MEDIAN_EFF ** 2 * (sigma[I] ** 2 / m[I] + sigma[J] ** 2 / m[J]) + (0.5 * kk * D) ** 2
    lo += -delta ** 2 / (2 * v) - 0.5 * np.log(2 * math.pi * v) + np.log(2 * np.maximum(D, 1e-9))
    soft = math.log(1 - BETA)
    if L is not None:
        lo += L * soft
    if C is not None:
        lo += C * soft
    return lo


def _components(n, I, J, keep):
    A = sparse.coo_matrix((np.ones(int(keep.sum())), (I[keep], J[keep])), shape=(n, n))
    return connected_components(A, directed=False)[1]


def _span_ok(X, sigma_bar):
    c = X - X.mean(0)
    _, V = np.linalg.eigh(c.T @ c)
    for ax in (V[:, 2], V[:, 1]):
        s = c @ ax
        if float(np.quantile(s, 0.98) - np.quantile(s, 0.02)) < MIN_SPAN * sigma_bar:
            return False
    return True


def strip_share(X, r, rng=None, max_q=STRIP_QUERIES):
    """Share of a patch's points (sampled) whose patch-only neighbourhood within r (6 sigma_bar or more) is narrower
    than r / 2 across its second principal axis (2-98 % quantiles). A face border still spans about r (half a
    disc), a strip along a thin tube spans only its own band."""
    rng = np.random.default_rng(0) if rng is None else rng
    tree = cKDTree(X)
    q = rng.choice(len(X), min(max_q, len(X)), replace=False)
    narrow = n_ok = 0
    for nb in tree.query_ball_point(X[q], r):
        if len(nb) < MIN_PCA:
            continue
        Y = X[nb] - X[nb].mean(0)
        v2 = np.linalg.eigh(Y.T @ Y)[1][:, 1]
        t = Y @ v2
        n_ok += 1
        narrow += int(float(np.quantile(t, 0.98) - np.quantile(t, 0.02)) < 0.5 * r)
    return narrow / n_ok if n_ok else 1.0


def local_pca(Q, r, min_pts=MIN_PCA, tree=None, refits=AXIS_REFITS):
    """Robust PCA of the neighbours within r of every point of Q (Q included). Returns eigenvalues (n, 3)
    descending, the main axis (n, 3), the neighbourhood centre (n, 3) and count (n,).

    The spread across the main axis is robust: l2 = l3 = median(perpendicular distance^2) / (2 ln 2) (a 2D Gaussian
    has median d^2 = 2 ln 2 sigma^2), so one stray point 8 cm off a 12 mm bar does not double it. The axis and
    centre are then refitted on the neighbours within 3 sigma of the axis line (refits times). Where a bar meets a
    rail, the window holds both: the refit locks onto the majority branch, so axes flip sharply at a junction
    instead of turning smoothly, and a 90 degree flip never chains two structures. Vectorised (sparse)."""
    tree = cKDTree(Q) if tree is None else tree
    pairs = tree.query_pairs(r, output_type="ndarray")
    n = len(Q)
    rows = np.concatenate([pairs[:, 0], pairs[:, 1], np.arange(n)])
    cols = np.concatenate([pairs[:, 1], pairs[:, 0], np.arange(n)])
    outer = (Q[:, :, None] * Q[:, None, :]).reshape(n, 9)
    wt = np.ones(len(rows))
    for it in range(refits + 1):
        A = sparse.csr_matrix((wt, (rows, cols)), shape=(n, n))
        cnt = np.maximum(np.asarray(A.sum(1)).ravel(), 1.0)
        mu = (A @ Q) / cnt[:, None]
        S2 = (A @ outer).reshape(n, 3, 3) / cnt[:, None, None]
        cov = S2 - mu[:, :, None] * mu[:, None, :]
        w, V = np.linalg.eigh(cov)
        w = np.maximum(w[:, ::-1], 0.0)
        axis = V[:, :, 2]
        q = Q[cols] - mu[rows]
        d2 = np.maximum(np.sum(q * q, 1) - np.sum(q * axis[rows], 1) ** 2, 0.0)
        med, _ = _group_median(rows[wt > 0], d2[wt > 0], n)
        w[:, 1] = w[:, 2] = med / (2 * math.log(2))
        if it < refits:
            wt = (d2 <= 9 * w[rows, 1]).astype(float)
            wt[len(rows) - n:] = 1.0                                   # a point always keeps itself
    w[cnt < min_pts] = np.nan
    return w, axis, mu, cnt


def filtered_tube_log_odds(Q, I, J, D, w, axis, mu, cnt, acc):
    """Second pass on tubes, as for surfaces: each point's axis is the main eigenvector of sum a a^T over its first-
    pass accepted neighbours (m of them; axis error / sqrt(m)) and its line passes through their mean centre; a
    curvature allowance (median angle per metre between filtered axes along accepted edges) keeps a helix whole. A
    T-junction point averages both branches into an axis that matches neither, so it no longer chains them."""
    n = len(Q)
    a, b = I[acc], J[acc]
    A = sparse.coo_matrix((np.ones(2 * len(a)), (np.concatenate([a, b]), np.concatenate([b, a]))), shape=(n, n)).tocsr()
    A = A + sparse.identity(n, format="csr")
    m = np.asarray(A.sum(1)).ravel()
    outer = (axis[:, :, None] * axis[:, None, :]).reshape(n, 9)
    T = np.asarray(A @ outer).reshape(n, 3, 3)
    af = np.linalg.eigh(T)[1][:, :, 2]
    muf = np.asarray(A @ mu) / m[:, None]
    th = np.arccos(np.clip(np.abs((af[a] * af[b]).sum(1)), 0.0, 1.0)) / np.maximum(D[acc], 1e-9)
    kap, _ = _group_median(np.concatenate([a, b]), np.concatenate([th, th]), n)
    perp = w[:, 1] + w[:, 2]
    s2 = perp / np.maximum(w[:, 0] * cnt, 1e-18) / m
    kk = 0.5 * (kap[I] + kap[J]) * D
    theta = np.arccos(np.clip(np.abs((af[I] * af[J]).sum(1)), 0.0, 1.0))
    lo = _log_rayleigh_ratio(theta, s2[I] + s2[J] + kk ** 2, half=True)
    w2 = np.maximum(0.5 * perp, 1e-12)
    dd = np.maximum(D, 1e-9) ** 2
    for x, y in ((I, J), (J, I)):
        q = Q[y] - muf[x]
        delta = np.linalg.norm(q - (q * af[x]).sum(1, keepdims=True) * af[x], axis=1)
        lo += 0.5 * (np.log(dd / (2 * w2[x])) - delta ** 2 / (2 * w2[x]))
    return lo


def tube_log_odds(Q, I, J, D, w, axis, mu, cnt):
    """Edge log-odds of one thin linear structure: axis agreement (Rayleigh vs sin on the half-sphere, axis error
    sqrt((l2 + l3) / (l1 n)) per point) and distance from each other's axis line (Rayleigh with the tube's own
    spread vs uniform in the disc of radius d_ij)."""
    perp = w[:, 1] + w[:, 2]
    s2_ax = perp / np.maximum(w[:, 0] * cnt, 1e-18)
    theta = np.arccos(np.clip(np.abs((axis[I] * axis[J]).sum(1)), 0.0, 1.0))
    lo = _log_rayleigh_ratio(theta, s2_ax[I] + s2_ax[J], half=True)

    def off(a, b):
        q = Q[b] - mu[a]
        return np.linalg.norm(q - (q * axis[a]).sum(1, keepdims=True) * axis[a], axis=1)

    w2 = np.maximum(0.5 * perp, 1e-12)
    dd = np.maximum(D, 1e-9) ** 2
    for a, b in ((I, J), (J, I)):
        delta = off(a, b)
        lo += 0.5 * (np.log(dd / (2 * w2[a])) - delta ** 2 / (2 * w2[a]))
    return lo


def _peel_tubes(P, free, sigma_bar, h):
    """Rounds of linear-structure extraction on the unassigned points. Returns a list of index arrays."""
    tubes = []
    for _ in range(PEEL_ROUNDS):
        idx = np.flatnonzero(free)
        if len(idx) < MIN_POINTS:
            break
        Q = P[idx]
        tree = cKDTree(Q)
        w, axis, mu, cnt = local_pca(Q, BAND_WINDOW * sigma_bar, tree=tree)
        s1 = np.sqrt(w[:, 0])
        a1d = np.where(np.isfinite(s1) & (s1 > 0), (s1 - np.sqrt(w[:, 1])) / np.where(s1 > 0, s1, 1.0), 0.0)
        lin = a1d >= LINEAR_A1D
        if lin.sum() < MIN_POINTS:
            break
        I, J, D = knn_edges(Q, h, tree=tree)
        e = lin[I] & lin[J]
        I, J, D = I[e], J[e], D[e]
        lo1 = tube_log_odds(Q, I, J, D, w, axis, mu, cnt)
        keep = filtered_tube_log_odds(Q, I, J, D, w, axis, mu, cnt, lo1 >= 0) >= 0
        comp = _components(len(Q), I, J, keep)
        found = 0
        for c in np.unique(comp[lin]):
            mem = np.flatnonzero((comp == c) & lin)
            if len(mem) < MIN_POINTS:
                continue
            X = Q[mem] - Q[mem].mean(0)
            ax = np.linalg.eigh(X.T @ X)[1][:, 2]
            s = X @ ax
            if float(np.quantile(s, 0.98) - np.quantile(s, 0.02)) < MIN_SPAN * sigma_bar:
                continue
            tubes.append(idx[mem])
            free[idx[mem]] = False
            found += 1
        if not found:
            break
    return tubes


def _surface_ok(P, mem, sigma_bar, hp):
    """A surface patch: >= 30 points, span >= 6 sigma_bar both ways, and not a strip (fewer than half of its sampled
    points narrower than r / 2 in a window r = max(6 sigma_bar, 3 h): the window must hold neighbours, so it is
    never smaller than the graph radius of the patch's own spacing)."""
    if len(mem) < MIN_POINTS or not _span_ok(P[mem], sigma_bar):
        return False
    r = max(MIN_SPAN * sigma_bar, RADIUS_H * float(np.median(hp[mem])))
    return strip_share(P[mem], r) < 0.5


def _clusters(P, free, sigma_bar):
    """Last peel (DBSCAN idea, Ester et al. 1996; scikit-learn BSD-3): connected leftovers within 6 sigma_bar
    through core points, so a part that is neither a surface nor a tube at this noise (a 6 cm rail) is not lost.
    A core point needs >= MIN_PCA neighbours and more than uniform leftovers would give: above the Poisson tail at
    false-alarm rate 1 / n of the background count (all leftovers spread over their bounding box). So floaters
    give nothing (B1), also when sigma_bar is large (B4: 6 sigma_bar = 48 cm)."""
    idx = np.flatnonzero(free)
    if len(idx) < MIN_POINTS:
        return []
    Q = P[idx]
    r = MIN_SPAN * sigma_bar
    pairs = cKDTree(Q).query_pairs(r, output_type="ndarray")
    if len(pairs) == 0:
        return []
    deg = np.bincount(pairs.ravel(), minlength=len(Q))
    vol = float(np.prod(np.maximum(np.ptp(Q, axis=0), 2 * r)))
    lam = len(Q) * (4.0 / 3.0) * math.pi * r ** 3 / vol
    core = deg >= max(MIN_PCA, float(poisson.isf(1.0 / len(Q), lam)) + 1)
    cc = core[pairs[:, 0]] & core[pairs[:, 1]]
    comp = _components(len(Q), pairs[:, 0], pairs[:, 1], cc)
    lab = np.where(core, comp, -1)
    border = ~core
    for a, b in ((0, 1), (1, 0)):                          # a border point joins one core neighbour's cluster
        x = border[pairs[:, a]] & core[pairs[:, b]]
        lab[pairs[x, a]] = comp[pairs[x, b]]
    out = []
    for c in np.unique(lab[lab >= 0]):
        m = np.flatnonzero(lab == c)
        if core[m].sum() >= MIN_POINTS:
            out.append(idx[m])
    if out:
        free[np.concatenate(out)] = False
    return out


def segment(P, N, sigma, sigma_n, lines=None, chroma=None, sigma_c=None, h=None, sigma_bar=None):
    """Surface patches, then tubes, then adjacency and convexity between patches."""
    P = np.asarray(P, float)
    N = unit(np.asarray(N, float))
    n = len(P)
    sigma = np.broadcast_to(np.asarray(sigma, float), (n,)).astype(float)
    sigma_n = np.broadcast_to(np.asarray(sigma_n, float), (n,)).astype(float)
    sb = float(np.median(sigma)) if sigma_bar is None else float(sigma_bar)
    tree = cKDTree(P)
    hp = local_spacing(P, N, tree) if h is None else np.full(n, float(h))
    hh = float(np.median(hp))
    I, J, D = knn_edges(P, hp, tree=tree)
    L = line_flags(P, I, J, lines, hh)
    C, sc = chroma_flags(chroma, I, J, sigma_c)
    lo1 = surface_log_odds(P, N, sigma, sigma_n, I, J, D, L, C)
    lo = filtered_log_odds(P, N, sigma, sigma_n, I, J, D, lo1 >= 0, L, C)
    acc = lo >= 0
    comp = _components(n, I, J, acc)
    labels = np.full(n, -1)
    kind = []
    order = np.argsort(-np.bincount(comp), kind="stable")
    sizes = np.bincount(comp)
    for c in order:
        if sizes[c] < MIN_POINTS:
            break
        mem = np.flatnonzero(comp == c)
        if _surface_ok(P, mem, sb, hp):
            labels[mem] = len(kind)
            kind.append("surface")
    for mem in _peel_tubes(P, labels < 0, sb, hh):
        labels[mem] = len(kind)
        kind.append("tube")
    for mem in _clusters(P, labels < 0, sb):
        labels[mem] = len(kind)
        kind.append("cluster")
    adj = adjacency(P, N, labels, I, J)
    return {"labels": labels, "kind": kind, "adjacency": adj, "h": hh, "h_point": hp, "sigma_bar": sb, "edges": (I, J),
            "log_odds": lo, "line_edges": int(L.sum()), "chroma_edges": int(C.sum()), "sigma_c": sc,
            "n_patches": len(kind)}


def adjacency(P, N, labels, I, J):
    """Pairs of patches linked by >= CONTACT_MIN graph edges, with the median convexity (n_i - n_j) . (p_i - p_j)
    of the linking edges (> 0 convex, Stein et al. 2014)."""
    a, b = labels[I], labels[J]
    x = (a >= 0) & (b >= 0) & (a != b)
    if not x.any():
        return {}
    ii, jj = I[x], J[x]
    lo, hi = np.minimum(a[x], b[x]), np.maximum(a[x], b[x])
    cvx = ((N[ii] - N[jj]) * (P[ii] - P[jj])).sum(1)
    out = {}
    key = lo.astype(np.int64) * (labels.max() + 1) + hi
    for k in np.unique(key):
        m = key == k
        if m.sum() >= CONTACT_MIN:
            out[(int(lo[m][0]), int(hi[m][0]))] = {"edges": int(m.sum()), "convex": float(np.median(cvx[m]))}
    return out


def patches(cloud, seg):
    """Patch dicts {points, normals, sigma, sigma_n, index, kind} in label order."""
    out = []
    for p, kd in enumerate(seg["kind"]):
        idx = np.flatnonzero(seg["labels"] == p)
        out.append({"points": cloud["points"][idx], "normals": cloud["normals"][idx],
                    "sigma": np.broadcast_to(np.asarray(cloud["sigma"], float), (len(cloud["points"]),))[idx],
                    "sigma_n": np.broadcast_to(np.asarray(cloud["sigma_n"], float), (len(cloud["points"]),))[idx],
                    "index": idx, "kind": kd})
    return out


def purity(labels_pred, labels_true):
    """Per patch: share of its labelled points (true label >= 0) carrying its majority true label."""
    out = {}
    for p in np.unique(labels_pred[labels_pred >= 0]):
        t = labels_true[(labels_pred == p) & (labels_true >= 0)]
        if len(t):
            out[int(p)] = float(np.bincount(t - t.min()).max() / len(t))
    return out
