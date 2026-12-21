"""Revolve profile r(z) (docs/research/universal-decomposition.md, section 4, "Revolve profile extraction").

Bin the axial height at 2 sigma_bar (capped at max_bins bins), take the median radius per bin, then split r(z)
into line / arc / cubic segments by dynamic programming over the summed description length (section 6
units: log2(R / sigma_bar) bits per parameter, log2(B) bits per breakpoint, Gaussian bits per bin residual,
capped at the cost of coding the bin raw). Breakpoints are cornices and kinks.

    prof = revolve_profile(points, axis_point, axis_dir, sigma_bar)
    r = eval_profile(prof["segments"], z)

numpy + scipy only.
"""
import math

import numpy as np
from scipy.spatial import cKDTree

from .kinematic import meridian
from .noise import robust_sigma

MEDIAN_EFFICIENCY = 1.2533    # standard error of a median = 1.2533 sigma / sqrt(n)
N_PARAMS = {"line": 2, "arc": 3, "cubic": 4}
MIN_BINS = {"line": 2, "arc": 4, "cubic": 6}


def _fit(kind, z, r, wt):
    """Weighted fit of one segment; returns (coef, residuals along r)."""
    if kind in ("line", "cubic"):
        deg = 1 if kind == "line" else 3
        zc = z.mean()
        coef = np.polyfit(z - zc, r, deg, w=wt)
        return ("poly", zc, coef), r - np.polyval(coef, z - zc)
    # arc: weighted algebraic circle fit (Kasa 1976) in the (z, r) plane, then r on the nearer branch
    A = np.column_stack([z, r, np.ones_like(z)]) * wt[:, None]
    b = -(z * z + r * r) * wt
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cz, cr = -sol[0] / 2, -sol[1] / 2
    rad2 = cz * cz + cr * cr - sol[2]
    span = z.max() - z.min()
    if not np.isfinite(rad2) or rad2 <= 0 or rad2 > (1e3 * max(span, 1e-6)) ** 2:
        return None, None
    sgn = 1.0 if np.median(r - cr) >= 0 else -1.0
    under = rad2 - (z - cz) ** 2
    if np.any(under < 0):
        return None, None
    model = cr + sgn * np.sqrt(under)
    return ("arc", cz, cr, math.sqrt(rad2), sgn), r - model


def _eval(seg_coef, z):
    if seg_coef[0] == "poly":
        return np.polyval(seg_coef[2], z - seg_coef[1])
    _, cz, cr, rad, sgn = seg_coef
    return cr + sgn * np.sqrt(np.maximum(rad * rad - (z - cz) ** 2, 0.0))


def revolve_profile(P, axis_point, axis_dir, sigma_bar, R_scale=None, max_bins=160, min_count=3):
    z, rho, _ = meridian(P, axis_point, axis_dir)
    if R_scale is None:
        R_scale = float(np.linalg.norm(np.ptp(np.asarray(P, float), axis=0)))
    out = segment_profile(z, rho, sigma_bar, R_scale, max_bins, min_count)
    out["axis_point"] = np.asarray(axis_point, float)
    out["axis_dir"] = np.asarray(axis_dir, float)
    return out


def segment_profile(z, rho, sigma_bar, R_scale=None, max_bins=160, min_count=3):
    """r(z) from any (height, radius) samples: medians per bin, then the description-length segmentation.
    Used for smooth revolves (rho = radius) and for N-gon revolves (rho = facet distance / cos(pi / N))."""
    z, rho = np.asarray(z, float), np.asarray(rho, float)
    lo, hi = float(np.min(z)), float(np.max(z))
    w = max(2.0 * sigma_bar, (hi - lo) / max_bins)
    edges = np.arange(lo, hi + w, w)
    b = np.clip(np.searchsorted(edges, z, side="right") - 1, 0, len(edges) - 2)
    zc, rc, sb = [], [], []
    for i in range(len(edges) - 1):
        sel = b == i
        cnt = int(sel.sum())
        if cnt < min_count:
            continue
        spread = max(robust_sigma(rho[sel]), sigma_bar)
        zc.append(0.5 * (edges[i] + edges[i + 1]))
        rc.append(float(np.median(rho[sel])))
        sb.append(MEDIAN_EFFICIENCY * spread / math.sqrt(cnt))
    zc, rc, sb = np.array(zc), np.array(rc), np.array(sb)
    B = len(zc)
    if R_scale is None:
        R_scale = float(math.hypot(hi - lo, float(np.max(rho))))
    L_par = math.log2(max(R_scale / sigma_bar, 2.0))
    L_out = L_par
    L_break = math.log2(max(B, 2))
    wt = 1.0 / sb
    best = np.full(B + 1, np.inf)
    best[0] = 0.0
    back = [None] * (B + 1)
    for j in range(1, B + 1):
        for i in range(j):
            nseg = j - i
            for kind in ("line", "arc", "cubic"):
                if nseg < MIN_BINS[kind]:
                    continue
                coef, res = _fit(kind, zc[i:j], rc[i:j], wt[i:j])
                if coef is None:
                    continue
                data = np.minimum((res / sb[i:j]) ** 2 / (2 * math.log(2)), L_out).sum()
                cost = best[i] + data + N_PARAMS[kind] * L_par + L_break
                if cost < best[j]:
                    best[j] = cost
                    back[j] = (i, kind, coef)
    segs, j = [], B
    while j > 0 and back[j] is not None:
        i, kind, coef = back[j]
        segs.append({"type": kind, "z0": float(zc[i]), "z1": float(zc[j - 1]), "coef": coef})
        j = i
    segs.reverse()
    return {"bins": {"z": zc, "r": rc, "sigma": sb}, "segments": segs, "dl_bits": float(best[B]),
            "bin_width": w}


def profile_slope(segments, z):
    """dr/dz of the segment that covers each height (central difference)."""
    h = 1e-5
    return (eval_profile(segments, np.asarray(z, float) + h) - eval_profile(segments, np.asarray(z, float) - h)) / (2 * h)


def eval_profile(segments, z):
    """Radius at heights z (nearest segment outside the covered range)."""
    z = np.asarray(z, float)
    out = np.full(z.shape, np.nan)
    mids = np.array([0.5 * (s["z0"] + s["z1"]) for s in segments])
    for k, s in enumerate(segments):
        lo = s["z0"] if k > 0 else -np.inf
        hi = segments[k + 1]["z0"] if k + 1 < len(segments) else np.inf
        sel = (z >= lo) & (z < hi)
        out[sel] = _eval(s["coef"], z[sel])
    if np.isnan(out).any() and len(segments):
        bad = np.isnan(out)
        k = np.abs(z[bad][:, None] - mids[None, :]).argmin(1)
        out[bad] = [_eval(segments[i]["coef"], np.array([zz]))[0] for i, zz in zip(k, z[bad])]
    return out


def profile_point_sigma(P, prof, step=None):
    """Robust distance of the points to the profile curve in the meridian plane (metres): the geometric,
    normal-direction residual, so near-horizontal parts of the profile are not inflated."""
    z, rho, _ = meridian(P, prof["axis_point"], prof["axis_dir"])
    zs = prof["bins"]["z"]
    step = step or prof["bin_width"] / 4
    zz = np.arange(zs.min(), zs.max() + step, step)
    curve = np.column_stack([zz, eval_profile(prof["segments"], zz)])
    d, _ = cKDTree(curve).query(np.column_stack([z, rho]))
    side = np.sign(rho - eval_profile(prof["segments"], np.clip(z, zz[0], zz[-1])))
    return robust_sigma(d * side)
