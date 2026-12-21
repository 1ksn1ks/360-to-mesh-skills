"""Least-squares fits that turn a part's points into candidate models of every family (section 14.2).

The kinematic classifier (section 4) proposes directions and axes; these fits give each family its parameters,
and mdl.py prices them all on the same thinned points. Every family is fitted for every part: the classifier's
ranking only orders the work, it never removes a family from the price list. numpy + scipy only.
"""
import math

import numpy as np

from . import kinematic, ngon
from .models import Extrusion, Loft, Prism, Revolve, Sweep, basis, unit
from .noise import robust_sigma
from .profile import N_PARAMS, eval_profile, segment_profile

LATERAL_COS = 0.95        # normals within 18 deg of the axis belong to caps, not to the profile
FACE_COS = 0.9            # same normal agreement as the plane test of section 2
REFITS = 2                # refit passes on the inliers (|d| <= 3 sigma_bar) of the previous pass


# ----------------------------------------------------------------------------- prism

def _dominant_direction(Nn, exclude=None, cone_deg=15.0):
    """Densest normal direction (sign-free) by counting neighbours within cone_deg; optionally restricted to
    normals perpendicular (within cone_deg) to `exclude`."""
    if exclude is not None:
        Nn = Nn[np.abs(Nn @ exclude) <= math.sin(math.radians(cone_deg))]
    if len(Nn) == 0:
        return None
    c = math.cos(math.radians(cone_deg))
    G = np.abs(Nn @ Nn.T) >= c
    i = int(np.argmax(G.sum(1)))
    S = Nn[G[i]]
    S = S * np.sign(S @ Nn[i])[:, None]
    d = unit(S.mean(0))
    if exclude is not None:
        d = unit(d - (d @ exclude) * exclude)
    return d


MIN_FACE = 50             # a face needs >= 50 points in its densest 6 sigma_bar window ...
FACE_SHARE = 0.25         # ... holding >= 25 % of the points whose normals agree with it


def _densest_window(x, width):
    """Centre (median of the members) and count of the densest window of the given width."""
    xs = np.sort(x)
    if len(xs) == 0:
        return 0.0, 0
    hi = np.searchsorted(xs, xs + width, side="right")
    cnt = hi - np.arange(len(xs))
    i = int(np.argmax(cnt))
    return float(np.median(xs[i:hi[i]])), int(cnt[i])


def fit_prism(P, N, sigma_bar, rng=None, max_normals=1500):
    """Box from the two densest normal directions and the face offsets. A face is observed when its points form
    a plane: the densest 6 sigma_bar window of their offsets holds >= MIN_FACE points and >= FACE_SHARE of them
    (scattered outliers with agreeing normals do not). An unobserved face takes the extent of the observed
    faces' inliers along its axis and is listed in `unobserved` (B2)."""
    rng = np.random.default_rng(0) if rng is None else rng
    P, N = np.asarray(P, float), unit(np.asarray(N, float))
    S = N[rng.choice(len(N), min(len(N), max_normals), replace=False)]
    a1 = _dominant_direction(S)
    a2 = _dominant_direction(S, exclude=a1)
    if a2 is None:
        a2 = basis(a1)[0]
    a3 = np.cross(a1, a2)
    axes = np.column_stack([a1, a2, a3])
    if axes[2, 2] < 0:                                   # keep the third axis up when it can be
        axes[:, 2] *= -1
        axes[:, 1] *= -1
    proj = P @ axes
    dots = N @ axes
    off = np.full((3, 2), np.nan)
    members = []
    for k in range(3):
        for j, sgn in enumerate((1.0, -1.0)):
            cand = sgn * dots[:, k] >= FACE_COS
            c, cnt = _densest_window(proj[cand, k], 6 * sigma_bar)
            if cnt >= MIN_FACE and cnt >= FACE_SHARE * cand.sum():
                off[k, j] = c
                members.append((k, cand & (np.abs(proj[:, k] - c) <= 3 * sigma_bar)))
    lo, hi, unobserved = np.zeros(3), np.zeros(3), []
    for k in range(3):
        for j, sgn, store in ((0, 1.0, hi), (1, -1.0, lo)):
            if np.isfinite(off[k, j]):
                store[k] = off[k, j]
            else:
                unobserved.append(("+" if sgn > 0 else "-") + "xyz"[k])
    observed = np.isfinite(off)
    support = [np.zeros(len(P), bool) for _ in range(3)]
    for k in range(3):
        for kk, mem in members:
            if kk != k:
                support[k] |= mem
    _unobserved_extents(P @ axes, support, observed, lo, hi)
    for _ in range(REFITS):                                  # least squares on the face inliers
        axes, lo, hi = _refine_box(P, N, axes, lo, hi, observed, sigma_bar)
        _unobserved_extents(P @ axes, support, observed, lo, hi)   # in the refined frame, not the first guess
    center = axes @ ((lo + hi) / 2)
    m = Prism(center, hi - lo, axes)
    m.unobserved = unobserved
    return m


def _unobserved_extents(proj, support, observed, lo, hi):
    """An unobserved face takes the extent (0.1 / 99.9 % quantile) of the other faces' inliers along its axis.
    Taken in the current frame: a 1 deg error of the first axis guess moves it by 1.7 cm per metre of face."""
    for k in range(3):
        x = proj[support[k], k] if support[k].sum() >= 10 else proj[:, k]
        if not observed[k, 0]:
            hi[k] = float(np.quantile(x, 0.999))
        if not observed[k, 1]:
            lo[k] = float(np.quantile(x, 0.001))


def _refine_box(P, N, axes, lo, hi, observed, sigma_bar):
    """One refinement: points within 3 sigma_bar of an observed face, inside its rectangle and with agreeing
    normals (else the neighbour faces' edge bands pull the offset inward) fit that face's plane. The axes are
    the rotation closest to the fitted normals, each weighted by its information (orthogonal Procrustes), and
    each observed offset is the mean projection of its inliers."""
    L = P @ axes
    D = N @ axes
    rows, cols, fits = [], [], []
    for k in range(3):
        o = [i for i in range(3) if i != k]
        inside = np.all((L[:, o] >= lo[o] - 3 * sigma_bar) & (L[:, o] <= hi[o] + 3 * sigma_bar), axis=1)
        for j, sgn, off in ((0, 1.0, hi[k]), (1, -1.0, lo[k])):
            if not observed[k, j]:
                continue
            mem = inside & (np.abs(L[:, k] - off) <= 3 * sigma_bar) & (sgn * D[:, k] >= FACE_COS)
            if mem.sum() < MIN_FACE:
                continue
            X = P[mem]
            _, Sv, Vt = np.linalg.svd(X - X.mean(0), full_matrices=False)
            n = Vt[2] * np.sign(Vt[2] @ axes[:, k])
            rows.append(n * (Sv[0] ** 2 + Sv[1] ** 2))       # weight = information of the fitted normal
            cols.append(k)
            fits.append((k, j, mem))
    if len(set(cols)) < 2:
        return axes, lo, hi
    M = np.zeros((3, 3))
    for n, k in zip(rows, cols):
        M[:, k] += n
    U, _, Vt = np.linalg.svd(M)
    R = U @ Vt
    if np.linalg.det(R) < 0:
        U[:, -1] *= -1
        R = U @ Vt
    lo, hi = lo.copy(), hi.copy()
    L = P @ R
    for k, j, mem in fits:
        (hi if j == 0 else lo)[k] = float(np.mean(L[mem, k]))
    return R, lo, hi


# ----------------------------------------------------------------------------- extrusions with a round outline

def _circle_fit(Q, iters=10):
    """Kasa algebraic fit, then Gauss-Newton with Huber weights."""
    A = np.column_stack([2 * Q, np.ones(len(Q))])
    b = (Q ** 2).sum(1)
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    c = sol[:2]
    r = math.sqrt(max(sol[2] + c @ c, 1e-12))
    for _ in range(iters):
        D = Q - c
        rho = np.linalg.norm(D, axis=1)
        res = rho - r
        s = max(robust_sigma(res), 1e-9)
        w = np.where(np.abs(res) <= 1.345 * s, 1.0, 1.345 * s / np.maximum(np.abs(res), 1e-12))
        J = np.column_stack([-D / np.maximum(rho, 1e-12)[:, None], -np.ones(len(Q))])
        step, *_ = np.linalg.lstsq(J * np.sqrt(w)[:, None], -res * np.sqrt(w), rcond=None)
        c, r = c + step[:2], r + step[2]
        if np.max(np.abs(step)) < 1e-9:
            break
    return c, abs(r)


def fit_extrusion_round(P, N, direction, sigma_bar, kind="circle"):
    """Circle or ellipse outline from the side points (normals perpendicular to the direction); the length is
    the extent of the side points within 3 sigma_bar of the outline."""
    P, N = np.asarray(P, float), unit(np.asarray(N, float))
    t = unit(direction)
    u, v = basis(t)
    side = np.abs(N @ t) < 0.5
    if side.sum() < 10:
        side = np.ones(len(P), bool)
    Q = np.column_stack([P[side] @ u, P[side] @ v])
    c, r = _circle_fit(Q)
    s_side = P[side] @ t
    if kind == "circle":
        res = np.abs(np.linalg.norm(Q - c, axis=1) - r)
        outline, uu = r, u
    else:
        D = Q - c
        _, _, Vt = np.linalg.svd(D - D.mean(0), full_matrices=False)
        ax = Vt[0]
        x, y = D @ ax, D @ np.array([-ax[1], ax[0]])
        sol, *_ = np.linalg.lstsq(np.column_stack([x * x, y * y]), np.ones(len(x)), rcond=None)
        a = 1 / math.sqrt(max(sol[0], 1e-12))
        b = 1 / math.sqrt(max(sol[1], 1e-12))
        res = np.abs(np.sqrt((x / a) ** 2 + (y / b) ** 2) - 1) * min(a, b)
        outline = (a, b)
        uu = ax[0] * u + ax[1] * v
    good = res <= 3 * sigma_bar
    sg = s_side[good] if good.sum() >= 10 else s_side
    s0, s1 = float(np.quantile(sg, 0.001)), float(np.quantile(sg, 0.999))
    o = c[0] * u + c[1] * v + s0 * t
    return Extrusion(o, t, uu, s1 - s0, kind, outline)


def curvature_seen(m, P, sigma):
    """A round outline needs curvature above the noise: its sagitta over the part's own chord (the 2-98 % extent
    of the points across the extrusion direction, at most the diameter) must exceed INLIER_K sigma. Below that
    the arc is a plane within noise (a 10 m wall band at sigma 8 cm fits a 400 m radius), and a plane family
    should code it (Occam)."""
    from .mdl import INLIER_K
    u, v = basis(m.t)
    Q = np.column_stack([P @ u, P @ v])
    Q = Q - Q.mean(0)
    w = np.linalg.svd(Q, full_matrices=False)[2][0]
    x = Q @ w
    chord = float(np.quantile(x, 0.98) - np.quantile(x, 0.02))
    if m.kind == "circle":
        r = float(m.outline)
    else:
        a, b = sorted(m.outline)[::-1]
        r = a * a / max(b, 1e-12)                          # flattest radius of curvature of the ellipse
    half = min(chord / 2, r)
    return r - math.sqrt(max(r * r - half * half, 0.0)) > INLIER_K * sigma


# ----------------------------------------------------------------------------- revolves

def _profile_from(z, rho, sigma_bar, R_scale=None):
    prof = segment_profile(z, rho, sigma_bar, R_scale)
    zs = prof["bins"]["z"].copy()
    if not prof["segments"] or len(zs) < 2:
        return zs, prof["bins"]["r"], 2 * len(zs), []
    zs[0] -= 0.5 * prof["bin_width"]               # bins are centred: the data reaches half a bin further
    zs[-1] += 0.5 * prof["bin_width"]
    R = eval_profile(prof["segments"], zs)
    nseg = len(prof["segments"])
    n_par = sum(N_PARAMS[s["type"]] for s in prof["segments"]) + nseg + 1     # + breakpoints and both ends
    return zs, R, n_par, prof["segments"]


def fit_revolve(P, N, axis_point, axis_dir, sigma_bar, sides=0, theta0=0.0, frame=None):
    """Smooth (sides = 0) or N-gon revolve. The profile comes from the lateral points (caps excluded by their
    normals), in circumradius units for an N-gon, segmented by description length (section 4)."""
    P, N = np.asarray(P, float), unit(np.asarray(N, float))
    d = unit(axis_dir)
    a = np.asarray(axis_point, float)
    a = a - (a @ d) * d
    lat = np.abs(N @ d) < LATERAL_COS
    if lat.sum() < 20:
        lat = np.ones(len(P), bool)
    proto = Revolve(a, d, [0.0, 1.0], [1.0, 1.0], sides, theta0, frame)
    Pl = P[lat]
    m = None
    for _ in range(REFITS + 1):                    # refit on the inliers of the previous pass (outlier bins)
        z, s = proto._zs(Pl)
        zs, R, n_par, segs = _profile_from(z, s / proto.c, sigma_bar)
        m = Revolve(a, d, zs, R, sides, theta0, (proto.e1, None), n_par, segs)
        keep = m.lateral_residual(Pl) <= 3 * sigma_bar
        if keep.sum() < 20 or keep.all():
            break
        Pl = Pl[keep]
    return m


def fit_revolve_ngon(P, N, sigma, axis_point, axis_dir, sides, theta0, sigma_bar):
    """N-gon revolve: the IRLS of section 5 refines the axis and theta0, then the profile is segmented."""
    r = ngon.refine_ngon(P, sigma, axis_point, axis_dir, sides, theta0, normals=N)
    return fit_revolve(P, N, r["axis_point"], r["axis_dir"], sigma_bar, sides, r["theta0"], r["frame"])


# ----------------------------------------------------------------------------- sweep and loft

def fit_sweep(P, axis_point, axis_dir, pitch, sigma_bar, frame=None):
    """Helix tube: radius = median distance from the axis, phase = circular mean, tube = median residual."""
    P = np.asarray(P, float)
    d = unit(axis_dir)
    a = np.asarray(axis_point, float)
    e1 = basis(d)[0] if frame is None else unit(frame[0])
    e2 = np.cross(d, e1)
    q = P - a
    z, x, y = q @ d, q @ e1, q @ e2
    phi = np.arctan2(y, x)
    Rh = float(np.median(np.hypot(x, y)))
    z0, z1 = float(np.quantile(z, 0.001)), float(np.quantile(z, 0.999))
    ph = float(np.angle(np.mean(np.exp(1j * (phi - 2 * math.pi * (z - z0) / pitch)))))
    m = Sweep(a, d, Rh, pitch, ph, z0, z1, 0.0, (e1, None))
    tube = float(np.median(m.residual(P)))
    m = Sweep(a, d, Rh, pitch, ph, z0, z1, tube, (e1, None))
    keep = m.residual(P) <= 3 * sigma_bar
    if keep.sum() >= 20 and not keep.all():
        z0, z1 = float(np.min(z[keep])), float(np.max(z[keep]))
        m = Sweep(a, d, Rh, pitch, ph, z0, z1, tube, (e1, None))
    return m


def fit_loft(P, axis_point, axis_dir, sigma_bar=None, sections=4, azimuths=16):
    """Median radius per (height, azimuth) cell; empty cells take the section median. With sigma_bar, one
    refit on the inliers of the first pass."""
    m = _fit_loft(P, axis_point, axis_dir, sections, azimuths)
    if sigma_bar is not None:
        keep = m.residual(P) <= 3 * sigma_bar
        if keep.sum() >= 20 and not keep.all():
            m = _fit_loft(np.asarray(P, float)[keep], axis_point, axis_dir, sections, azimuths)
    return m


def _fit_loft(P, axis_point, axis_dir, sections, azimuths):
    P = np.asarray(P, float)
    d = unit(axis_dir)
    a = np.asarray(axis_point, float)
    e1, e2 = basis(d)
    q = P - a
    z, rho, phi = q @ d, np.hypot(q @ e1, q @ e2), np.arctan2(q @ e2, q @ e1)
    z0, z1 = float(np.quantile(z, 0.002)), float(np.quantile(z, 0.998))
    zk = np.linspace(z0, z1, sections)
    half = 0.5 * (z1 - z0) / max(sections - 1, 1)
    r = np.zeros((sections, azimuths))
    jb = np.floor(np.mod(phi, 2 * math.pi) / (2 * math.pi) * azimuths).astype(int) % azimuths
    for k in range(sections):
        sel = np.abs(z - zk[k]) <= half
        med = float(np.median(rho[sel])) if sel.any() else float(np.median(rho))
        for j in range(azimuths):
            c = sel & (jb == j)
            r[k, j] = float(np.median(rho[c])) if c.sum() >= 3 else med
    return Loft(a, d, zk, r, (e1, None))


# ----------------------------------------------------------------------------- all families for one part

def candidates(P, N, sigma, sigma_n, sigma_bar, rng=None):
    """One fitted model per family (two outlines for round extrusions, smooth and N-gon revolves when the
    spectrum finds facets). The mesh fallback is added by mdl.candidate_scores on the thinned points."""
    rng = np.random.default_rng(0) if rng is None else rng
    P, N = np.asarray(P, float), unit(np.asarray(N, float))
    cl = kinematic.classify(P, N, sigma_n, sigma=None, rng=rng)
    out = {"classify": cl, "models": []}
    models = out["models"]

    def add(fn, *args, **kw):
        try:
            m = fn(*args, **kw)
        except (np.linalg.LinAlgError, ValueError, IndexError, FloatingPointError):
            return
        if m is not None:
            models.append(m)

    add(fit_prism, P, N, sigma_bar, rng)
    t = unit(cl["translation"] if cl["translation"] is not None else
             np.linalg.eigh((N.T @ N))[1][:, 0])
    sig_med = float(np.median(np.broadcast_to(np.asarray(sigma, float), (len(P),))))
    for kind in ("circle", "ellipse"):
        n0 = len(models)
        add(fit_extrusion_round, P, N, t, sigma_bar, kind)
        if len(models) > n0 and not curvature_seen(models[-1], P, sig_med):
            models.pop()
    rot = cl["rotation"]
    if rot is not None:
        ap = cl["frame"]["s"] * rot["point"] + cl["frame"]["mu"]
        add(fit_revolve, P, N, ap, rot["dir"], sigma_bar)
        est = ngon.estimate_n_theta0(P, N, ap, rot["dir"])
        if np.isfinite(est["N"]):
            add(fit_revolve_ngon, P, N, sigma, ap, rot["dir"], est["N"], est["theta0"], sigma_bar)
        pitch = cl["frame"]["s"] * rot["pitch"]
        if 2 * math.pi * abs(pitch) > kinematic.BAND_WINDOW * sigma_bar and cl["helix_rms"] < cl["rot_rms"]:
            add(fit_sweep, P, ap, rot["dir"], 2 * math.pi * pitch, sigma_bar)
        add(fit_loft, P, ap, rot["dir"], sigma_bar)
    else:
        add(fit_loft, P, P.mean(0), t, sigma_bar)
    return out
