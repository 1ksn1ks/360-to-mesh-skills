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
from .models import Extrusion, Prism, Revolve, unit

MIN_VIEWS = 3              # section 8: outlines in >= 3 views ...
MIN_SPREAD_DEG = 30.0      # ... at least about 30 deg apart
GRID_BUDGET = 2_000_000    # voxels
BOX_PAD = 0.5              # scene box enlarged by half its size on every side
VIEW_SHARE = 0.5           # a view supports a component when it supports half of its voxels
VERTICAL_DEG = 15.0        # a box stays upright when its main axis is within 15 deg of Z
MIN_SIZE_H = RD.ATTR_H     # section 18.3: the two largest extents >= 10 h, the smallest structure repair adds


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


def explained_reach(vw, cam, h):
    """Pixels within ATTR_H h (back-projected at the card's median depth in this view) of the rendered card: by the
    section 17.3 attribution they belong to the card's misfit, so they never support a new volume (section 18.3)."""
    if vw is None:
        return None
    card = vw["id"] >= 0
    if not card.any():
        return None
    z = float(np.median(vw["depth"][card]))
    reach = RD.ATTR_H * h * cam["f"] / max(z, 1e-9)
    return ndimage.distance_transform_edt(~card) <= reach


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


RIM = 64                   # rim points per circle of a cylinder silhouette: hull error r (1 - cos(pi/64)) < 0.0013 r


def _vertices(model):
    """Points whose convex hull is the solid: 8 box corners, 2 x RIM cylinder rim points, 10 gable-prism corners.
    Every volume family here is convex, so its silhouette is the hull of these points projected."""
    if isinstance(model, Prism):
        s = np.array([[i, j, k] for i in (-0.5, 0.5) for j in (-0.5, 0.5) for k in (-0.5, 0.5)])
        return model.c + (s * model.size) @ model.A.T
    if isinstance(model, Revolve):
        th = np.linspace(0, 2 * math.pi, RIM, endpoint=False)
        ring = np.outer(np.cos(th), model.e1) + np.outer(np.sin(th), model.e2)
        return np.concatenate([model.a + z * model.d + r * ring for z, r in ((model.z[0], model.R[0]),
                                                                             (model.z[-1], model.R[-1]))])
    V = model.outline
    base = model.o + V[:, :1] * model.u + V[:, 1:] * model.v
    return np.concatenate([base, base + model.L * model.t])


def _hull_mask(model, cam):
    """Silhouette of a convex volume: the convex hull of its projected vertices (all in front), as a pixel mask."""
    u, v, z = VW.project(cam, _vertices(model))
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


def refine(build, p, steps, targets, valids, cams, v_min):
    """Coordinate descent on the outline XOR (over observed pixels): each parameter moves by +-step while the XOR
    drops; steps halve from the voxel size to v_min. build(p) returns the model, or None when p is invalid.
    The visual hull contains the object with wedges at the corners, so its fit is only the start."""
    def cost(q):
        m = build(q)
        if m is None:
            return math.inf
        tot = 0
        for tg, vd, cam in zip(targets, valids, cams):
            mk = _hull_mask(m, cam)
            if mk is not None:
                tot += int(((mk ^ tg) & vd).sum())
        return tot

    p = np.asarray(p, float).copy()
    best, k = cost(p), 1.0
    while k * min(steps) >= v_min:
        moved = True
        while moved:
            moved = False
            for i in range(len(p)):
                for sgn in (-1.0, 1.0):
                    q = p.copy()
                    q[i] += sgn * k * steps[i]
                    c2 = cost(q)
                    if c2 < best:
                        p, best, moved = q, c2, True
        k /= 2
    return build(p), p, best


def _box_builder(box, v_min):
    def build(q):
        lo, hi = q[:3], q[3:]
        if (hi - lo <= v_min).any():
            return None
        return Prism(box.c + box.A @ ((lo + hi) / 2), hi - lo, box.A)
    return build


def refine_box(box, targets, valids, cams, v_start, v_min):
    """The oriented box refined face by face on the outline XOR (Spec 015)."""
    p0 = np.concatenate([-box.size / 2, box.size / 2])
    m, _, best = refine(_box_builder(box, v_min), p0, [v_start] * 6, targets, valids, cams, v_min)
    return m, best


def _upright(box):
    return abs(box.A[2, 2]) > 1 - 1e-9


def cylinder_start(X, v):
    """Upright cylinder from voxel centres X (spacing v): centre and radius from the area of the voxel footprint
    (its distinct (x, y) columns), z range from the voxels (section 18.3 item 5)."""
    cols = np.unique(np.floor(X[:, :2] / v).astype(np.int64), axis=0)
    xy = (cols + 0.5) * v
    r = math.sqrt(len(cols) * v * v / math.pi)
    return np.array([xy[:, 0].mean(), xy[:, 1].mean(), r, X[:, 2].min() - v / 2, X[:, 2].max() + v / 2])


def _cylinder_builder(v_min):
    def build(q):
        cx, cy, r, z0, z1 = q
        if r <= v_min or z1 - z0 <= v_min:
            return None
        return Revolve([cx, cy, 0.0], [0, 0, 1.0], [z0, z1], [r, r], N=0)
    return build


def gable_start(box, X, v, ridge_axis):
    """Gable prism inside the refined upright box, ridge along box axis ridge_axis (0 or 1): eave and ridge heights
    by least squares on a tent through the voxel top heights across the width. Parameters: the box's lo (3),
    hi (3) and the eave height above lo_z."""
    L = (X - box.c) @ box.A
    k = 1 - ridge_axis
    lo, hi = -box.size / 2, box.size / 2
    half = box.size[k] / 2
    bins = np.floor((L[:, k] - lo[k]) / v).astype(int)
    s, top = [], []
    for b in np.unique(bins):
        sel = bins == b
        s.append(abs(lo[k] + (b + 0.5) * v) / max(half, 1e-9))
        top.append(L[sel, 2].max() + v / 2)
    s, top = np.clip(np.array(s), 0, 1), np.array(top)
    M = np.column_stack([1 - s, s])                       # top = ridge (1 - s) + eave s
    (ridge, eave), *_ = np.linalg.lstsq(M, top, rcond=None)
    eave = float(np.clip(eave - lo[2], v, box.size[2] - v))
    return np.concatenate([lo, hi, [eave]])


def _gable_builder(box, ridge_axis, v_min):
    k = 1 - ridge_axis
    t = box.A[:, ridge_axis]
    u = np.cross([0, 0, 1.0], t)                          # (t, u, v = t x u = +Z); the pentagon is symmetric in u

    def build(q):
        lo, hi, e = q[:3], q[3:6], q[6]
        size = hi - lo
        if (size <= v_min).any() or e <= v_min or e >= size[2] - v_min:
            return None
        c = box.c + box.A @ ((lo + hi) / 2)
        w = size[k] / 2
        o = c - (size[ridge_axis] / 2) * t - (size[2] / 2) * np.array([0, 0, 1.0])
        poly = [(-w, 0.0), (w, 0.0), (w, e), (0.0, size[2]), (-w, e)]
        return Extrusion(o, t, u, size[ridge_axis], "polygon", poly)
    return build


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
    labs, near = [], []
    for e, vw in zip(ev, scene["views"]):
        lab, n = outlines(e, vw)
        labs.append(lab)
        near.append(explained_reach(vw, e["cam"], h))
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
        sup = lab > 0
        if near[k] is not None:
            sup = sup & ~near[k]
        support[k, ok] = sup[vi[ok], ui[ok]]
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
        v_min = max(px, sigma_bar)
        vcams = [cams[k] for k in vs]
        box, xor = refine_box(box, targets, valids, vcams, vox, v_min)
        rec["outline_xor_px"] = int(xor)
        ext = np.sort(box.size)
        if ext[1] < MIN_SIZE_H * h:
            out["refused"].append(dict(rec, reason=f"smaller than {MIN_SIZE_H:.0f} h ({MIN_SIZE_H * h:.3f} m) in its two "
                                                    f"largest extents: {ext[2]:.3f} x {ext[1]:.3f} m"))
            continue
        cands = [box]
        if _upright(box):                                  # section 18.3 item 5: the other convex part families
            m, _, _ = refine(_cylinder_builder(v_min), cylinder_start(X, vox), [vox] * 5, targets, valids, vcams,
                             v_min)
            if m is not None:
                cands.append(m)
            for ax in (0, 1):
                m, _, _ = refine(_gable_builder(box, ax, v_min), gable_start(box, X, vox, ax), [vox] * 7, targets,
                                 valids, vcams, v_min)
                if m is not None:
                    cands.append(m)
        # MDL on the section 6 subsample of the supporting views (<= 24, pairwise >= 15 deg): neighbouring views are
        # not independent evidence (section 18.1 item 8)
        vsel = VW.select_views(vcams, c, 24, 15.0)
        ids = {id(cm) for cm in vsel}
        vm = [k for k in vs if id(cams[k]) in ids]
        rec["mdl_views"] = int(len(vm))
        evm, vwm = [ev[k] for k in vm], [scene["views"][k] for k in vm]
        res_all = [score_volume(m, evm, vwm, sigma_bar, R, reach_models=cands) for m in cands]
        rec["families"] = [{"family": _family(r["score"]["model"]), "total_bits": round(r["score"]["total"], 1),
                            "reject": bool(r["reject"])} for r in res_all]
        sel = mdl.select([dict(r["score"], reject=r["reject"]) for r in res_all])
        if sel["best"] is None:
            res = res_all[0]
            rec.update(gain_bits=res["gain"], need_bits=res["need"], free_frac=res["free_frac"])
            out["refused"].append(dict(rec, reason="free-space backstop: the volume lies in observed free space"))
            continue
        res = next(r for r in res_all if r["score"]["model"] is sel["best"]["model"])
        rec.update(gain_bits=res["gain"], need_bits=res["need"], free_frac=res["free_frac"],
                   family=_family(res["score"]["model"]))
        if res["gain"] < res["need"]:
            out["refused"].append(dict(rec, reason="relative-gain stop (section 8 rule 3)"))
        else:
            out["accepted"].append(dict(rec, model=res["score"]["model"], score=res["score"], spread_deg=widest))
    return out


def _family(model):
    if isinstance(model, Prism):
        return "box"
    return "cylinder" if isinstance(model, Revolve) else "gable"


def score_volume(model, evs, vws, sigma_bar, R, reach_models=None):
    """Section 8 acceptance: the proposal against coding the unexplained outline samples near it raw.
    Unexplained samples: observed contour and edge samples near the proposal (within 3 sigma_px + 2 px of its
    silhouette) and not on a rendered part. reach_models (default [model]): the candidates compared, whose
    silhouettes together set the samples, so that every candidate codes the same data and their totals compare."""
    pseudo, raw = [], 0.0
    reach_models = [model] if reach_models is None else reach_models
    h_r = RD.scene_spacing([model], [e["cam"] for e in evs])
    for e, vw in zip(evs, vws):
        cam = e["cam"]
        L2 = math.log2(cam["W"] * cam["H"])
        mask = np.zeros((cam["H"], cam["W"]), bool)
        for m in reach_models:
            mk = RD.part_layer(m, cam, h_r, np.random.default_rng(0), sigma_bar=sigma_bar)[0]
            mask |= mk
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
    X, _ = model.sample(2 * sigma_bar, np.random.default_rng(0))
    data = {"sigma_bar": sigma_bar, "points": X}
    vb = mdl.view_bits(model, data, pseudo, h_render=h_r)
    Lp, _ = mdl.param_bits(model, R, sigma_bar)
    total = mdl.L_FAMILY + Lp + vb["L_sil"] + vb["L_free"] + vb["L_crease"]
    need = max(30.0, 0.02 * raw)
    score = {"family": model.family, "model": model, "n_params": model.n_params(), "total": total,
             "L_family": mdl.L_FAMILY, "L_params": Lp, "L_sil": vb["L_sil"], "L_free": vb["L_free"],
             "L_crease": vb["L_crease"], "rms_over_sigma": None, "n_inliers": 0}
    return {"gain": raw - total, "need": need, "reject": vb["reject"], "free_frac": vb["free_frac"], "score": score}
