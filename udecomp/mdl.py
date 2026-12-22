"""Stage 5: description length of every family, the free-space backstop, and the selection rule (sections 6, 14).

    data = prepare(points, sigma)                      # Poisson-disk thinning at h >= 2 sigma_xy
    ev   = views.observe_model(...) or None            # multi-view evidence (optional)
    s    = score(model, data, ev)                      # bits per term, hard free-space reject
    pick = select([s, ...])                            # within 30 bits, the fewer parameters win

DL = L_family + L_params + L_3D + L_sil + L_free + L_crease. Changes against section 6, from the tests:

- an inlier also codes its position along the observed part of the surface, log2(area / sigma_bar^2), and
  every point pays one inlier/outlier flag (n H2(outlier fraction)); without both a box drawn through a noise
  cloud beats coding the cloud raw (B1). The observed area is the model area within 5 h of the data, counted
  on a fixed world lattice (cell c = 2.5 h, nodes within c / 2 of the surface, c^2 each), so the same surface
  gets the same area whichever family writes it. Over the whole model area, every unseen face would cost each
  point log2(A_model / A_seen) bits and a mesh of the seen part would beat any partly seen primitive (B2);
- outliers code inside the part's box at sigma_bar: L_out = sum log2(extent / sigma_bar), which is the
  3 log2(R / sigma_bar) of section 6 for a cube of side R;
- the silhouette term codes the observed contour (samples >= 2 sigma_xy apart) against the model's contour, so
  every candidate, "no part" included, codes the same samples; a model contour outside the object is already
  charged by L_free;
- the crease term is two-sided: observed edges the model does not explain cost L_out2D each, and model creases
  with no observed edge within 3 sigma_px cost L_out2D each. One-sided, a crease-free mesh always wins it.

numpy + scipy only.
"""
import math

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import noise
from . import views as VW
from .models import FAMILIES, Mesh

BITS_PER_VERTEX = 17.0            # section 6: 12-16 bits geometry + 2 bits connectivity, rounded
TIE_BITS = 30.0                   # section 6: within 30 bits, the candidate with fewer parameters wins
INLIER_K = 3.0                    # inliers: |d| <= 3 sigma_i
FREE_K = 3.0                      # free-space violation: > 3 sigma_px inside free space
RENDER_BUDGET = 5_000_000         # surface samples per splat (memory): a fit far larger than the scene (a revolve
                                  # of 100 m radius from a small face) is sampled coarser, never by billions
REJECT_FRAC = 0.05                # hard reject: > 5 % of the surface samples ...
REJECT_VIEWS = 3                  # ... in >= 3 views
CREASE_ALPHA = 1.0
COVER_RADIUS = 5.0                # observed area: model surface within 5 h of the data ...
COVER_CELL = 2.5                  # ... counted on a fixed world lattice of 2.5 h
LAMBDA_GRID = tuple(float(x) for x in 2.0 ** np.linspace(-2, 2, 9))      # 0.25 ... 4
L_FAMILY = math.log2(len(FAMILIES))
HALF_LOG2_2PI = 0.5 * math.log2(2 * math.pi)
LN2 = math.log(2)


def _h2(p):
    return 0.0 if p <= 0 or p >= 1 else -(p * math.log2(p) + (1 - p) * math.log2(1 - p))


def prepare(P, sigma, rng=None, h=None, sigma_xy=None, R=None, L_out=None, sigma_bar=None):
    """Thinned points and the scales every term shares. R, L_out and sigma_bar may be forced (all parts of one
    scene are priced in the scene's units)."""
    P = np.asarray(P, float)
    sig = np.broadcast_to(np.asarray(sigma, float), (len(P),)).astype(float)
    sb = float(np.median(sig)) if sigma_bar is None else float(sigma_bar)
    hh = noise.thinning_spacing(sb if sigma_xy is None else sigma_xy, h)
    keep = noise.poisson_thin(P, hh, np.random.default_rng(0) if rng is None else rng)
    X, s = P[keep], sig[keep]
    ext = np.maximum(np.ptp(X, axis=0), 2 * sb)
    tree = cKDTree(X)
    c, r = COVER_CELL * hh, COVER_RADIUS * hh
    lo, hi = X.min(0) - r, X.max(0) + r
    axes = [np.arange(np.floor(a / c), np.ceil(b / c) + 1) * c for a, b in zip(lo, hi)]
    G = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    near = np.isfinite(tree.query(G, distance_upper_bound=r)[0])
    return {"points": X, "sigma": s, "sigma_bar": sb, "h": hh, "index": keep, "n": len(X), "tree": tree,
            "cover_nodes": G[near], "cover_cell": c,
            "R": float(np.linalg.norm(ext)) if R is None else float(R),
            "L_out": float(np.sum(np.log2(ext / sb))) if L_out is None else float(L_out)}


def param_bits(model, R, sigma_bar, lam=1.0):
    """L_params of section 6. Returns (bits at lam, raw mesh bits before lam)."""
    c = model.cost()
    lr = math.log2(max(R / sigma_bar, 2.0))
    la = math.log2(max(2 * math.pi * R / sigma_bar, 2.0))
    bits = c.get("lengths", 0) * lr + c.get("angles", 0) * la + sum(math.log2(n) for n in c.get("ints", []))
    bits += c.get("bits", 0.0)
    mesh = c.get("vertices", 0) * BITS_PER_VERTEX
    return bits + lam * mesh, mesh


def observed_area(model, data):
    """Model area within COVER_RADIUS h of the data: lattice nodes near the data that lie within half a cell of
    the model surface, c^2 each (a shell of thickness c holds A / c^2 nodes of a lattice of spacing c)."""
    G, c = data["cover_nodes"], data["cover_cell"]
    if len(G) == 0:
        return 0.0
    return min(model.area(), float((model.residual(G) <= 0.5 * c).sum()) * c * c)


def data_bits(model, data):
    """L_3D with per-point sigma_i on the thinned points."""
    X, s, sb = data["points"], data["sigma"], data["sigma_bar"]
    n = len(X)
    d = model.residual(X)
    inl = np.isfinite(d) & (d <= INLIER_K * s)
    k = int(inl.sum())
    a_obs = observed_area(model, data)
    tang = math.log2(max(a_obs, sb * sb) / (sb * sb))
    di, si = d[inl], s[inl]
    L_in = float(np.sum(di ** 2 / (2 * si ** 2 * LN2) + HALF_LOG2_2PI + np.log2(si / sb))) + k * tang
    L = n * _h2((n - k) / n) + L_in + (n - k) * data["L_out"]
    rms = float(np.sqrt(np.mean((di / si) ** 2))) if k else math.inf
    return {"L_3D": L, "n_inliers": k, "outlier_frac": (n - k) / n, "rms_over_sigma": rms, "observed_area": a_obs}


def _pixel_bits(e, sigma_px, L2):
    return np.minimum(e ** 2 / (2 * sigma_px ** 2 * LN2) + HALF_LOG2_2PI, L2)


def free_space_only(evidence):
    """Evidence reduced to the free-space test and the crease check: no silhouette or edge samples to attribute."""
    if not evidence:
        return None
    out = []
    for e in evidence:
        f = dict(e)
        f["bnd_pix"] = (np.zeros(0, int), np.zeros(0, int))
        f["edge_sparse"] = np.zeros((0, 2))
        out.append(f)
    return out


def view_bits(model, data, evidence, sigma_px=VW.SIGMA_PX, alpha=CREASE_ALPHA, seed=0, h_render=None):
    """L_sil, L_free and L_crease over the views, and the hard free-space reject."""
    sb = data["sigma_bar"]
    rng = np.random.default_rng(seed)
    cams = [e["cam"] for e in evidence]
    if h_render is None:
        c, r = VW.scene_sphere(data["points"])
        h_render = VW.render_spacing(cams, c, r)
    h_min = math.sqrt(max(float(model.area()), 0.0) / RENDER_BUDGET)
    Xs, _ = model.sample(max(h_render, h_min), rng)
    Xf, _ = model.sample(max(2 * sb, h_min), rng)
    cd = model.creases(h_render)
    cs = model.creases(2 * sb)
    out = {"L_sil": 0.0, "L_free": 0.0, "L_crease": 0.0, "free_frac": [], "bad_views": 0,
           "unseen_creases": 0, "unexplained_edges": 0}
    for e in evidence:
        cam = e["cam"]
        L2 = math.log2(cam["W"] * cam["H"])
        mask, zb = VW.splat(cam, Xs)
        mb = VW.boundary(mask)
        occ = e.get("occ_depth")
        if occ is not None:
            # section 17.3: contour and crease pixels behind another part are hidden, neither charged nor used
            zfill = np.where(np.isfinite(zb), zb, np.inf)
            if mb.any():
                zz = ndimage.grey_erosion(np.where(np.isfinite(zfill), zfill, 1e30), size=3)
                mb &= ~(zz > occ + 3 * sb + 3.0 * np.where(np.isfinite(occ), occ, 0.0) / cam["f"])
            zb = np.minimum(zb, occ)
        bv, bu = e["bnd_pix"]
        if len(bv):
            if mb.any():
                dist = ndimage.distance_transform_edt(~mb)[bv, bu]
                out["L_sil"] += float(_pixel_bits(dist, sigma_px, L2).sum())
            else:
                out["L_sil"] += len(bv) * L2
        u, v, z = VW.project(cam, Xf)
        ok, uu, vv = VW.pixels(cam, u, v, z)
        viol = e["free_dist"][vv[ok], uu[ok]] > FREE_K * sigma_px
        nv = int(viol.sum())
        out["L_free"] += nv * L2
        frac = nv / max(int(ok.sum()), 1)
        out["free_frac"].append(frac)
        out["bad_views"] += int(frac > REJECT_FRAC)
        tol = 3 * sb
        vis_s, us, vs = VW.visible_creases(cam, *cs, zb, tol)
        if vis_s.any():
            if e["edge_tree"] is not None:
                dd, _ = e["edge_tree"].query(np.column_stack([us[vis_s], vs[vis_s]]))
            else:
                dd = np.full(int(vis_s.sum()), np.inf)
            unseen = int((dd > FREE_K * sigma_px).sum())
            out["unseen_creases"] += unseen
            out["L_crease"] += alpha * unseen * L2
        obs = e["edge_sparse"]
        if len(obs):
            vis_d, ud, vd = VW.visible_creases(cam, *cd, zb, tol, VW.LENIENT_DEPTH)
            expl = np.column_stack([ud[vis_d], vd[vis_d]])
            if e.get("edges_from_contours") and mb.any():
                # in a photograph every visible model contour is also an image edge (section 17.3)
                cv, cu = np.nonzero(mb)
                expl = np.concatenate([expl, np.column_stack([cu + 0.5, cv + 0.5])])
            if len(expl):
                dd, _ = cKDTree(expl).query(obs)
                out["L_crease"] += alpha * float(_pixel_bits(dd, sigma_px, L2).sum())
                out["unexplained_edges"] += int((dd > FREE_K * sigma_px).sum())
            else:
                out["L_crease"] += alpha * len(obs) * L2
                out["unexplained_edges"] += len(obs)
    out["reject"] = out["bad_views"] >= REJECT_VIEWS
    return out


def score(model, data, evidence=None, lam=1.0, alpha=CREASE_ALPHA, seed=0):
    """Description length of one candidate, term by term (bits)."""
    Lp, mesh_raw = param_bits(model, data["R"], data["sigma_bar"], lam)
    d3 = data_bits(model, data)
    vb = view_bits(model, data, evidence, alpha=alpha, seed=seed) if evidence else \
        {"L_sil": 0.0, "L_free": 0.0, "L_crease": 0.0, "free_frac": [], "bad_views": 0, "reject": False,
         "unseen_creases": 0, "unexplained_edges": 0}
    Lf = getattr(model, "n_parts", 1) * L_FAMILY
    total = Lf + Lp + d3["L_3D"] + vb["L_sil"] + vb["L_free"] + vb["L_crease"]
    return {"family": model.family, "model": model, "n_params": model.n_params(), "L_family": Lf,
            "L_params": Lp, "L_mesh_raw": mesh_raw, "lam": lam, **d3,
            **{k: vb[k] for k in ("L_sil", "L_free", "L_crease", "free_frac", "bad_views", "reject",
                                  "unseen_creases", "unexplained_edges")},
            "total": total}


def score_none(data, evidence=None):
    """No part: every thinned point coded raw, and every observed contour and edge sample unexplained
    (B1 must end here or at a low-confidence mesh)."""
    n = data["n"]
    L_sil = L_cr = 0.0
    n_edges = 0
    for e in evidence or []:
        L2 = math.log2(e["cam"]["W"] * e["cam"]["H"])
        L_sil += len(e["bnd_pix"][0]) * L2
        L_cr += len(e["edge_sparse"]) * L2
        n_edges += len(e["edge_sparse"])
    return {"family": "none", "model": None, "n_params": 0, "L_family": 0.0, "L_params": 0.0, "L_mesh_raw": 0.0,
            "lam": 1.0, "L_3D": n * data["L_out"], "n_inliers": 0, "outlier_frac": 1.0, "rms_over_sigma": math.inf,
            "observed_area": 0.0, "L_sil": L_sil, "L_free": 0.0, "L_crease": L_cr, "free_frac": [], "bad_views": 0,
            "reject": False, "unseen_creases": 0, "unexplained_edges": n_edges,
            "total": n * data["L_out"] + L_sil + L_cr}


def with_lambda(s, lam):
    t = dict(s)
    delta = (lam - s["lam"]) * s["L_mesh_raw"]
    t.update(lam=lam, L_params=s["L_params"] + delta, total=s["total"] + delta)
    return t


def select(scores, tie_bits=TIE_BITS):
    """Hard-rejected candidates drop out; then, within tie_bits of the lowest DL, the fewest parameters win
    (lower DL breaks a tie in parameter count)."""
    ok = [s for s in scores if not s["reject"]]
    if not ok:
        return {"best": None, "min": None, "tie_applied": False, "near": [], "ranked": [],
                "rejected": list(scores)}
    ranked = sorted(ok, key=lambda s: s["total"])
    lo = ranked[0]
    near = [s for s in ranked if s["total"] <= lo["total"] + tie_bits]
    win = min(near, key=lambda s: (s["n_params"], s["total"]))
    return {"best": win, "min": lo, "tie_applied": win is not lo, "near": near, "ranked": ranked,
            "rejected": [s for s in scores if s["reject"]]}


def label_of(family):
    if family in ("mesh", "superquadric"):
        return "organic"
    return "none" if family in (None, "none") else "primitive"


def calibrate_lambda(items, grid=LAMBDA_GRID):
    """Section 6: lambda maximising agreement between the selector and hand labels ('primitive' / 'organic')
    over the grid 0.25 ... 4; ties go to the lambda closest to 1 (in log scale). items: [(scores, label)]
    with the scores computed at any lambda."""
    table = []
    for lam in grid:
        agree = 0
        for scores, label in items:
            b = select([with_lambda(s, lam) for s in scores])["best"]
            agree += int(b is not None and label_of(b["family"]) == label)
        table.append((lam, agree))
    best = max(table, key=lambda t: (t[1], -abs(math.log2(t[0]))))
    return {"lambda": best[0], "agreement": best[1] / max(len(items), 1), "table": table}


def candidate_scores(models, data, evidence=None, lam=1.0, mesh=True, none=True):
    """Score fitted models plus the mesh proxy of the thinned points and the no-part option."""
    out = [score(m, data, evidence, lam) for m in models]
    if mesh:
        proxy = Mesh.proxy(data["points"], data["sigma_bar"], data["h"])
        if proxy.V > 0:
            out.append(score(proxy, data, evidence, lam))
    if none:
        out.append(score_none(data, evidence))
    return out
