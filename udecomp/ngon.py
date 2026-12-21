"""Faceted revolves (docs/research/universal-decomposition.md, section 5).

merge_facets      >= 3 facet patches whose exposed rulings e_k are perpendicular to one axis d (or >= 4 planar
                  facets whose normals lie on one cone about d) form an ngon_revolve candidate.
axis_point_from_facets  the axis line: every facet keeps the same apothem at each height.
estimate_n_theta0 (N, theta0) from the circular harmonic spectrum of the horizontal normal azimuths, with the
                  coverage window subtracted so occlusion does not fake facets (section 13.2).
refine_ngon       robust IRLS: Huber on 3D points, one-sided loss on perspective silhouette rays (a ray may
                  never cut into the model: Huber; a gap is tolerated: Cauchy), R(z) per height bin solved in
                  closed form each iteration, theta0 and the axis by Gauss-Newton.

numpy only (plus udecomp.kinematic).
"""
import math

import numpy as np

from .kinematic import classify, unit
from .noise import HUBER_DELTA, robust_sigma

M_RANGE = range(3, 17)        # section 5: m = 3 ... 16
AZ_BINS = 360                 # section 5: coverage normalisation over 360 azimuth bins
CAUCHY_SCALE = 3.0            # section 5: gaps (r > 0) use Cauchy with scale 3 sigma
TWO_PI = 2 * math.pi


def basis(d):
    d = unit(d)
    a = np.array([1.0, 0, 0]) if abs(d[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = unit(a - (a @ d) * d)
    return e1, np.cross(d, e1)


def wrap_theta(theta, N):
    """theta modulo the symmetry period 2 pi / N, in [0, 2 pi / N)."""
    return float(np.mod(theta, TWO_PI / N))


def theta_error(a, b, N):
    """Smallest angle between two N-gon phases."""
    p = TWO_PI / N
    d = np.mod(a - b + p / 2, p) - p / 2
    return float(abs(d))


# ----------------------------------------------------------------------------- spectrum

def spectrum(P, N, axis_point, axis_dir, w_src=None, m_range=M_RANGE, bins=AZ_BINS):
    """S(m) of the horizontal normal azimuths alpha (section 5) and W(m) of the point azimuths phi with the same
    weights. A smooth revolve has alpha = phi, so S(m) <= W(m): its spectrum is the coverage window's. A
    faceted N-gon collapses alpha onto N directions, so S(N) is near 1 whatever facets are missing."""
    d = unit(axis_dir)
    e1, e2 = basis(d)
    Nn = np.asarray(N, float)
    nh = Nn - np.outer(Nn @ d, d)
    q = np.linalg.norm(nh, axis=1)
    alpha = np.arctan2(nh @ e2, nh @ e1)
    V = np.asarray(P, float) - np.asarray(axis_point, float)
    phi = np.arctan2(V @ e2, V @ e1)
    b = (np.floor((alpha + math.pi) / TWO_PI * bins).astype(int)) % bins
    cnt = np.bincount(b, minlength=bins)
    u = 1.0 / cnt[b]
    w = q * u * (1.0 if w_src is None else np.asarray(w_src, float))
    W = w.sum()
    n_eff = W * W / np.sum(w * w)
    ms = np.array(list(m_range))
    za = np.exp(1j * np.outer(ms, alpha)) @ w
    zp = np.exp(1j * np.outer(ms, phi)) @ w
    return {"m": ms, "S": np.abs(za) / W, "W": np.abs(zp) / W, "phase": np.angle(za), "n_eff": float(n_eff),
            "weights": w, "alpha": alpha}


def estimate_n_theta0(P, N, axis_point, axis_dir, w_src=None, m_range=M_RANGE):
    """(N, theta0) of a faceted revolve, or N = inf for a smooth one.

    thr = 3 / sqrt(n_eff) (section 5). Faceted orders: S(m) >= thr and S(m) - W(m) >= thr (above the coverage
    window). N = the smallest such m within thr of the largest S; harmonics 2N, 3N score lower because the
    normal noise attenuates S(m) like exp(-m^2 sigma^2 / 2). theta0 = (arg sum w e^{i N alpha} - pi) / N."""
    sp = spectrum(P, N, axis_point, axis_dir, w_src, m_range)
    thr = 3.0 / math.sqrt(sp["n_eff"])
    ok = (sp["S"] >= thr) & (sp["S"] - sp["W"] >= thr)
    out = {"spectrum": sp, "thr": thr}
    if not ok.any():
        out.update(N=math.inf, theta0=None)
        return out
    smax = sp["S"][ok].max()
    pick = np.flatnonzero(ok & (sp["S"] >= smax - thr))[0]
    Nh = int(sp["m"][pick])
    theta0 = wrap_theta((sp["phase"][pick] - math.pi) / Nh, Nh)
    out.update(N=Nh, theta0=theta0)
    return out


def section5_rule(est):
    """The revision 2 rule, kept for comparison: the smallest m with S(m) >= max(0.5 max S, 3 / sqrt(n_eff)),
    N = inf when max S < 3 / sqrt(n_eff). No coverage window, no harmonic tie-break."""
    sp, thr = est["spectrum"], est["thr"]
    if sp["S"].max() < thr:
        return math.inf
    return int(sp["m"][np.flatnonzero(sp["S"] >= max(0.5 * sp["S"].max(), thr))[0]])


# ----------------------------------------------------------------------------- facet grouping

def merge_facets(patches, tau=None):
    """patches: [{points, normals, sigma_n[, w]}]. Classifies each patch (section 4) and groups the facets of an
    N-gon revolve. Ruling path: patches exposing a translation e_k (extrusion or cylinder) with all e_k within
    tau of perpendicular to the axis d = smallest eigenvector of sum e_k e_k^T; needs >= 3. Planar path:
    >= 4 plane patches whose normals lie on one cone about d (d = normal of the plane through the normal
    tips, spread of n_k . d <= tau). Returns {axis_dir, members, method, results} or None."""
    res = [classify(p["points"], p["normals"], p["sigma_n"], w=p.get("w")) for p in patches]
    t = TAU_FROM(res) if tau is None else tau
    ruled = [i for i, r in enumerate(res) if r["translation"] is not None and r["cls"] in ("extrusion", "cylinder")]
    if len(ruled) >= 3:
        E = np.array([res[i]["translation"] for i in ruled])
        _, V = np.linalg.eigh(E.T @ E)
        d = V[:, 0]
        dev = np.abs(E @ d)
        members = [i for i, dv in zip(ruled, dev) if dv <= math.sin(t)]
        if len(members) >= 3:
            d = _orient_up(d, patches, members)
            return {"axis_dir": d, "members": members, "method": "ruling", "results": res}
    planes = [i for i, r in enumerate(res) if r["cls"] == "plane"]
    if len(planes) >= 4:
        Nk = np.array([unit(np.mean(patches[i]["normals"], 0)) for i in planes])
        C = np.cov((Nk - Nk.mean(0)).T)
        _, V = np.linalg.eigh(C)
        d = V[:, 0]
        if Nk.mean(0) @ d < 0:
            d = -d
        proj = Nk @ d
        if np.ptp(proj) <= t and np.all(np.abs(proj) < math.cos(t)):
            return {"axis_dir": d, "members": planes, "method": "normal_cone", "results": res}
    return None


def TAU_FROM(results):
    return float(np.median([r["tau"] for r in results]))


def _orient_up(d, patches, members):
    """Point the axis away from the side the facet normals face on average (up for domes)."""
    nz = np.mean([np.mean(patches[i]["normals"], 0) @ d for i in members])
    return d if nz >= 0 else -d


def facet_normals(patches, members, d):
    """Horizontal (perpendicular to d) unit normal of each facet: weighted mean of its normals' projections."""
    out = []
    for i in members:
        Nn = np.asarray(patches[i]["normals"], float)
        nh = Nn - np.outer(Nn @ d, d)
        out.append(unit(nh.mean(0)))
    return np.array(out)


def axis_point_from_facets(patches, members, d, bin_width=0.1):
    """Axis line through a point a (perpendicular component): in each height bin every facet k has the same
    apothem, n_k . (p - a) = A_b. Bin means are removed, leaving a 2-parameter least-squares problem."""
    d = unit(d)
    e1, e2 = basis(d)
    nk = facet_normals(patches, members, d)
    rows, rhs, bins = [], [], []
    for j, i in enumerate(members):
        P = np.asarray(patches[i]["points"], float)
        z = P @ d
        rows.append(np.column_stack([np.full(len(P), nk[j] @ e1), np.full(len(P), nk[j] @ e2)]))
        rhs.append(P @ nk[j])
        bins.append(np.floor(z / bin_width).astype(int))
    A, y, b = np.concatenate(rows), np.concatenate(rhs), np.concatenate(bins)
    _, inv = np.unique(b, return_inverse=True)
    cnt = np.bincount(inv)
    for col in range(2):
        A[:, col] -= (np.bincount(inv, A[:, col]) / cnt)[inv]
    y = y - (np.bincount(inv, y) / cnt)[inv]
    sol, *_ = np.linalg.lstsq(A, y, rcond=None)
    return sol[0] * e1 + sol[1] * e2


# ----------------------------------------------------------------------------- IRLS refinement

def _geom(g, a0, d0, e1, e2):
    theta, ox, oy, tx, ty = g
    a = a0 + ox * e1 + oy * e2
    d = unit(d0 + tx * e1 + ty * e2)
    f1 = unit(e1 - (e1 @ d) * d)
    f2 = np.cross(d, f1)
    return theta, a, d, f1, f2


def _point_terms(g, P, N, a0, d0, e1, e2, edges):
    """Horizontal facet distance A (apothem direction; radius for N = 0), cos(pi / N) and the node position."""
    theta, a, d, f1, f2 = _geom(g, a0, d0, e1, e2)
    V = P - a
    z = V @ d
    x, y = V @ f1, V @ f2
    b, lam = _node_pos(z, edges)
    if N:
        phi = np.arctan2(y, x)
        k = np.floor(np.mod(phi - theta, TWO_PI) / (TWO_PI / N))
        beta = theta + math.pi / N + TWO_PI * k / N
        A = x * np.cos(beta) + y * np.sin(beta)
        c = math.cos(math.pi / N)
    else:
        A = np.hypot(x, y)
        c = 1.0
    return A, c, b, lam


def _node_pos(z, edges):
    """Bin index b and position lam in [0, 1] between nodes b and b + 1 (R(z) is piecewise linear)."""
    b = np.clip(np.searchsorted(edges, z, side="right") - 1, 0, len(edges) - 2)
    lam = np.clip((z - edges[b]) / (edges[b + 1] - edges[b]), 0.0, 1.0)
    return b, lam


def _interp(R, b, lam):
    return (1 - lam) * R[b] + lam * R[b + 1]


def _ray_terms(g, rays, N, a0, d0, e1, e2, edges):
    """r_j = B_j - R(z_j) D_j: signed slice-plane distance from ray j to the model (negative = the ray cuts into
    the model, i.e. free space is violated). For a convex N-gon the grazed corner maximises nu . c_k and does
    not depend on R, so r is linear in the R nodes."""
    theta, a, d, f1, f2 = _geom(g, a0, d0, e1, e2)
    O, NU = rays["o"], rays["nu"]
    zr = (O - a) @ d
    b, lam = _node_pos(zr, edges)
    centre = a + zr[:, None] * d
    Bv = -np.einsum("ij,ij->i", NU, centre - O)
    if N:
        ang = theta + TWO_PI * np.arange(N) / N
        Ck = np.outer(np.cos(ang), f1) + np.outer(np.sin(ang), f2)
        D = (NU @ Ck.T).max(1)
    else:
        D = np.linalg.norm(NU - np.outer(NU @ d, d), axis=1)
    return Bv, D, b, lam


def _weights_points(u):
    au = np.abs(u)
    return np.where(au <= HUBER_DELTA, 1.0, HUBER_DELTA / np.maximum(au, 1e-12))


def _weights_rays(u, one_sided):
    w = _weights_points(u)
    if one_sided:
        w = np.where(u > 0, 1.0 / (1.0 + (u / CAUCHY_SCALE) ** 2), w)
    return w


def refine_ngon(P, sigma, axis_point, axis_dir, N, theta0=0.0, normals=None, rays=None, bin_width=None,
                iters=20, one_sided=True, max_bins=100):
    """Robust IRLS of section 5. N = 0 or inf fits a smooth revolve (circle slices).

    sigma: per-point noise (m). normals: optional, the horizontal residual of a point on a near-horizontal
    surface is noisier by 1 / |n_h|, so its sigma is divided by max(|n_h|, 0.2). rays: from
    synth.ngon_slice_rays or the same layout. Bin width max(2 sigma_bar, height / max_bins).
    R(z) is piecewise linear between nodes at the bin edges (z = edges, R per node, nan where unsupported).
    Returns {N, theta0, axis_point, axis_dir, edges, z, R, rms_over_sigma, ray_r, ray_sigma, iters}."""
    N = 0 if (N is None or not np.isfinite(N)) else int(N)
    P = np.asarray(P, float)
    n = len(P)
    sig = np.broadcast_to(np.asarray(sigma, float), (n,)).astype(float)
    a0 = np.asarray(axis_point, float)
    d0 = unit(axis_dir)
    e1, e2 = basis(d0)
    if normals is not None:
        Nn = unit(np.asarray(normals, float))
        qh = np.linalg.norm(Nn - np.outer(Nn @ d0, d0), axis=1)
        sig = sig / np.maximum(qh, 0.2)
    z0 = (P - a0) @ d0
    bw = bin_width or max(2.0 * float(np.median(sig)), (z0.max() - z0.min()) / max_bins)
    edges = np.arange(z0.min(), z0.max() + bw, bw)
    B = len(edges) - 1
    g = np.array([float(theta0 or 0.0), 0.0, 0.0, 0.0, 0.0])
    has_rays = rays is not None and len(rays["o"]) > 0
    rs = rays["sigma"] if has_rays else None
    wp = np.ones(n)
    wr = np.ones(len(rs)) if has_rays else None
    R = np.full(B + 1, np.nan)
    D2 = np.zeros((max(B - 1, 0), B + 1))
    for i in range(B - 1):
        D2[i, i:i + 3] = (1.0, -2.0, 1.0)

    def _accumulate(M, rhs, b, lam, coef, y, W):
        a0_, a1_ = (1 - lam) * coef, lam * coef
        M[np.arange(B + 1), np.arange(B + 1)] += np.bincount(b, W * a0_ * a0_, B + 1) + \
            np.bincount(b + 1, W * a1_ * a1_, B + 1)
        off = np.bincount(b, W * a0_ * a1_, B + 1)[:B]
        M[np.arange(B), np.arange(1, B + 1)] += off
        M[np.arange(1, B + 1), np.arange(B)] += off
        rhs += np.bincount(b, W * a0_ * y, B + 1) + np.bincount(b + 1, W * a1_ * y, B + 1)

    def solve_R(g, wp, wr):
        """Weighted least squares for the R nodes (piecewise-linear R(z)); a tiny second-difference ridge keeps
        nodes without data interpolated instead of singular; unsupported nodes are returned as nan."""
        M = np.zeros((B + 1, B + 1))
        rhs = np.zeros(B + 1)
        A, c, b, lam = _point_terms(g, P, N, a0, d0, e1, e2, edges)
        _accumulate(M, rhs, b, lam, np.full(n, c), A, wp / sig ** 2)
        if has_rays:
            Bv, D, br, lr = _ray_terms(g, rays, N, a0, d0, e1, e2, edges)
            _accumulate(M, rhs, br, lr, D, Bv, wr / rs ** 2)
        support = np.diag(M).copy()
        eps = 1e-6 * float(np.mean(support[support > 0])) if np.any(support > 0) else 1.0
        sol = np.linalg.solve(M + eps * D2.T @ D2 + 1e-12 * eps * np.eye(B + 1), rhs)
        return np.where(support > 0, sol, np.nan)

    def residuals(g, R):
        A, c, b, lam = _point_terms(g, P, N, a0, d0, e1, e2, edges)
        rp = (A - _interp(R, b, lam) * c) / sig
        if has_rays:
            Bv, D, br, lr = _ray_terms(g, rays, N, a0, d0, e1, e2, edges)
            rr = (Bv - _interp(R, br, lr) * D) / rs
        else:
            rr = np.zeros(0)
        return rp, rr

    it = 0
    for it in range(1, iters + 1):
        R = solve_R(g, wp, wr)
        rp, rr = residuals(g, R)
        okp = np.isfinite(rp)
        wp = np.where(okp, _weights_points(np.where(okp, rp, 0.0)), 0.0)
        if has_rays:
            okr = np.isfinite(rr)
            wr = np.where(okr, _weights_rays(np.where(okr, rr, 0.0), one_sided), 0.0)
        R = solve_R(g, wp, wr)

        def wres(gg):
            a, b_ = residuals(gg, R)
            out = np.concatenate([np.sqrt(wp) * np.nan_to_num(a), np.sqrt(wr) * np.nan_to_num(b_)]) \
                if has_rays else np.sqrt(wp) * np.nan_to_num(a)
            return out

        r0 = wres(g)
        J = np.empty((len(r0), 5))
        steps = (1e-5, 1e-5, 1e-5, 1e-5, 1e-5)
        for j in range(5):
            gp = g.copy()
            gp[j] += steps[j]
            J[:, j] = (wres(gp) - r0) / steps[j]
        H = J.T @ J
        lam = 1e-6 * np.trace(H) / 5 + 1e-12
        delta = -np.linalg.solve(H + lam * np.eye(5), J.T @ r0)
        f0 = r0 @ r0
        accepted = False
        for _ in range(6):
            r1 = wres(g + delta)
            if r1 @ r1 < f0:
                g = g + delta
                accepted = True
                break
            delta *= 0.5
        if not accepted or np.max(np.abs(delta)) < 1e-8:
            break
    R = solve_R(g, wp, wr)
    rp, rr = residuals(g, R)
    theta, a, d, f1, f2 = _geom(g, a0, d0, e1, e2)
    out = {"N": N if N else math.inf, "theta0": wrap_theta(theta, N) if N else None, "axis_point": a,
           "axis_dir": d, "edges": edges, "z": edges, "R": R,
           "rms_over_sigma": robust_sigma(rp[np.isfinite(rp)]), "iters": it, "frame": (e1, e2),
           "_g": g, "_a0": a0, "_d0": d0}
    if has_rays:
        out["ray_r"] = rr * rs
        out["ray_sigma"] = rs
    return out


def ray_residuals(model, rays, dR=0.0):
    """Signed slice-plane distances (m) of rays to a refined model, with R(z) + dR (a proposal)."""
    e1, e2 = model["frame"]
    N = 0 if not np.isfinite(model["N"]) else int(model["N"])
    Bv, D, b, lam = _ray_terms(model["_g"], rays, N, model["_a0"], model["_d0"], e1, e2, model["edges"])
    return Bv - (_interp(model["R"], b, lam) + dR) * D


def free_space_violations(model, rays, dR=0.0, k=3.0):
    """Fraction of rays that cut more than k sigma into the model (section 6 backstop, on rays)."""
    r = ray_residuals(model, rays, dR)
    ok = np.isfinite(r)
    return float(np.mean(r[ok] < -k * rays["sigma"][ok])) if ok.any() else float("nan")
