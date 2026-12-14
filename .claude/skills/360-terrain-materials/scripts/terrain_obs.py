#!/usr/bin/env python3
"""terrain_obs.py - the ground evidence grid: what the original frames show on every ground cell.

    terrain_obs.py --frames transforms.json --dem terrain/dem.npz --cloud splat.ply [--align world_align.json]
                   [--min-opacity 0.2] [--bases terrain/bases.json] [--sub 4] [--band 0.6]
                   [--max-dist 40] [--min-cos 0.25] [--max-side 1000] [--keep 6] [--gain-lattice 4]
                   [--max-up 20] [--limit-frames 0] --out obs.npz [--preview obs_preview.png]

Analysis only (owner decision 2026-12-14): photos decide classes and measure colours; nothing here is ever
put on the mesh as a texture. The grid is the DTM grid subdivided --sub times (same origin), so the zone map
built on it lines up with dem.npz.

1. Occluders: a DSM from the dense cloud (95th-percentile height per DTM cell, closed over 1-cell holes).
   A DTM cell is ground when DSM - DTM <= --band; others (roofs, trees, cars) hide what lies behind them
   and are never observed themselves. Cells inside a --bases box are never ground either (the DTM carries
   the roof height there). Ground under canopy stays unobserved: honest unknown, filled later.
2. Visibility per frame: each ground sub-cell centre (on the DTM) within --max-dist of the camera, in the
   image and seen at |cos| >= --min-cos, is marched toward the camera; it is visible when no non-ground DSM
   cell and no terrain rises above the line of sight.
3. Colour per observation: the mean LINEAR RGB over the cell's pixel footprint (integral image, box size from
   distance, at least 3x3 px), the luminance spread inside it (texture), the clipped-pixel share (> 20 % = dropped).
4. Exposure (opt-in, --gains): one gain per frame and channel solved by least squares in log space over
   lattice cells that several frames see (panorama gain compensation, Brown & Lowe 2007, IJCV 74(1)), weak
   prior gain = 1. Off by default: on the reference scene the gains (p5-p95 0.27-2.13) absorbed view-angle
   and shadow effects, tinted the scene and made the split-half check worse (p90 dE 12.5 vs 11.1).
5. Per cell the --keep best observations (weight = |cos| x resolution, saturating at 4 px per cell) are
   kept, gain-corrected; the cell colour is their per-channel median, its texture that of the sharpest view.

Checks written to the json: observed share of the DTM mesh area and of its ground; per-cell agreement of
two frame halves (median CIEDE76 in Lab, frames split in alternating blocks of 60); gain-solve residual
before/after; gain range. Out: obs.npz {x0, y0, G (sub-cell), sub, ground (bool), rgb_lin (ny,nx,3 float16,
NaN = not observed), n_obs, tex, best_cos, keep_rgb/keep_w/keep_frame/keep_tex (top-K records), frame_names,
gains} + obs.json. Exit 0 ok, 1 nothing observed. numpy + scipy + Pillow.
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import lsqr

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(SKILLS, "360-terrain", "scripts"))
sys.path.insert(0, os.path.join(SKILLS, "360-metric-grid", "scripts"))

_LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)


# ------------------------------------------------------------------ grids
def load_dem(path):
    d = np.load(path)
    dem = d["dem"].astype(np.float64)
    cov = d["covered"].astype(bool) if "covered" in d.files else np.isfinite(dem)
    cov &= np.isfinite(dem)
    return float(d["x0"]), float(d["y0"]), float(d["G"]), dem, cov


def build_dsm(xyz, x0, y0, G, shape, dem, cov, pct=95.0):
    """per DTM cell the pct-percentile height of all cloud points; no points -> DTM; closed over 1-cell holes."""
    ny, nx = shape
    ix = np.floor((xyz[:, 0] - x0) / G).astype(np.int64)
    iy = np.floor((xyz[:, 1] - y0) / G).astype(np.int64)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    key = (iy[ok] * nx + ix[ok])
    z = xyz[ok, 2]
    order = np.lexsort((z, key))
    key, z = key[order], z[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)]
    pick = starts + np.floor((ends - starts - 1) * pct / 100.0).astype(np.int64)
    dsm = np.full(ny * nx, np.nan)
    dsm[key[starts]] = z[pick]
    dsm = dsm.reshape(ny, nx)
    base = np.where(cov, dem, np.nan)
    dsm = np.where(np.isfinite(dsm), dsm, base)
    filled = np.where(np.isfinite(dsm), dsm, -1e9)
    closed = ndimage.grey_closing(filled, size=3)          # fills 1-cell gaps in canopies/roofs
    dsm = np.where(np.isfinite(dsm), np.maximum(dsm, np.where(closed > -1e8, closed, dsm)), dsm)
    dsm = np.where(cov, np.fmax(dsm, dem), dsm)
    return dsm


def box_mask(x0, y0, G, shape, bases_path):
    ny, nx = shape
    m = np.zeros(shape, bool)
    if not bases_path:
        return m
    xs = x0 + (np.arange(nx) + 0.5) * G
    ys = y0 + (np.arange(ny) + 0.5) * G
    for b in json.load(open(bases_path, encoding="utf-8"))["bases"]:
        bx0, by0, bx1, by1 = b["box"]
        jx = (xs >= min(bx0, bx1)) & (xs <= max(bx0, bx1))
        jy = (ys >= min(by0, by1)) & (ys <= max(by0, by1))
        m |= jy[:, None] & jx[None, :]
    return m


# ------------------------------------------------------------------ image helpers
def srgb8_to_linear(a):
    c = a.astype(np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def integral(img):
    """(H,W,C) -> (H+1,W+1,C) float64 integral image."""
    s = np.zeros((img.shape[0] + 1, img.shape[1] + 1, img.shape[2]), np.float64)
    s[1:, 1:] = img.cumsum(0).cumsum(1)
    return s


def box_mean(I, v, u, r):
    """mean of the (2r+1)^2 box around (v,u), clipped at the borders. I from integral()."""
    H, W = I.shape[0] - 1, I.shape[1] - 1
    va, vb = np.clip(v - r, 0, H), np.clip(v + r + 1, 0, H)
    ua, ub = np.clip(u - r, 0, W), np.clip(u + r + 1, 0, W)
    area = np.maximum((vb - va) * (ub - ua), 1)[:, None]
    return (I[vb, ub] - I[va, ub] - I[vb, ua] + I[va, ua]) / area


def load_image(f, max_side):
    from PIL import Image
    img = Image.open(f["file"]).convert("RGB")
    k = max(1, int(math.ceil(max(img.size) / float(max_side))))
    if k > 1:
        img = img.reduce(k)
    sx, sy = img.size[0] / float(f["W"]), img.size[1] / float(f["H"])
    return np.asarray(img), sx, sy


# ------------------------------------------------------------------ one frame
class Scene:
    def __init__(self, a, dem_path, xyz):
        x0, y0, G, dem, cov = load_dem(dem_path)
        self.x0, self.y0, self.G, self.dem, self.cov = x0, y0, G, dem, cov
        self.sub = a.sub
        self.Gz = G / a.sub
        self.dsm = build_dsm(xyz, x0, y0, G, dem.shape, dem, cov)
        self.boxes = box_mask(x0, y0, G, dem.shape, a.bases)
        self.ground_parent = cov & (self.dsm - dem <= a.band) & ~self.boxes
        self.blocker = cov & (self.dsm - dem > a.band)            # roofs, trees, cars: they hide ground
        self.dsm_occ = np.where(self.blocker, self.dsm, np.where(cov, dem, -1e9))
        gy, gx = np.gradient(np.where(cov, dem, np.nan), G)
        nrm = np.stack([-np.nan_to_num(gx), -np.nan_to_num(gy), np.ones_like(dem)], -1)
        self.nrm = nrm / np.linalg.norm(nrm, axis=-1, keepdims=True)
        # sub-cells: ground candidates with their centre on the DTM (bilinear)
        s = a.sub
        ny, nx = dem.shape
        self.shape = (ny * s, nx * s)
        par = np.repeat(np.repeat(self.ground_parent, s, 0), s, 1)
        self.ground = par
        iy, ix = np.nonzero(par)
        self.cell_iy, self.cell_ix = iy.astype(np.int32), ix.astype(np.int32)
        cx = x0 + (ix + 0.5) * self.Gz
        cy = y0 + (iy + 0.5) * self.Gz
        demf = np.where(cov, dem, np.nan)
        idx = ndimage.distance_transform_edt(~cov, return_distances=False, return_indices=True)
        demn = demf[idx[0], idx[1]]
        fy = (cy - y0) / G - 0.5
        fx = (cx - x0) / G - 0.5
        cz = ndimage.map_coordinates(demn, [fy, fx], order=1, mode="nearest")
        self.P = np.stack([cx, cy, cz], 1)
        self.Pn = self.nrm[iy // s, ix // s]
        self.lookup = np.full(self.shape, -1, np.int64)
        self.lookup[iy, ix] = np.arange(len(iy))

    def candidates(self, C, max_dist):
        """indices of ground sub-cells within max_dist (horizontal) of the camera."""
        s, Gz = self.sub, self.Gz
        j0 = int(max(0, math.floor((C[0] - max_dist - self.x0) / Gz)))
        j1 = int(min(self.shape[1], math.ceil((C[0] + max_dist - self.x0) / Gz)))
        i0 = int(max(0, math.floor((C[1] - max_dist - self.y0) / Gz)))
        i1 = int(min(self.shape[0], math.ceil((C[1] + max_dist - self.y0) / Gz)))
        if j1 <= j0 or i1 <= i0:
            return np.zeros(0, np.int64)
        win = self.lookup[i0:i1, j0:j1].ravel()
        win = win[win >= 0]
        d = np.hypot(self.P[win, 0] - C[0], self.P[win, 1] - C[1])
        return win[d <= max_dist]

    def visible(self, idx, C, chunk=200000):
        """True where the line of sight from the ground cell to C clears every occluder."""
        out = np.zeros(len(idx), bool)
        step = self.G * 0.5
        ny, nx = self.dem.shape
        for a in range(0, len(idx), chunk):
            P = self.P[idx[a:a + chunk]]
            D = C[None, :] - P
            hd = np.hypot(D[:, 0], D[:, 1])
            n = int(min(max(np.ceil(hd.max() / step), 1), 400))
            ok = np.ones(len(P), bool)
            for k in range(1, n + 1):
                h = k * step
                act = ok & (h < hd) & (h >= 0.75 * self.G)
                if not act.any():
                    if (h >= hd).all():
                        break
                    continue
                t = h / np.maximum(hd[act], 1e-9)
                Q = P[act] + t[:, None] * D[act]
                jx = np.floor((Q[:, 0] - self.x0) / self.G).astype(np.int64)
                jy = np.floor((Q[:, 1] - self.y0) / self.G).astype(np.int64)
                inside = (jx >= 0) & (jx < nx) & (jy >= 0) & (jy < ny)
                occ = np.zeros(len(Q), bool)
                zz = self.dsm_occ[np.clip(jy, 0, ny - 1), np.clip(jx, 0, nx - 1)]
                occ[inside] = Q[inside, 2] < zz[inside] - 0.1
                sub_idx = np.flatnonzero(act)
                ok[sub_idx[occ]] = False
            out[a:a + chunk] = ok
        return out


def observe(scene, f, a, img_cache=None):
    """-> (cell idx, linear rgb (n,3), weight, tex, cos) for the ground cells this frame sees."""
    C = f["c2w"][:3, 3]
    idx = scene.candidates(C, a.max_dist)
    if not len(idx):
        return None
    P = scene.P[idx]
    pc = P @ f["w2c"][:3, :3].T + f["w2c"][:3, 3]
    z = pc[:, 2]
    good = z > 0.3
    u = f["fx"] * pc[:, 0] / np.maximum(z, 1e-6) + f["cx"]
    v = f["fy"] * pc[:, 1] / np.maximum(z, 1e-6) + f["cy"]
    good &= (u >= 0) & (u < f["W"]) & (v >= 0) & (v < f["H"])
    ray = C[None, :] - P
    dist = np.linalg.norm(ray, axis=1)
    cos = np.abs((scene.Pn[idx] * ray).sum(1)) / np.maximum(dist, 1e-9)
    good &= cos >= a.min_cos
    if not good.any():
        return None
    idx, u, v, dist, cos = idx[good], u[good], v[good], dist[good], cos[good]
    vis = scene.visible(idx, C)
    if not vis.any():
        return None
    idx, u, v, dist, cos = idx[vis], u[vis], v[vis], dist[vis], cos[vis]
    rgb8, sx, sy = load_image(f, a.max_side)
    lin = srgb8_to_linear(rgb8)
    L = lin @ _LUM
    clip = ((rgb8 >= 250).any(-1) | (rgb8 <= 3).all(-1)).astype(np.float32)
    stack = np.concatenate([lin, L[..., None], (L * L)[..., None], clip[..., None]], -1)
    I = integral(stack)
    ui = np.clip(np.round(u * sx).astype(np.int64), 0, rgb8.shape[1] - 1)
    vi = np.clip(np.round(v * sy).astype(np.int64), 0, rgb8.shape[0] - 1)
    px = f["fx"] * sx * scene.Gz / np.maximum(dist, 1e-6)          # cell size in pixels
    r = np.clip(np.floor(px / 2.0), 1, 7).astype(np.int64)        # >= 3x3 px, so texture is never 0
    m = box_mean(I, vi, ui, r)
    keep = m[:, 5] <= 0.2
    if not keep.any():
        return None
    tex = np.sqrt(np.maximum(m[:, 4] - m[:, 3] ** 2, 0.0))
    w = cos * np.minimum(1.0, px / 4.0)
    return idx[keep], m[keep, :3].astype(np.float32), w[keep], tex[keep].astype(np.float32), cos[keep]


# ------------------------------------------------------------------ gains
def solve_gains(rows, n_frames, prior=0.05):
    """rows: list of (cell, frame, log rgb (3,), w). -> gains (F,3), residual rms before/after (log units)."""
    if not rows:
        return np.ones((n_frames, 3)), None, None
    cell = np.concatenate([r[0] for r in rows])
    frame = np.concatenate([r[1] for r in rows])
    y = np.concatenate([r[2] for r in rows])
    w = np.concatenate([r[3] for r in rows])
    uc, cinv, ccount = np.unique(cell, return_inverse=True, return_counts=True)
    multi = ccount[cinv] >= 2
    cell, frame, y, w, cinv = cell[multi], frame[multi], y[multi], w[multi], None
    if not len(cell):
        return np.ones((n_frames, 3)), None, None
    uc, cinv = np.unique(cell, return_inverse=True)
    nc = len(uc)
    n = len(cell)
    sw = np.sqrt(w)
    rows_i = np.r_[np.arange(n), np.arange(n), n + np.arange(n_frames)]
    cols_i = np.r_[cinv, nc + frame, nc + np.arange(n_frames)]
    vals = np.r_[sw, sw, np.full(n_frames, prior)]
    A = coo_matrix((vals, (rows_i, cols_i)), shape=(n + n_frames, nc + n_frames)).tocsr()
    gains = np.ones((n_frames, 3))
    before, after = [], []
    for ch in range(3):
        b = np.r_[sw * y[:, ch], np.zeros(n_frames)]
        sol = lsqr(A, b, atol=1e-8, btol=1e-8, iter_lim=3000)[0]
        g = sol[nc:]
        gains[:, ch] = np.exp(g)
        a_c = sol[:nc]
        mean_c = np.bincount(cinv, weights=w * y[:, ch], minlength=nc) / np.maximum(np.bincount(cinv, weights=w, minlength=nc), 1e-12)
        before.append(np.sqrt(np.average((y[:, ch] - mean_c[cinv]) ** 2, weights=w)))
        after.append(np.sqrt(np.average((y[:, ch] - a_c[cinv] - g[frame]) ** 2, weights=w)))
    return gains, float(np.mean(before)), float(np.mean(after))


# ------------------------------------------------------------------ colour check
def lin_to_lab(lin):
    import terrain_materials_classify as tm
    lin = np.clip(np.asarray(lin, float), 0, 1)
    s = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return tm.srgb_to_lab(s * 255.0)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--dem", required=True)
    ap.add_argument("--cloud", required=True, help="dense cloud for the occluder DSM (splat PLY or plain cloud)")
    ap.add_argument("--align", default="", help="world_align.json when the cloud is in the training frame")
    ap.add_argument("--min-opacity", type=float, default=0.2)
    ap.add_argument("--bases", default="", help="terrain bases.json: cells inside a base box are never ground")
    ap.add_argument("--sub", type=int, default=4, help="sub-cells per DTM cell side (0.25 m on a 1 m DTM)")
    ap.add_argument("--band", type=float, default=0.6, help="DSM - DTM at most this = ground (m)")
    ap.add_argument("--max-dist", type=float, default=40.0)
    ap.add_argument("--min-cos", type=float, default=0.25)
    ap.add_argument("--max-side", type=int, default=1000)
    ap.add_argument("--keep", type=int, default=6)
    ap.add_argument("--gain-lattice", type=int, default=4, help="every Nth sub-cell per axis feeds the gain solve")
    ap.add_argument("--gains", action="store_true",
                    help="solve per-frame exposure gains (off by default: on the reference scene they absorbed "
                         "view-angle and shadow effects and worsened the split-half check, log #72)")
    ap.add_argument("--max-up", type=float, default=20.0, help="skip frames looking more than this above horizontal")
    ap.add_argument("--limit-frames", type=int, default=0, help="debug: use only every Nth frame (0 = all)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", default="")
    a = ap.parse_args(argv)
    t0 = time.time()

    from frame import load_frames
    from terrain_ground import load_cloud
    frames = load_frames(a.frames)
    for f in frames.values():
        f["w2c"] = np.linalg.inv(f["c2w"])
        f["W"], f["H"] = int(f["width"]), int(f["height"])
    names = sorted(n for n, f in frames.items() if os.path.exists(f["file"])
                   and math.degrees(math.asin(max(-1.0, min(1.0, f["c2w"][2, 2])))) <= a.max_up)
    if a.limit_frames > 1:
        names = names[::a.limit_frames]
    xyz, _ = load_cloud(a.cloud, a.min_opacity, a.align)
    scene = Scene(a, a.dem, xyz)
    del xyz
    nC = len(scene.P)
    print(f"terrain_obs: {len(names)} frames, {nC} ground sub-cells of {scene.Gz:.3f} m "
          f"({int(scene.ground_parent.sum())} of {int(scene.cov.sum())} DTM cells are ground; "
          f"{int(scene.blocker.sum())} occluder cells)")

    # pass 1: gains from lattice cells
    lat = (scene.cell_iy % a.gain_lattice == 0) & (scene.cell_ix % a.gain_lattice == 0)
    rows = []
    for fi, nm in enumerate(names if not (not a.gains) else []):
        got = observe(scene, frames[nm], a)
        if got is None:
            continue
        idx, lin, w, _tex, _cos = got
        m = lat[idx] & (lin.min(1) > 1e-4)
        if m.any():
            rows.append((idx[m], np.full(int(m.sum()), fi, np.int64), np.log(lin[m]), w[m]))
        if fi % 100 == 0:
            print(f"terrain_obs: pass 1 frame {fi}/{len(names)} ({time.time() - t0:.0f} s)")
    gains, res_before, res_after = (np.ones((len(names), 3)), None, None) if (not a.gains) else \
        solve_gains(rows, len(names))
    del rows
    print(f"terrain_obs: gains solved, log residual {res_before} -> {res_after}; "
          f"gain p5/p95 {np.percentile(gains, 5):.2f}/{np.percentile(gains, 95):.2f}")

    # pass 2: keep the K best gain-corrected observations per cell + split-half sums
    K = a.keep
    keep_rgb = np.full((nC, K, 3), np.nan, np.float32)
    keep_w = np.zeros((nC, K), np.float32)
    keep_tex = np.full((nC, K), np.nan, np.float32)
    keep_frame = np.full((nC, K), -1, np.int16)
    n_obs = np.zeros(nC, np.int32)
    best_cos = np.zeros(nC, np.float32)
    half_sum = np.zeros((2, nC, 3))
    half_w = np.zeros((2, nC))
    for fi, nm in enumerate(names):
        got = observe(scene, frames[nm], a)
        if got is None:
            continue
        idx, lin, w, tex, cos = got
        lin = lin / gains[fi][None, :].astype(np.float32)
        n_obs[idx] += 1
        best_cos[idx] = np.maximum(best_cos[idx], cos)
        h = (fi // 60) % 2
        np.add.at(half_sum[h], idx, lin * w[:, None])
        np.add.at(half_w[h], idx, w)
        slot = keep_w[idx].argmin(1)
        better = w > keep_w[idx, slot]
        ii, ss = idx[better], slot[better]
        keep_w[ii, ss] = w[better]
        keep_rgb[ii, ss] = lin[better]
        keep_tex[ii, ss] = tex[better]
        keep_frame[ii, ss] = fi
        if fi % 100 == 0:
            print(f"terrain_obs: pass 2 frame {fi}/{len(names)} ({time.time() - t0:.0f} s)")

    seen = n_obs > 0
    if not seen.any():
        print("terrain_obs: no ground cell observed")
        return 1
    import warnings
    warnings.filterwarnings("ignore", "All-NaN slice")
    with np.errstate(all="ignore"):
        cell_rgb = np.nanmedian(keep_rgb, 1)
        cell_tex = keep_tex[np.arange(nC), keep_w.argmax(1)]   # texture from the sharpest view
    ny, nx = scene.shape
    rgb_lin = np.full((ny, nx, 3), np.nan, np.float32)
    rgb_lin[scene.cell_iy, scene.cell_ix] = cell_rgb
    tex = np.full((ny, nx), np.nan, np.float32)
    tex[scene.cell_iy, scene.cell_ix] = cell_tex
    nobs = np.zeros((ny, nx), np.int32)
    nobs[scene.cell_iy, scene.cell_ix] = n_obs
    bcos = np.zeros((ny, nx), np.float32)
    bcos[scene.cell_iy, scene.cell_ix] = best_cos

    # checks
    both = (half_w[0] > 0) & (half_w[1] > 0)
    dE = None
    if both.any():
        la = lin_to_lab(half_sum[0][both] / half_w[0][both, None])
        lb = lin_to_lab(half_sum[1][both] / half_w[1][both, None])
        d = np.linalg.norm(la - lb, axis=1)
        dE = {"cells": int(both.sum()), "median": round(float(np.median(d)), 2),
              "p90": round(float(np.percentile(d, 90)), 2)}
    sub2 = a.sub * a.sub
    mesh_area_cells = int(scene.cov.sum()) * sub2
    ground_cells = nC
    checks = {"observed_share_of_mesh": round(int(seen.sum()) / max(mesh_area_cells, 1), 3),
              "observed_share_of_ground": round(int(seen.sum()) / max(ground_cells, 1), 3),
              "ground_share_of_mesh": round(ground_cells / max(mesh_area_cells, 1), 3),
              "median_obs_per_seen_cell": int(np.median(n_obs[seen])),
              "split_half_dE76": dE,
              "gain_log_residual_before": res_before, "gain_log_residual_after": res_after,
              "gain_p5_p95": [round(float(np.percentile(gains, 5)), 3), round(float(np.percentile(gains, 95)), 3)]}
    meta = {"frames": a.frames, "dem": a.dem, "cloud": a.cloud, "sub": a.sub, "G_sub": scene.Gz, "band": a.band,
            "max_dist": a.max_dist, "min_cos": a.min_cos, "max_side": a.max_side, "keep": K, "gains": not (not a.gains),
            "n_frames_used": len(names), "seconds": round(time.time() - t0, 1)}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x0=scene.x0, y0=scene.y0, G=scene.Gz, sub=a.sub, G_dem=scene.G,
                        ground=scene.ground, blocker=scene.blocker, dsm=scene.dsm.astype(np.float32),
                        rgb_lin=rgb_lin.astype(np.float16), n_obs=nobs, tex=tex.astype(np.float16),
                        best_cos=bcos.astype(np.float16), cell_iy=scene.cell_iy, cell_ix=scene.cell_ix,
                        keep_rgb=keep_rgb.astype(np.float16), keep_w=keep_w.astype(np.float16),
                        keep_tex=keep_tex.astype(np.float16), keep_frame=keep_frame,
                        frame_names=np.array(names), gains=gains.astype(np.float32))
    jpath = os.path.splitext(a.out)[0] + ".json"
    with open(jpath, "w", encoding="utf-8") as fh:
        json.dump({"checks": checks, "meta": meta}, fh, indent=1)
    if a.preview:
        from PIL import Image
        lin = np.nan_to_num(rgb_lin, nan=0.0)
        s = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.clip(lin, 0, 1) ** (1 / 2.4) - 0.055)
        img = (np.clip(s, 0, 1) * 255).astype(np.uint8)[::-1]          # north up
        Image.fromarray(img).save(a.preview)
    print(f"terrain_obs: {json.dumps(checks)}")
    print(f"terrain_obs: -> {a.out} ({time.time() - t0:.0f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
