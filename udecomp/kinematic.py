"""Kinematic normal classifier (docs/research/universal-decomposition.md, section 4).

A surface is invariant under the uniform motion v(x) = cbar + c x x iff v(p_i) . n_i = 0, i.e. m_i^T C = 0 with
the Plucker coordinates m_i = [p_i x n_i ; n_i] and C = [c ; cbar] (Pottmann and Randrup 1998; Pottmann et al.,
ECCV 2004). The eigenvectors of M = sum w_i m_i m_i^T with small eigenvalues span the motions that leave the
patch (nearly) invariant; their count k says plane / sphere (3), cylinder (2), extrusion, revolve or helix (1),
freeform (0).

classify() never commits: it returns the top 2-3 card families, ranked first by a point-level consistency check
(the patch's own noise sigma, 1.5 sigma as in section 7) and then by RMS of the normalised residual, so MDL
(stage 5) picks the winner.

    res = classify(points, normals, sigma_n, sigma=sigma)
    res["cls"], res["k"], res["candidates"][0]["family"]

numpy + scipy only.
"""
import math

import numpy as np
from scipy.spatial import cKDTree

from .noise import robust_sigma

NEAR_AXIS = 0.05          # section 4 step 4: exclude |v| < 0.05 (normalised units) from the RMS
TAU_FACTOR = 3.0          # tau = 3 median(sigma_n)
AMBIGUOUS_MARGIN = 1.5    # section 4 step 7: freeform joins the candidates when RMS(e_k+1) / tau < 1.5
CONSISTENT = 1.5          # section 7: a fit is consistent when its residual is <= 1.5 sigma
BAND_WINDOW = 10.0        # curve_thickness window radius in sigma_bar: it saturates near window / 2,
                          # so 10 sigma still sees a 3-5 sigma band (section 13.3)
NESTED = {frozenset(("prism", "extrusion")), frozenset(("ngon_revolve", "sweep"))}   # special cases, not rivals


def unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1.0, n)


def plucker(P, N):
    return np.hstack([np.cross(P, N), N])


def _wrms(x, w):
    return float(np.sqrt(np.sum(w * x * x) / np.sum(w))) if np.sum(w) > 0 else math.inf


def rms_eps(Q, N, C, w):
    """Weighted RMS of eps_i = (m_i . C) / |cbar + c x p_i| (section 4 step 4), points near an axis excluded."""
    c, cb = C[:3], C[3:]
    v = cb[None, :] + np.cross(c[None, :], Q)
    vn = np.linalg.norm(v, axis=1)
    ok = vn >= NEAR_AXIS
    if ok.sum() < 3:
        return math.inf
    eps = (N[ok] * v[ok]).sum(1) / vn[ok]
    return _wrms(eps, w[ok])


def _best_rotation(E):
    """The motion in span(E) with the largest rotation part, and its axis, point and pitch."""
    U, S, Vt = np.linalg.svd(E[:3], full_matrices=False)
    C = E @ Vt[0]
    c, cb = C[:3], C[3:]
    cc = float(c @ c)
    if cc < 1e-12:
        return None
    d = c / math.sqrt(cc)
    a = np.cross(c, cb) / cc
    pitch = float(c @ cb) / cc
    C0 = np.concatenate([c, cb - pitch * c])          # pure rotation: translation along the axis removed
    return {"C": C, "C0": C0, "dir": d, "point": a, "pitch": pitch}


def _sphere_centre(Q, N, w):
    A = np.zeros((3, 3))
    b = np.zeros(3)
    for i in range(3):
        for j in range(3):
            A[i, j] = np.sum(w * ((i == j) - N[:, i] * N[:, j]))
    proj = Q - (Q * N).sum(1, keepdims=True) * N
    b = (w[:, None] * proj).sum(0)
    x, *_ = np.linalg.lstsq(A, b, rcond=None)
    return x


# ----------------------------------------------------------------------------- point-level consistency

def curve_thickness(X, sigma_bar, rng=None, max_q=300, max_nb=300, max_ref=8000):
    """Noise across a 2D point band around an unknown smooth curve. For windows of radius BAND_WINDOW sigma_bar
    around random query points, a quadratic is fitted to the window's points in their PCA frame, and the
    window's spread is 1.4826 MAD of their offsets from it. Returns the median spread over windows (metres),
    or nan with too few points. A thin noisy band reads as its noise; a region filled wider than the window
    reads as about window / 2 (a uniform disc), far above 1.5 sigma."""
    rng = np.random.default_rng(0) if rng is None else rng
    X = np.asarray(X, float)
    if len(X) < 20:
        return float("nan")
    r = BAND_WINDOW * sigma_bar
    ref = X if len(X) <= max_ref else X[rng.choice(len(X), max_ref, replace=False)]
    tree = cKDTree(ref)
    q = rng.choice(len(X), min(max_q, len(X)), replace=False)
    nbs = tree.query_ball_point(X[q], r)
    spreads = []
    for nb in nbs:
        if len(nb) < 12:
            continue
        if len(nb) > max_nb:
            nb = rng.choice(nb, max_nb, replace=False)
        Y = ref[nb]
        c = Y.mean(0)
        _, _, Vt = np.linalg.svd(Y - c, full_matrices=False)
        s = (Y - c) @ Vt[0]
        t = (Y - c) @ Vt[1]
        A = np.column_stack([np.ones_like(s), s, s * s])
        coef, *_ = np.linalg.lstsq(A, t, rcond=None)
        spreads.append(robust_sigma(t - A @ coef))
    return float(np.median(spreads)) if len(spreads) >= 10 else float("nan")


def _frame2(d):
    d = unit(d)
    a = np.array([1.0, 0, 0]) if abs(d[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = unit(a - (a @ d) * d)
    return e1, np.cross(d, e1)


def meridian(P, axis_point, axis_dir):
    """Axial height z, radius rho and azimuth phi of points about an axis."""
    d = unit(axis_dir)
    e1, e2 = _frame2(d)
    V = np.asarray(P, float) - np.asarray(axis_point, float)
    z = V @ d
    x, y = V @ e1, V @ e2
    return z, np.hypot(x, y), np.arctan2(y, x)


def point_residual_sigma(P, hyp, sigma_bar, rng=None):
    """Robust noise of the points about the hypothesis' surface, in metres (nan for freeform)."""
    cls, p = hyp["cls"], hyp["params"]
    if cls == "plane":
        return robust_sigma(P @ p["normal"] - p["offset"])
    if cls == "sphere":
        return robust_sigma(np.linalg.norm(P - p["centre"], axis=1) - p["radius"])
    if cls == "extrusion":
        e1, e2 = _frame2(p["direction"])
        return curve_thickness(np.column_stack([P @ e1, P @ e2]), sigma_bar, rng)
    if cls in ("revolve", "helix"):
        z, rho, phi = meridian(P, p["axis_point"], p["axis_dir"])
        pitch = p.get("pitch", 0.0) if cls == "helix" else 0.0
        period = 2 * math.pi * abs(pitch)
        if period > BAND_WINDOW * sigma_bar:          # a smaller pitch is a revolve at this noise
            zeta = np.mod(z - pitch * phi, period)
            hist, edges = np.histogram(zeta, bins=64, range=(0.0, period))
            cut = edges[int(np.argmin(hist))]          # branch cut where the wrapped band is emptiest
            z = np.mod(zeta - cut, period)
        return curve_thickness(np.column_stack([z, rho]), sigma_bar, rng)
    return float("nan")


# ----------------------------------------------------------------------------- classifier

FAMILY = {"plane": "prism", "extrusion": "extrusion", "revolve": "ngon_revolve", "sphere": "ngon_revolve",
          "helix": "sweep", "freeform": "freeform"}
PRIMARY = {"plane": ["plane"], "sphere": ["sphere"], "cylinder": ["extrusion", "revolve"],
           "extrusion": ["extrusion"], "revolve": ["revolve"], "helix": ["helix"], "freeform": []}


def classify(P, N, sigma_n, w=None, sigma=None, tau=None, top_k=3, rng=None):
    """Section 4 algorithm on one patch.

    P, N: (n, 3) points and unit normals (world). sigma_n: normal noise per point (rad) or a scalar.
    w: source weights (e.g. noise.normal_weights). sigma: point noise (m), enables the point-level check.
    Returns {cls, k, tau, rms (6 eigenvectors), margin, candidates, low_confidence, translation,
    rotation, frame}. Candidates: [{family, cls, score (RMS eps / tau), params, residual_sigma,
    rms_over_sigma, consistent}] in rank order; params are in world units."""
    P = np.asarray(P, float)
    N = unit(np.asarray(N, float))
    n = len(P)
    sn = np.broadcast_to(np.asarray(sigma_n, float), (n,))
    w = np.ones(n) if w is None else np.asarray(w, float)
    tau = TAU_FACTOR * float(np.median(sn)) if tau is None else float(tau)
    mu = (w[:, None] * P).sum(0) / w.sum()
    s = math.sqrt(float((w * ((P - mu) ** 2).sum(1)).sum() / w.sum())) or 1.0
    Q = (P - mu) / s
    m = plucker(Q, N)
    M = (m * (w / sn ** 2)[:, None]).T @ m
    lam, E = np.linalg.eigh(M)
    rms = [rms_eps(Q, N, E[:, j], w) for j in range(6)]
    k = 0
    while k < 6 and rms[k] <= tau:
        k += 1
    margin = rms[k] / tau if k < 6 else math.inf

    # hypotheses
    NN = (N * w[:, None]).T @ N
    ev, V = np.linalg.eigh(NN)
    t = V[:, 0]
    trans_rms = _wrms(N @ t, w)
    nbar = V[:, 2]
    if nbar @ N.mean(0) < 0:
        nbar = -nbar
    plane_rms = _wrms(np.linalg.norm(np.cross(N, nbar), axis=1), w)
    rot = _best_rotation(E[:, :max(k, 1)] if k >= 2 else E[:, :1])
    if rot is not None:
        rot_rms = rms_eps(Q, N, rot["C0"], w)
        helix_rms = rms_eps(Q, N, rot["C"], w)
    else:
        rot_rms = helix_rms = math.inf
    xc = _sphere_centre(Q, N, w)
    rv = Q - xc
    rad = float(np.median(np.linalg.norm(rv, axis=1)))
    sphere_rms = _wrms(np.linalg.norm(np.cross(N, unit(rv)), axis=1), w)

    if k >= 3:
        cls = "plane" if plane_rms <= tau else "sphere"
    elif k == 2:
        if trans_rms <= tau and rot is not None:
            cls = "cylinder" if abs(rot["dir"] @ t) >= math.cos(tau) else "extrusion"
        elif trans_rms <= tau:
            cls = "extrusion"
        else:
            cls = "revolve" if rot_rms <= tau else "helix"
    elif k == 1:
        cls = "extrusion" if trans_rms <= tau else ("revolve" if rot_rms <= tau else "helix")
    else:
        cls = "freeform"

    # world-unit parameters
    hyps = {
        "plane": {"score": plane_rms / tau, "params": {"normal": nbar, "offset": float(np.median(P @ nbar))}},
        "extrusion": {"score": trans_rms / tau, "params": {"direction": t}},
        "sphere": {"score": sphere_rms / tau, "params": {"centre": s * xc + mu, "radius": s * rad}},
    }
    if rot is not None:
        a_world = s * rot["point"] + mu
        hyps["revolve"] = {"score": rot_rms / tau,
                           "params": {"axis_point": a_world, "axis_dir": rot["dir"], "N": math.inf}}
        hyps["helix"] = {"score": helix_rms / tau,
                         "params": {"axis_point": a_world, "axis_dir": rot["dir"], "pitch": s * rot["pitch"]}}
    if cls == "cylinder":
        hyps["extrusion"]["params"]["direction"] = t if t @ rot["dir"] >= 0 else -t

    order = [h for h in PRIMARY[cls] if h in hyps]
    rest = sorted((h for h in hyps if h not in order), key=lambda h: hyps[h]["score"])
    order += rest
    cands, seen = [], set()
    for h in order:
        fam = FAMILY[h]
        if fam in seen:
            continue
        seen.add(fam)
        cands.append({"family": fam, "cls": h, "score": float(hyps[h]["score"]), "params": hyps[h]["params"]})
    if sigma is not None:
        sb = float(np.median(np.broadcast_to(np.asarray(sigma, float), (n,))))
        for c in cands:
            rs = point_residual_sigma(P, c, sb, rng)
            c["residual_sigma"] = rs
            c["rms_over_sigma"] = rs / sb if np.isfinite(rs) else math.inf
            c["consistent"] = bool(np.isfinite(rs) and rs <= CONSISTENT * sb)
        primary = cands[:len(PRIMARY[cls])]
        others = cands[len(PRIMARY[cls]):]
        primary.sort(key=lambda c: (not c["consistent"], c["score"]))
        others.sort(key=lambda c: (not c["consistent"], c["score"]))
        cands = primary + others
    ambiguous = margin < AMBIGUOUS_MARGIN
    keep = cands[:top_k]
    if cls == "freeform" or ambiguous:
        ff = {"family": "freeform", "cls": "freeform", "score": float(margin), "params": {},
              "residual_sigma": float("nan"), "rms_over_sigma": math.inf, "consistent": None}
        keep = ([ff] + keep[:top_k - 1]) if cls == "freeform" else (keep[:top_k - 1] + [ff])
    low_conf = bool(ambiguous)
    if sigma is not None:
        good = [c["family"] for c in keep if c["consistent"]]
        for i in range(len(good)):
            for j in range(i + 1, len(good)):
                if good[i] != good[j] and frozenset((good[i], good[j])) not in NESTED:
                    low_conf = True
    return {"cls": cls, "k": k, "tau": tau, "rms": rms, "eigvals": lam, "margin": margin,
            "candidates": keep, "low_confidence": low_conf,
            "translation": t if trans_rms <= tau else None, "trans_rms": trans_rms,
            "rotation": rot, "rot_rms": rot_rms, "helix_rms": helix_rms, "plane_rms": plane_rms,
            "sphere_rms": sphere_rms, "frame": {"mu": mu, "s": s}}
