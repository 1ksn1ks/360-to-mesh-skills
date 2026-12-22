"""Per-part multi-view renderer and evidence from photographs (research note section 17.3).

    cams  = cams_from_frames(cloudio.load_frames("frames.json"), scale=k)    # fx / fy kept apart
    keep, info = select_subset(cams, centre, radius)                         # section 1 stage 1a: 150-300
    scene = render_scene(models, cams, sigma_bar)                            # z-buffer with part ids
    ev    = observe_images(images, cams, points, sigma_bar, h_cloud)        # free / object / unknown, edges
    per_part, unexplained = attribute(ev, scene, h)                          # evidence for each part's MDL

A view's render is a z-buffer that stores the id of the nearest part per pixel (the PyTorch3D pix_to_face idea),
plus the second-nearest depth, so each part's occluder depth is the depth of every other part. Contours come from
the id map: against the background (silhouette), against a farther part (occluding contour, owned by the nearer
part) and against a part at the same depth (seam, both). Evidence from a photograph: a hit mask from the fused
points, a 2-component sky mixture in (Y, u, v) fitted to the non-hit pixels of the top 10 % of rows, free =
non-hit and sky-coloured, unknown otherwise; edges from the Gaussian gradient of Y, u and v at a Rayleigh
false-alarm threshold with non-maximum suppression. numpy + scipy only.
"""
import math

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import noise
from . import views as VW
from .models import unit

WORK_LONG_SIDE = 1024           # working resolution: long side <= 1024 px (integer block mean)
SUBSET_MIN, SUBSET_MAX = 150, 300   # section 1 stage 1a
SKY_BAND = 0.10                 # section 1: sky model fitted to the top 10 % of the image
SKY_MIN_SHARE = 0.5             # ... kept only if at least half of that band has no depth
SKY_CHI2 = 14.16                # chi2(3) 0.9973 quantile: 3 sigma in (Y, u, v)
QUANT_VAR = (1.0 / 255.0) ** 2 / 12.0   # 8-bit quantisation variance: covariance floor
EDGE_P = 1e-4 / 3.0             # false-alarm rate per pixel per channel
EDGE_K = math.sqrt(2.0 * math.log(1.0 / EDGE_P))   # Rayleigh threshold in units of sigma_g (4.54)
GRAD_SIGMA = 1.0                # px, Gaussian derivative scale
ATTR_H = 10.0                   # attribution reach: 10 h back-projected (the smallest repair structure)
SURF_R = 2.0                    # surface support: neighbours within 2 h_cloud ...
SURF_MIN = 3                    # ... at least 3 (a surface point expects pi (2h)^2 / h^2 = 12.6; an outlier << 1)
MAX_EM_SAMPLES = 20000


# ----------------------------------------------------------------------------- cameras and the view subset

def cams_from_frames(frames, scale=1):
    """cloudio.load_frames records (c2w rotation, fx, fy, cx, cy, w, h) -> render cameras at 1 / scale."""
    k = float(scale)
    out = []
    for i, fr in enumerate(frames):
        fx, fy = fr["fx"] / k, fr["fy"] / k
        out.append({"C": np.asarray(fr["C"], float), "R": np.asarray(fr["R"], float).T, "fx": fx, "fy": fy,
                    "f": math.sqrt(fx * fy), "cx": fr["cx"] / k, "cy": fr["cy"] / k,
                    "W": int(fr["w"] // scale), "H": int(fr["h"] // scale), "index": i,
                    "name": fr.get("name"), "file": fr.get("file")})
    return out


def working_scale(w, h, long_side=WORK_LONG_SIDE):
    return max(1, int(math.ceil(max(w, h) / float(long_side))))


def _sees(cam, X):
    u, v, z = VW.project(cam, np.atleast_2d(X))
    return (z > 0) & (u >= 0) & (v >= 0) & (u < cam["W"]) & (v < cam["H"])


def select_subset(cams, center, radius, n_min=SUBSET_MIN, n_max=SUBSET_MAX):
    """Frames that contain the object's bounding-sphere centre (in front, outside the sphere), then greedy max-min
    on viewing directions up to n_max. Fewer than n_min usable frames: all are kept and the shortfall reported."""
    center = np.asarray(center, float)
    ok = [i for i, c in enumerate(cams)
          if np.linalg.norm(c["C"] - center) > radius and bool(_sees(c, center)[0])]
    info = {"available": len(cams), "usable": len(ok), "min": n_min, "max": n_max}
    if len(ok) <= n_max:
        info.update(kept=len(ok), below_min=len(ok) < n_min)
        return ok, info
    D = np.array([unit(cams[i]["C"] - center) for i in ok])
    mean = unit(D.mean(0)) if np.linalg.norm(D.mean(0)) > 1e-9 else D[0]
    first = int(np.argmax(D @ mean))
    sel = [first]
    best = D @ D[first]                                       # max cosine to the selected set
    while len(sel) < n_max:
        j = int(np.argmin(best))
        sel.append(j)
        best = np.maximum(best, D @ D[j])
    rest = np.setdiff1d(np.arange(len(D)), sel)
    cover = float(np.degrees(np.arccos(np.clip(best[rest].min(), -1, 1)))) if len(rest) else 0.0
    info.update(kept=len(sel), below_min=False, cover_deg=cover)     # farthest-point: <= 2 x optimal covering
    return sorted(ok[j] for j in sel), info


# ----------------------------------------------------------------------------- per-part z-buffer render

def _splat_depth(cam, X, N=None):
    """Raw nearest-sample depth (and normal) per pixel; inf / zero where no sample lands."""
    H, W = cam["H"], cam["W"]
    u, v, z = VW.project(cam, X)
    ok, ui, vi = VW.pixels(cam, u, v, z)
    pix = vi[ok] * W + ui[ok]
    zz = z[ok]
    zb = np.full(H * W, np.inf)
    nb = None
    if len(pix):
        order = np.lexsort((zz, pix))
        first = np.ones(len(order), bool)
        first[1:] = pix[order][1:] != pix[order][:-1]
        sel = order[first]
        zb[pix[sel]] = zz[sel]
        if N is not None:
            nb = np.zeros((H * W, 3))
            nb[pix[sel]] = N[ok][sel]
    return zb.reshape(H, W), (None if nb is None else nb.reshape(H, W, 3))


def _fill_inside(mask, zb, nb=None):
    """Depth (and normal) of mask pixels that got no sample: the nearest pixel that did."""
    fin = np.isfinite(zb)
    if not fin.any():
        return zb, nb
    hole = mask & ~fin
    if hole.any():
        _, (iy, ix) = ndimage.distance_transform_edt(~fin, return_indices=True)
        zb = zb.copy()
        zb[hole] = zb[iy[hole], ix[hole]]
        if nb is not None:
            nb = nb.copy()
            nb[hole] = nb[iy[hole], ix[hole]]
    zb = np.where(mask, zb, np.inf)
    return zb, nb


def _see_through(zb, nb, cam, sigma_bar):
    """Random samples at 0.5 px leave about e^-4 = 1.8 % of pixels without a front sample, and a back-face sample
    shows through. A pixel deeper than the median of its 3 x 3 neighbourhood by more than the depth tolerance is
    such a hole: it takes the median depth (and the normal of its nearest-depth neighbour). The median, not the
    minimum, leaves a straight self-occlusion edge alone (there the far side holds the majority)."""
    big = np.where(np.isfinite(zb), zb, 1e30)
    med = ndimage.median_filter(big, size=3, mode="nearest")
    hole = np.isfinite(zb) & (med < 1e29) & (zb > med + depth_tol(cam, np.minimum(med, 1e6), sigma_bar))
    if not hole.any():
        return zb, nb
    zb = zb.copy()
    zb[hole] = med[hole]
    if nb is not None:
        nb = nb.copy()
        H, W = zb.shape
        best = np.full((H, W), np.inf)
        pick = np.zeros((H, W, 3))
        pad = np.pad(big, 1, constant_values=1e30)
        padn = np.pad(nb, ((1, 1), (1, 1), (0, 0)))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                zz = pad[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
                take = zz < best
                best = np.where(take, zz, best)
                pick[take] = padn[1 + dy:1 + dy + H, 1 + dx:1 + dx + W][take]
        nb[hole] = pick[hole]
    return zb, nb


def part_layer(model, cam, h, rng, normals=False, sigma_bar=0.01):
    """One part in one view: closed silhouette mask, filled depth (inf outside) and optional normals."""
    X, N = model.sample(h, rng)
    zb, nb = _splat_depth(cam, X, N if normals else None)
    zb, nb = _see_through(zb, nb, cam, sigma_bar)
    mask = np.isfinite(zb)
    if mask.any():                       # closed, not hole-filled: an opening through a part must stay open
        mask = ndimage.binary_closing(mask, iterations=2) | mask
    zf, nf = _fill_inside(mask, zb, nb)
    return mask, zf, nf


def depth_tol(cam, z, sigma_bar):
    """Depth tolerance between parts: 3 sigma_bar plus 3 pixel footprints (views.visible_creases)."""
    return 3.0 * sigma_bar + 3.0 * z / cam["f"]


def scene_spacing(models, cams, rng=None):
    """0.5 px at the nearest depth of the scene's bounding sphere (views.render_spacing)."""
    rng = np.random.default_rng(0) if rng is None else rng
    X = np.concatenate([m.sample(max(0.05, math.sqrt(m.area() / 2000.0)), rng)[0] for m in models])
    c, r = VW.scene_sphere(X)
    return min(0.5 * max(np.linalg.norm(cm["C"] - c) - r, 1e-3) / max(cm.get("fx", cm["f"]), cm.get("fy", cm["f"])) for cm in cams)


def render_view(models, cam, sigma_bar, h, rng=None, normals=False):
    """Composite of every part: id map (-1 background), nearest and second-nearest depth, per-part contours."""
    rng = np.random.default_rng(0) if rng is None else rng
    H, W = cam["H"], cam["W"]
    d1, d2 = np.full((H, W), np.inf), np.full((H, W), np.inf)
    idm = np.full((H, W), -1, int)
    nrm = np.zeros((H, W, 3)) if normals else None
    for k, m in enumerate(models):
        mask, zf, nf = part_layer(m, cam, h, rng, normals, sigma_bar)
        if not mask.any():
            continue
        front = zf < d1
        d2 = np.where(front, d1, np.minimum(d2, zf))
        d1 = np.where(front, zf, d1)
        idm[front] = k
        if normals:
            nrm[front] = nf[front]
    out = {"cam": cam, "id": idm, "depth": d1, "depth2": d2, "normal": nrm}
    out["contours"] = contours(idm, d1, cam, sigma_bar, len(models))
    return out


def contours(idm, depth, cam, sigma_bar, n_parts):
    """Per part: silhouette pixels (4-neighbour background), occluding pixels (4-neighbour farther part) and seam
    pixels (4-neighbour part at the same depth). A boundary where the neighbour is in front gives nothing."""
    H, W = idm.shape
    sil = np.zeros((H, W), bool)
    occ = np.zeros((H, W), bool)
    seam = np.zeros((H, W), bool)
    fin = np.isfinite(depth)
    depth = np.where(fin, depth, 1e30)
    tol = np.where(fin, depth_tol(cam, np.where(fin, depth, 0.0), sigma_bar), 0.0)
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        nid = np.full((H, W), -2, int)
        nd = np.full((H, W), 1e30)
        ys = slice(max(dy, 0), H + min(dy, 0))
        yd = slice(max(-dy, 0), H + min(-dy, 0))
        xs = slice(max(dx, 0), W + min(dx, 0))
        xd = slice(max(-dx, 0), W + min(-dx, 0))
        nid[yd, xd] = idm[ys, xs]
        nd[yd, xd] = depth[ys, xs]
        me = idm >= 0
        sil |= me & (nid == -1)
        other = me & (nid >= 0) & (nid != idm)
        occ |= other & (nd > depth + tol)
        seam |= other & (np.abs(nd - depth) <= tol)
    out = {}
    for k in range(n_parts):
        mk = idm == k
        out[k] = {"sil": np.nonzero(sil & mk), "occ": np.nonzero(occ & mk), "seam": np.nonzero(seam & mk),
                  "visible": int(mk.sum())}
    return out


def render_scene(models, cams, sigma_bar, h=None, rng=None, normals=False):
    """render_view for every camera at one sample spacing (0.5 px at the scene's nearest depth)."""
    h = scene_spacing(models, cams) if h is None else h
    return {"h": h, "views": [render_view(models, c, sigma_bar, h, rng, normals) for c in cams]}


def occluder_depth(view, k):
    """Depth of every part except k: the nearest depth where k is not in front, else the second-nearest."""
    return np.where(view["id"] == k, view["depth2"], view["depth"])


# ----------------------------------------------------------------------------- evidence from photographs

def _yuv(img):
    s = img.sum(2)
    ss = np.where(s > 1e-6, s, 1.0)
    Y = 0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]
    u = np.where(s > 1e-6, img[..., 0] / ss, 1.0 / 3.0)
    v = np.where(s > 1e-6, img[..., 1] / ss, 1.0 / 3.0)
    return np.stack([Y, u, v], -1)


def gmm2(F, rng, iters=60):
    """EM for a 2-component Gaussian mixture (full covariance, floored at the quantisation variance)."""
    n = len(F)
    if n > MAX_EM_SAMPLES:
        F = F[rng.choice(n, MAX_EM_SAMPLES, replace=False)]
        n = len(F)
    mu = np.array([np.quantile(F[:, 0], 0.25), np.quantile(F[:, 0], 0.75)])
    lab = (np.abs(F[:, 0] - mu[1]) < np.abs(F[:, 0] - mu[0])).astype(int)
    R = np.column_stack([1 - lab, lab]).astype(float)
    floor = QUANT_VAR * np.eye(3)
    for _ in range(iters):
        Nk = R.sum(0) + 1e-12
        w = Nk / n
        M = (R.T @ F) / Nk[:, None]
        S = []
        for k in range(2):
            D = F - M[k]
            S.append((D * R[:, k:k + 1]).T @ D / Nk[k] + floor)
        L = np.zeros((n, 2))
        for k in range(2):
            Si = np.linalg.inv(S[k])
            D = F - M[k]
            L[:, k] = math.log(max(w[k], 1e-12)) - 0.5 * np.einsum("ij,jk,ik->i", D, Si, D) \
                - 0.5 * math.log(max(np.linalg.det(S[k]), 1e-300))
        L -= L.max(1, keepdims=True)
        Rn = np.exp(L)
        Rn /= Rn.sum(1, keepdims=True)
        if np.abs(Rn - R).max() < 1e-6:
            R = Rn
            break
        R = Rn
    return {"w": w, "mu": M, "cov": S}


def sky_mask(img, hit, rng=None):
    """Sky-coloured pixels: Mahalanobis^2 <= SKY_CHI2 to a component of the mixture fitted to the non-hit pixels of
    the top SKY_BAND of rows. None when less than SKY_MIN_SHARE of that band is non-hit (no sky in the view)."""
    rng = np.random.default_rng(0) if rng is None else rng
    H = img.shape[0]
    band = np.zeros(hit.shape, bool)
    band[:max(1, int(math.ceil(SKY_BAND * H)))] = True
    cand = band & ~hit
    if cand.sum() < SKY_MIN_SHARE * band.sum() or cand.sum() < 10:
        return None, None
    F = _yuv(img)
    g = gmm2(F[cand], rng)
    flat = F.reshape(-1, 3)
    d2 = np.full(len(flat), np.inf)
    for k in range(2):
        D = flat - g["mu"][k]
        d2 = np.minimum(d2, np.einsum("ij,jk,ik->i", D, np.linalg.inv(g["cov"][k]), D))
    return (d2 <= SKY_CHI2).reshape(hit.shape), g


def hit_mask(cam, P, h_cloud):
    """Pixels with data: fused points splatted and closed with as many iterations as their projected spacing.
    Holes are not filled: a hole in the data may be an opening to the sky."""
    u, v, z = VW.project(cam, P)
    ok, ui, vi = VW.pixels(cam, u, v, z)
    m = np.zeros((cam["H"], cam["W"]), bool)
    if not ok.any():
        return m, None
    m[vi[ok], ui[ok]] = True
    zmed = float(np.median(z[ok]))
    k = max(1, int(math.ceil(h_cloud * cam["f"] / zmed)))
    return ndimage.binary_closing(m, iterations=k) | m, zmed


def _mad_sigma(*arrays):
    return max(1.4826 * float(np.median(np.abs(np.concatenate([a.ravel() for a in arrays])))), 1e-9)


def edge_points(img):
    """Edge pixels: Gaussian-gradient magnitude of Y, u, v, each divided by its noise, above EDGE_K, then
    non-maximum suppression. Y noise is one number (1.4826 MAD of its gradient). Chromaticity noise depends on
    brightness: for u = R / S with iid channel noise sigma, var(u) = sigma^2 ((S - R)^2 + 2 R^2) / S^4 (and the
    same for v with G), so u and v gradients are divided by that factor times the RGB gradient noise.
    Returns pixel-centre coordinates (u, v) and the noise levels."""
    g = lambda a, o: ndimage.gaussian_filter(a, GRAD_SIGMA, order=o)
    F = _yuv(img)
    sm = ndimage.gaussian_filter(img, (GRAD_SIGMA, GRAD_SIGMA, 0))
    S = np.maximum(sm.sum(2), 1e-3)
    s_rgb = _mad_sigma(*[g(img[..., c], (0, 1)) for c in range(3)], *[g(img[..., c], (1, 0)) for c in range(3)])
    scale = [None,
             np.sqrt((S - sm[..., 0]) ** 2 + 2 * sm[..., 0] ** 2) / S ** 2,
             np.sqrt((S - sm[..., 1]) ** 2 + 2 * sm[..., 1] ** 2) / S ** 2]
    best = np.zeros(F.shape[:2])
    gx_b = np.zeros_like(best)
    gy_b = np.zeros_like(best)
    sig = []
    for c in range(3):
        gx, gy = g(F[..., c], (0, 1)), g(F[..., c], (1, 0))
        if c == 0:
            s = _mad_sigma(gx, gy)
            m = np.hypot(gx, gy) / s
        else:
            s = s_rgb
            m = np.hypot(gx, gy) / (s * np.maximum(scale[c], 1e-9))
        sig.append(s)
        take = m > best
        best = np.where(take, m, best)
        gx_b = np.where(take, gx, gx_b)
        gy_b = np.where(take, gy, gy_b)
    ang = np.mod(np.arctan2(gy_b, gx_b), np.pi)
    q = np.round(ang / (np.pi / 4)).astype(int) % 4                 # 0: x, 1: diagonal, 2: y, 3: anti-diagonal
    off = {0: (0, 1), 1: (1, 1), 2: (1, 0), 3: (1, -1)}
    keep = best > EDGE_K
    pad = np.pad(best, 1)
    H, W = best.shape
    for k, (dy, dx) in off.items():
        a = pad[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        b = pad[1 - dy:1 - dy + H, 1 - dx:1 - dx + W]
        sel = q == k
        keep &= ~sel | ((best >= a) & (best >= b))
    vv, uu = np.nonzero(keep)
    return np.column_stack([uu + 0.5, vv + 0.5]), sig


def _thin2d(Q, radius, rng):
    if len(Q) == 0 or radius <= 1.0:
        return np.arange(len(Q))
    return noise.poisson_thin(np.column_stack([Q, np.zeros(len(Q))]), radius, rng)


def surface_points(P, h_cloud):
    """Points with >= SURF_MIN neighbours within SURF_R h_cloud: isolated outliers are no surface, so they must
    not block free space or make contour samples."""
    P = np.asarray(P, float)
    if len(P) == 0:
        return P
    cnt = cKDTree(P).query_ball_point(P, SURF_R * h_cloud, return_length=True) - 1
    return P[cnt >= SURF_MIN]


SPECK_MAX = 2                   # sky false negatives: rate p = 0.0027 per pixel, so blobs of s pixels number about
                                # N p^s; for s >= 3 fewer than one per image is expected


def _fill_specks(free, hit):
    """Non-free, non-hit blobs of <= SPECK_MAX pixels with no hit pixel are sky noise and become free."""
    lab, n = ndimage.label(~free)
    if n == 0:
        return free
    size = np.bincount(lab.ravel())
    small = np.flatnonzero(size <= SPECK_MAX)
    small = small[small > 0]
    if len(small) == 0:
        return free
    bad = np.unique(lab[hit & np.isin(lab, small)])
    return free | (np.isin(lab, small) & ~np.isin(lab, bad))


def observe_image(img, cam, P, sigma_bar, h_cloud, rng=None):
    """One photograph -> evidence in the shape mdl.view_bits reads, plus the free / hit / unknown masks.
    P: surface points (surface_points of the fused cloud)."""
    rng = np.random.default_rng(0) if rng is None else rng
    if img.shape[0] != cam["H"] or img.shape[1] != cam["W"]:
        raise ValueError(f"image is {img.shape[1]} x {img.shape[0]}, camera expects {cam['W']} x {cam['H']}")
    hit, zmed = hit_mask(cam, P, h_cloud)
    sky, g = sky_mask(img, hit, rng)
    free = (~hit & sky) if sky is not None else np.zeros(hit.shape, bool)
    if free.any():
        free = _fill_specks(free, hit)
    depth = zmed if zmed is not None else float(np.linalg.norm(cam["C"]))
    step = max(1.0, 2.0 * sigma_bar * cam["f"] / depth)
    nb = ndimage.binary_dilation(free, structure=ndimage.generate_binary_structure(2, 1)) & ~free
    bv, bu = np.nonzero(nb)
    keep = _thin2d(np.column_stack([bu + 0.5, bv + 0.5]), step, rng)
    E, sig = edge_points(img)
    ks = _thin2d(E, step, rng)
    return {"cam": cam, "source": "images", "edges_from_contours": True, "free": free, "hit": hit,
            "unknown": ~free & ~hit, "sky": sky is not None, "sky_model": g,
            "free_dist": ndimage.distance_transform_edt(free), "bnd_pix": (bv[keep], bu[keep]),
            "edge_all": E, "edge_tree": cKDTree(E) if len(E) else None, "edge_sparse": E[ks],
            "edge_sigma": sig, "depth_med": depth, "step_px": step}


def observe_images(images, cams, P, sigma_bar, h_cloud, rng=None):
    S = surface_points(P, h_cloud)
    return [observe_image(im, c, S, sigma_bar, h_cloud, rng) for im, c in zip(images, cams)]


# ----------------------------------------------------------------------------- attribution

def _owner(view, sigma_px=VW.SIGMA_PX):
    """Pixel owner for attribution: the visible part, except that the far side of an occluding contour within
    3 sigma_px belongs to the nearer part (its contour makes that edge)."""
    own = view["id"].copy()
    r = max(1, int(math.ceil(3 * sigma_px)))
    st = ndimage.generate_binary_structure(2, 1)
    for k, c in view["contours"].items():
        if len(c["occ"][0]):
            m = np.zeros(own.shape, bool)
            m[c["occ"]] = True
            own[ndimage.binary_dilation(m, st, iterations=r)] = k
    return own


def attribute(evidence, scene, h, n_parts=None):
    """Split each view's observed contour and edge samples among the parts. A sample goes to the part whose
    visible region (owner map) is nearest, if within ATTR_H h back-projected at that part's median depth; other
    samples are unexplained. Returns (per_part evidence lists, unexplained per view)."""
    views = scene["views"]
    K = n_parts if n_parts is not None else (max(views[0]["contours"].keys()) + 1 if views and views[0]["contours"]
                                             else 0)
    per = [[] for _ in range(K)]
    unexpl = []
    for e, vw in zip(evidence, views):
        cam = e["cam"]
        own = _owner(vw)
        has = own >= 0
        zmed = {}
        for k in range(K):
            zz = vw["depth"][vw["id"] == k]
            zmed[k] = float(np.median(zz)) if len(zz) else math.inf
        if has.any():
            dist, (iy, ix) = ndimage.distance_transform_edt(~has, return_indices=True)
        else:
            dist = np.full(own.shape, np.inf)
            iy = ix = None

        def assign(pv, pu):
            if len(pv) == 0 or iy is None:
                return np.full(len(pv), -1)
            who = own[iy[pv, pu], ix[pv, pu]]
            reach = np.array([ATTR_H * h * cam["f"] / zmed[w] if w >= 0 and np.isfinite(zmed[w]) else 0.0
                              for w in who])
            return np.where(dist[pv, pu] <= reach, who, -1)

        bv, bu = e["bnd_pix"]
        wb = assign(bv, bu)
        es = e["edge_sparse"]
        ev_v = np.clip(np.floor(es[:, 1]).astype(int), 0, own.shape[0] - 1) if len(es) else np.zeros(0, int)
        ev_u = np.clip(np.floor(es[:, 0]).astype(int), 0, own.shape[1] - 1) if len(es) else np.zeros(0, int)
        we = assign(ev_v, ev_u)
        for k in range(K):
            f = dict(e)
            f["bnd_pix"] = (bv[wb == k], bu[wb == k])
            f["edge_sparse"] = es[we == k]
            f["occ_depth"] = occluder_depth(vw, k)
            f["visible_px"] = vw["contours"][k]["visible"] if k in vw["contours"] else 0
            per[k].append(f)
        unexpl.append({"bnd_pix": (bv[wb < 0], bu[wb < 0]), "edge_sparse": es[we < 0]})
    return per, unexpl


# ----------------------------------------------------------------------------- synthetic photographs (tests)

SKY_RGB = (0.52, 0.66, 0.86)
SUN = (0.43, 0.26, 0.86)
FILL = (-0.62, -0.31, 0.25)


def photograph(models, colours, cam, h, sky=SKY_RGB, noise_sd=2.0 / 255.0, rng=None, sun=SUN, fill=FILL):
    """A Lambert-shaded photograph of the models against a uniform sky (sun, a weaker fill light and sky
    ambient), with Gaussian pixel noise and 8-bit quantisation. For the synthetic suite only."""
    rng = np.random.default_rng(0) if rng is None else rng
    vw = render_view(models, cam, 1e-3, h, rng, normals=True)
    s, f = unit(np.asarray(sun, float)), unit(np.asarray(fill, float))
    N = vw["normal"]
    shade = 0.25 * (0.6 + 0.4 * N[..., 2]) + 0.75 * np.clip(N @ s, 0, None) + 0.3 * np.clip(N @ f, 0, None)
    img = np.empty(N.shape)
    img[:] = np.asarray(sky, float)
    for k, col in enumerate(colours):
        m = vw["id"] == k
        img[m] = np.clip(shade[m, None] * np.asarray(col, float)[None], 0, 1)
    img = img + rng.normal(scale=noise_sd, size=img.shape)
    return np.round(np.clip(img, 0, 1) * 255.0) / 255.0, vw
