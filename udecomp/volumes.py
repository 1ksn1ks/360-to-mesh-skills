"""Missing volumes proposed from views (research note sections 8 and 17.3).

    out = propose(models, evidence, P, sigma, sigma_bar, R, L_out, h)
    out["accepted"]    # [{model, score, views, spread_deg, gain_bits}]
    out["refused"]     # [{reason, views, spread_deg, ...}]

evidence: render.observe_images output (free / hit masks, observed contour and edges). A missing volume shows in a
photograph as a region that is neither free nor rendered by the card nor hit by data. Its connected components
that do not touch the image border are outlines. Voxels over the scene box (enlarged by half its size on every
side) are carved by free space only, and supported where they land inside an outline. Components of uncarved
voxels supported in >= 3 views whose viewing directions include 3 pairwise >= 30 deg apart become oriented-box
proposals. A proposal is accepted only if it passes the hard free-space backstop and the section 8 relative-gain
stop against coding the outline samples it explains raw. Nothing is filled where no view saw an outline.
numpy + scipy only.
"""
import math

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError

from . import mdl
from . import render as RD
from . import views as VW
from .models import Prism, unit

MIN_VIEWS = 3              # section 8: outlines in >= 3 views ...
MIN_SPREAD_DEG = 30.0      # ... at least about 30 deg apart
GRID_BUDGET = 2_000_000    # voxels
BOX_PAD = 0.5              # scene box enlarged by half its size on every side
VIEW_SHARE = 0.5           # a view supports a component when it supports half of its voxels
VERTICAL_DEG = 15.0        # a box stays upright when its main axis is within 15 deg of Z


def outlines(e, view_render):
    """Per view: label image of outline components (0 = none): not free, not hit, not rendered, not touching
    the image border."""
    U = ~e["free"] & ~e["hit"]
    if view_render is not None:
        U &= view_render["id"] < 0
    lab, n = ndimage.label(U)
    if n == 0:
        return lab, 0
    border = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    lab[np.isin(lab, border[border > 0])] = 0
    return lab, int(len(np.unique(lab)) - 1)


def _spread(dirs):
    """Greedy set of directions pairwise >= MIN_SPREAD_DEG apart: its size, and the widest pairwise angle among
    all the directions (for the report)."""
    if len(dirs) == 0:
        return 0, 0.0
    c = math.cos(math.radians(MIN_SPREAD_DEG))
    keep = [0]
    for i in range(1, len(dirs)):
        if all(float(dirs[i] @ dirs[j]) <= c for j in keep):
            keep.append(i)
    G = np.clip(dirs @ dirs.T, -1, 1)
    return len(keep), float(np.degrees(np.arccos(G.min())))


def _min_area_dir(Q):
    """Direction of the minimum-area enclosing rectangle of 2D points: one side lies on a convex-hull edge
    (Freeman and Shapira 1975). PCA has no preferred axis on a square footprint."""
    try:
        H = Q[ConvexHull(Q).vertices]
    except (QhullError, ValueError):
        return np.array([1.0, 0.0, 0.0])
    E = np.roll(H, -1, axis=0) - H
    best, ang = math.inf, 0.0
    for th in np.arctan2(E[:, 1], E[:, 0]):
        d = np.array([math.cos(th), math.sin(th)])
        n = np.array([-d[1], d[0]])
        area = float(np.ptp(H @ d) * np.ptp(H @ n))
        if area < best:
            best, ang = area, th
    return np.array([math.cos(ang), math.sin(ang), 0.0])


def oriented_box(X, v):
    """Box around voxel centres X (spacing v): principal axes, upright when the main axis is near Z."""
    c = X.mean(0)
    _, _, Vt = np.linalg.svd(X - c, full_matrices=True)    # a full basis also for 1 voxel or a flat slab
    if abs(Vt[0, 2]) >= math.cos(math.radians(VERTICAL_DEG)) or abs(Vt[2, 2]) >= math.cos(math.radians(VERTICAL_DEG)):
        a = _min_area_dir(X[:, :2] - c[:2])
        A = np.column_stack([a, np.cross([0, 0, 1.0], a), [0, 0, 1.0]])
    else:
        A = Vt.T
        if np.linalg.det(A) < 0:
            A[:, 2] = -A[:, 2]
    L = (X - c) @ A
    lo, hi = L.min(0) - v / 2, L.max(0) + v / 2
    return Prism(c + A @ ((lo + hi) / 2), hi - lo, A)


def _box_mask(box, cam):
    """Silhouette of a box: the convex hull of its 8 projected corners (all in front), as a pixel mask."""
    s = np.array([[i, j, k] for i in (-0.5, 0.5) for j in (-0.5, 0.5) for k in (-0.5, 0.5)])
    Cn = box.c + (s * box.size) @ box.A.T
    u, v, z = VW.project(cam, Cn)
    if (z <= 1e-6).any():
        return None
    Q = np.column_stack([u, v])
    try:
        H = Q[ConvexHull(Q).vertices]
    except (QhullError, ValueError):
        return None
    m = np.zeros((cam["H"], cam["W"]), bool)
    x0, x1 = max(int(np.floor(H[:, 0].min())), 0), min(int(np.ceil(H[:, 0].max())), cam["W"] - 1)
    y0, y1 = max(int(np.floor(H[:, 1].min())), 0), min(int(np.ceil(H[:, 1].max())), cam["H"] - 1)
    if x1 < x0 or y1 < y0:
        return m
    yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    px, py = xx + 0.5, yy + 0.5
    inside = np.ones(px.shape, bool)
    E = np.roll(H, -1, axis=0) - H
    for (ax, ay), (ex, ey) in zip(H, E):                  # counter-clockwise hull: inside is on the left
        inside &= ex * (py - ay) - ey * (px - ax) >= 0
    m[y0:y1 + 1, x0:x1 + 1] = inside
    return m


def refine_box(box, targets, valids, cams, v_start, v_min):
    """Move each of the six faces while the outline XOR (over observed pixels) drops; steps halve from v_start to
    v_min. The visual hull contains the object with wedges at the corners, so its box is only the start."""
    lo, hi = -box.size / 2, box.size / 2

    def cost(lo_, hi_):
        b = Prism(box.c + box.A @ ((lo_ + hi_) / 2), hi_ - lo_, box.A)
        tot = 0
        for tg, vd, cam in zip(targets, valids, cams):
            m = _box_mask(b, cam)
            if m is None:
                continue
            tot += int(((m ^ tg) & vd).sum())
        return tot

    best = cost(lo, hi)
    step = v_start
    while step >= v_min:
        moved = True
        while moved:
            moved = False
            for ax in range(3):
                for side in (0, 1):
                    for sgn in (-1.0, 1.0):
                        lo2, hi2 = lo.copy(), hi.copy()
                        (lo2 if side == 0 else hi2)[ax] += sgn * step
                        if hi2[ax] - lo2[ax] <= v_min:
                            continue
                        c2 = cost(lo2, hi2)
                        if c2 < best:
                            lo, hi, best, moved = lo2, hi2, c2, True
        step /= 2
    return Prism(box.c + box.A @ ((lo + hi) / 2), hi - lo, box.A), best


def _box(P, models, h):
    pts = [np.asarray(P, float)]
    rng = np.random.default_rng(0)
    for m in models:
        pts.append(m.sample(max(h, math.sqrt(m.area() / 2000.0)), rng)[0])
    X = np.concatenate([p for p in pts if len(p)])
    lo, hi = X.min(0), X.max(0)
    pad = BOX_PAD * (hi - lo)
    return lo - pad, hi + pad


def propose(models, evidence, P, sigma, sigma_bar, R, L_out, h, scene=None):
    """Missing-volume proposals from views (see the module docstring)."""
    out = {"accepted": [], "refused": [], "outlines": 0}
    ev = [e for e in evidence if e.get("free") is not None]
    if not ev:
        return out
    cams = [e["cam"] for e in ev]
    if scene is None:
        scene = RD.render_scene(models, cams, sigma_bar) if models else {"views": [None] * len(ev)}
    labs = []
    for e, vw in zip(ev, scene["views"]):
        lab, n = outlines(e, vw)
        labs.append(lab)
        out["outlines"] += n
    if out["outlines"] == 0:
        return out
    lo, hi = _box(P, models, h)
    vox = max(h, float(np.prod(hi - lo) / GRID_BUDGET) ** (1.0 / 3.0))
    axes = [np.arange(a + vox / 2, b, vox) for a, b in zip(lo, hi)]
    shape = tuple(len(a) for a in axes)
    G = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    carved = np.zeros(len(G), bool)
    support = np.zeros((len(ev), len(G)), bool)
    for k, (e, lab) in enumerate(zip(ev, labs)):
        cam = e["cam"]
        u, v, z = VW.project(cam, G)
        ok, ui, vi = VW.pixels(cam, u, v, z)
        carved[ok] |= e["free"][vi[ok], ui[ok]]
        support[k, ok] = lab[vi[ok], ui[ok]] > 0
    keep = ~carved & (support.sum(0) >= MIN_VIEWS)
    if not keep.any():
        if support.any():
            out["refused"].append({"reason": f"no voxel is supported in >= {MIN_VIEWS} views and uncarved",
                                   "max_views": int(support.sum(0).max())})
        return out
    lab3, n3 = ndimage.label(keep.reshape(shape))
    flat = lab3.ravel()
    for comp in range(1, n3 + 1):
        idx = np.flatnonzero(flat == comp)
        X = G[idx]
        c = X.mean(0)
        share = support[:, idx].mean(1)
        vs = np.flatnonzero(share >= VIEW_SHARE)
        dirs = np.array([unit(cams[k]["C"] - c) for k in vs]) if len(vs) else np.zeros((0, 3))
        n_spread, widest = _spread(dirs)
        rec = {"views": int(len(vs)), "spread_views": int(n_spread), "widest_deg": round(widest, 1),
               "voxels": int(len(idx)), "voxel_m": vox, "centre": c.tolist()}
        if len(vs) < MIN_VIEWS:
            out["refused"].append(dict(rec, reason=f"seen in {len(vs)} views (< {MIN_VIEWS})"))
            continue
        if n_spread < MIN_VIEWS:
            out["refused"].append(dict(rec, reason=f"views less than {MIN_SPREAD_DEG:.0f} deg apart "
                                                    f"(only {n_spread} pairwise >= {MIN_SPREAD_DEG:.0f} deg)"))
            continue
        box = oriented_box(X, vox)
        targets, valids = [], []
        for k in vs:
            lab = labs[k]
            u, v, z = VW.project(cams[k], X)
            ok, ui, vi = VW.pixels(cams[k], u, v, z)
            ids = np.unique(lab[vi[ok], ui[ok]])
            targets.append(np.isin(lab, ids[ids > 0]))
            vd = ~ev[k]["hit"]
            if scene["views"][k] is not None:
                vd &= scene["views"][k]["id"] < 0
            valids.append(vd)
        z_med = float(np.median([np.linalg.norm(cams[k]["C"] - c) for k in vs]))
        px = z_med / max(cams[vs[0]]["f"], 1e-9)                   # one pixel at the volume's depth
        box, xor = refine_box(box, targets, valids, [cams[k] for k in vs], vox, max(px, sigma_bar))
        rec["outline_xor_px"] = int(xor)
        res = score_volume(box, [ev[k] for k in vs], [scene["views"][k] for k in vs], sigma_bar, R)
        rec.update(gain_bits=res["gain"], need_bits=res["need"], free_frac=res["free_frac"])
        if res["reject"]:
            out["refused"].append(dict(rec, reason="free-space backstop: the box lies in observed free space"))
        elif res["gain"] < res["need"]:
            out["refused"].append(dict(rec, reason="relative-gain stop (section 8 rule 3)"))
        else:
            out["accepted"].append(dict(rec, model=box, score=res["score"], spread_deg=widest))
    return out


def score_volume(model, evs, vws, sigma_bar, R):
    """Section 8 acceptance: the proposal against coding the unexplained outline samples near it raw.
    Unexplained samples: observed contour and edge samples farther than ATTR_H h from every rendered part."""
    pseudo, raw = [], 0.0
    h_r = RD.scene_spacing([model], [e["cam"] for e in evs])
    rng = np.random.default_rng(0)
    for e, vw in zip(evs, vws):
        cam = e["cam"]
        L2 = math.log2(cam["W"] * cam["H"])
        mask, _, _ = RD.part_layer(model, cam, h_r, rng, sigma_bar=sigma_bar)
        reach = ndimage.binary_dilation(mask, iterations=max(1, int(math.ceil(3 * VW.SIGMA_PX))) + 2)
        if vw is not None:
            reach &= vw["id"] < 0
        bv, bu = e["bnd_pix"]
        sel = reach[bv, bu]
        es = e["edge_sparse"]
        if len(es):
            iv = np.clip(np.floor(es[:, 1]).astype(int), 0, cam["H"] - 1)
            iu = np.clip(np.floor(es[:, 0]).astype(int), 0, cam["W"] - 1)
            se = reach[iv, iu]
        else:
            se = np.zeros(0, bool)
        f = dict(e)
        f["bnd_pix"] = (bv[sel], bu[sel])
        f["edge_sparse"] = es[se] if len(es) else es
        f["occ_depth"] = vw["depth"] if vw is not None else None
        pseudo.append(f)
        raw += (int(sel.sum()) + int(se.sum())) * L2
    X, _ = model.sample(2 * sigma_bar, rng)
    data = {"sigma_bar": sigma_bar, "points": X}
    vb = mdl.view_bits(model, data, pseudo, h_render=h_r)
    Lp, _ = mdl.param_bits(model, R, sigma_bar)
    total = mdl.L_FAMILY + Lp + vb["L_sil"] + vb["L_free"] + vb["L_crease"]
    need = max(30.0, 0.02 * raw)
    score = {"family": model.family, "model": model, "n_params": model.n_params(), "total": total,
             "L_family": mdl.L_FAMILY, "L_params": Lp, "L_sil": vb["L_sil"], "L_free": vb["L_free"],
             "L_crease": vb["L_crease"], "rms_over_sigma": None, "n_inliers": 0}
    return {"gain": raw - total, "need": need, "reject": vb["reject"], "free_frac": vb["free_frac"], "score": score}
