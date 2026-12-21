#!/usr/bin/env python3
"""structure_card.py - the structure card of one object, from the point cloud, BEFORE any modelling (CPU only).

    structure_card.py --cloud raw/reconstruction/points.ply --box x0,y0,x1,y1 --id b01 --out wiki/b01/structure.json
                      [--align world_align.json] [--box-order xyxy|xxyy] [--ground-z Z] [--min-opacity 0.1]
                      [--scale-source gps|reference --scale-residual R] [--review pending|approved]
    structure_card.py --approve wiki/b01/structure.json [--by NAME]       # the human review step

What it does (domain "building")
  1. crop: streams the cloud in chunks (memmap; the whole scene is never in RAM) and keeps the points inside the
     building's box (+ --pad). 3DGS splat PLYs are filtered by opacity, --align maps a training frame to the world.
  2. ground: the densest low level in the box (the outline-fit ground rule), unless --ground-z is given.
  3. roof surface: per --cell the top points (within --top-band of the cell's high percentile) above ground +
     --min-roof-h; facade points stay for step 6.
  4. planes: sequential RANSAC with local seeds (Fischler & Bolles 1981; Schnabel, Wahl & Klein 2007, CGF 26(2)),
     least-squares refit. A hypothesis is scored only on cells with a normal within --normal-deg
     (Xu, Jiang, Shan, Zhang & Li 2016, Remote Sensing 8(1):5). A cell with no normal does not vote.
     When the median occupied cell holds fewer than 6 points, that normal comes from the 6 nearest
     neighbours instead, with the same RMS gate. The inlier distance stays --ransac-thr.
     The winning plane then keeps every point within the distance threshold, so the eave is not dropped.
     Patches merge when each lies on the other's plane. Open3D's segment_plane is not needed.
  5. roof graph: patches that touch on the grid are adjacent; each edge is typed from the planes' intersection line
     and both planes' slope: ridge (level, both fall away), valley (level, both rise away), hip (inclined, convex),
     valley (inclined, concave), step (heights jump at the shared boundary). This is the roof topology graph of
     Verma, Kumar & Hsu 2006 ("3D building detection and modeling from aerial LIDAR data", CVPR) and the target
     graphs of Oude Elberink & Vosselman 2009 ("Building reconstruction by target based graph matching on
     incomplete laser data", Sensors 9(8)); error patterns as in Xiong et al. 2014 (ISPRS J. 93).
  6. volumes: patches joined by ridge/hip/valley edges are one volume (steps split volumes). Roof type per volume:
     flat (all planes level), shed (one sloped plane; an outshot when it leans against a higher volume), gable (two
     planes, one ridge), hip (two trapezoids + two triangles: a ridge and hips). A valley, three planes, more than
     four, or mixed flat + sloped is an L/T plan or something the kit cannot build: kit null = needs-review.
     Footprint, ridge direction, eave/ridge heights and overhangs come from the roof and the facade points.

Out: structure.json, a generic schema (360-outline-fit/references/structure-card.md):
  {schema, domain, id, scale {source, residual, confidence}, up, ground_z, review {status, by, at},
   parts [{id, kit, params, parent, joint, symmetry, fit {inlier_rms, uncovered, ...}}], graph {...}, needs_review}
params hold only numbers the kit accepts (metres, degrees); a part with kit null needs review.
Exit 0 = card written (even with needs-review parts), 1 = no roof found, 2 = bad input. numpy + scipy.
"""
import argparse
import datetime
import json
import math
import os
import re
import sys

import numpy as np
from scipy import ndimage

SCHEMA = "structure-card/1"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = dict(cell=0.5, pad=1.0, min_roof_h=2.0, top_band=0.6, ransac_thr=0.12, ransac_iter=400, min_plane_pts=40,
                max_planes=12, flat_deg=5.0, max_slope_deg=70.0, normal_deg=12.0, normal_rms=0.05, merge_deg=15.0, merge_off=0.25,
                merge_gap=2.0, step_m=0.35,
                level_deg=10.0, wall_band=0.4, default_overhang=0.35, slab=0.15, min_part_m2=6.0, oppose_gap=2.0, min_explained=0.6, seed=0)


# ----------------------------------------------------------------------------- cloud crop (bounded RAM)
def _ply_header(path):
    with open(path, "rb") as fh:
        if fh.readline().strip() != b"ply":
            raise ValueError(f"{path}: not a PLY file")
        fmt, n, props, in_vertex = None, 0, [], False
        while True:
            ln = fh.readline().decode("ascii", "replace").strip()
            if ln.startswith("format"):
                fmt = ln.split()[1]
            elif ln.startswith("element"):
                in_vertex = ln.split()[1] == "vertex"
                if in_vertex:
                    n = int(ln.split()[2])
            elif ln.startswith("property") and in_vertex:
                t = ln.split()
                props.append((t[2], t[1]))
            elif ln == "end_header":
                return fmt, n, props, fh.tell()


_TYPES = {"char": "i1", "uchar": "u1", "int8": "i1", "uint8": "u1", "short": "<i2", "ushort": "<u2", "int16": "<i2",
          "uint16": "<u2", "int": "<i4", "uint": "<u4", "int32": "<i4", "uint32": "<u4", "float": "<f4",
          "float32": "<f4", "double": "<f8", "float64": "<f8"}


def crop_cloud(path, box, align=None, min_opacity=0.1, chunk=1_000_000):
    """points (N,3) inside box (x0,y0,x1,y1) in the world frame. A binary PLY is read through a memmap chunk by
    chunk, so a multi-GB splat never sits in RAM; other formats go through pflib.load_points."""
    x0, y0, x1, y1 = box
    M = None if align is None else np.asarray(align, float)
    out = []
    if path.lower().endswith(".ply"):
        fmt, n, props, off = _ply_header(path)
        if fmt == "binary_little_endian":
            dt = np.dtype([(nm, _TYPES[t]) for nm, t in props])
            data = np.memmap(path, dtype=dt, mode="r", offset=off, shape=(n,))
            names = [p[0] for p in props]
            for s in range(0, n, chunk):
                d = data[s:s + chunk]
                P = np.stack([d["x"], d["y"], d["z"]], 1).astype(np.float64)
                if "opacity" in names:
                    P = P[1.0 / (1.0 + np.exp(-d["opacity"].astype(np.float64))) >= min_opacity]
                if M is not None:
                    P = P @ M[:3, :3].T + M[:3, 3]
                keep = (P[:, 0] >= x0) & (P[:, 0] <= x1) & (P[:, 1] >= y0) & (P[:, 1] <= y1)
                out.append(P[keep])
            return np.concatenate(out) if out else np.zeros((0, 3))
    sys.path.insert(0, HERE)
    from pflib import load_points
    P = load_points(path)
    if M is not None:
        P = P @ M[:3, :3].T + M[:3, 3]
    keep = (P[:, 0] >= x0) & (P[:, 0] <= x1) & (P[:, 1] >= y0) & (P[:, 1] <= y1)
    return P[keep]


def ground_level(P, binw=0.1):
    """densest low level (the outline-fit ground rule): the lowest height-histogram peak holding at least a third
    of the highest peak's points. Stray points far below the ground (common in splats) are too sparse to count."""
    z = P[:, 2]
    lo, hi = np.percentile(z, 0.5), np.percentile(z, 99.5)
    h, ed = np.histogram(z, np.arange(lo - binw, hi + 2 * binw, binw))
    h = ndimage.uniform_filter1d(h.astype(float), 3)
    strong = np.flatnonzero(h >= h.max() / 3.0)
    k = int(strong[0])
    while k + 1 < len(h) and h[k + 1] >= h[k]:                  # climb to the top of that peak
        k += 1
    return float((ed[k] + ed[k + 1]) / 2)


# ----------------------------------------------------------------------------- roof surface + planes
def top_points(P, ground, o):
    """per grid cell the points near the cell's high percentile and above ground + min_roof_h (the roof skin)."""
    R = P[P[:, 2] > ground + o["min_roof_h"]]
    if not len(R):
        return R
    ij = np.floor(R[:, :2] / o["cell"]).astype(np.int64)
    key = ij[:, 0] * 1_000_003 + ij[:, 1]
    order = np.argsort(key)
    R, key = R[order], key[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    keep = np.zeros(len(R), bool)
    for s, e in zip(starts, np.r_[starts[1:], len(R)]):
        hi = np.percentile(R[s:e, 2], 90)
        keep[s:e] = R[s:e, 2] >= hi - o["top_band"]
    return R[keep]


def fit_plane(Q):
    c = Q.mean(0)
    _, _, vt = np.linalg.svd(Q - c, full_matrices=False)
    n = vt[2]
    if n[2] < 0:
        n = -n
    return n, -float(n @ c)


def tilt_deg(n):
    return math.degrees(math.acos(min(1.0, abs(float(n[2])))))


def grid_components(Q, cell):
    """connected components of the points' grid cells -> label per point."""
    ij = np.floor(Q[:, :2] / cell).astype(np.int64)
    lo = ij.min(0)
    ij -= lo
    occ = np.zeros(tuple(ij.max(0) + 1), bool)
    occ[ij[:, 0], ij[:, 1]] = True
    lab, n = ndimage.label(occ, structure=np.ones((3, 3)))
    return lab[ij[:, 0], ij[:, 1]], n


def cell_normals(Q, cell, planar_rms):
    """upward normal per point from its grid cell. NaN when the cell is too small, a line, or not one plane.

    A ridge cell holds two slopes, so its normal must not vote. Schnabel, Wahl and Klein 2007 accept a plane
    only when its normal agrees with the support; Xu, Jiang, Shan, Zhang and Li 2016 (Remote Sensing 8(1):5,
    CC BY) write the same hard test as distance and normal angle together. Their weight functions are not used.
    """
    ij = np.floor(Q[:, :2] / cell).astype(np.int64)
    order = np.lexsort((ij[:, 1], ij[:, 0]))
    ij_s = ij[order]
    starts = np.flatnonzero(np.r_[True, np.any(ij_s[1:] != ij_s[:-1], axis=1)])
    ends = np.r_[starts[1:], len(Q)]
    cn = np.full((len(Q), 3), np.nan)
    for s, e in zip(starts, ends):
        sel = order[s:e]
        if len(sel) < 6:
            continue
        pts = Q[sel]
        c = pts.mean(0)
        _, sv, vt = np.linalg.svd(pts - c, full_matrices=False)
        if sv[1] < 0.05:                                     # a line: the normal is not observable
            continue
        n = vt[2]
        if n[2] < 0:
            n = -n
        if np.sqrt(np.mean((pts @ n - float(n @ c)) ** 2)) > planar_rms:
            continue
        cn[sel] = n
    return cn


def median_cell_count(Q, cell):
    """median number of points in an occupied plan cell. Empty cells are not counted."""
    if not len(Q):
        return 0.0
    ij = np.floor(Q[:, :2] / cell).astype(np.int64)
    _, counts = np.unique(ij, axis=0, return_counts=True)
    return float(np.median(counts))


def median_spacing(Q):
    """median plan distance to the nearest other point. 0 when the points coincide."""
    if len(Q) < 2:
        return 0.0
    from scipy.spatial import cKDTree
    dist, _ = cKDTree(Q[:, :2]).query(Q[:, :2], k=2)
    return float(np.median(dist[:, 1]))


def hull_area(xy):
    """area of the plan convex hull. 0 when the points do not span an area.

    SciPy's ConvexHull.volume is the area in 2D. A line or a duplicate set has no hull.
    """
    if len(xy) < 3:
        return 0.0
    from scipy.spatial import ConvexHull
    try:
        return float(ConvexHull(np.asarray(xy, float)).volume)
    except Exception:
        return 0.0


def support_floor(Q, o):
    """inlier floor. A dense cloud keeps min_plane_pts. A sparse one uses the count those
    points would be at the density where one cell first holds 6, and never goes below 6.

    λ_cell = 6 / cell² is that density. A hull that does not span an area keeps the dense floor,
    so a line cannot lower it.
    """
    area = hull_area(Q[:, :2])
    if area <= 0.0:
        return int(o["min_plane_pts"])
    lam = len(Q) / area
    lam_cell = 6.0 / (o["cell"] ** 2)
    scaled = int(math.ceil(o["min_plane_pts"] * lam / lam_cell))
    return int(min(o["min_plane_pts"], max(6, scaled)))


def knn_normals(Q, k, planar_rms):
    """upward normal per point from its k nearest neighbours, the point itself included.

    Same gates as cell_normals: under 6 points, a line, or RMS over planar_rms leaves a missing
    normal, and a missing normal does not vote. k is 6, the cell minimum. The query is SciPy's cKDTree.
    """
    cn = np.full((len(Q), 3), np.nan)
    if len(Q) < 6:
        return cn
    from scipy.spatial import cKDTree
    kk = min(int(k), len(Q))
    _, ix = cKDTree(Q).query(Q, k=kk)
    if kk == 1:
        ix = ix[:, None]
    for i in range(len(Q)):
        sel = np.unique(ix[i])
        if len(sel) < 6:
            continue
        pts = Q[sel]
        c = pts.mean(0)
        _, sv, vt = np.linalg.svd(pts - c, full_matrices=False)
        if sv[1] < 0.05:                                     # a line: the normal is not observable
            continue
        n = vt[2]
        if n[2] < 0:
            n = -n
        if np.sqrt(np.mean((pts @ n - float(n @ c)) ** 2)) > planar_rms:
            continue
        cn[i] = n
    return cn


def link_components(Q, radius):
    """component label per point (1..n) for plan neighbours within radius.

    radius is the 8-connected diagonal the dense grid already uses, widened to the sample spacing:
    two points one spacing apart stay one patch, and a wider gap still splits two roofs.
    """
    n = len(Q)
    parent = np.arange(n)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if n and radius > 0.0:
        from scipy.spatial import cKDTree
        for a, b in cKDTree(Q[:, :2]).query_pairs(float(radius)):
            ra, rb = find(int(a)), find(int(b))
            if ra != rb:
                parent[rb] = ra
    if not n:
        return np.zeros(0, int), 0
    lab = np.array([find(i) for i in range(n)])
    _, inv = np.unique(lab, return_inverse=True)
    return inv + 1, int(inv.max()) + 1


def with_normal(cn, idx, n, cos_thr):
    """points whose cell normal is known and within the angle gate.

    A missing normal is not a vote (Xu et al. 2016: distance and normal angle are both required).
    The eave is kept afterwards by the distance test, not here.
    """
    if not len(idx):
        return idx
    dots = cn[idx] @ (n / max(np.linalg.norm(n), 1e-12))
    known = np.isfinite(cn[idx, 0])
    return idx[known & (np.abs(dots) >= cos_thr)]


def ransac_planes(R, o, rng):
    """sequential RANSAC with local seeds -> list of (n, d, point indices). Each plane is cut to its largest
    connected patch on the grid, so one plane never spans two separate roofs."""
    cos_thr = math.cos(math.radians(o["normal_deg"]))
    left = np.arange(len(R))
    planes = []
    while len(left) >= o["min_plane_pts"] and len(planes) < o["max_planes"]:
        Q = R[left]
        if o.get("sparse"):
            cn = knn_normals(Q, 6, o["normal_rms"])             # the cell normal is undefined below 6 per cell
        else:
            cn = cell_normals(Q, o["cell"], o["normal_rms"])
        best = None                                                 # (score, normal, distance inliers)
        for _ in range(o["ransac_iter"]):
            s = rng.integers(len(Q))
            near = np.flatnonzero(np.abs(Q[:, :2] - Q[s, :2]).max(1) < 3.0)
            if len(near) < 3:
                continue
            tri = Q[rng.choice(near, 3, replace=False)]
            n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            nn = np.linalg.norm(n)
            if nn < 1e-9:
                continue
            n = n / nn
            if n[2] < 0:
                n = -n
            if tilt_deg(n) > o["max_slope_deg"]:
                continue
            dist_inl = np.flatnonzero(np.abs((Q - tri[0]) @ n) < o["ransac_thr"])
            score = len(with_normal(cn, dist_inl, n, cos_thr))       # a cell with no normal does not vote
            if best is None or score > best[0]:
                best = (score, n, dist_inl)
        if best is None or best[0] < o["min_plane_pts"]:
            break
        agree = with_normal(cn, best[2], best[1], cos_thr)
        n, d = fit_plane(Q[agree if len(agree) >= 3 else best[2]])
        inl = np.flatnonzero(np.abs(Q @ n + d) < o["ransac_thr"])    # the winning plane keeps every point on it
        if len(inl) < o["min_plane_pts"]:
            left = np.delete(left, best[2][: max(1, len(best[2]) // 10)])
            continue
        if o.get("sparse"):
            radius = max(o["cell"], float(o.get("link_spacing") or 0.0)) * math.sqrt(2.0)
            lab, nlab = link_components(Q[inl], radius)
        else:
            lab, nlab = grid_components(Q[inl], o["cell"])
        if nlab > 1:
            inl = inl[lab == np.bincount(lab)[1:].argmax() + 1]
        if len(inl) < o["min_plane_pts"]:
            left = np.delete(left, best[2][: max(1, len(best[2]) // 10)])
            continue
        n, d = fit_plane(Q[inl])
        if tilt_deg(n) > o["max_slope_deg"]:                    # a facade strip after the refit: not roof
            left = np.delete(left, inl)
            continue
        planes.append([n, d, left[inl]])
        left = np.delete(left, inl)
    return absorb_on_larger(R, drop_under(R, planes, o), o)


def absorb_on_larger(R, planes, o):
    """dissolve a plane whose points already lie on other planes, even when it is the larger one.

    A level eave ring can hold more points than any one slope, so a size order keeps it. Schnabel, Wahl and
    Klein 2007 (CGF 26(2)): a point within epsilon of a shape belongs to that shape. A level patch uses the
    step height as epsilon, because the ring and the wall top sit just outside the RANSAC band and a real
    flat, or a chimney, is further than a step. The target keeps the equation fit on its own consensus
    set: the loose band is not refit, or the eave pulls the slope flat. Dissolve only one way: the target
    plane's own points must not lie on the plane being removed. A hip end and a lean-to are sloped, so
    they keep the tight band. Their reference code is research-only and is not used.
    """
    changed = True
    while changed and len(planes) > 1:
        changed = False
        order = sorted(range(len(planes)), key=lambda i: len(planes[i][2]))
        for j in order:
            Q = R[planes[j][2]]
            nj, dj = planes[j][0], planes[j][1]
            thr = o["step_m"] if tilt_deg(nj) < o["flat_deg"] else o["ransac_thr"]
            safe = []
            for i in range(len(planes)):
                if i == j:
                    continue
                Pi = R[planes[i][2]]
                if float((np.abs(Pi @ nj + dj) < thr).mean()) >= 0.6:
                    continue                                 # mutual: same surface, or j cuts through i
                safe.append(i)
            if not safe:
                continue
            dist = np.column_stack([np.abs(Q @ planes[i][0] + planes[i][1]) for i in safe])
            nearest = dist.min(1)
            if float((nearest < thr).mean()) < 0.6:
                continue
            owners = dist.argmin(1)
            for k, i in enumerate(safe):
                take = np.flatnonzero((owners == k) & (nearest < thr))
                if not len(take):
                    continue
                idx = np.r_[planes[i][2], planes[j][2][take]]
                planes[i] = [planes[i][0], planes[i][1], idx]
            del planes[j]
            changed = True
            break
    return planes


def drop_under(R, planes, o):
    """a patch whose points sit under another, larger patch's plane inside that patch's extent (wall tops, the
    soffit side of an eave, a gutter) is not a roof face."""
    cell = o["cell"]
    cells = [set(map(tuple, np.floor(R[idx, :2] / cell).astype(np.int64))) for _, _, idx in planes]
    keep = []
    for i, (n, d, idx) in enumerate(planes):
        Q = R[idx]
        ij = np.floor(Q[:, :2] / cell).astype(np.int64)
        under = False
        for j, (n2, d2, idx2) in enumerate(planes):
            if j == i or len(idx2) <= len(idx):
                continue
            inside = np.array([(a, b) in cells[j]
                               for a, b in ij])                 # stacked under patch j: same plan cell
            if inside.mean() > 0.6 and np.median(plane_z(n2, d2, Q[inside, :2]) - Q[inside, 2]) > 0.3:
                under = True
                break
        if not under:
            keep.append([n, d, idx])
    return keep


def plane_z(n, d, xy):
    return -(n[0] * xy[..., 0] + n[1] * xy[..., 1] + d) / n[2]


# ----------------------------------------------------------------------------- roof graph
def label_grid(R, planes, cell):
    ij = np.floor(R[:, :2] / cell).astype(np.int64)
    lo = ij.min(0)
    shape = tuple(ij.max(0) - lo + 1)
    lab = np.full(shape, -1, np.int32)
    votes = {}
    for k, (_n, _d, idx) in enumerate(planes):
        for i, j in ij[idx] - lo:
            votes.setdefault((i, j), []).append(k)
    for (i, j), ks in votes.items():
        lab[i, j] = np.bincount(ks).argmax()
    return lab, lo


def edge_type(pa, pb, boundary_xy, o):
    """classify the shared boundary of two patches from their planes."""
    (na, da, ca), (nb, db, cb) = pa, pb
    za, zb = plane_z(na, da, boundary_xy), plane_z(nb, db, boundary_xy)
    if np.median(np.abs(za - zb)) > o["step_m"]:
        return "step"
    ta, tb = tilt_deg(na), tilt_deg(nb)
    if ta < o["flat_deg"] and tb < o["flat_deg"]:
        return "coplanar"
    line = np.cross(na, nb)
    if np.linalg.norm(line) < 1e-6:
        return "coplanar"
    line /= np.linalg.norm(line)
    # convex (ridge/hip) when the upward normals lean apart: na·d > nb·d for d from centroid b to centroid a
    # (Hu, Miao and Hou 2021, Remote Sensing 13(10) 1946, F_con; Elberink and Vosselman 2009 label the same way).
    d = np.asarray(ca, float) - np.asarray(cb, float)
    convex = float(na @ d) > float(nb @ d)
    level = math.degrees(math.asin(min(1.0, abs(line[2])))) < o["level_deg"]
    if level:
        return "ridge" if convex else "valley"
    return "hip" if convex else "valley"


def roof_graph(R, planes, o, pair=True):
    cell = o["cell"]
    if o.get("sparse"):
        cell = max(cell, float(o.get("link_spacing") or 0.0))   # samples one spacing apart still share an edge
    lab, lo = label_grid(R, planes, cell)
    cents = [R[idx].mean(0) for _n, _d, idx in planes]
    pairs = {}
    for di, dj in ((1, 0), (0, 1)):
        a = lab[: lab.shape[0] - di, : lab.shape[1] - dj]
        b = lab[di:, dj:]
        m = (a >= 0) & (b >= 0) & (a != b)
        for (i, j) in zip(*np.nonzero(m)):
            k = tuple(sorted((int(a[i, j]), int(b[i, j]))))
            xy = (np.array([i + lo[0], j + lo[1]]) + 0.5 + 0.5 * np.array([di, dj])) * cell
            pairs.setdefault(k, []).append(xy)
    edges = []
    for (a, b), xy in pairs.items():
        if len(xy) < 2:
            continue
        t = edge_type((planes[a][0], planes[a][1], cents[a]), (planes[b][0], planes[b][1], cents[b]),
                      np.array(xy), o)
        edges.append({"a": a, "b": b, "type": t, "length_m": round(len(xy) * cell, 2)})
    if pair:
        edges = ridge_pairs(R, planes, edges, o)
    return edges


def ridge_pairs(R, planes, edges, o):
    """two sloped planes that face opposite ways and whose top edges both reach their (level) intersection line
    are one ridge, even where the grid boundary between them is noisy or missing (a side the drone saw less)."""
    have = {(e["a"], e["b"]) for e in edges if e["type"] != "step"}
    out = [e for e in edges if not (e["type"] == "step" and ridge_ok(R, planes, e["a"], e["b"], o))]
    for a in range(len(planes)):
        for b in range(a + 1, len(planes)):
            if (a, b) in have or any(e["a"] == a and e["b"] == b for e in out):
                continue
            if ridge_ok(R, planes, a, b, o):
                out.append({"a": a, "b": b, "type": "ridge", "length_m": None, "paired": True})
    for e in out:
        if e["type"] == "step" and ridge_ok(R, planes, e["a"], e["b"], o):
            e["type"] = "ridge"
    return out


def ridge_ok(R, planes, a, b, o, tol=0.4):
    (na, da, ia), (nb, db, ib) = planes[a], planes[b]
    if tilt_deg(na) < o["flat_deg"] or tilt_deg(nb) < o["flat_deg"]:
        return False
    ha, hb = na[:2] / (np.linalg.norm(na[:2]) + 1e-12), nb[:2] / (np.linalg.norm(nb[:2]) + 1e-12)
    if ha @ hb > -0.94:                                          # not facing opposite ways (> ~20 deg off)
        return False
    line = np.cross(na, nb)
    if math.degrees(math.asin(min(1.0, abs(line[2]) / np.linalg.norm(line)))) > o["level_deg"]:
        return False
    span = float(o.get("link_spacing") or 0.0)
    if span > 0.0:
        # one sample off the ridge misses it by tan(pitch) * spacing; the points still sit in the inlier band
        pitch = max(tilt_deg(na), tilt_deg(nb))
        tol = max(tol, math.tan(math.radians(pitch)) * span + o["ransac_thr"])
    for idx in (ia, ib):
        Q = R[idx]
        top = Q[Q[:, 2] >= np.percentile(Q[:, 2], 95)]
        zl = plane_z(na, da, top[:, :2])                          # on the line both planes share this height
        zm = plane_z(nb, db, top[:, :2])
        if np.median(np.abs(zl - zm)) > tol:
            return False
    return True


def merge_coplanar(R, planes, o):
    """adjacent patches that are one surface become one.

    The normal of a small patch wanders, so the gate is the median point-to-plane distance each way
    (Rabbani, van den Heuvel and Vosselman 2006: over-segmentation is joined by a smoothness residual),
    with merge_deg only as a cap under a real hip or a lean-to. A shallow gable diverges across its
    width, so the median keeps it two planes.
    """
    changed = True
    while changed and len(planes) > 1:
        changed = False
        cand = [(e["a"], e["b"]) for e in roof_graph(R, planes, o, pair=False)]
        cand += [(i, j) for i in range(len(planes)) for j in range(i + 1, len(planes))
                 if (i, j) not in cand and patch_gap(R, planes[i][2], planes[j][2]) <= o["merge_gap"]]
        for a, b in cand:
            na, nb = planes[a][0], planes[b][0]
            ang = math.degrees(math.acos(min(1.0, abs(float(na @ nb)))))
            if ang > o["merge_deg"]:
                continue
            on_b = np.abs(R[planes[a][2]] @ planes[b][0] + planes[b][1])
            on_a = np.abs(R[planes[b][2]] @ planes[a][0] + planes[a][1])
            if float(np.median(on_b)) > o["merge_off"] or float(np.median(on_a)) > o["merge_off"]:
                continue
            idx = np.r_[planes[a][2], planes[b][2]]
            n, d = fit_plane(R[idx])
            if np.sqrt(np.mean((R[idx] @ n + d) ** 2)) > o["merge_off"]:
                continue
            planes[a] = [n, d, idx]
            del planes[b]
            changed = True
            break
    return planes


def patch_gap(R, ia, ib):
    """smallest xy distance between two patches' bounding boxes (0 when they overlap)."""
    A, B = R[ia, :2], R[ib, :2]
    d = np.maximum(0.0, np.maximum(A.min(0) - B.max(0), B.min(0) - A.max(0)))
    return float(np.hypot(*d))


# ----------------------------------------------------------------------------- volumes -> kit parts
def components(nodes, edges, join=("ridge", "hip", "valley", "coplanar")):
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for e in edges:
        if e["type"] in join:
            parent[find(e["a"])] = find(e["b"])
    groups = {}
    for n in nodes:
        groups.setdefault(find(n), []).append(n)
    return sorted(groups.values(), key=lambda g: -len(g))


def frame_of(yaw):
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    return np.array([c, s]), np.array([-s, c])


def extent(XY, ax, ay, lo=2, hi=98):
    u, v = XY @ ax, XY @ ay
    return (np.percentile(u, lo), np.percentile(u, hi)), (np.percentile(v, lo), np.percentile(v, hi))


def min_area_yaw(XY):
    """yaw of the minimum-area bounding rectangle (rotating calipers over the hull directions, 1 deg grid)."""
    best = (1e18, 0.0)
    for yaw in range(0, 180):
        ax, ay = frame_of(yaw)
        (u0, u1), (v0, v1) = extent(XY, ax, ay)
        area = (u1 - u0) * (v1 - v0)
        if area < best[0]:
            best = (area, float(yaw))
    return best[1]


def volume_part(pid, R, P, planes, group, edges, ground, o):
    """one roof volume -> a card part {id, kit, params, fit, ...}."""
    idx = np.concatenate([planes[k][2] for k in group])
    XY = R[idx, :2]
    tilts = [tilt_deg(planes[k][0]) for k in group]
    sloped = [k for k, t in zip(group, tilts) if t >= o["flat_deg"]]
    inner = [e for e in edges if e["a"] in group and e["b"] in group]
    types = sorted(e["type"] for e in inner)
    resid = np.concatenate([R[planes[k][2]] @ planes[k][0] + planes[k][1] for k in group])
    fit = {"inlier_rms": round(float(np.sqrt(np.mean(resid ** 2))), 3), "planes": len(group),
           "plane_tilts_deg": [round(t, 1) for t in tilts], "edges": types, "points": int(len(idx))}
    kit, why, yaw = None, "", None
    apex = None
    if sloped and len(sloped) == len(group) and "valley" not in types and len(group) >= 3:
        # planes meeting at one point: a pyramid or an N-gon cone. Tested BEFORE the hip, because two opposite
        # pyramid facets pair as a level "ridge" through the apex (docs/research/roof-kit-primitives.md R1)
        apex = apex_test(R, planes, group, o)
    if not sloped:
        kit = "building.flat"
        yaw = min_area_yaw(XY)
    elif len(sloped) != len(group):
        why = "flat and sloped planes in one volume"
    elif "valley" in types:
        why = "valley: L/T plan or crossing roofs (not a kit shape)"
    elif apex is not None and apex.get("kit"):
        return apex_part(pid, R, P, planes, group, ground, o, apex, fit)
    elif apex is not None and apex.get("why") and not (len(group) == 4 and types.count("ridge") >= 1
                                                        and types.count("hip") >= 2):
        why = apex["why"]
    elif len(group) == 1:
        kit = "building.shed"
        n = planes[group[0]][0]
        up = np.array([-n[0] / n[2], -n[1] / n[2]])
        yaw = math.degrees(math.atan2(up[1], up[0])) - 90.0      # local +y = uphill (lean_to_house)
    elif len(group) == 2 and types.count("ridge") == 1:
        kit = "building.gable"
    elif len(group) == 4 and types.count("ridge") >= 1 and types.count("hip") >= 2:
        kit = "building.hip"
    else:
        why = f"{len(group)} planes with edges {types}: not a kit shape"
    if kit in ("building.gable", "building.hip"):
        e = next(e for e in inner if e["type"] == "ridge")
        line = np.cross(planes[e["a"]][0], planes[e["b"]][0])
        yaw = math.degrees(math.atan2(line[1], line[0])) % 180.0
        fit["pitch_pair_deg"] = [round(tilt_deg(planes[e["a"]][0]), 1), round(tilt_deg(planes[e["b"]][0]), 1)]
    if kit is None:
        fit.update(plan_region(R[idx]))
        part = {"id": pid, "kit": None, "params": {}, "parent": None, "joint": "rigid", "symmetry": [],
                "fit": dict(fit, needs_review=why)}
        return part
    ax, ay = frame_of(yaw)
    (u0, u1), (v0, v1) = extent(XY, ax, ay)
    cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
    centre = cu * ax + cv * ay
    roof_len, roof_wid = u1 - u0, v1 - v0
    # facade points under the roof edge give the wall footprint and so the overhangs
    W = P[(P[:, 2] > ground + o["wall_band"]) & (P[:, 2] < ground + o["min_roof_h"] - 0.2)]
    if len(W):
        u, v = W[:, :2] @ ax, W[:, :2] @ ay
        W = W[(u > u0 - 0.5) & (u < u1 + 0.5) & (v > v0 - 0.5) & (v < v1 + 0.5)]
    wall_ok = len(W) >= 50
    if wall_ok:
        (wu0, wu1), (wv0, wv1) = extent(W[:, :2], ax, ay, 5, 95)
        # walls are the footprint; a wall run reaching past the roof points (within reach) means the cloud missed the
        # roof edge, not that the walls are wrong. Beyond that reach the facade points belong to something else.
        reach = 2 * o["default_overhang"] + 1.0
        length = max(1.0, wu1 - wu0 if wu1 - wu0 <= roof_len + reach else roof_len)
        width = max(1.0, wv1 - wv0 if wv1 - wv0 <= roof_wid + reach else roof_wid)
    else:
        length = max(roof_len / 2, roof_len - 2 * o["default_overhang"])     # never negative on a small roof
        width = max(roof_wid / 2, roof_wid - 2 * o["default_overhang"])
    ov_side = max(0.0, (roof_wid - width) / 2)
    ov_end = max(0.0, (roof_len - length) / 2)
    zs = R[idx, 2]
    ridge_z, eave_z = float(np.percentile(zs, 98)), float(np.percentile(zs, 2))
    fit.update(ridge_z=round(ridge_z, 3), eave_z=round(eave_z, 3), roof_length=round(roof_len, 2),
               roof_width=round(roof_wid, 2), walls_seen=bool(wall_ok),
               uncovered=round(float(uncovered(R[idx], ax, ay, (u0, u1, v0, v1), o["cell"])), 3))
    params = {"cx": round(float(centre[0]), 3), "cy": round(float(centre[1]), 3), "yaw_deg": round(float(yaw), 2),
              "length": round(float(length), 3), "width": round(float(width), 3), "ground_z": round(ground, 3)}
    if kit == "building.flat":
        # roof top = plate + slab, no parapet: the builder is told both (roof-kit-primitives R3). A reviewer who sees
        # a parapet sets parapet_h and lowers wall_h by the same amount.
        params.update(wall_h=round(ridge_z - ground - o["slab"], 3), slab=o["slab"], parapet_h=0.0)
    else:
        pitch = float(np.mean([tilt_deg(planes[k][0]) for k in sloped][:2] if kit != "building.hip" else
                              [tilt_deg(planes[k][0]) for k in sloped]))
        t, th = math.tan(math.radians(pitch)), o["slab"] / math.cos(math.radians(pitch))
        over = ov_side if kit != "building.shed" else ov_side / 2
        params.update(pitch_deg=round(pitch, 2), eave_over=round(over, 3),
                      wall_h=round(eave_z + over * t - th - ground, 3))
        if kit == "building.gable":
            params["gable_over"] = round(ov_end, 3)
    return {"id": pid, "kit": kit, "params": params, "parent": None, "joint": "rigid", "symmetry": [], "fit": fit}


def uncovered(Q, ax, ay, rect, cell):
    """share of the roof rectangle's cells with no roof point (holes the planes do not explain)."""
    u0, u1, v0, v1 = rect
    nu, nv = max(1, int((u1 - u0) / cell)), max(1, int((v1 - v0) / cell))
    iu = np.clip(((Q[:, :2] @ ax - u0) / cell).astype(int), 0, nu - 1)
    iv = np.clip(((Q[:, :2] @ ay - v0) / cell).astype(int), 0, nv - 1)
    occ = np.zeros((nu, nv), bool)
    occ[iu, iv] = True
    return 1.0 - occ.mean()


# ----------------------------------------------------------------------------- apex and cap volumes
# docs/research/roof-kit-primitives.md, section 3 "Card". No new tuned numbers: the gates are the card's own
# inlier distance (ransac_thr), cell, min_explained, min_part_m2, default_overhang and wall_ok floor.
AZ_TOL = 20.0           # deg: opposite / regular facet directions (ridge_ok's cosine -0.94 is ~20 deg)
MAX_SIDES = 12          # beyond 12 a facet is < 30 deg wide and a sparse cloud cannot separate them: round fit
MIN_WALL_PTS = 50       # facade points that measure a wall (volume_part's wall_ok)
BULGE_MAX = 1.6         # onion: widest radius up to ~1.45 x the neck
MIN_WALL_H = 1.0        # a cap or apex roof with less wall under it is not a volume the kits build


def _hull(XY):
    """scipy ConvexHull of plan points (equations = unit outward normals + offsets), or None."""
    from scipy.spatial import ConvexHull
    try:
        return ConvexHull(np.asarray(XY, float))
    except Exception:  # noqa: BLE001  collinear or too few points
        return None


def _depth(h, p):
    """how far p lies inside the hull (negative outside)."""
    return float(-np.max(h.equations[:, :2] @ np.asarray(p, float)[:2] + h.equations[:, 2]))


def plan_region(Q, max_vertices=32):
    """fit.outline / fit.z_top of a part without kit numbers: the plan convex hull of its points and their
    98th-percentile height, so the outline fit can still select them (sil_ref.card_prisms)."""
    h = _hull(Q[:, :2]) if len(Q) >= 3 else None
    if h is None:
        return {}
    ring = Q[h.vertices, :2]
    if len(ring) > max_vertices:
        ring = ring[np.linspace(0, len(ring) - 1, max_vertices).round().astype(int)]
    return {"outline": [[round(float(x), 2), round(float(y), 2)] for x, y in ring],
            "z_top": round(float(np.percentile(Q[:, 2], 98)), 3)}


def _circmean(deg):
    a = np.radians(np.asarray(deg, float))
    return float(np.degrees(math.atan2(np.sin(a).mean(), np.cos(a).mean())))


def _facade(P, ground, o):
    return P[(P[:, 2] > ground + o["wall_band"]) & (P[:, 2] < ground + o["min_roof_h"] - 0.2)]


def _mad(a):
    a = np.asarray(a, float)
    return float(np.median(np.abs(a - np.median(a)))) if len(a) else 0.0


def apex_test(R, planes, group, o):
    """Do the group's sloped planes meet at one point? {"kit", "apex", ...} or {"why"}.

    Least-squares common point x* of the planes. Accepted when x* is an inlier of every plane (within ransac_thr,
    the band each plane was fitted to), lies within one cell of the group's plan hull and no lower than the group's
    98th-percentile height - ransac_thr. For a hip with ridge length l the best point misses the planes by
    (l / 4) sin(pitch) (two planes hold the ridge, two end planes pass l/2 beyond it): > 0.12 m for l > 0.96 m at
    30 deg, so a hip with a measurable ridge stays a hip. 4 facets 90 deg apart = pyramid; N facets at regular steps
    (3..12 sides) = cone (partial when facets are missing behind an apex on the roof's edge); anything else meeting
    at one point goes to the revolution fit."""
    N = np.array([planes[k][0] for k in group])
    d = np.array([planes[k][1] for k in group])
    x = np.linalg.lstsq(N, -d, rcond=None)[0]
    miss = float(np.max(np.abs(N @ x + d)))
    Q = R[np.concatenate([planes[k][2] for k in group])]
    thr, cell = o["ransac_thr"], o["cell"]
    if miss > thr:
        return {"why": f"{len(group)} sloped planes do not meet at one point (off by {miss:.2f} m > "
                       f"{thr:.2f} m) and are not a hip: not a kit shape"}
    h = _hull(Q[:, :2])
    if h is None or _depth(h, x) < -cell:
        return {"why": f"{len(group)} planes meet outside their roof"}
    if x[2] < np.percentile(Q[:, 2], 98) - thr:
        return {"why": f"{len(group)} planes meet below their roof top"}
    az = np.array([math.degrees(math.atan2(planes[k][0][1], planes[k][0][0])) % 360.0 for k in group])
    out = {"apex": x, "miss": miss, "az": az.tolist()}
    a = np.sort(az)
    gaps = np.diff(np.r_[a, a[0] + 360.0])
    if len(group) == 4 and np.all(np.abs(gaps - 90.0) <= AZ_TOL):
        return dict(out, kit="building.pyramid", yaw=_circmean((az % 90.0) * 4.0) / 4.0)
    step = float(np.median(gaps))
    sides = int(round(360.0 / step)) if step > 1.0 else 0
    k = np.round(gaps / (360.0 / max(sides, 1)))
    if not (3 <= sides <= MAX_SIDES) or np.any(k < 1) or np.any(np.abs(gaps - k * 360.0 / sides) > AZ_TOL):
        return dict(out, why=f"{len(group)} facets meet at one point but are not a regular polygon (gaps "
                              f"{', '.join(f'{g:.0f}' for g in gaps)} deg): a round roof or an irregular plan")
    step = 360.0 / sides
    big = int(np.argmax(gaps))
    if k.max() > 1 and _depth(h, x) <= cell:          # facets missing behind an apex on the roof's edge: partial
        first = a[(big + 1) % len(a)]
        arc = 360.0 - gaps[big] + step
        arc = step * round(arc / step)
        j = np.round(((a - first) % 360.0) / step)
        yaw = first + _circmean(a - first - j * step) + arc / 2.0 - step / 2.0
    else:                                             # whole (a facet the cloud missed is still there)
        arc = 360.0
        yaw = _circmean(((a + 180.0 - step / 2.0) % step) * (360.0 / step)) * step / 360.0
    return dict(out, kit="building.cone", sides=sides, arc=float(arc), yaw=float((yaw + 180.0) % 360.0 - 180.0))


def _null(pid, fit, why, Q=None):
    f = dict(fit, needs_review=why)
    if Q is not None:
        f.update(plan_region(Q))
    return {"id": pid, "kit": None, "params": {}, "parent": None, "joint": "rigid", "symmetry": [], "fit": f}


def apex_part(pid, R, P, planes, group, ground, o, apex, fit):
    """card part of a pyramid or an N-gon cone (apex_test said which): footprint from the facade points (else the
    roof edge - default_overhang), rise = run x tan(pitch) per facet, plate = apex top - slab thickness - rise."""
    Q = R[np.concatenate([planes[k][2] for k in group])]
    x = apex["apex"]
    tilts = np.array([tilt_deg(planes[k][0]) for k in group])
    az = np.array(apex["az"])
    W = _facade(P, ground, o)
    dov, slab = o["default_overhang"], o["slab"]
    fit = dict(fit, apex_miss_m=round(apex["miss"], 3), ridge_z=round(float(x[2]), 3),
               eave_z=round(float(np.percentile(Q[:, 2], 2)), 3))
    params = {"cx": round(float(x[0]), 3), "cy": round(float(x[1]), 3)}
    if apex["kit"] == "building.pyramid":
        yaw = apex["yaw"]
        ax, ay = frame_of(yaw)
        rel = Q[:, :2] - x[:2]
        ru, rv = float(np.percentile(np.abs(rel @ ax), 98)), float(np.percentile(np.abs(rel @ ay), 98))
        hl, hw, seen = ru - dov, rv - dov, False
        if len(W):
            wr = W[:, :2] - x[:2]
            wu, wv = np.abs(wr @ ax), np.abs(wr @ ay)
            near = (wu <= ru + 0.5) & (wv <= rv + 0.5)
            if near.sum() >= MIN_WALL_PTS:
                wu, wv = wu[near], wv[near]
                on_u = wu / max(ru, 1e-6) >= wv / max(rv, 1e-6)          # on the wall it is nearest to
                if on_u.sum() >= 10 and (~on_u).sum() >= 10:
                    hl, hw, seen = float(np.median(wu[on_u])), float(np.median(wv[~on_u])), True
        hl, hw = max(hl, ru / 2), max(hw, rv / 2)
        if hw > hl:                                   # length along local x is the longer side
            yaw, hl, hw, ru, rv = yaw + 90.0, hw, hl, rv, ru
        runs = np.where(np.abs(((az - yaw) + 90.0) % 180.0 - 90.0) < 45.0, hl, hw)
        rise = float(np.mean(runs * np.tan(np.radians(tilts))))
        th = slab / math.cos(math.atan2(rise, hw))
        params.update(yaw_deg=round(float((yaw + 180.0) % 360.0 - 180.0), 2), length=round(2 * hl, 3),
                      width=round(2 * hw, 3))
        eo = max(0.0, rv - hw)
        fit.update(roof_length=round(2 * ru, 2), roof_width=round(2 * rv, 2), walls_seen=seen)
    else:
        sides, arc, yaw = apex["sides"], apex["arc"], apex["yaw"]
        step = 360.0 / sides
        fa = np.radians(yaw - arc / 2.0 + step / 2.0 + step * np.arange(int(round(arc / step))))
        U = np.c_[np.cos(fa), np.sin(fa)]

        def support(XY):
            return ((XY - x[:2]) @ U.T).max(1)

        def in_arc(XY):
            if arc >= 360.0 - 1e-6:
                return np.ones(len(XY), bool)
            rel = XY - x[:2]
            ang = (np.degrees(np.arctan2(rel[:, 1], rel[:, 0])) - yaw + 180.0) % 360.0 - 180.0
            return np.abs(ang) <= arc / 2.0 - step / 4.0
        qa = in_arc(Q[:, :2])
        r_edge = float(np.percentile(support(Q[qa, :2]) if qa.any() else support(Q[:, :2]), 98))
        r_wall, seen = r_edge - dov, False
        round_wall = False
        if len(W):
            sw = support(W[:, :2])
            sel = in_arc(W[:, :2]) & (sw <= r_edge + 0.5) & (sw >= 0.5 * r_edge)
            if sel.sum() >= MIN_WALL_PTS:
                r_wall, seen = float(np.median(sw[sel])), True
                # RANSAC cuts a round cone into ~N facets too. The wall tells them apart: a round wall keeps a
                # constant distance from the axis, an N-gon wall a constant support distance (the smaller spread wins)
                rad = np.hypot(W[sel, 0] - x[0], W[sel, 1] - x[1])
                if _mad(rad) < _mad(sw[sel]):
                    round_wall, r_wall = True, float(np.median(rad))
        r_wall = max(r_wall, 0.5 * r_edge)
        if round_wall:
            sides = 0
        pitch = float(np.mean(tilts))
        rise = r_wall * math.tan(math.radians(pitch))
        th = slab / math.cos(math.radians(pitch))
        eo = max(0.0, r_edge - r_wall)
        params.update(yaw_deg=round(float(yaw), 2), radius=round(r_wall, 3), sides=int(sides),
                      arc_deg=round(float(arc), 1))
        fit.update(roof_radius=round(r_edge, 2), walls_seen=seen)
    wall_h = float(x[2]) - th - rise - ground
    if wall_h < MIN_WALL_H:
        return _null(pid, fit, f"{apex['kit']}: only {wall_h:.2f} m of wall under the roof", Q)
    params.update(ground_z=round(ground, 3), wall_h=round(wall_h, 3), roof_h=round(rise, 3), eave_over=round(eo, 3))
    return {"id": pid, "kit": apex["kit"], "params": params, "parent": None, "joint": "rigid", "symmetry": [],
            "fit": fit}


# -- caps of revolution (Pottmann & Randrup 1998: distance to a surface of revolution = distance to its profile in
#    the meridian plane; the axis is vertical, the card's up)
def _profile(fam, s, R, b):
    if fam == "cone":
        return R * (1.0 - s)
    return R * np.sqrt(np.clip(1.0 - s * s, 0.0, None)) * (1.0 + (b - 1.0) * np.sin(np.pi * s))


def meridian_dist(r, z, pr, pz):
    """distance from each point (r, z) to the polyline through (pr, pz)."""
    A = np.stack([pr[:-1], pz[:-1]], 1)
    D = np.stack([pr[1:], pz[1:]], 1) - A
    L2 = np.maximum((D ** 2).sum(1), 1e-12)
    X = np.stack([r, z], 1)[:, None, :] - A[None]
    t = np.clip((X * D[None]).sum(2) / L2[None], 0.0, 1.0)
    return np.sqrt(((X - t[..., None] * D[None]) ** 2).sum(2)).min(1)


def revolution_fit(Q, o, rng=None):
    """Fit a vertical-axis cap (cone, dome, onion) to roof points Q: (result dict, None) or (None, why).

    Free: axis x, y, base z_b, height h, base radius R (+ bulge for the onion), least squares (soft L1, scale =
    ransac_thr) on the meridian distance to the profile. Family: the fewest free values whose inliers (within
    ransac_thr, the plane inlier band) explain min_explained of the points; cone vs dome by the larger share, the
    onion only when neither passes. Accepted when the inliers cover >= 270 deg around the axis (three quadrants: the
    axis is fixed from both sides) or, for a cone, the axis lies on the points' plan edge (a partial cone), and
    span at least 3 of the 4 quarters of the cap height (a ring of eave points is not a cap)."""
    from scipy.optimize import least_squares
    thr, cell = o["ransac_thr"], o["cell"]
    if len(Q) < o["min_plane_pts"]:
        return None, f"{len(Q)} points (< {o['min_plane_pts']})"
    rng = rng or np.random.default_rng(o.get("seed", 0))
    if len(Q) > 1500:                                 # the fit needs the shape, not every point
        Q = Q[rng.choice(len(Q), 1500, replace=False)]
    zt, zl = float(np.percentile(Q[:, 2], 98)), float(np.percentile(Q[:, 2], 2))
    a0 = Q[Q[:, 2] >= zt - 2 * thr, :2].mean(0)
    r0 = float(np.percentile(np.hypot(Q[:, 0] - a0[0], Q[:, 1] - a0[1]), 95))
    if zt - zl < 2 * thr or r0 < 2 * cell:
        return None, f"cap {zt - zl:.2f} m high, {r0:.2f} m radius: below what the {cell} m grid resolves"
    s = np.linspace(0.0, 1.0, 25)
    zmin = float(Q[:, 2].min())
    res = {}
    for fam in ("cone", "dome", "onion"):
        def f(p, fam=fam):
            # the part is a shaft + a cap (roof_kit.dome_house / cone_house): the meridian profile is the vertical line
            # r = R below the cap's base, then the cap. top_points keeps up to top_band of the shaft's (or fascia's)
            # face in the cells along the rim; with no shaft in the profile those points can only be met by a lower,
            # wider cap, and a dome meets its shaft tangentially, so its base then slides by h sqrt(2 ransac_thr / R)
            # inside the inlier band (docs/research/roof-kit-primitives.md, CI round 1)
            b = p[5] if fam == "onion" else 1.0
            r = np.hypot(Q[:, 0] - p[0], Q[:, 1] - p[1])
            pr, pz = _profile(fam, s, p[4], b), p[2] + s * p[3]
            return meridian_dist(r, Q[:, 2], np.r_[p[4], pr], np.r_[min(zmin, p[2]), pz])
        lo = [a0[0] - r0, a0[1] - r0, zl - (zt - zl) - cell, 2 * thr, 2 * cell]
        hi = [a0[0] + r0, a0[1] + r0, zt - 2 * thr, 2 * (zt - zl) + 2 * cell, 2 * r0 + cell]
        x0 = [a0[0], a0[1], zl, zt - zl, r0]
        if fam == "onion":
            lo, hi, x0 = lo + [1.0], hi + [BULGE_MAX], x0 + [1.2]
        x0 = np.clip(x0, np.asarray(lo) + 1e-6, np.asarray(hi) - 1e-6)
        sol = least_squares(f, x0, bounds=(lo, hi), loss="soft_l1", f_scale=thr, max_nfev=100)
        d = f(sol.x)
        res[fam] = (float((d <= thr).mean()), sol.x, d)
    need = o["min_explained"]
    ok = [fm for fm in ("cone", "dome") if res[fm][0] >= need]
    fam = max(ok, key=lambda fm: res[fm][0]) if ok else ("onion" if res["onion"][0] >= need
                                                          and res["onion"][1][5] > 1.05 else None)
    shares = ", ".join(f"{fm} {res[fm][0]:.0%}" for fm in res)
    if fam is None:
        return None, f"no cap of revolution explains {need:.0%} of the points within {thr} m ({shares})"
    share, p, d = res[fam]
    inl = (d <= thr) & (Q[:, 2] >= p[2] - thr)           # the cap's own inliers: the shaft says nothing about the cap
    sq = np.clip((Q[inl, 2] - p[2]) / p[3], 0.0, 0.999)
    quarters = len(np.unique((sq * 4).astype(int)))
    if quarters < 3:
        return None, f"{fam} inliers cover {quarters} of 4 quarters of the cap height (a ring, not a cap)"
    # the same 3-of-4 rule across the plan radius: a cap seen from above fills its disc, a ring of eave or wall-top
    # points only its rim. Needed because a ring fits a cap as low as h's bound (2 x ransac_thr), where the height
    # quarters lie inside one inlier band and say nothing.
    rmax = float(np.max(_profile(fam, s, p[4], p[5] if fam == "onion" else 1.0)))
    rq = np.clip(np.hypot(Q[inl, 0] - p[0], Q[inl, 1] - p[1]) / max(rmax, 1e-9), 0.0, 0.999)
    rquarters = len(np.unique((rq * 4).astype(int)))
    if rquarters < 3:
        return None, f"{fam} inliers cover {rquarters} of 4 quarters of the cap radius (a ring, not a cap)"
    ang = np.sort(np.degrees(np.arctan2(Q[inl, 1] - p[1], Q[inl, 0] - p[0])) % 360.0)
    cover = 30.0 * len(np.unique((ang // 30.0).astype(int)))
    out = {"family": fam, "axis": (float(p[0]), float(p[1])), "zb": float(p[2]), "h": float(p[3]), "R": float(p[4]),
           "bulge": float(p[5]) if fam == "onion" else 1.0, "share": share, "cover": cover, "arc": 360.0, "yaw": 0.0,
           "shares": shares}
    if cover >= 270.0:
        return out, None
    h = _hull(Q[:, :2])
    if fam != "cone" or h is None or _depth(h, p[:2]) > cell:
        return None, f"{fam} inliers cover only {cover:.0f} deg around the axis (>= 270 needed)"
    gaps = np.diff(np.r_[ang, ang[0] + 360.0])
    g = int(np.argmax(gaps))
    arc = 15.0 * round((360.0 - gaps[g]) / 15.0)
    yaw = ang[(g + 1) % len(ang)] + arc / 2.0
    out.update(arc=float(arc), yaw=float((yaw + 180.0) % 360.0 - 180.0))
    return out, None


def revolution_part(pid, Q, P, ground, o, rv, need_walls=False):
    """card part of a round cone (building.cone, sides 0) or a dome / onion (building.dome) from revolution_fit."""
    ax = np.asarray(rv["axis"])
    R, zb, h = rv["R"], rv["zb"], rv["h"]
    W = _facade(P, ground, o)
    seen, r_wall = False, None
    if len(W):
        dist = np.hypot(W[:, 0] - ax[0], W[:, 1] - ax[1])
        sel = (dist >= 0.5 * R) & (dist <= R + 0.5)
        if rv["arc"] < 360.0 - 1e-6:
            ang = (np.degrees(np.arctan2(W[:, 1] - ax[1], W[:, 0] - ax[0])) - rv["yaw"] + 180.0) % 360.0 - 180.0
            sel &= np.abs(ang) <= rv["arc"] / 2.0
        if sel.sum() >= MIN_WALL_PTS:
            r_wall, seen = float(np.median(dist[sel])), True
    fit = {"revolution": rv["family"], "inlier_share": round(rv["share"], 3), "cover_deg": rv["cover"],
           "points": int(len(Q)), "ridge_z": round(zb + h, 3), "eave_z": round(zb, 3), "walls_seen": seen,
           "families": rv["shares"]}
    if need_walls and not seen:
        return _null(pid, fit, "a cap of revolution with no wall under it (a tree crown or clutter?)", Q)
    cone = rv["family"] == "cone"
    if r_wall is None:
        r_wall = R - o["default_overhang"] if cone else R
    r_wall = max(r_wall, 0.5 * R)
    params = {"cx": round(float(ax[0]), 3), "cy": round(float(ax[1]), 3), "yaw_deg": round(rv["yaw"], 2),
              "radius": round(r_wall, 3), "sides": 0, "ground_z": round(ground, 3)}
    if cone:
        t = h / R
        rise = r_wall * t
        wall_h = zb + h - o["slab"] / math.cos(math.atan(t)) - rise - ground
        params.update(arc_deg=round(rv["arc"], 1), wall_h=round(wall_h, 3), roof_h=round(rise, 3),
                      eave_over=round(max(0.0, R - r_wall), 3))
    else:
        wall_h = zb - ground
        params.update(wall_h=round(wall_h, 3), cap_h=round(h, 3), bulge=round(rv["bulge"], 3),
                      eave_over=round(max(0.0, R - r_wall), 3))
    if wall_h < MIN_WALL_H:
        return _null(pid, fit, f"cap of revolution with only {wall_h:.2f} m of wall under it", Q)
    return {"id": pid, "kit": "building.cone" if cone else "building.dome", "params": params, "parent": None,
            "joint": "rigid", "symmetry": [], "fit": fit}


def under_roof(R, planes, group, o):
    """roof points a kit volume already explains although RANSAC left them out: inside the plan hull of its plane
    inliers grown by one cell (the grid's resolution) and no higher than its roof surface + ransac_thr (the plane
    inlier band). The surface of a kit roof is convex (gable, hip, shed, flat, pyramid, cone), so its height over a
    point is the lowest of its planes there. These are the eave band, wall tops and fascias under the roof's edge:
    left in, a ring of them fits a cap of revolution as low as the fit's bounds allow (docs/research/
    roof-kit-primitives.md, CI round 1). A tower or spire rising out of the roof stays out: it is above the planes."""
    idx = np.concatenate([planes[k][2] for k in group])
    h = _hull(R[idx, :2])
    if h is None:
        return np.zeros(len(R), bool)
    inside = -(R[:, :2] @ h.equations[:, :2].T + h.equations[:, 2]).max(1) >= -o["cell"]
    z = np.full(len(R), np.inf)
    for k in group:
        n, d = planes[k][0], planes[k][1]
        if abs(n[2]) > 1e-6:
            z = np.minimum(z, -(R[:, :2] @ n[:2] + d) / n[2])
    return inside & (R[:, 2] <= z + o["ransac_thr"])


def cap_parts(oid, R, P, planes, group_parts, ground, o, vi):
    """The revolution fit on (a) every kit-null volume's points plus the unexplained roof points over it and (b)
    clusters of roof points no volume explains (area >= min_part_m2; these need a wall under them).
    -> ({null part id: new part}, [added parts], vi, roof points newly explained)."""
    kit_pts = np.zeros(len(R), bool)
    null_pts = np.zeros(len(R), bool)
    for group, part in group_parts:
        for k in group:
            (kit_pts if part["kit"] else null_pts)[planes[k][2]] = True
    for group, part in group_parts:
        if part["kit"]:
            kit_pts |= under_roof(R, planes, group, o)
    claimed = np.zeros(len(R), bool)
    replaced, added = {}, []
    for group, part in group_parts:
        if part["kit"]:
            continue
        idx = np.concatenate([planes[k][2] for k in group])
        extra = np.flatnonzero(~kit_pts & ~null_pts & ~claimed)
        h = _hull(R[idx, :2])
        if h is not None and len(extra):
            dep = -(R[extra, :2] @ h.equations[:, :2].T + h.equations[:, 2]).max(1)
            extra = extra[dep >= -o["cell"]]
        sel = np.r_[idx, extra]
        rv, why = revolution_fit(R[sel], o)
        if rv is not None:
            new = revolution_part(part["id"], R[sel], P, ground, o, rv)
            if new["kit"]:
                replaced[part["id"]] = new
                claimed[sel] = True
                continue
            why = new["fit"]["needs_review"]
        part["fit"]["revolution"] = why
    rest = np.flatnonzero(~kit_pts & ~null_pts & ~claimed)
    if len(rest) >= o["min_plane_pts"]:
        lab, n = grid_components(R[rest], o["cell"])
        for c in range(1, n + 1):
            sel = rest[lab == c]
            if len(sel) < o["min_plane_pts"]:
                continue
            if o.get("sparse"):
                area = hull_area(R[sel, :2])
            else:
                area = len(np.unique(np.floor(R[sel, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
            if area < o["min_part_m2"]:
                continue
            rv, _why = revolution_fit(R[sel], o)
            if rv is None:
                continue
            new = revolution_part(f"{oid}_v{vi + 1}", R[sel], P, ground, o, rv, need_walls=True)
            if new["kit"]:
                vi += 1
                added.append(new)
                claimed[sel] = True
    return replaced, added, vi, int((claimed & ~kit_pts & ~null_pts).sum())


def attach_outshots(parts):
    """a shed whose high edge sits under a higher volume's eave and touches it is that volume's outshot."""
    vols = [p for p in parts if p["kit"]]
    for p in vols:
        if p["kit"] != "building.shed":
            continue
        pp = p["params"]
        best = None
        for q in vols:
            if q is p or q["kit"] == "building.shed":
                continue
            d = math.hypot(pp["cx"] - q["params"]["cx"], pp["cy"] - q["params"]["cy"])
            qp = q["params"]
            size = 2 * qp["radius"] if "radius" in qp else (qp["width"] + qp["length"]) / 2
            reach = size + pp["width"]
            if d < reach and q["fit"]["eave_z"] > p["fit"]["eave_z"] and (best is None or d < best[0]):
                best = (d, q)
        if best:
            p["kit"], p["parent"], p["joint"] = "building.outshot", best[1]["id"], "contact"


def opposed_sheds(parts, o, tol_deg=20.0):
    """two sheds that slope up toward each other and nearly meet are either one gable whose ridge the cloud did not
    show, or a real split roof: the card cannot tell, so a person decides."""
    out = []
    sh = [p for p in parts if p["kit"] == "building.shed"]
    for i, p in enumerate(sh):
        for q in sh[i + 1:]:
            dy = (p["params"]["yaw_deg"] - q["params"]["yaw_deg"]) % 360.0
            if abs(dy - 180.0) > tol_deg:
                continue
            up = frame_of(p["params"]["yaw_deg"])[1]          # local +y = uphill
            d = np.array([q["params"]["cx"] - p["params"]["cx"], q["params"]["cy"] - p["params"]["cy"]])
            gap = abs(float(d @ up)) - (p["fit"]["roof_width"] + q["fit"]["roof_width"]) / 2
            if float(d @ up) > 0 and gap <= o["oppose_gap"]:
                out.append(f"{p['id']}+{q['id']}: opposed sheds {gap:.1f} m apart: unseen ridge (gable) or split roof")
    return out


def symmetric_params(parts, tol=1.5):
    """volumes that share a pitch within tol degrees are listed as sharing one parameter."""
    sl = [p for p in parts if "pitch_deg" in p.get("params", {})]
    for p in sl:
        p["symmetry"] = [{"param": "pitch_deg", "with": [q["id"] for q in sl if q is not p
                                                          and abs(q["params"]["pitch_deg"] - p["params"]["pitch_deg"]) <= tol]}]
        if not p["symmetry"][0]["with"]:
            p["symmetry"] = []


def build_card(P, oid, o, ground=None, scale=None, review="pending", rng=None):
    o = dict(o)
    rng = rng or np.random.default_rng(o["seed"])
    ground = ground_level(P) if ground is None else float(ground)
    R = top_points(P, ground, o)
    if len(R) >= 6 and median_cell_count(R, o["cell"]) < 6:
        # the cell normal is not an estimator here: a typical cell holds fewer than its own minimum
        o["sparse"] = True
        o["link_spacing"] = median_spacing(R)
        o["min_plane_pts"] = support_floor(R, o)
    card = {"schema": SCHEMA, "domain": "building", "id": oid, "up": [0, 0, 1], "ground_z": round(ground, 3),
            "scale": scale or {"source": "reference", "residual": None, "confidence": None},
            "review": {"status": review, "by": None, "at": None}, "parts": [], "graph": {}, "needs_review": [],
            "points": {"cropped": int(len(P)), "roof": int(len(R))}}
    if len(R) < o["min_plane_pts"]:
        card["needs_review"].append("no roof surface found in the box")
        return card
    planes = merge_coplanar(R, ransac_planes(R, o, rng), o)
    edges = roof_graph(R, planes, o)
    card["graph"] = {"planes": [{"id": k, "tilt_deg": round(tilt_deg(n), 1), "points": int(len(idx)),
                                 "normal": [round(float(v), 4) for v in n]} for k, (n, _d, idx) in enumerate(planes)],
                     "edges": edges}
    used, vi, minor, group_parts = 0, 0, [], []
    for group in components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in group])
        if o.get("sparse"):
            area = hull_area(R[idx, :2])                     # occupied 0.5 m cells under-count a sparse face
        else:
            area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
        if area < o["min_part_m2"]:                             # a chimney, a dormer cheek, a stray patch
            minor.append({"planes": [int(k) for k in group], "area_m2": round(float(area), 2)})
            continue
        vi += 1
        part = volume_part(f"{oid}_v{vi}", R, P, planes, group, edges, ground, o)
        used += len(idx)
        card["parts"].append(part)
        group_parts.append((group, part))
    # caps of revolution: kit-null volumes and unexplained roof clusters (docs/research/roof-kit-primitives.md)
    replaced, added, vi, extra = cap_parts(oid, R, P, planes, group_parts, ground, o, vi)
    card["parts"] = [replaced.get(p["id"], p) for p in card["parts"]] + added
    used += extra
    card["minor_patches"] = minor
    attach_outshots(card["parts"])
    card["needs_review"] += opposed_sheds(card["parts"], o)
    symmetric_params(card["parts"])
    card["fit"] = {"roof_points_in_planes": round(used / max(1, len(R)), 3)}
    if card["fit"]["roof_points_in_planes"] < o["min_explained"]:
        card["needs_review"].append(f"parts explain only {card['fit']['roof_points_in_planes']:.0%} of the roof points:"
                                    " the card is incomplete (thin cloud, clutter or a shape the planes missed)")
    card["needs_review"] += [f"{p['id']}: {p['fit'].get('needs_review')}" for p in card["parts"] if not p["kit"]]
    return card


_NUM_LIST = re.compile(
    r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?:,-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)*$"
)


def bind_numeric_values(argv):
    """join an option to a following negative number or coordinate list.

    argparse treats a token that starts with '-' as a flag. A single negative number can be a
    value; `-68.41,-11,1,2` is not a number, matches no option, and exits 2. The '=' form is the
    one argparse accepts. Positive values are left as separate tokens.
    """
    out = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if tok.startswith("--") and "=" not in tok and nxt.startswith("-") and _NUM_LIST.match(nxt):
            out.append(tok + "=" + nxt)
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def parse_box(text, order):
    v = [float(x) for x in text.split(",")]
    if order == "xxyy":
        v = [v[0], v[2], v[1], v[3]]
    return min(v[0], v[2]), min(v[1], v[3]), max(v[0], v[2]), max(v[1], v[3])


def approve(path, by):
    card = json.load(open(path, encoding="utf-8"))
    card["review"] = {"status": "approved", "by": by or os.environ.get("USER") or os.environ.get("USERNAME"),
                      "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(card, fh, indent=1)
    return card


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cloud")
    ap.add_argument("--box", help="x0,y0,x1,y1 world metres (or x0,x1,y0,y1 with --box-order xxyy)")
    ap.add_argument("--box-order", default="xyxy", choices=("xyxy", "xxyy"))
    ap.add_argument("--id", default="b01")
    ap.add_argument("--out")
    ap.add_argument("--align", help="JSON with a 4x4 'matrix' (cloud frame -> world)")
    ap.add_argument("--min-opacity", type=float, default=0.1)
    ap.add_argument("--ground-z", type=float)
    ap.add_argument("--scale-source", default="reference", choices=("gps", "reference"))
    ap.add_argument("--scale-residual", type=float)
    ap.add_argument("--scale-confidence", type=float)
    ap.add_argument("--review", default="pending", choices=("pending", "approved"))
    ap.add_argument("--approve", metavar="CARD", help="mark a card as reviewed and approved")
    ap.add_argument("--by")
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k.replace("_", "-"), type=type(v), default=v)
    argv = list(sys.argv[1:] if argv is None else argv)
    a = ap.parse_args(bind_numeric_values(argv))
    if a.approve:
        c = approve(a.approve, a.by)
        print(f"structure_card: {a.approve} approved by {c['review']['by']}")
        return 0
    if not (a.cloud and a.box and a.out):
        ap.error("--cloud, --box and --out are required (or --approve CARD)")
    o = {k: getattr(a, k) for k in DEFAULTS}
    x0, y0, x1, y1 = parse_box(a.box, a.box_order)
    align = json.load(open(a.align, encoding="utf-8"))["matrix"] if a.align else None
    try:
        P = crop_cloud(a.cloud, (x0 - o["pad"], y0 - o["pad"], x1 + o["pad"], y1 + o["pad"]), align, a.min_opacity)
    except (OSError, ValueError) as exc:
        print(f"structure_card: {exc}")
        return 2
    scale = {"source": a.scale_source, "residual": a.scale_residual, "confidence": a.scale_confidence}
    card = build_card(P, a.id, o, a.ground_z, scale, a.review)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(card, fh, indent=1)
    for p in card["parts"]:
        print(f"  {p['id']}: {p['kit'] or 'NEEDS-REVIEW'} {json.dumps(p['params'])} "
              f"fit rms {p['fit']['inlier_rms']} {p['fit'].get('needs_review', '')}")
    print(f"structure_card: {len(card['parts'])} part(s), {len(card['needs_review'])} need review -> {a.out}")
    return 0 if card["parts"] else 1


if __name__ == "__main__":
    sys.exit(main())
