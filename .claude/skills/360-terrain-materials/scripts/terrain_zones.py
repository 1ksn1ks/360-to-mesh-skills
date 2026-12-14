#!/usr/bin/env python3
"""terrain_zones.py - ground zones from the photo evidence grid: classes, filled gaps, clean borders.

    terrain_zones.py --obs obs.npz --sun sun.npz --dem terrain/dem.npz [--rules rules.json]
                     [--kmin 2] [--kmax 8] [--merge-de 6] [--beta 1.0] [--sigma-de 10] [--iters 12]
                     [--min-area 4] [--max-fill 10] [--holdout 0.1] [--seed 0]
                     --out zones.npz [--preview zones_preview.png] [--inspect]

One rule set for every scene; no per-area parameter exists.
1. Lighting: shadowed cells (sun.npz) x the scene's per-channel lit/shadow ratio, then every cell x the
   gray-edge white balance (sun.npz `wb`).
2. Features per observed cell: CIE L*a*b* of the corrected colour and log texture (luminance spread over mean
   inside the cell's footprint: lighting-free), lightly median-filtered (3x3 cells).
3. Clusters: diagonal Gaussian mixture (EM, k-means++ start, seeded) for k = --kmin..--kmax, k by BIC;
   clusters closer than --merge-de (CIE76) with similar texture merge, so lighting cannot split a material.
4. Naming: rules on the cluster centres (owner decision: rules by default; the judge is optional and never
   required). A cluster no rule names stays "unclassified" (needs-review), it is never guessed.
5. Fill: class probabilities of the observed cells are interpolated into every unobserved mesh cell by
   push-pull (pyramid normalized averaging): smooth, no Voronoi shards. Cells farther than --max-fill from any
   observation get the scene's main non-path class and are marked inferred_far.
6. Regularise: contrast-aware Potts mean-field (--iters): neighbour agreement weighted by
   exp(-dE^2 / 2 --sigma-de^2) where both cells are observed, so borders follow visible edges; unobserved
   cells take half-weight evidence. Then components under --min-area m^2 join the majority of their ring.
Checks (zones.json): observed / inferred / inferred_far shares, components per class, islands under the
minimum (must be 0), border jaggedness (component perimeter / perimeter after a 5x5 open-close, area
weighted; shards score high), spatial holdout (hide --holdout of the observed cells in 4 m blocks, run 5-6
again, accuracy against their own evidence label; the nearest-neighbour fill's accuracy is reported next to
it), seed stability is the self-test's job.
Out: zones.npz {x0, y0, G, labels (int16, -1 = outside the mesh), observed, inferred_far, prob_max, classes}
+ zones.json. numpy + scipy.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import terrain_materials_classify as tmc  # noqa: E402  (srgb_to_lab, exg, C_rgb)

DEFAULT_RULES = {
    # Lab of the shade-corrected colour, texture = log(luminance spread / mean) inside the cell footprint
    "grass": {"a_max": -4.0, "exg_min": 0.03},
    "asphalt": {"l_max": 45.0, "chroma_max": 12.0, "tex_max": -1.6},
    "soil": {"b_min": 14.0, "tex_min": -2.3},
    "paving": {"b_min": 10.0},
    "concrete": {"l_min": 60.0, "chroma_max": 12.0},
    "gravel": {"chroma_max": 14.0, "tex_min": -1.6},
}
PATH_CLASSES = ("asphalt", "gravel", "paving", "concrete")


# ------------------------------------------------------------------ colour
def lin_to_srgb8(lin):
    lin = np.clip(lin, 0.0, 1.0)
    s = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return s * 255.0


# ------------------------------------------------------------------ GMM (diagonal, numpy)
def gmm_fit(X, k, seed, iters=60):
    rng = np.random.default_rng(seed)
    n, d = X.shape
    C = [X[rng.integers(n)]]
    for _ in range(k - 1):
        dd = np.min(np.stack([((X - c) ** 2).sum(1) for c in C]), 0)
        C.append(X[rng.choice(n, p=dd / max(dd.sum(), 1e-12))])
    mu = np.array(C)
    var = np.tile(X.var(0) + 1e-6, (k, 1))
    pi = np.full(k, 1.0 / k)
    ll_old = -np.inf
    for _ in range(iters):
        logp = log_gauss(X, mu, var) + np.log(pi)[None, :]
        m = logp.max(1, keepdims=True)
        ll = float((m[:, 0] + np.log(np.exp(logp - m).sum(1))).sum())
        R = np.exp(logp - m)
        R /= R.sum(1, keepdims=True)
        nk = R.sum(0) + 1e-9
        mu = (R.T @ X) / nk[:, None]
        var = (R.T @ (X ** 2)) / nk[:, None] - mu ** 2 + 1e-4
        pi = nk / n
        if abs(ll - ll_old) < 1e-4 * abs(ll):
            break
        ll_old = ll
    bic = -2 * ll + (k * (2 * d) + k - 1) * np.log(n)
    return mu, var, pi, bic


def log_gauss(X, mu, var):
    return -0.5 * (((X[:, None, :] - mu[None]) ** 2 / var[None]).sum(-1) + np.log(2 * np.pi * var).sum(-1)[None])


def gmm_resp(X, mu, var, pi, chunk=400000):
    out = np.empty((len(X), len(pi)), np.float32)
    for a in range(0, len(X), chunk):
        lp = log_gauss(X[a:a + chunk], mu, var) + np.log(pi)[None]
        lp -= lp.max(1, keepdims=True)
        p = np.exp(lp)
        out[a:a + chunk] = p / p.sum(1, keepdims=True)
    return out


# ------------------------------------------------------------------ naming
def name_centre(L, a, b, tex, rules):
    chroma = float(np.hypot(a, b))
    r = rules
    if a <= r["grass"]["a_max"] and tmc.exg(tmc.C_rgb((L, a, b))) >= r["grass"]["exg_min"]:
        return "grass"
    if b >= r["soil"]["b_min"] and tex >= r["soil"]["tex_min"]:
        return "soil"
    if b >= r["paving"]["b_min"]:
        return "paving"
    if L <= r["asphalt"]["l_max"] and chroma <= r["asphalt"]["chroma_max"] and tex <= r["asphalt"]["tex_max"]:
        return "asphalt"
    if L >= r["concrete"]["l_min"] and chroma <= r["concrete"]["chroma_max"]:
        return "concrete"
    if chroma <= r["gravel"]["chroma_max"] and tex >= r["gravel"]["tex_min"]:
        return "gravel"
    if L <= r["asphalt"]["l_max"] and chroma <= r["asphalt"]["chroma_max"]:
        return "asphalt"
    return "unclassified"


# ------------------------------------------------------------------ fill + regularise
def push_pull(P, w):
    """normalized-averaging pyramid fill: P (H,W,K) known where w > 0 -> P everywhere."""
    levels = [(P * w[..., None], w.astype(np.float64))]
    while min(levels[-1][1].shape) > 2:
        Pw, ww = levels[-1]
        H, W = ww.shape
        H2, W2 = (H + 1) // 2, (W + 1) // 2
        pad = lambda g: np.pad(g, [(0, H2 * 2 - H), (0, W2 * 2 - W)] + [(0, 0)] * (g.ndim - 2))
        Pw2 = pad(Pw).reshape(H2, 2, W2, 2, -1).sum((1, 3))
        ww2 = pad(ww).reshape(H2, 2, W2, 2).sum((1, 3))
        levels.append((Pw2, ww2))
    Pw, ww = levels[-1]
    est = Pw / np.maximum(ww[..., None], 1e-12)
    for Pw, ww in reversed(levels[:-1]):
        H, W = ww.shape
        up = np.repeat(np.repeat(est, 2, 0), 2, 1)[:H, :W]
        own = Pw / np.maximum(ww[..., None], 1e-12)
        a = np.clip(ww, 0, 1)[..., None]
        est = a * own + (1 - a) * up
    return est


def mean_field(U, lab, observed, beta, sigma, iters, mesh):
    """Q (H,W,K) from unaries U with a contrast-aware 4-neighbour Potts prior."""
    H, W, K = U.shape
    wts = []
    for dy, dx in ((0, 1), (1, 0)):
        dl = np.zeros((H, W))
        both = np.zeros((H, W), bool)
        sl_a = (slice(0, H - dy), slice(0, W - dx))
        sl_b = (slice(dy, H), slice(dx, W))
        dl[sl_a] = ((lab[sl_a] - lab[sl_b]) ** 2).sum(-1)
        both[sl_a] = observed[sl_a] & observed[sl_b]
        w = np.where(both, np.exp(-dl / (2 * sigma ** 2)), 1.0)
        ok = np.zeros((H, W), bool)
        ok[sl_a] = mesh[sl_a] & mesh[sl_b]
        wts.append((dy, dx, np.where(ok, w, 0.0).astype(np.float32)))
    Q = np.exp(-(U - U.min(-1, keepdims=True)))
    Q /= Q.sum(-1, keepdims=True)
    for _ in range(iters):
        msg = np.zeros_like(Q)
        for dy, dx, w in wts:
            sl_a = (slice(0, H - dy), slice(0, W - dx))
            sl_b = (slice(dy, H), slice(dx, W))
            msg[sl_a] += w[sl_a][..., None] * Q[sl_b]
            msg[sl_b] += w[sl_a][..., None] * Q[sl_a]
        E = -U + beta * msg
        E -= E.max(-1, keepdims=True)
        Q = np.exp(E)
        Q /= Q.sum(-1, keepdims=True)
    return Q


def min_area(labels, mesh, n_min, rounds=3):
    """components under n_min cells take the majority label of the ring around them."""
    lab = labels.copy()
    for _ in range(rounds):
        changed = 0
        for c in np.unique(lab[mesh]):
            comp, n = ndimage.label(lab == c)
            if n == 0:
                continue
            sizes = np.bincount(comp.ravel())
            small = np.flatnonzero(sizes < n_min)
            small = small[small > 0]
            if not len(small):
                continue
            sm = np.isin(comp, small)
            cid = ndimage.grey_dilation(np.where(sm, comp, 0), size=3)
            ring = (cid > 0) & ~sm & mesh & (lab >= 0)
            if not ring.any():
                continue
            K = int(lab.max()) + 1
            key = cid[ring].astype(np.int64) * K + lab[ring]
            cnt = np.bincount(key, minlength=(int(comp.max()) + 1) * K).reshape(-1, K)
            best = cnt.argmax(1)
            has = cnt.sum(1) > 0
            repl = sm & has[comp]
            lab[repl] = best[comp[repl]]
            changed += int(repl.sum())
        if not changed:
            break
    return lab


def jaggedness(labels, mesh):
    """area-weighted median of perimeter / perimeter after a 5x5 open-close, over components >= 16 cells."""
    vals, wts = [], []
    for c in np.unique(labels[mesh]):
        comp, n = ndimage.label(labels == c)
        if n == 0:
            continue
        sizes = np.bincount(comp.ravel())
        objs = ndimage.find_objects(comp)
        for i, sl in enumerate(objs, 1):
            if sizes[i] < 16 or sl is None:
                continue
            sl = tuple(slice(max(0, s.start - 3), s.stop + 3) for s in sl)
            m = comp[sl] == i
            p = perimeter(m)
            ms = ndimage.binary_closing(ndimage.binary_opening(m, np.ones((5, 5))), np.ones((5, 5)))
            ps = perimeter(ms) if ms.any() else p
            vals.append(p / max(ps, 1))
            wts.append(sizes[i])
    if not vals:
        return None
    o = np.argsort(vals)
    cw = np.cumsum(np.array(wts)[o])
    return float(np.array(vals)[o][np.searchsorted(cw, cw[-1] / 2)])


def perimeter(m):
    m = np.pad(m, 1)
    return int((m[1:, :] != m[:-1, :]).sum() + (m[:, 1:] != m[:, :-1]).sum())


# ------------------------------------------------------------------ pipeline
def run_fill(P_obs, observed, mesh, lab, a, Gz):
    """push-pull + mean-field + min-area -> labels, Q."""
    Pf = push_pull(np.where(observed[..., None], P_obs, 0.0), observed.astype(float))
    P = np.where(observed[..., None], P_obs, Pf)
    U = -np.log(np.clip(P, 1e-4, 1.0))
    U = np.where(observed[..., None], U, 0.5 * U)
    Q = mean_field(U.astype(np.float32), lab, observed, a.beta, a.sigma_de, a.iters, mesh)
    labels = np.where(mesh, Q.argmax(-1), -1).astype(np.int16)
    labels = min_area(labels, mesh, int(round(a.min_area / (Gz * Gz))))
    return labels, Q


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--obs", required=True)
    ap.add_argument("--sun", default="", help="sun.npz; without it no shadow correction")
    ap.add_argument("--dem", required=True)
    ap.add_argument("--rules", default="")
    ap.add_argument("--kmin", type=int, default=2)
    ap.add_argument("--kmax", type=int, default=8)
    ap.add_argument("--merge-de", type=float, default=6.0)
    ap.add_argument("--beta", type=float, default=1.0)
    ap.add_argument("--sigma-de", type=float, default=10.0)
    ap.add_argument("--iters", type=int, default=12)
    ap.add_argument("--min-area", type=float, default=4.0, help="m^2")
    ap.add_argument("--max-fill", type=float, default=10.0, help="m, same as the DTM's hole fill")
    ap.add_argument("--holdout", type=float, default=0.1)
    ap.add_argument("--sample", type=int, default=120000, help="cells for the mixture fit")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", default="")
    ap.add_argument("--inspect", action="store_true", help="print cluster centres and stop")
    a = ap.parse_args(argv)
    rng = np.random.default_rng(a.seed)

    o = np.load(a.obs)
    d = np.load(a.dem)
    x0, y0, Gz, sub = float(o["x0"]), float(o["y0"]), float(o["G"]), int(o["sub"])
    rgb = o["rgb_lin"].astype(np.float64)
    tex = o["tex"].astype(np.float64)
    H, W = rgb.shape[:2]
    mesh = np.repeat(np.repeat(d["covered"].astype(bool), sub, 0), sub, 1)[:H, :W]
    observed = np.isfinite(rgb).all(-1) & (rgb.sum(-1) > 1e-5) & mesh
    ratio = np.ones(3)
    wb = np.ones(3)
    if a.sun:
        s = np.load(a.sun)
        ratio = s["ratio"].astype(float)
        sh = s["shadow"].astype(bool)
        rgb = np.where(sh[..., None], rgb * ratio[None, None, :], rgb)
        if "wb" in s.files:
            wb = s["wb"].astype(float)
            rgb = rgb * wb[None, None, :]
    # features (median-filtered 3x3 over observed cells)
    _, (fiy, fix) = ndimage.distance_transform_edt(~observed, return_indices=True)
    rgb_nn = np.nan_to_num(rgb[fiy, fix], nan=0.0)          # unobserved cells borrow the nearest observed value
    rgbf = np.stack([ndimage.median_filter(rgb_nn[..., c], 3, mode="nearest") for c in range(3)], -1)
    lab = np.zeros((H, W, 3))
    lab[observed] = tmc.srgb_to_lab(lin_to_srgb8(rgbf[observed]))
    Lm = np.maximum(rgbf @ np.array([0.2126, 0.7152, 0.0722]), 1e-4)
    tx = np.log(np.clip(np.nan_to_num(tex, nan=0.0) / Lm, 1e-3, 10.0))
    feat = np.zeros((H, W, 4))
    feat[..., 0] = lab[..., 0] / 10.0
    feat[..., 1] = lab[..., 1] / 5.0
    feat[..., 2] = lab[..., 2] / 5.0
    feat[..., 3] = tx * 2.0
    X = feat[observed]
    samp = X[rng.choice(len(X), min(a.sample, len(X)), replace=False)]

    fits = []
    for k in range(a.kmin, a.kmax + 1):
        fits.append((k,) + gmm_fit(samp, k, a.seed))
    k_best, mu, var, pi, _ = min(fits, key=lambda t: t[4])
    bics = {int(t[0]): round(float(t[4]), 1) for t in fits}
    # merge near-identical clusters
    cen = np.column_stack([mu[:, 0] * 10, mu[:, 1] * 5, mu[:, 2] * 5, mu[:, 3] / 2])
    groups = list(range(len(mu)))
    for i in range(len(mu)):
        for j in range(i + 1, len(mu)):
            if np.linalg.norm(cen[i, :3] - cen[j, :3]) < a.merge_de and abs(cen[i, 3] - cen[j, 3]) < 0.3:
                gi, gj = groups[i], groups[j]
                groups = [gi if g == gj else g for g in groups]
    rules = json.loads(json.dumps(DEFAULT_RULES))
    if a.rules:
        for k, v in json.loads(open(a.rules, encoding="utf-8").read()).items():
            rules.setdefault(k, {}).update(v)
    names = [name_centre(*cen[i], rules) for i in range(len(mu))]
    print(f"terrain_zones: k={k_best} by BIC {bics}")
    for i in range(len(mu)):
        print(f"  cluster {i} (group {groups[i]}) share {pi[i]:.2f}  L {cen[i,0]:.1f} a {cen[i,1]:.1f} "
              f"b {cen[i,2]:.1f} tex {cen[i,3]:.2f} -> {names[i]}")
    if a.inspect:
        return 0
    classes = sorted(set(names), key=lambda n: (n == "unclassified", n))
    R = gmm_resp(X, mu, var, pi)
    P_obs = np.zeros((H, W, len(classes)), np.float32)
    Pc = np.zeros((len(X), len(classes)), np.float32)
    for i, nm in enumerate(names):
        Pc[:, classes.index(nm)] += R[:, i]
    P_obs[observed] = Pc

    labels, Q = run_fill(P_obs, observed, mesh, lab, a, Gz)
    # far from any evidence: the scene's main non-path class, flagged
    dist = ndimage.distance_transform_edt(~observed) * Gz
    far = mesh & (dist > a.max_fill)
    obs_lab = Pc.argmax(1)
    cnt = np.bincount(obs_lab, minlength=len(classes))
    nonpath = [i for i, c in enumerate(classes) if c not in PATH_CLASSES and c != "unclassified"]
    main_cls = max(nonpath, key=lambda i: cnt[i]) if nonpath else int(cnt.argmax())
    labels[far] = main_cls

    # spatial holdout: hide 4 m blocks of observed cells, refill, compare with their own evidence label
    blk = max(1, int(round(4.0 / Gz)))
    by, bx = np.meshgrid(np.arange(H) // blk, np.arange(W) // blk, indexing="ij")
    bid = by * (W // blk + 2) + bx
    ub = np.unique(bid[observed])
    hide_b = rng.choice(ub, max(1, int(len(ub) * a.holdout)), replace=False)
    hide = observed & np.isin(bid, hide_b)
    keep_obs = observed & ~hide
    lab_h, _ = run_fill(np.where(keep_obs[..., None], P_obs, 0), keep_obs, mesh, lab, a, Gz)
    truth = np.full((H, W), -1)
    truth[observed] = obs_lab
    acc = float((lab_h[hide] == truth[hide]).mean()) if hide.any() else None
    _, (niy, nix) = ndimage.distance_transform_edt(~keep_obs, return_indices=True)
    nn = truth[niy, nix]
    acc_nn = float((nn[hide] == truth[hide]).mean()) if hide.any() else None

    comps = {}
    for ci, c in enumerate(classes):
        _, n = ndimage.label(labels == ci)
        comps[c] = int(n)
    n_min = int(round(a.min_area / (Gz * Gz)))
    islands = 0
    for ci in range(len(classes)):
        comp, n = ndimage.label(labels == ci)
        if n:
            islands += int((np.bincount(comp.ravel())[1:] < n_min).sum())
    jag = jaggedness(labels, mesh)
    mesh_n = int(mesh.sum())
    shares = {c: round(float((labels == i).sum()) / max(mesh_n, 1), 3) for i, c in enumerate(classes)}
    stats = {}
    for i, c in enumerate(classes):
        m = observed & (labels == i) & ~far
        if m.any():
            stats[c] = {"corrected_srgb": [int(round(v)) for v in lin_to_srgb8(np.median(rgb[m], 0))],
                        "observed_cells": int(m.sum())}
    checks = {"observed_share": round(float((observed & mesh).sum()) / max(mesh_n, 1), 3),
              "inferred_share": round(float((mesh & ~observed & ~far).sum()) / max(mesh_n, 1), 3),
              "inferred_far_share": round(float(far.sum()) / max(mesh_n, 1), 3),
              "components": comps, "islands_under_min": islands, "jaggedness": None if jag is None else round(jag, 3),
              "holdout_accuracy": None if acc is None else round(acc, 3),
              "holdout_accuracy_nearest_neighbour": None if acc_nn is None else round(acc_nn, 3),
              "class_share": shares}
    meta = {"k": int(k_best), "bic": bics, "names": names, "groups": groups, "ratio": ratio.tolist(), "white_balance": wb.tolist(),
            "rules": rules, "beta": a.beta, "sigma_de": a.sigma_de, "iters": a.iters, "min_area": a.min_area,
            "max_fill": a.max_fill, "seed": a.seed, "main_fill_class": classes[main_cls]}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x0=x0, y0=y0, G=Gz, sub=sub, labels=labels, observed=observed, inferred_far=far,
                        inferred=mesh & ~observed, prob_max=Q.max(-1).astype(np.float16), classes=np.array(classes))
    with open(os.path.splitext(a.out)[0] + ".json", "w", encoding="utf-8") as fh:
        json.dump({"classes": classes, "stats": stats, "checks": checks, "meta": meta}, fh, indent=1)
    if a.preview:
        from PIL import Image
        pal = np.array([(230, 25, 25), (25, 160, 25), (30, 70, 230), (240, 200, 20), (230, 20, 200),
                        (20, 200, 200), (240, 120, 20), (120, 60, 200)], np.uint8)
        img = np.zeros((H, W, 3), np.uint8)
        for i in range(len(classes)):
            img[labels == i] = pal[i % len(pal)]
        img[far] = img[far] // 2
        Image.fromarray(img[::-1]).save(a.preview)
    print(f"terrain_zones: classes {classes}")
    print(f"terrain_zones: {json.dumps(checks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
