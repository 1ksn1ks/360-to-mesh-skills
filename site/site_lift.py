#!/usr/bin/env python3
"""site_lift.py - site-objects method step 2: lift per-frame class masks onto the dense cloud (multi-view voting).

    python site/site_lift.py --raw <dir> --out <dir> [--holdout 0.2] [--min-share 0.6] [--min-frames 3]
                             [--sigma-px 3.0] [--occ-margin 0.3] [--seed 0]

`--raw` holds frames.json, masks/index.json + masks/<frame>.png (object-ID masks with a palette) and
reconstruction/points.npz. Every point is projected into every frame. A point collects class votes from
the frames that show its class: the class mask's Euclidean distance at the point's own pixel decides the
vote weight (Gaussian falloff with --sigma-px px), scaled by mask score x |cos incidence| x (1/GSD).
Visibility follows the terrain_materials_measure.py occlusion convention: a point votes only where no
other hit is more than --occ-margin m in front of it (per-pixel z-buffer), so leaves and cars mask the
ground behind them. A point label is the winning class when it holds >= --min-share of the vote weight
from >= --min-frames distinct frames, else unknown (never built, never guessed). Ground classes (kits in
GROUND_KITS) also go to a fine grid on the DTM (cell = max(2 x median GSD, 0.1 m), not the 1 m terrain
grid). A hashed holdout (--holdout of the frames, ranked by sha256(seed:name)) never votes; step 6 scores
against those frames, so the photo check stays honest.

Writes <out>/lift.json (params, classes, per-class counts, holdout), <out>/points.npz (xyz, label, nframes,
share) and <out>/grid.npz (cell, origin, labels, counts). Deterministic, CPU-only (numpy/scipy/Pillow),
no models, no downloads.

Licences: numpy (BSD-3-Clause), scipy (BSD-3-Clause), Pillow (MIT-CMU) - all already in requirements.txt.
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

MASK_TOL = 24                      # nearest palette colour within this /255 distance is that id
GROUND_KITS = ("site.road", "site.path", "site.area", "site.curb")
VOTE_FRAC = 0.05                   # a vote whose Gaussian weight is below this counts for no frame


def load(raw):
    with open(os.path.join(raw, "frames.json"), encoding="utf-8") as fh:
        frames = json.load(fh)["frames"]
    with open(os.path.join(raw, "masks", "index.json"), encoding="utf-8") as fh:
        index = json.load(fh)
    pts = np.load(os.path.join(raw, "reconstruction", "points.npz"))["xyz"]
    return frames, index, np.ascontiguousarray(pts, dtype=np.float32)


def decode_masks(frames, index, raw):
    pal = [np.array(p["rgb"], dtype=np.int16) for p in index["palette"]]
    out = {}
    for f in frames:
        img = np.asarray(Image.open(os.path.join(raw, "masks", f["name"] + ".png")).convert("RGB"),
                         dtype=np.int16)
        m = np.full(img.shape[:2], -1, np.int16)
        for k, rgb in enumerate(pal):
            d = np.abs(img - rgb).max(axis=2)
            m[d <= MASK_TOL] = k
        out[f["name"]] = m
    return out


def holdout_frames(frames, frac, seed):
    """Hash-ranked frames that never vote (same idea as the terrain holdout cells)."""
    k = int(frac * len(frames))
    if k <= 0:
        return set()
    order = sorted(range(len(frames)),
                   key=lambda i: hashlib.sha256(f"{seed}:{frames[i]['name']}".encode()).digest())
    return {frames[i]["name"] for i in order[:k]}


def estimate_normals(pts, k=12):
    """Local-PCA normal per point: the smallest eigenvector of the k-NN covariance."""
    from scipy.spatial import cKDTree
    tree = cKDTree(pts)
    _, idx = tree.query(pts, k=k)
    nb = pts[idx]
    c = nb - nb.mean(axis=1, keepdims=True)
    cov = np.einsum("nki,nkj->nij", c, c) / float(k)
    _, v = np.linalg.eigh(cov)
    return v[:, :, 0]


def frame_projection(f, pts, normals):
    """Project every point. Returns (idx, ui, vi, z, dist, cos, w) for visible in-image points.

    w = the mask-score-free vote part: |cos incidence| x (1/GSD), GSD = dist / fx (m per pixel)."""
    c2w = np.asarray(f["c2w"], float)
    R, t = c2w[:3, :3], c2w[:3, 3]
    d = pts - t
    cam = d @ R                                    # world -> camera (OpenCV: x right, y down, z forward)
    z = cam[:, 2]
    zs = np.where(z > 1e-6, z, 1.0)
    u = f["fx"] * cam[:, 0] / zs + f["cx"]
    v = f["fy"] * cam[:, 1] / zs + f["cy"]
    dist = np.linalg.norm(d, axis=1)
    ray = d / np.maximum(dist, 1e-9)[:, None]
    cos = np.abs((ray * normals).sum(axis=1))
    valid = (z > 0.05) & (u >= 0) & (u < f["width"]) & (v >= 0) & (v < f["height"]) \
        & np.isfinite(dist) & (dist > 1e-6)
    idx = np.nonzero(valid)[0]
    ui = np.clip(np.round(u[idx]).astype(np.int64), 0, f["width"] - 1)
    vi = np.clip(np.round(v[idx]).astype(np.int64), 0, f["height"] - 1)
    w = cos[idx] * f["fx"] / dist[idx]
    return idx, ui, vi, z[idx], dist[idx], cos[idx], w


def popcount_rows(a):
    return np.unpackbits(a.view(np.uint8).reshape(a.shape[0], a.shape[1], 8), axis=2).sum(axis=2)


def lift(frames, masks, index, pts, args):
    pal = index["palette"]
    classes = sorted({p["class"] for p in pal})
    cidx = {c: i for i, c in enumerate(classes)}
    pcls = np.array([cidx[p["class"]] for p in pal])
    pscore = np.array([float(p.get("score", 1.0)) for p in pal])
    cscore = np.zeros(len(classes))
    for k in range(len(pal)):
        cscore[pcls[k]] = max(cscore[pcls[k]], pscore[k])
    gclass = np.zeros(len(classes), bool)      # a class is ground when a palette entry of it is a ground kit
    for k in range(len(pal)):
        if pal[k].get("kit", "") in GROUND_KITS:
            gclass[pcls[k]] = True
    hold = holdout_frames(frames, args.holdout, args.seed)
    voters = [f for f in frames if f["name"] not in hold]
    if len(voters) < args.min_frames:
        raise SystemExit(f"site_lift: {len(voters)} voting frames after holdout, need >= {args.min_frames}")
    if len(voters) > 64:
        raise SystemExit("site_lift: more than 64 voting frames (bitmask limit)")
    normals = estimate_normals(pts, args.knn)
    N, C = len(pts), len(classes)
    Wt = np.zeros((N, C), np.float32)
    Fm = np.zeros((N, C), np.uint64)
    r_eff = args.sigma_px * np.sqrt(-2.0 * np.log(VOTE_FRAC))   # weight >= VOTE_FRAC within this radius
    gsds = []
    for slot, f in enumerate(voters):
        idx, ui, vi, z, dist, cos, w = frame_projection(f, pts, normals)
        if not len(idx):
            continue
        # per-pixel z-buffer, far to near: the nearest write wins (terrain_materials_measure.py convention)
        zb = np.full((f["height"], f["width"]), np.inf)
        order = np.argsort(-z)
        zb[vi[order], ui[order]] = z[order]
        visible = z <= zb[vi, ui] + args.occ_margin
        gsds.extend((dist[visible] / f["fx"]).tolist())
        cls = masks[f["name"]]
        for c in range(C):
            members = np.nonzero(pcls == c)[0]
            mc = np.isin(cls, members)
            d = distance_transform_edt(~mc)[vi, ui]
            sel = visible & (d <= r_eff)
            if not sel.any():
                continue
            wgt = np.exp(-(d[sel] ** 2) / (2.0 * args.sigma_px ** 2))
            Wt[idx[sel], c] += (w[sel] * wgt * cscore[c]).astype(np.float32)
            Fm[idx[sel], c] |= np.uint64(1) << np.uint64(slot)
    tot = Wt.sum(axis=1)
    win = Wt.argmax(axis=1)
    rows = np.arange(N)
    share = Wt[rows, win] / np.maximum(tot, 1e-12)
    nfr = popcount_rows(Fm)[rows, win]
    labeled = (tot > 0) & (share >= args.min_share) & (nfr >= args.min_frames)
    label = np.where(labeled, win, -1).astype(np.int16)

    # Fine DTM grid for the ground classes: cell = max(2 x median GSD, 0.1 m).
    gsd_med = float(np.median(gsds)) if gsds else 0.05
    cell = max(2.0 * gsd_med, 0.1)
    xy = pts[:, :2]
    mn = np.floor(xy.min(axis=0) / cell) * cell
    ncell = np.ceil((xy.max(axis=0) - mn) / cell).astype(np.int64) + 1
    gx = np.clip(((xy[:, 0] - mn[0]) / cell).astype(np.int64), 0, ncell[0] - 1)
    gy = np.clip(((xy[:, 1] - mn[1]) / cell).astype(np.int64), 0, ncell[1] - 1)
    G = int(ncell[0] * ncell[1])
    gmask = labeled & gclass[np.clip(label, 0, None)]
    gidx = gy[gmask] * ncell[0] + gx[gmask]
    gcls = label[gmask]
    Wg = np.bincount(gidx * C + gcls, weights=tot[gmask], minlength=G * C).reshape(G, C)
    cnt = np.bincount(gidx, minlength=G)
    gtot = Wg.sum(axis=1)
    gwin = Wg.argmax(axis=1)
    grows = np.arange(G)
    gshare = Wg[grows, gwin] / np.maximum(gtot, 1e-12)
    glab = np.where((gtot > 0) & (gshare >= args.min_share) & (cnt > 0), gwin, -1).astype(np.int16)

    per_class = {}
    for c in classes:
        per_class[c] = {"points": int((label == cidx[c]).sum()),
                        "weight": float(Wt[:, cidx[c]].sum())}
    return {"label": label, "nframes": nfr.astype(np.uint8), "share": share.astype(np.float32),
            "classes": classes, "per_class": per_class, "holdout": sorted(hold),
            "gsd_median": gsd_med, "cell": cell, "grid_origin": mn.tolist(), "grid_shape": ncell.tolist(),
            "grid_labels": glab, "grid_counts": cnt.astype(np.int32), "n_points": N,
            "unknown_frac": float((~labeled).mean()), "voters": [f["name"] for f in voters]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", required=True, help="dir with frames.json, masks/, reconstruction/points.npz")
    ap.add_argument("--out", required=True, help="output dir (lift.json, points.npz, grid.npz)")
    ap.add_argument("--holdout", type=float, default=0.2)
    ap.add_argument("--min-share", type=float, default=0.6)
    ap.add_argument("--min-frames", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--knn", type=int, default=12)
    ap.add_argument("--sigma-px", type=float, default=1.25,
                    help="Gaussian vote falloff radius (px); a vote counts for a frame within this window "
                         "(calibrated on the synthetic scene: thin objects keep support, wide masks stay stable)")
    ap.add_argument("--occ-margin", type=float, default=0.3,
                    help="a point this far (m) behind a nearer hit does not vote (occlusion)")
    args = ap.parse_args(argv)
    raw, out = os.path.abspath(args.raw), os.path.abspath(args.out)
    frames, index, pts = load(raw)
    masks = decode_masks(frames, index, raw)
    res = lift(frames, masks, index, pts, args)
    os.makedirs(out, exist_ok=True)
    np.savez_compressed(os.path.join(out, "points.npz"), xyz=pts, label=res["label"],
                        nframes=res["nframes"], share=res["share"])
    np.savez_compressed(os.path.join(out, "grid.npz"), cell=res["cell"],
                        origin=np.array(res["grid_origin"]), labels=res["grid_labels"],
                        counts=res["grid_counts"])
    meta = {k: res[k] for k in ("classes", "per_class", "holdout", "gsd_median", "cell",
                                "grid_origin", "grid_shape", "n_points", "unknown_frac", "voters")}
    meta["params"] = {"holdout": args.holdout, "min_share": args.min_share,
                      "min_frames": args.min_frames, "seed": args.seed, "knn": args.knn,
                      "sigma_px": args.sigma_px, "occ_margin": args.occ_margin}
    with open(os.path.join(out, "lift.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    print(f"site_lift: {res['n_points']} points, {len(res['classes'])} classes, "
          f"unknown {res['unknown_frac']:.3f}, holdout {res['holdout']}, cell {res['cell']:.3f} m")
    for c, s in sorted(res["per_class"].items()):
        print(f"  {c}: {s['points']} points")
    return 0


if __name__ == "__main__":
    sys.exit(main())