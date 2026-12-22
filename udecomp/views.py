"""Multi-view evidence for the MDL terms of section 6 (research note section 14.3).

Pinhole cameras on a ring, splat rendering of model surfaces into masks and depth buffers, and the observed
evidence per view: free-space distance, silhouette-boundary distance and 2D crease edges (sub-pixel points).
In the synthetic suite the observed evidence is rendered from the true surface; on real data the same fields
come from the sky / free-space masks and the SOLD2 / photometric edges of section 1. numpy + scipy only.
"""
import math

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .models import unit

SIGMA_PX = 0.7          # section 6: pixel noise of contours and line segments
LENIENT_DEPTH = 0.05    # observed edges and explaining creases: hidden only if 5 % of the depth behind


def look_at(C, target, up=(0.0, 0.0, 1.0)):
    fwd = unit(np.asarray(target, float) - np.asarray(C, float))
    right = unit(np.cross(fwd, up))
    down = np.cross(fwd, right)
    return np.vstack([right, down, fwd])


def ring_cameras(center, radius, n=12, elevations=(15.0, 35.0), W=640, H=480, fill=0.8, dist_factor=3.0,
                 az0_deg=7.0):
    """n cameras on a ring around center at dist_factor * radius, alternating elevations; the bounding sphere
    of the given radius spans fill * H pixels."""
    center = np.asarray(center, float)
    dist = dist_factor * radius
    f = fill * 0.5 * H * math.sqrt(dist * dist - radius * radius) / radius
    cams = []
    for i in range(n):
        az = math.radians(az0_deg) + 2 * math.pi * i / n
        el = math.radians(elevations[i % len(elevations)])
        C = center + dist * np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
        cams.append({"C": C, "R": look_at(C, center), "f": f, "cx": W / 2.0, "cy": H / 2.0, "W": W, "H": H})
    return cams


def select_views(cams, center, max_views=24, min_sep_deg=15.0):
    """Section 6 view subsample: up to max_views with pairwise angular separation >= min_sep_deg (greedy)."""
    dirs = [unit(c["C"] - center) for c in cams]
    keep = []
    for i, d in enumerate(dirs):
        if all(math.degrees(math.acos(float(np.clip(d @ dirs[j], -1, 1)))) >= min_sep_deg for j in keep):
            keep.append(i)
        if len(keep) == max_views:
            break
    return [cams[i] for i in keep]


def project(cam, X):
    Xc = (np.asarray(X, float) - cam["C"]) @ cam["R"].T
    z = Xc[:, 2]
    zs = np.where(z > 1e-9, z, 1e-9)
    fx, fy = cam.get("fx", cam["f"]), cam.get("fy", cam["f"])          # real frames keep fx and fy apart
    return fx * Xc[:, 0] / zs + cam["cx"], fy * Xc[:, 1] / zs + cam["cy"], z


def pixels(cam, u, v, z):
    ok = (z > 1e-6) & (u >= 0) & (v >= 0) & (u < cam["W"]) & (v < cam["H"])
    return ok, np.floor(u).astype(int), np.floor(v).astype(int)


def splat(cam, X, close=2):
    """Occupancy mask (holes closed) and raw depth buffer of surface samples (spacing <= about 0.5 px)."""
    u, v, z = project(cam, X)
    ok, ui, vi = pixels(cam, u, v, z)
    H, W = cam["H"], cam["W"]
    mask = np.zeros((H, W), bool)
    mask[vi[ok], ui[ok]] = True
    zb = np.full(H * W, np.inf)
    np.minimum.at(zb, vi[ok] * W + ui[ok], z[ok])
    zb = zb.reshape(H, W)
    if close:
        mask = ndimage.binary_closing(mask, iterations=close) | mask
    mask = ndimage.binary_fill_holes(mask)
    return mask, zb          # raw depths: an empty pixel has nothing in front (a window minimum hides rims)


def boundary(mask):
    return mask & ~ndimage.binary_erosion(mask)


def render_spacing(cams, center, radius):
    """Sample spacing for splat rendering: 0.5 px at the nearest depth of the bounding sphere."""
    return min(0.5 * (np.linalg.norm(c["C"] - center) - radius) / c["f"] for c in cams)


def visible_creases(cam, Xc, N1, N2, zb, tol, rel=0.0):
    """Crease samples facing the camera on at least one side and not hidden behind the depth buffer by more
    than tol + 3 px footprints + rel * depth. Strict (rel = 0) for the unseen-crease penalty; lenient
    (rel = LENIENT_DEPTH) for observed edges and for the creases that may explain them, because a pixel of a
    surface seen at a grazing angle spans a large depth range (a 3 deg view of a cap: 25 cm per pixel)."""
    if len(Xc) == 0:
        return np.zeros(0, bool), np.zeros(0), np.zeros(0)
    toc = cam["C"] - Xc
    front = ((N1 * toc).sum(1) > 0) | ((N2 * toc).sum(1) > 0)
    u, v, z = project(cam, Xc)
    ok, ui, vi = pixels(cam, u, v, z)
    vis = front & ok
    zz = np.full(len(Xc), np.inf)
    zz[ok] = zb[vi[ok], ui[ok]]
    vis &= z <= zz + tol + 3.0 * z / cam["f"] + rel * z
    return vis, u, v


def observe(X, Nrm, creases_dense, creases_sparse, cams, sigma_bar):
    """Observed evidence per view from a true surface: dense samples (X, Nrm), dense crease samples
    (spacing <= 0.5 px) for the edge map and sparse crease samples (spacing 2 sigma_bar) that the model must
    explain, and observed contour pixels thinned to >= 2 sigma_bar apart at the contour's depth.
    Returns [{cam, mask, free_dist, bnd_pix, edge_tree, edge_sparse}]."""
    out = []
    for cam in cams:
        mask, zb = splat(cam, X)
        free_dist = ndimage.distance_transform_edt(~mask)          # free pixel -> distance to the object
        bv, bu = np.nonzero(boundary(mask))
        zz = zb[bv, bu]
        depth = float(np.median(zz[np.isfinite(zz)])) if np.isfinite(zz).any() else float(np.linalg.norm(cam["C"]))
        step = max(1, int(round(2 * sigma_bar * cam["f"] / depth)))
        vis, u, v = visible_creases(cam, *creases_dense, zb, 3 * sigma_bar, LENIENT_DEPTH)
        tree = cKDTree(np.column_stack([u[vis], v[vis]])) if vis.any() else None
        vs, us, vv = visible_creases(cam, *creases_sparse, zb, 3 * sigma_bar, LENIENT_DEPTH)
        out.append({"cam": cam, "mask": mask, "free_dist": free_dist, "bnd_pix": (bv[::step], bu[::step]),
                    "edge_tree": tree,
                    "edge_sparse": np.column_stack([us[vs], vv[vs]])})
    return out


def scene_sphere(X):
    """Centre and radius of the bounding sphere of a point set (axis-aligned box)."""
    X = np.asarray(X, float)
    return 0.5 * (X.min(0) + X.max(0)), 0.5 * float(np.linalg.norm(np.ptp(X, axis=0)))


def observe_model(model, cams, sigma_bar, rng=None, center=None, radius=None):
    """Evidence rendered from a known surface (the synthetic ground truth)."""
    rng = np.random.default_rng(0) if rng is None else rng
    if center is None or radius is None:
        X0, _ = model.sample(0.05, rng)
        center = 0.5 * (X0.min(0) + X0.max(0))
        radius = 0.5 * float(np.linalg.norm(np.ptp(X0, axis=0)))
    h = render_spacing(cams, center, radius)
    X, Nrm = model.sample(h, rng)
    return observe(X, Nrm, model.creases(h), model.creases(2 * sigma_bar), cams, sigma_bar)
