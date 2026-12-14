#!/usr/bin/env python3
"""terrain_materials_classify.py - ground zones from the drone's own cloud colours.

    terrain_materials_classify.py --cloud COLOURED_CLOUD [--ground terrain/ground.npz] [--band 0.6]
                                 [--pts-per-cell 8] [--cell-min 0.25] [--cell-max 2.0] [--bin 0.05]
                                 [--min-pts 4] [--k 6] [--seed 0] [--min-share 0.03]
                                 [--shade-radius auto] [--shade-pct 95] [--shade-gain 2.5]
                                 [--dem terrain/dem.npz] [--fill-radius 0] [--fill-sigma-z 1.0]
                                 [--min-zone-area 0] [--rules rules.json] [--out zones.npz] [--json zones.json]

Ground points first: with --ground (360-terrain's ground.npz) a point is ground when its cell's densest
height E is finite and |z - E| <= --band; without it, the same densest-height rule is computed here
(histogram mode + median within one bin, as terrain_ground.py / ground.py). Per cell then: median RGB,
colour spread (texture), and a plane-fit normal (for the photo-measurement step's view-angle score).

Classification is training-free and site-agnostic (universal): shade-lift the cell medians first
(one global rule for the whole scene - every cell darker than its neighbourhood's lit percentile
level is multiplied up toward it, gain capped at --shade-gain; retinex-style bright reference,
Land & McCann; flat lighting is a no-op), then seeded k-means on [L*, a*, b*, log1p(tex)] of the
shade-lifted colours, then centroid naming rules (greenness -> grass, warm+rough -> soil, warm ->
paving, dark neutral -> asphalt, bright+smooth -> concrete, rough -> gravel; the chroma classes
come before the brightness one so shadow cannot rename a warm material). Thresholds are generic
defaults, overridable with --rules; a cluster under --min-share of the cells stays unclassified
rather than guessed (the repo's needs-review convention). A 3x3 majority filter cleans the labels;
isolated cells keep their own label. Stats (cloud_srgb, centroid_lab) stay on the ORIGINAL colours;
only clustering/naming see the lifted ones, so the reported cloud colours remain what the drone saw.

Cloud: .npz (xyz + rgb), coloured .ply (red/green/blue uchar/ushort/float), .xyz/.csv/.txt with 6 columns.
Coverage fill (one general rule, scene-wide): with --dem (the terrain stage's dem.npz) every covered cell of
the terrain mesh that has no class of its own gets the class of its nearest labelled cell (Euclidean nearest
labelled neighbour), so the whole mesh is mapped, not just the ~14 % the cloud's ground data reaches. The
cells the fill adds carry no ground data of their own: they are marked `inferred` (zones.npz `inferred`
mask, zones.json meta) and excluded from the measure step's pixel sampling, so the fill never shifts a
measured colour - measurement keeps using exactly the cells it used before the fill.
Zone map (`zmap`, the render's grid): the measured labels alone are speckled (43 % of this scene's measured
cells sit in components under 36 cells), so with --dem the classifier also derives one smooth zone map
scene-wide: a distance x DTM-height weighted vote fills every covered cell from the labelled cells within
--fill-radius (auto: 1/32 of the grid's long side), a 3x3 majority cleans specks and borders, then every
component under --min-zone-area (auto: 2/10000 of the mesh cells) takes the majority label of the cells
ringing it. The map is contiguous and has no zone under the minimum; measurement still samples `labels`
(measured cells fixed, inferred excluded), so the map never feeds a measured colour.
Out: zones.npz {x0, y0, G, labels (int16, -1 = no data / unclassified), inferred (bool, filled from a
neighbour, not measured), zmap (int16, the smooth zone map for renders; = labels without --dem), normals
(ny,nx,3), npts, cell_rgb, cell_rgb_norm (shade-normalised medians; stats and evidence stay on cell_rgb)}
     zones.json {classes, per-class stats incl. cloud-median sRGB, meta incl. zone count and min zone area}.
     Exit 0 ok, 1 no ground cells.
numpy + scipy + stdlib only (sRGB->Lab implemented here, D65).
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy import ndimage

# ------------------------------------------------------------------ colour science (stdlib + numpy)
_SRGB_M = np.array([[0.4124564, 0.3575761, 0.1804375],
                    [0.2126729, 0.7151522, 0.0721750],
                    [0.0193339, 0.1191920, 0.9503041]])   # sRGB -> XYZ (D65)
_WHITE = np.array([0.95047, 1.0, 1.08883])                # D65


def srgb_to_lab(rgb8):
    """(N,3) sRGB 0..255 -> (N,3) CIE L*a*b* (D65). IEC 61966-2-1 EOTF, same transfer as color_mgmt."""
    c = np.asarray(rgb8, float).reshape(-1, 3) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = lin @ _SRGB_M.T
    t = xyz / _WHITE
    e = 216.0 / 24389.0
    fc = np.where(t > e, np.cbrt(t), (24389.0 / 27.0 * t + 16.0) / 116.0)
    fx, fy, fz = fc[:, 0], fc[:, 1], fc[:, 2]
    return np.stack([116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)], 1)


def exg(rgb8):
    """Excess Green index (Woebbecke et al. 1995) of one RGB triple, 0..1 inputs."""
    r, g, b = (float(v) for v in rgb8)
    s = r + g + b
    return (2.0 * g - r - b) / s if s > 0 else 0.0


# ------------------------------------------------------------------ coloured cloud
def load_colored(path):
    """-> (xyz (N,3) float, rgb (N,3) float 0..255)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".npz":
        d = np.load(path)
        key = next((k for k in ("xyz", "points", "pts") if k in d.files), d.files[0])
        xyz = np.asarray(d[key], float)
        rkey = next((k for k in ("rgb", "color", "colour", "col") if k in d.files), None)
        if rkey is None:
            raise SystemExit(f"{path}: no rgb/color array in the npz")
        rgb = np.asarray(d[rkey], float)
        if rgb.max() <= 1.0:
            rgb *= 255.0
        return xyz[:len(rgb)], rgb[:len(xyz)]
    if ext == ".ply":
        return _read_ply_rgb(path)
    a = np.loadtxt(path, delimiter="," if ext == ".csv" else None, ndmin=2)
    if a.shape[1] < 6:
        raise SystemExit(f"{path}: needs 6 columns x,y,z,r,g,b")
    rgb = a[:, 3:6]
    if rgb.max() <= 1.0:
        rgb *= 255.0
    return a[:, :3], rgb


_PLY_TYPES = {"char": "i1", "uchar": "u1", "int8": "i1", "uint8": "u1", "short": "i2", "ushort": "u2",
              "int16": "i2", "uint16": "u2", "int": "i4", "uint": "u4", "int32": "i4", "uint32": "u4",
              "float": "f4", "float32": "f4", "double": "f8", "float64": "f8"}


def _read_ply_rgb(path):
    with open(path, "rb") as fh:
        if fh.readline().strip() != b"ply":
            raise SystemExit(f"{path}: not a PLY file")
        fmt, n, props, in_vertex = None, 0, [], False
        while True:
            ln = fh.readline().decode("ascii", "replace").strip()
            if ln.startswith("format"):
                fmt = ln.split()[1]
            elif ln.startswith("element"):
                _, name, cnt = ln.split()
                in_vertex = name == "vertex"
                if in_vertex:
                    n = int(cnt)
            elif ln.startswith("property") and in_vertex:
                props.append((ln.split()[2], _PLY_TYPES[ln.split()[1]]))
            elif ln == "end_header":
                break
        names = [p[0].lower() for p in props]
        rcol = next((i for i, nm in enumerate(names) if nm in ("red", "r", "diffuse_red")), None)
        gcol = next((i for i, nm in enumerate(names) if nm in ("green", "g", "diffuse_green")), None)
        bcol = next((i for i, nm in enumerate(names) if nm in ("blue", "b", "diffuse_blue")), None)
        if rcol is None or gcol is None or bcol is None:
            raise SystemExit(f"{path}: PLY has no red/green/blue vertex properties")
        if fmt == "ascii":
            a = np.loadtxt(fh, max_rows=n, ndmin=2)
            xyz = np.stack([a[:, i] for i in (0, 1, 2)], 1)
            rgb = np.stack([a[:, i] for i in (rcol, gcol, bcol)], 1)
        else:
            end = "<" if fmt == "binary_little_endian" else ">"
            dt = np.dtype([(nm, end + t) for nm, t in props])
            a = np.frombuffer(fh.read(dt.itemsize * n), dtype=dt, count=n)
            xyz = np.stack([a["x"], a["y"], a["z"]], 1).astype(float)
            rnm, gnm, bnm = props[rcol][0], props[gcol][0], props[bcol][0]
            rgb = np.stack([a[rnm], a[gnm], a[bnm]], 1).astype(float)
    if rgb.max() <= 1.0:
        rgb *= 255.0
    keep = np.isfinite(xyz).all(1) & np.isfinite(rgb).all(1)
    return xyz[keep], rgb[keep]


# ------------------------------------------------------------------ ground points per cell
def densest_cell_keep(xyz, x0, y0, G, binw, min_pts):
    """(ix, iy, keep_mask) with the densest-height rule: per cell the histogram-mode z bin, points in it."""
    nx = int(np.ceil((xyz[:, 0].max() - x0) / G)) + 1
    ny = int(np.ceil((xyz[:, 1].max() - y0) / G)) + 1
    ix = np.floor((xyz[:, 0] - x0) / G).astype(np.int64)
    iy = np.floor((xyz[:, 1] - y0) / G).astype(np.int64)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    keep = np.zeros(len(xyz), bool)
    order = np.lexsort((iy[ok], ix[ok]))
    io = np.flatnonzero(ok)[order]
    key = ix[io] * (ny + 2) + iy[io]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)]
    for s, e in zip(starts, ends):
        if e - s < min_pts:
            continue
        idx = io[s:e]
        zz = xyz[idx, 2]
        edges = np.arange(zz.min() - binw, zz.max() + 2 * binw, binw)
        h, ed = np.histogram(zz, edges)
        z0 = ed[h.argmax()] + binw / 2
        keep[idx[np.abs(zz - z0) <= binw]] = True
    return ix, iy, keep, nx, ny


def ground_cell_keep(xyz, gz, band):
    """Points inside the band around each ground cell's densest height (terrain_ground's ground.npz)."""
    x0, y0, G, E = float(gz["x0"]), float(gz["y0"]), float(gz["G"]), gz["E"]
    ny, nx = E.shape
    ix = np.floor((xyz[:, 0] - x0) / G).astype(np.int64)
    iy = np.floor((xyz[:, 1] - y0) / G).astype(np.int64)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    keep = np.zeros(len(xyz), bool)
    e = E[np.clip(iy, 0, ny - 1), np.clip(ix, 0, nx - 1)]
    keep[ok] = np.isfinite(e[ok]) & (np.abs(xyz[ok, 2] - e[ok]) <= band)
    return ix, iy, keep, nx, ny


# ------------------------------------------------------------------ per-cell stats
def cell_stats(ix, iy, xyz, rgb, nx, ny, min_pts):
    """median rgb (uint8), texture (mean per-channel std), plane normal, npts per cell."""
    npts = np.zeros((ny, nx), np.int32)
    cell_rgb = np.zeros((ny, nx, 3), np.uint8)
    tex = np.full((ny, nx), np.nan)
    normals = np.full((ny, nx, 3), np.nan, np.float32)
    key = ix * ny + iy
    order = np.argsort(key)
    key, order = key[order], order
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)]
    for s, e in zip(starts, ends):
        idx = order[s:e]
        k = key[s]
        iy_k, ix_k = k % ny, k // ny          # key = ix * ny + iy
        if e - s < min_pts:
            continue
        npts[iy_k, ix_k] = e - s
        cell_rgb[iy_k, ix_k] = np.median(rgb[idx], 0).astype(np.uint8)
        tex[iy_k, ix_k] = float(rgb[idx].std(0).mean())
        p = xyz[idx]
        c = p.mean(0)
        d = p - c
        A = d.T @ d + 1e-9 * np.eye(3)
        try:
            coef = np.linalg.solve(A, d.T @ (p[:, 2] - c[2]))
            nrm = np.array([-coef[0], -coef[1], 1.0])
            normals[iy_k, ix_k] = (nrm / np.linalg.norm(nrm)).astype(np.float32)
        except np.linalg.LinAlgError:
            pass
    return npts, cell_rgb, tex, normals


# ------------------------------------------------------------------ shade normalisation (global rule)
_LUM = np.array([0.2126, 0.7152, 0.0722])


def shade_normalise(cell_rgb, have, radius, pct, gain_cap):
    """Lift shadowed cells toward their neighbourhood's lit level; one rule for the whole scene.

    Shade only darkens (retinex-style bright-reference assumption), so the lit estimate of a cell is
    the masked --shade-pct percentile of the ground cells' linear luminance within --shade-radius
    cells (auto: 1/40 of the grid's long side, min 3 - shadow features scale with the scene). The
    gain is clip(ref/Y, 1, --shade-gain): it never darkens, so flat lighting and a genuinely dark
    material inside one large area stay untouched - only cells darker than their neighbourhood are
    lifted, up to the cap. No-data cells stay black and are never classified.
    """
    rgb = cell_rgb.astype(float) / 255.0
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    Y = lin @ _LUM
    hi = ndimage.percentile_filter(np.where(have, Y, -1.0), pct, size=2 * int(radius) + 1)
    gain = np.clip(hi / np.maximum(Y, 1e-4), 1.0, gain_cap)
    lin_n = np.clip(lin * gain[..., None], 0.0, 1.0)
    s = np.where(lin_n <= 0.0031308, 12.92 * lin_n, 1.055 * lin_n ** (1 / 2.4) - 0.055)
    return (np.clip(s, 0.0, 1.0) * 255.0).astype(np.uint8)


# ------------------------------------------------------------------ k-means (seeded, numpy only)
def kmeans(X, k, seed, iters=30):
    rng = np.random.default_rng(seed)
    cents = [X[rng.integers(len(X))]]
    for _ in range(k - 1):
        d = np.min(np.stack([((X - c) ** 2).sum(1) for c in cents]), 0)
        p = d / max(d.sum(), 1e-12)
        cents.append(X[rng.choice(len(X), p=p)])
    C = np.array(cents)
    for _ in range(iters):
        dist = np.stack([((X - c) ** 2).sum(1) for c in C], 1)
        lab = dist.argmin(1)
        newC = np.stack([X[lab == j].mean(0) if (lab == j).any() else C[j] for j in range(len(C))])
        if np.allclose(newC, C, atol=1e-6):
            C = newC
            break
        C = newC
    return lab, C


DEFAULT_RULES = {
    "grass": {"a_max": -6.0, "exg_min": 0.04},
    "asphalt": {"l_max": 38.0},
    "soil": {"b_min": 10.0, "tex_min": 4.0},
    "paving": {"b_min": 8.0},
    "concrete": {"l_min": 55.0, "tex_max": 10.0},
    "gravel": {"tex_min": 10.0},
}


def name_clusters(C, tex_c, rules, min_share, n_cells):
    """-> (name per cluster, keep bool). Priority order; unnamed or too small -> unclassified."""
    names, keep = [], []
    for j in range(len(C)):
        L, a, b = (float(v) * 25.0 for v in C[j, :3])   # features were scaled by /25 for k-means
        t = tex_c[j]
        name, ok = "unclassified", True
        # chroma classes first: warm ground is soil/paving even where shadow left it dark, so the
        # brightness rule (asphalt) cannot eat a warm material; then neutral dark -> asphalt,
        # neutral bright -> concrete, rough -> gravel.
        if a <= rules["grass"]["a_max"] and exg(C_rgb((L, a, b))) >= rules["grass"]["exg_min"]:
            name = "grass"
        elif b >= rules["soil"]["b_min"] and t >= rules["soil"]["tex_min"]:
            name = "soil"
        elif b >= rules["paving"]["b_min"]:
            name = "paving"
        elif L <= rules["asphalt"]["l_max"]:
            name = "asphalt"
        elif L >= rules["concrete"]["l_min"] and t <= rules["concrete"]["tex_max"]:
            name = "concrete"
        elif t >= rules["gravel"]["tex_min"]:
            name = "gravel"
        else:
            ok = False
        names.append(name)
        keep.append(ok)
    return names, keep


def C_rgb(lab):
    """approximate sRGB of a Lab triple (for the ExG test); Lab -> XYZ -> sRGB, D65."""
    fy = (lab[0] + 16.0) / 116.0
    fx = fy + lab[1] / 500.0
    fz = fy - lab[2] / 200.0
    e = 216.0 / 24389.0
    f = np.array([fx, fy, fz])
    t = np.where(f ** 3 > e, f ** 3, (f * 116.0 - 16.0) * 27.0 / 24389.0) * _WHITE
    m = np.linalg.inv(_SRGB_M)
    lin = np.clip(m @ t, 0.0, 1.0)
    s = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return (s * 255.0).tolist()


def majority_filter(labels, n_classes):
    """3x3 majority vote over classified cells; unclassified/no-data stay -1."""
    out = labels.copy()
    counts = np.zeros((n_classes, labels.shape[0], labels.shape[1]))
    for c in range(n_classes):
        counts[c] = ndimage.uniform_filter((labels == c).astype(np.float32), size=3)
    best = counts.argmax(0)
    any_cls = counts.max(0) > 0
    out[any_cls] = best[any_cls]
    return out


def _vote_fill(lab, mesh, heights, n_classes, radius, sigma_d, sigma_z):
    """Gaussian distance x DTM-height weighted vote of the labelled cells -> per-class scores."""
    ny, nx = lab.shape
    ys, xs = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    w = np.exp(-(ys ** 2 + xs ** 2) / (2 * sigma_d * sigma_d)).astype(np.float32)
    hmesh = np.where(mesh, heights, 0.0).astype(np.float32)
    # height weight as a lookup: dz quantised in units of sigma_z, exp(-i^2/2) per unit
    n_bin = 8                                          # |dz| beyond 8 sigma_z weights ~1e-14
    lut = np.exp(-(np.arange(-n_bin, n_bin + 1) ** 2) / 2.0).astype(np.float32)

    def shifted(a, dy, dx):
        out = np.zeros_like(a)
        y0, y1 = max(0, dy), min(ny, ny + dy)
        x0, x1 = max(0, dx), min(nx, nx + dx)
        out[y0:y1, x0:x1] = a[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
        return out

    scores = np.zeros((n_classes, ny, nx), np.float32)
    for c in range(n_classes):
        m = (lab == c) & mesh
        s = np.zeros((ny, nx), np.float32)
        for dy in range(-radius, radius + 1):
            row = w[dy + radius]
            for dx in range(-radius, radius + 1):
                ww = float(row[dx + radius])
                if ww < 1e-5:
                    continue
                sm = shifted(m, dy, dx)
                if sigma_z > 0:
                    dz = hmesh - shifted(hmesh, dy, dx)
                    idx = np.clip(np.rint(dz / sigma_z).astype(np.int32), -n_bin, n_bin) + n_bin
                    s += sm * (ww * lut[idx]).astype(np.float32)
                else:
                    s += sm * ww
        scores[c] = s
    return scores


def smooth_zone_map(labels, mesh, heights, n_classes, radius, sigma_d, sigma_z, min_area):
    """One scene-wide smooth zone map: vote fill + 3x3 majority + min-area ring pass.

    Starts from the measurement grid (`labels`, measured cells fixed), fills every covered cell with no
    class from the labelled cells within `radius` (weight = Gaussian distance x Gaussian DTM-height
    difference), then a 3x3 majority over all labelled cells cleans specks and borders, then every
    component under `min_area` cells takes the majority label of the ring of cells around it (2 cells
    wide, repeated until nothing is under the minimum). Returns the map; off-mesh cells stay -1.
    """
    ny, nx = labels.shape
    lab = np.where(mesh, labels, -1).astype(np.int16)
    scores = _vote_fill(lab, mesh, heights, n_classes, radius, sigma_d, sigma_z)
    lab[(lab < 0) & mesh] = scores.argmax(0)[(lab < 0) & mesh]
    counts = np.zeros((n_classes, ny, nx), np.float32)
    for c in range(n_classes):
        counts[c] = ndimage.uniform_filter((lab == c).astype(np.float32), size=3)
    best = counts.argmax(0)
    has = (lab >= 0) & mesh
    lab[has] = best[has]
    struct = np.ones((3, 3), int)
    for _ in range(3):
        weak = np.zeros((ny, nx), bool)
        for c in range(n_classes):
            comp, n = ndimage.label(lab == c, structure=struct)
            if n == 0:
                continue
            sizes = np.bincount(comp.ravel())
            small = np.flatnonzero(sizes[1:] < min_area) + 1
            if small.size:
                weak |= np.isin(comp, small) & mesh
        if not weak.any():
            break
        wcomp, wn = ndimage.label(weak, structure=struct)
        for cid in range(1, wn + 1):
            m = wcomp == cid
            ring = ndimage.binary_dilation(m, structure=np.ones((5, 5), int)) & ~weak & mesh & (lab >= 0)
            if not ring.any():
                continue
            cnts = np.array([np.count_nonzero(ring & (lab == c)) for c in range(n_classes)])
            lab[m] = cnts.argmax()
    return lab


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cloud", required=True, help="coloured cloud (.npz xyz+rgb, coloured .ply, .xyz/.csv 6 cols)")
    ap.add_argument("--ground", default="", help="360-terrain ground.npz: ground points within --band of E")
    ap.add_argument("--band", type=float, default=0.6, help="ground band around E (m); splat centres sit ~0.16 m above")
    ap.add_argument("--pts-per-cell", type=float, default=8.0)
    ap.add_argument("--cell-min", type=float, default=0.25)
    ap.add_argument("--cell-max", type=float, default=2.0)
    ap.add_argument("--bin", type=float, default=0.05)
    ap.add_argument("--min-pts", type=int, default=4)
    ap.add_argument("--k", type=int, default=6, help="clusters (default 6 = the six ground classes)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--min-share", type=float, default=0.03, help="clusters under this share stay unclassified")
    ap.add_argument("--shade-radius", type=int, default=0,
                    help="shade-lift window radius in cells; 0 = auto (1/40 of the grid's long side, min 3), "
                         "-1 disables the lift")
    ap.add_argument("--shade-pct", type=float, default=95.0, help="lit-reference percentile of the window")
    ap.add_argument("--shade-gain", type=float, default=2.5,
                    help="max shade-lift gain (shade rarely exceeds ~2-3x; more is albedo, not shade)")
    ap.add_argument("--dem", default="",
                    help="terrain stage dem.npz; with it every covered mesh cell with no class of its own "
                         "gets the nearest labelled cell's class (filled cells are marked inferred, not measured)")
    ap.add_argument("--fill-radius", type=int, default=0,
                    help="zone-map vote radius in cells; 0 = auto (1/32 of the grid's long side, min 6)")
    ap.add_argument("--fill-sigma-z", type=float, default=1.0,
                    help="zone-map vote DTM-height sigma in m (0 disables the height weight)")
    ap.add_argument("--min-zone-area", type=int, default=0,
                    help="zone-map minimum zone size in cells; 0 = auto (2/10000 of the mesh cells, min 16)")
    ap.add_argument("--rules", default="", help="JSON overriding DEFAULT_RULES")
    ap.add_argument("--out", required=True, help="zones.npz")
    ap.add_argument("--json", default="", help="zones.json (default: <out>.json)")
    a = ap.parse_args(argv)

    xyz, rgb = load_colored(a.cloud)
    if len(xyz) < 500:
        print(f"terrain_materials_classify: only {len(xyz)} points")
        return 1
    gz = np.load(a.ground) if a.ground else None
    if gz is not None:
        ix, iy, keep, nx, ny = ground_cell_keep(xyz, gz, a.band)
        x0, y0, G = float(gz["x0"]), float(gz["y0"]), float(gz["G"])
    else:
        lo = np.percentile(xyz, 0.5, axis=0)
        hi = np.percentile(xyz, 99.5, axis=0)
        x0, y0 = float(lo[0]), float(lo[1])
        area = max((hi[0] - lo[0]) * (hi[1] - lo[1]), 1.0)
        G = float(np.clip(np.sqrt(a.pts_per_cell / max(len(xyz) / area, 1e-9)), a.cell_min, a.cell_max))
        ix, iy, keep, nx, ny = densest_cell_keep(xyz, x0, y0, G, a.bin, a.min_pts)
    n_ground = int(keep.sum())
    if n_ground < 100:
        print(f"terrain_materials_classify: only {n_ground} ground points; check --ground/--band")
        return 1
    npts, cell_rgb, tex, normals = cell_stats(ix[keep], iy[keep], xyz[keep], rgb[keep], nx, ny, a.min_pts)
    have = npts >= a.min_pts
    if have.sum() < 50:
        print(f"terrain_materials_classify: only {int(have.sum())} cells with ground colour")
        return 1

    radius = a.shade_radius if a.shade_radius > 0 else max(3, int(round(max(nx, ny) / 40.0)))
    if radius > 0:
        cell_rgb_n = shade_normalise(cell_rgb, have, radius, a.shade_pct, a.shade_gain)
    else:
        cell_rgb_n = cell_rgb
    lab_c = srgb_to_lab(cell_rgb_n[have].astype(float))
    feats = np.column_stack([lab_c[:, 0] / 25.0, lab_c[:, 1] / 25.0, lab_c[:, 2] / 25.0,
                             np.log1p(tex[have] * 4.0)])
    k = min(a.k, int(have.sum()))
    clab, cents = kmeans(feats, k, a.seed)
    rules = dict(DEFAULT_RULES)
    if a.rules:
        rules.update(json.loads(open(a.rules, encoding="utf-8").read()))
    tex_c = np.array([tex[have][clab == j].mean() if (clab == j).any() else 0.0 for j in range(k)])
    names, keep_c = name_clusters(cents, tex_c, rules, a.min_share, int(have.sum()))
    sizes = np.bincount(clab, minlength=k)
    share = sizes / max(int(have.sum()), 1)
    labels = np.full((ny, nx), -1, np.int16)
    class_names = []
    for j in range(k):
        if not keep_c[j] or share[j] < a.min_share:
            continue
        nm = names[j]
        if nm not in class_names:
            class_names.append(nm)
        labels[have] = np.where(clab == j, class_names.index(nm), labels[have])
    if not class_names:
        print("terrain_materials_classify: every cluster stayed unclassified (raise --min-share? lower --k)")
        return 1
    labels = majority_filter(labels, len(class_names))

    # Coverage fill (one general rule, scene-wide): every covered cell of the terrain mesh with no class
    # of its own gets the class of its nearest labelled cell. The cells the fill adds are marked inferred -
    # they carry no ground data of their own, so the measure step never samples them and the fill cannot
    # shift a measured colour (measurement keeps using the cells it used before the fill).
    mesh_cells = ny * nx
    pre = labels >= 0
    dem = None
    if a.dem:
        dem = np.load(a.dem)
        dx0, dy0, dG = float(dem["x0"]), float(dem["y0"]), float(dem["G"])
        if max(abs(dx0 - x0), abs(dy0 - y0), abs(dG - G)) > 1e-3:
            raise SystemExit(f"terrain_materials_classify: dem grid ({dx0}, {dy0}, {dG}) != zones grid "
                             f"({x0}, {y0}, {G}); the DTM and the zones must share one grid")
        mesh = dem["covered"] if "covered" in dem.files else np.isfinite(dem["dem"])
        mesh_cells = int(mesh.sum())
        if pre.any():
            _, (niy, nix) = ndimage.distance_transform_edt(~pre, return_indices=True)
            targets = (labels < 0) & mesh
            labels[targets] = labels[niy[targets], nix[targets]]
    inferred = (labels >= 0) & ~pre      # cells the coverage fill added: never measured
    n_measured = int((labels >= 0).sum()) - int(inferred.sum())

    # Zone map (one general rule, scene-wide): the measurement grid alone is speckled, so the renders get
    # one smooth contiguous map - vote fill + 3x3 majority + min-area ring pass over the mesh. Measurement
    # keeps sampling `labels` (measured cells fixed, inferred excluded), so the map never feeds a
    # measured colour; without --dem the map is the measurement grid itself.
    zone_stats, fill_radius, fill_min_area = None, 0, 0
    if dem is not None:
        fill_radius = a.fill_radius if a.fill_radius > 0 else max(6, int(round(max(nx, ny) / 32.0)))
        fill_min_area = a.min_zone_area if a.min_zone_area > 0 else max(16, int(round(mesh_cells * 0.0002)))
        heights = dem["dem"] if "dem" in dem.files else np.zeros((ny, nx), np.float32)
        meas = np.where((labels >= 0) & ~inferred, labels, -1).astype(np.int16)   # measured grid only:
        # the vote must not see the nearest-neighbour fill above, or the map reproduces its shards
        zmap = smooth_zone_map(meas, mesh, heights, len(class_names), fill_radius, fill_radius / 3.0,
                               a.fill_sigma_z, fill_min_area)
        zone_stats = {}
        for ci, nm in enumerate(class_names):
            comp, n = ndimage.label(zmap == ci, structure=np.ones((3, 3), int))
            sizes = np.bincount(comp.ravel())[1:] if n else np.array([0], np.int64)
            zone_stats[nm] = {"zones": int(n), "min_cells": int(sizes.min()) if n else 0}
        zone_stats["total_zones"] = sum(zone_stats[nm]["zones"] for nm in class_names)
    else:
        zmap = labels

    stats = {}
    for ci, nm in enumerate(class_names):
        m = (labels == ci) & have          # stats over cells with ground data only; the majority
        # filter may spread a label into no-data cells for a contiguous zone map
        stats[nm] = {"n_cells": int(m.sum()),
                     "share": round(float(m.sum()) / max(int((have & (labels >= 0)).sum()), 1), 3),
                     "cloud_srgb": [int(v) for v in np.median(cell_rgb[m].reshape(-1, 3), 0)],
                     "centroid_lab": [round(float(v), 1) for v in srgb_to_lab(np.median(cell_rgb[m].reshape(-1, 3), 0)[None, :])[0]]}
    meta = {"cloud": a.cloud, "ground": a.ground, "band": a.band, "G": round(G, 3), "k": a.k, "seed": a.seed,
            "min_share": a.min_share, "shade_radius": radius, "shade_pct": a.shade_pct,
            "shade_gain": a.shade_gain,
            "ground_points": n_ground, "classified_cells": int((labels >= 0).sum()),
            "unclassified_cells": int(((labels == -1) & have).sum()),
            "mesh_cells": mesh_cells, "measured_cells": n_measured, "inferred_cells": int(inferred.sum()),
            "coverage": round(int((labels >= 0).sum()) / max(mesh_cells, 1), 3)}
    if zone_stats:
        meta["zones"] = zone_stats
        meta["zone_fill"] = {"radius": fill_radius, "sigma_z": a.fill_sigma_z,
                             "min_zone_area": fill_min_area}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, x0=x0, y0=y0, G=G, labels=labels, inferred=inferred, zmap=zmap,
                        normals=normals, npts=npts, cell_rgb=cell_rgb, cell_rgb_norm=cell_rgb_n)
    jpath = a.json or (os.path.splitext(a.out)[0] + ".json")
    with open(jpath, "w", encoding="utf-8") as fh:
        json.dump({"classes": class_names, "stats": stats, "meta": meta}, fh, indent=1)
    print(f"terrain_materials_classify: {n_ground} ground points, {int((labels >= 0).sum())} classified cells "
          f"of {ny * nx}, {int(((labels == -1) & have).sum())} unclassified -> {a.out}")
    print(f"terrain_materials_classify: coverage {n_measured} measured + {int(inferred.sum())} inferred "
          f"of {mesh_cells} mesh cells ({int((labels >= 0).sum()) / max(mesh_cells, 1):.0%})")
    if zone_stats:
        print(f"terrain_materials_classify: zone map {zone_stats['total_zones']} zones, smallest "
              f"{min(zone_stats[nm]['min_cells'] for nm in class_names)} cells "
              f"(fill radius {fill_radius}, min area {fill_min_area})")
    for nm in class_names:
        s = stats[nm]
        print(f"  {nm:<14} {s['n_cells']:>6} cells ({s['share']:.0%})  cloud sRGB {s['cloud_srgb']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())