#!/usr/bin/env python3
"""structure_card.py - the structure card of one object, from the dense cloud, BEFORE any modelling (CPU only).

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
  4. planes: Open3D segment_plane, sequential, seeded (planes_o3d.py) on the roof skin.
     A voxel grid and a statistical outlier filter are used only to find the planes. Each plane is
     one seeded RANSAC call with probability 1, so every iteration runs. The core is the inliers
     whose normals lie within --merge-deg of the plane. That search produces hypotheses: leaving
     the sampling pool is not final membership. On a roof, every point then goes to the nearest
     hypothesis by |r|/band, the plane is refit, and that repeats until the labels settle (at most
     10 rounds). DBSCAN keeps the largest component of each refit. A point with no plane in band
     stays unassigned. A plane steeper than --max-slope-deg is dropped. Planes merge when each
     lies on the other's plane. There is no numpy fallback.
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
Exit 0 = card written (even with needs-review parts), 1 = no roof found, 2 = bad input or Open3D missing
(pip install open3d). numpy + scipy + open3d.
"""
import argparse
import datetime
import json
import math
import os
import sys
import time

import numpy as np
from scipy import ndimage

import planes_o3d

SCHEMA = "structure-card/1"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = dict(cell=0.5, pad=1.0, min_roof_h=2.0, top_band=0.6, min_plane_pts=40,
                max_planes=12, flat_deg=5.0, max_slope_deg=70.0, merge_deg=15.0, merge_off=0.25,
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


def roof_planes(R, o):
    """Open3D patches -> [n, d, idx, band], facade strips dropped, then the existing under/absorb guards.

    band is 3 * robust sigma of that plane (planes_o3d.detect). idx indexes R.
    labels_unsettled on the returned list is true when the roof label loop hit its cap.
    """
    found = planes_o3d.detect(R, "roof", split_deg=o["merge_deg"], seed=o["seed"])
    unsettled = bool(getattr(found, "labels_unsettled", False))
    planes = []
    for p in found:
        n = np.asarray(p["n"], float)
        if tilt_deg(n) > o["max_slope_deg"]:                    # a facade strip: not roof
            continue
        planes.append([n, float(p["d"]), np.asarray(p["idx"], np.int64), float(p["band"])])
    planes = absorb_on_larger(R, drop_under(R, planes, o), o)
    flagged = planes_o3d._PlaneList(planes)
    flagged.labels_unsettled = unsettled
    return flagged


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
            thr = o["step_m"] if tilt_deg(nj) < o["flat_deg"] else planes[j][3]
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
                planes[i] = [planes[i][0], planes[i][1], idx, planes[i][3]]
            del planes[j]
            changed = True
            break
    return planes


def drop_under(R, planes, o):
    """a patch whose points sit under another, larger patch's plane inside that patch's extent (wall tops, the
    soffit side of an eave, a gutter) is not a roof face."""
    cell = o["cell"]
    cells = [set(map(tuple, np.floor(R[idx, :2] / cell).astype(np.int64))) for _n, _d, idx, _band in planes]
    keep = []
    for i, (n, d, idx, band) in enumerate(planes):
        Q = R[idx]
        ij = np.floor(Q[:, :2] / cell).astype(np.int64)
        under = False
        for j, (n2, d2, idx2, _band2) in enumerate(planes):
            if j == i or len(idx2) <= len(idx):
                continue
            inside = np.array([(a, b) in cells[j]
                               for a, b in ij])                 # stacked under patch j: same plan cell
            if inside.mean() > 0.6 and np.median(plane_z(n2, d2, Q[inside, :2]) - Q[inside, 2]) > 0.3:
                under = True
                break
        if not under:
            keep.append([n, d, idx, band])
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
    for k, (_n, _d, idx, _band) in enumerate(planes):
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
    lab, lo = label_grid(R, planes, o["cell"])
    cents = [R[idx].mean(0) for _n, _d, idx, _band in planes]
    pairs = {}
    for di, dj in ((1, 0), (0, 1)):
        a = lab[: lab.shape[0] - di, : lab.shape[1] - dj]
        b = lab[di:, dj:]
        m = (a >= 0) & (b >= 0) & (a != b)
        for (i, j) in zip(*np.nonzero(m)):
            k = tuple(sorted((int(a[i, j]), int(b[i, j]))))
            xy = (np.array([i + lo[0], j + lo[1]]) + 0.5 + 0.5 * np.array([di, dj])) * o["cell"]
            pairs.setdefault(k, []).append(xy)
    edges = []
    for (a, b), xy in pairs.items():
        if len(xy) < 2:
            continue
        t = edge_type((planes[a][0], planes[a][1], cents[a]), (planes[b][0], planes[b][1], cents[b]),
                      np.array(xy), o)
        edges.append({"a": a, "b": b, "type": t, "length_m": round(len(xy) * o["cell"], 2)})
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
    (na, da, ia, _ba), (nb, db, ib, _bb) = planes[a], planes[b]
    if tilt_deg(na) < o["flat_deg"] or tilt_deg(nb) < o["flat_deg"]:
        return False
    ha, hb = na[:2] / (np.linalg.norm(na[:2]) + 1e-12), nb[:2] / (np.linalg.norm(nb[:2]) + 1e-12)
    if ha @ hb > -0.94:                                          # not facing opposite ways (> ~20 deg off)
        return False
    line = np.cross(na, nb)
    if math.degrees(math.asin(min(1.0, abs(line[2]) / np.linalg.norm(line)))) > o["level_deg"]:
        return False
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
            planes[a] = [n, d, idx, max(planes[a][3], planes[b][3])]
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


def extent_uniform(XY, ax, ay, lo=2, hi=98):
    """Centre and full width of a uniform plan projection.

    The p-th percentile of a uniform on [a, b] is a + (p/100)*(b-a), so the lo-hi
    range is (hi-lo)/100 of the true width (David & Nagaraja 2003). lo=2, hi=98
    keeps the 2% outlier cut and divides by 0.96. plane-detection-rootcause.md 3.2.
    """
    (q0, q1), (r0, r1) = extent(XY, ax, ay, lo, hi)
    scale = (hi - lo) / 100.0
    du, dv = (q1 - q0) / scale, (r1 - r0) / scale
    cu, cv = (q0 + q1) / 2.0, (r0 + r1) / 2.0
    return (cu - du / 2.0, cu + du / 2.0), (cv - dv / 2.0, cv + dv / 2.0)


# card_check len_m. A rectangle whose sides differ by at most this has no unique yaw.
# plane-detection-rootcause-2.md sections 1.1 and 3.5. Not tuned.
YAW_TIE_M = 0.6


def _quarter_turn(a, b):
    """True when two yaws are the same rectangle turned 90 degrees."""
    d = abs(float(a) - float(b)) % 180.0
    d = min(d, 180.0 - d)
    return abs(d - 90.0) < 1e-6


def orient_longer(yaw, along, across):
    """Return (yaw in [0, 180), along, across, yaw_period).

    Length is the side along yaw. When the across side is longer by more than
    YAW_TIE_M, swap the sides and add 90 degrees. A difference within YAW_TIE_M
    is a tie: the sides stay, and yaw_period is 90. Otherwise yaw_period is 180.
    Open3D OrientedBoundingBox puts the longest axis first (note section 1.1).
    """
    yaw = float(yaw) % 180.0
    along, across = float(along), float(across)
    if abs(along - across) <= YAW_TIE_M:
        return yaw, along, across, 90
    if across > along:
        return (yaw + 90.0) % 180.0, across, along, 180
    return yaw, along, across, 180


def min_area_yaw(XY):
    """Yaw in [0, 180) of the minimum-area box, with the longer side along yaw.

    A 1 degree grid over the 2-98 percentile box. Two orientations 90 degrees
    apart are the same rectangle (Freeman and Shapira 1975). When their areas
    differ by at most a side move of YAW_TIE_M, the longer side wins, and a
    side tie keeps the lower yaw.
    """
    best = None
    for yaw in range(0, 180):
        ax, ay = frame_of(yaw)
        (u0, u1), (v0, v1) = extent(XY, ax, ay)
        along, across = float(u1 - u0), float(v1 - v0)
        area = along * across
        cand = (area, float(yaw), along, across)
        if best is None:
            best = cand
            continue
        band = YAW_TIE_M * max(best[2], best[3], along, across, 1.0)
        if _quarter_turn(yaw, best[1]) and abs(area - best[0]) <= band:
            # Same rectangle. Prefer the longer along-side, then the lower yaw.
            short = 1 if across > along + YAW_TIE_M else 0
            best_short = 1 if best[3] > best[2] + YAW_TIE_M else 0
            if (short, float(yaw)) < (best_short, best[1]):
                best = cand
        elif area < best[0]:
            best = cand
    yaw, _along, _across, _period = orient_longer(best[1], best[2], best[3])
    return yaw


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
    if not sloped:
        kit = "building.flat"
        yaw = min_area_yaw(XY)
    elif len(sloped) != len(group):
        why = "flat and sloped planes in one volume"
    elif "valley" in types:
        why = "valley: L/T plan or crossing roofs (not a kit shape)"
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
        part = {"id": pid, "kit": None, "params": {}, "parent": None, "joint": "rigid", "symmetry": [],
                "fit": dict(fit, needs_review=why)}
        return part
    # Flats take yaw from the min-area box. The written length and width can still
    # come out swapped (walls, not the percentile box), so measure again on that yaw.
    # Ridge and uphill yaws are not min-area yaws (note section 1.1).
    yaw_period = None
    for _pass in range(3):
        ax, ay = frame_of(yaw)
        (u0, u1), (v0, v1) = extent_uniform(XY, ax, ay)
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        centre = cu * ax + cv * ay
        roof_len, roof_wid = float(u1 - u0), float(v1 - v0)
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
        if kit != "building.flat":
            break
        yaw2, length2, width2, yaw_period = orient_longer(yaw, length, width)
        if abs((yaw2 - float(yaw)) % 180.0) < 1e-6:
            yaw = yaw2
            break
        if _pass == 2:
            # The footprint's long side is across this yaw. Centre is unchanged
            # under a 90 degree turn; the roof box is remeasured in the new frame.
            yaw = yaw2
            length, width = length2, width2
            ov_side, ov_end = ov_end, ov_side
            ax, ay = frame_of(yaw)
            (u0, u1), (v0, v1) = extent_uniform(XY, ax, ay)
            cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
            centre = cu * ax + cv * ay
            roof_len, roof_wid = float(u1 - u0), float(v1 - v0)
            break
        yaw = yaw2
    if yaw_period == 90:
        fit["yaw_period"] = 90
    zs = R[idx, 2]
    ridge_z, eave_z = float(np.percentile(zs, 98)), float(np.percentile(zs, 2))
    fit.update(ridge_z=round(ridge_z, 3), eave_z=round(eave_z, 3), roof_length=round(roof_len, 2),
               roof_width=round(roof_wid, 2), walls_seen=bool(wall_ok), extent="uniform-quantile 2-98",
               uncovered=round(float(uncovered(R[idx], ax, ay, (u0, u1, v0, v1), o["cell"])), 3))
    params = {"cx": round(float(centre[0]), 3), "cy": round(float(centre[1]), 3), "yaw_deg": round(float(yaw), 2),
              "length": round(float(length), 3), "width": round(float(width), 3), "ground_z": round(ground, 3)}
    if kit == "building.flat":
        params["wall_h"] = round(ridge_z - ground - o["slab"], 3)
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
            reach = (q["params"]["width"] + q["params"]["length"]) / 2 + pp["width"]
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
    _ = rng  # the caller samples the cloud. o["seed"] is passed to planes_o3d.detect.
    t0 = time.perf_counter()
    ground = ground_level(P) if ground is None else float(ground)
    R = top_points(P, ground, o)
    card = {"schema": SCHEMA, "domain": "building", "id": oid, "up": [0, 0, 1], "ground_z": round(ground, 3),
            "scale": scale or {"source": "reference", "residual": None, "confidence": None},
            "review": {"status": review, "by": None, "at": None}, "parts": [], "graph": {}, "needs_review": [],
            "points": {"cropped": int(len(P)), "roof": int(len(R))}}
    if len(R) < o["min_plane_pts"]:
        card["needs_review"].append("no roof surface found in the box")
        card["timing_s"] = round(time.perf_counter() - t0, 3)
        return card
    raw = roof_planes(R, o)
    if getattr(raw, "labels_unsettled", False):
        card["needs_review"].append("plane labels did not settle")
    planes = merge_coplanar(R, raw, o)
    edges = roof_graph(R, planes, o)
    card["graph"] = {"planes": [{"id": k, "tilt_deg": round(tilt_deg(n), 1), "points": int(len(idx)),
                                 "normal": [round(float(v), 4) for v in n]}
                                for k, (n, _d, idx, _band) in enumerate(planes)],
                     "edges": edges}
    used, vi, minor = 0, 0, []
    for group in components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in group])
        area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
        if area < o["min_part_m2"]:                             # a chimney, a dormer cheek, a stray patch
            minor.append({"planes": [int(k) for k in group], "area_m2": round(float(area), 2)})
            continue
        vi += 1
        part = volume_part(f"{oid}_v{vi}", R, P, planes, group, edges, ground, o)
        used += len(idx)
        card["parts"].append(part)
    card["minor_patches"] = minor
    attach_outshots(card["parts"])
    card["needs_review"] += opposed_sheds(card["parts"], o)
    symmetric_params(card["parts"])
    card["fit"] = {"roof_points_in_planes": round(used / max(1, len(R)), 3)}
    if card["fit"]["roof_points_in_planes"] < o["min_explained"]:
        card["needs_review"].append(f"parts explain only {card['fit']['roof_points_in_planes']:.0%} of the roof points:"
                                    " the card is incomplete (thin cloud, clutter or a shape the planes missed)")
    card["needs_review"] += [f"{p['id']}: {p['fit'].get('needs_review')}" for p in card["parts"] if not p["kit"]]
    card["timing_s"] = round(time.perf_counter() - t0, 3)
    return card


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
    a = ap.parse_args(argv)
    if a.approve:
        c = approve(a.approve, a.by)
        print(f"structure_card: {a.approve} approved by {c['review']['by']}")
        return 0
    if not (a.cloud and a.box and a.out):
        ap.error("--cloud, --box and --out are required (or --approve CARD)")
    planes_o3d.require_open3d()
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
