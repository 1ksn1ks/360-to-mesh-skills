#!/usr/bin/env python3
"""site_card.py - site-objects method steps 3-4: identify (the site card) + measure (one shape fit per kit).

    python site/site_card.py --lift <dir> --raw <dir> --out <site.json|dir>
                             [--types <answers.json>] [--buildings <footprints.json>]
                             [--lines <limap_lines.json>] [--min-marking-frames 3]

Reads the step-2 lift output (--lift: lift.json, points.npz, grid.npz) and the scene's raw masks
(--raw: masks/index.json, frames.json). IDENTIFY: every lift class gets its kit from the mask palette,
and the card holds one entry per detected object: id, kit, class, params (kit numbers only), evidence
(frames, vote share, point count, fit residual) and needs_review (why, if not built). MEASURE: one
bounded parametric fitter per kit, regularised the way builders build (constant widths, straight or
smoothly curved edges, plumb posts, level caps):

  site.road/path  class cells -> two-pass morphological close (0.5 x median width; the first pass
                  estimates the width on the speckled mask) then open (0.25 x median width, so the
                  narrowest real branch survives the erosion) -> skeletonise (scikit-image, BSD-3) ->
                  graph of paths (skan, BSD-3), terminal spurs shorter than the local width pruned ->
                  one median width per edge (2 x distance-transform value, the distance-function width
                  rule) -> trimmed smoothing spline per edge (scipy splprep, BSD-3; points > 0.4 m off
                  the fit are dropped and refit, so a junction bulge cannot bow a straight edge);
                  junctions clustered, kind T/X from the touching-path count; surface_z and camber
                  from cross-sections.
  site.curb       along each fitted road edge, cross-sections every 0.5 m; a curb-labeled point
                  0.06-0.30 m above the fitted road surface inside the +/-1.5 m band (method 2.2
                  starts at 1.0, calibrated on the synthetic scene) is a detection
                  (Miraliakbari/Hahn/Sok, ISPRS 2015). Detections chain (0.8 m), runs >= 2 m become
                  polylines; the junction gap stays open. BUILT only when the cloud step agrees with a
                  photo line: a curb mask in >= 2 frames or a LIMAP/LSD line file (--lines); one kind
                  of evidence alone means needs_review (method 2.2).
  site.area       class cells -> close (0.36 m) -> components >= min cells -> contour polygons; a
                  face with too little evidence stays plain ground (no entry), never a guessed class.
  site.tree       tree-labeled points -> clusters; per tree: trunk base (centroid of the lowest
                  points, snapped to the ground), height (top - ground), crown base (lowest 0.25 m bin
                  where the radius reaches half the max), 8 sector radii, and a profile class from a
                  sphere-vs-cone envelope fit on the binned max radius (the ForestTools CHM method:
                  local maxima + watershed territory, simplified to clusters here).
  site.hedge/bush clusters; PCA aspect > 3 -> hedge (centreline + width + height + top shape), else
                  bush (ellipsoid centre + radii, base on the ground).
  site.fence      fence points -> PCA polyline (straight when the aspect is > 3); height from the top;
                  post spacing from density peaks along the axis only when >= 4 peaks land in the
                  plausible 0.8-4.5 m range, else needs_review (posts come from line tracks, 2.6).
  site.pole       pole points -> base (centroid of the lowest points), height, shaft tilt from
                  per-band centroids, radius from a seeded RANSAC circle fit on the base band
                  (axis-then-circle; pyRANSAC-3D, Apache-2.0, is the reference tool). Head geometry
                  needs >= 25 points in the head band, else needs_review.
  site.marking    only when the palette carries a marking class: votes inside the fitted road, the
                  >= 3-frame / >= 2-position / 60 % share bar of method 2.9 (owner decision 4). The
                  fixture carries no marking class, so this fitter stays unproven until a fixture
                  with markings exists; it reports needs_review rather than guess.

Closed-choice type questions (leaf type, fence type, pole head) are answered by the VLM upstream and
passed in with --types {"answers": {"<id>": {"leaf_type": ["broadleaf", 0.95], ...}}}; confidence
below 0.7 is unknown and the entry goes to needs_review. --buildings skips objects whose
representative point falls inside a built building footprint (ownership, method step 3).
Deterministic, CPU-only.

Licences: numpy/scipy (BSD-3-Clause), scikit-image (BSD-3-Clause, some files BSD-2-Clause), skan
(BSD-3-Clause) - all read from the installed packages' own licence texts on 2026-12-14, matching the
method's section 6; Pillow (MIT-CMU). No models, no downloads.
"""
import argparse
import json
import os
import sys

import numpy as np
import skan
from PIL import Image
from scipy.interpolate import splprep, splev
from scipy.ndimage import binary_closing, binary_opening, distance_transform_edt, label as cclabel
from scipy.spatial import cKDTree
from skimage.measure import find_contours
from skimage.morphology import disk, skeletonize

MASK_TOL = 24
GROUND_AREA_KITS = ("site.road", "site.path", "site.area")
CURB_STEP_MIN, CURB_STEP_MAX = 0.06, 0.30
CURB_BAND = 1.5                 # +-m around the road edge a curb step is looked for (method 2.2
                                # starts at 1.0; calibrated to 1.5 on the synthetic scene so a
                                # slightly off road edge still finds the step)
TREE_CLUSTER_R = 0.6
TYPE_CONF_MIN = 0.7
FENCE_SPACING_RANGE = (0.8, 4.5)
FENCE_MIN_PEAKS = 4
POLE_HEAD_MIN_POINTS = 25


# ---------------------------------------------------------------- helpers

def poly_len(p):
    return float(np.sum(np.linalg.norm(np.diff(p, axis=0), axis=1))) if len(p) > 1 else 0.0


def resample(p, step):
    p = np.asarray(p, float)
    if len(p) < 2:
        return p
    t = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    tt = np.arange(0.0, t[-1], step)
    if tt.size == 0:
        return p
    return np.stack([np.interp(tt, t, p[:, 0]), np.interp(tt, t, p[:, 1])], axis=1)


def dist_pts_poly(pts, poly):
    """Min distance from (N,2) points to the polyline (M,2)."""
    best = np.full(len(pts), np.inf)
    for a, b in zip(poly[:-1], poly[1:]):
        ab = np.array(b, float) - np.array(a, float)
        L2 = float(ab @ ab)
        if L2 <= 0:
            best = np.minimum(best, np.linalg.norm(pts - np.array(a, float), axis=1))
            continue
        tt = np.clip(((pts - np.array(a, float)) @ ab) / L2, 0.0, 1.0)
        best = np.minimum(best, np.linalg.norm(pts - (np.array(a, float) + tt[:, None] * ab), axis=1))
    return best


def smooth_poly(p, step=0.25, trim=0.4):
    """Smoothing spline (scipy splprep) through a resampled polyline; straight input stays straight.

    Iteratively refits dropping points more than `trim` m off the current spline: a skeleton
    bulge at a junction merge must not bow a 6 m road edge metres off its chord."""
    p = np.asarray(p, float)
    if len(p) < 3:
        return resample(p, step)
    p = resample(p, 0.5)
    keep = np.ones(len(p), bool)
    fit = None
    for _ in range(4):
        q = p[keep]
        if len(q) < 3:
            break
        try:
            tck, _ = splprep([q[:, 0], q[:, 1]], k=min(3, len(q) - 1), s=max(0.02, 0.03 * len(q)))
            tt = np.linspace(0.0, 1.0, max(8, int(poly_len(q) / step)))
            fit = np.stack([splev(tt, tck)[0], splev(tt, tck)[1]], axis=1)
        except Exception:
            return resample(p, step)
        d = np.min([np.linalg.norm(q - f, axis=1) for f in fit], axis=0)
        nk = d <= trim
        if nk.sum() < 3 or bool((nk == keep).all()):
            break
        keep = nk
    return fit if fit is not None else resample(p, step)


def pca2(pts):
    """(centroid, major axis unit, minor axis unit, singular values) of 2D points."""
    c = pts.mean(axis=0)
    _, s, vt = np.linalg.svd(pts - c, full_matrices=False)
    return c, vt[0], vt[1], s


def clusters_of(pts2, radius):
    """Distance-radius clustering (union-find); returns index lists sorted by centroid (x, y)."""
    n = len(pts2)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in cKDTree(pts2).query_pairs(radius):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = [np.array(g) for g in groups.values()]
    out.sort(key=lambda g: (pts2[g].mean(axis=0)[0], pts2[g].mean(axis=0)[1]))
    return out


def point_in_poly(pt, poly):
    """Ray casting; poly (M,2)."""
    x, y = float(pt[0]), float(pt[1])
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0 + 1e-12) + x0:
            inside = not inside
    return inside


def shoelace(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def load_types(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    out = {}
    for key, answers in doc.get("answers", {}).items():
        clean = {}
        for k, v in answers.items():
            if isinstance(v, (list, tuple)) and len(v) == 2:
                clean[k] = (str(v[0]), float(v[1]))
        out[key] = clean
    return out


def type_answer(types, obj_id, key):
    """Closed-choice answer for obj_id/key with confidence >= TYPE_CONF_MIN, else None."""
    for k in (obj_id, f"site_{obj_id}"):
        if k in types and key in types[k]:
            val, conf = types[k][key]
            if conf >= TYPE_CONF_MIN:
                return val
    return None


# ---------------------------------------------------------------- inputs

def load_lift(lift_dir):
    with open(os.path.join(lift_dir, "lift.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    pn = np.load(os.path.join(lift_dir, "points.npz"))
    gn = np.load(os.path.join(lift_dir, "grid.npz"))
    return meta, pn["xyz"], pn["label"].astype(np.int16), pn["share"], gn


def load_palette(raw):
    with open(os.path.join(raw, "masks", "index.json"), encoding="utf-8") as fh:
        index = json.load(fh)
    kit_of = {}
    for p in index["palette"]:
        kit_of.setdefault(p["class"], set()).add(p["kit"])
    return {c: sorted(k)[0] for c, k in kit_of.items()}, index


def mask_class_frames(raw, kit):
    """Frames whose masks carry >= 1 pixel of `kit` (nearest palette colour within MASK_TOL)."""
    with open(os.path.join(raw, "masks", "index.json"), encoding="utf-8") as fh:
        index = json.load(fh)
    members = [p["rgb"] for p in index["palette"] if p.get("kit") == kit]
    frames = sorted(f[:-4] for f in os.listdir(os.path.join(raw, "masks")) if f.endswith(".png"))
    out = []
    for name in frames:
        img = np.asarray(Image.open(os.path.join(raw, "masks", name + ".png")).convert("RGB"), dtype=np.int16)
        if any((np.abs(img - np.array(rgb, dtype=np.int16)).max(axis=2) <= MASK_TOL).any() for rgb in members):
            out.append(name)
    return out


def load_line_tracks(path):
    """Optional LIMAP/LSD 3D line file (entry-51 convention): [{"p0": [x,y,z], "p1": [x,y,z]}]."""
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    lines = doc.get("lines", doc if isinstance(doc, list) else [])
    out = []
    for ln in lines:
        try:
            out.append((np.array(ln["p0"], float), np.array(ln["p1"], float)))
        except (KeyError, TypeError, ValueError):
            continue
    return out


# ---------------------------------------------------------------- kit fitters
# One fitter per kit. Each returns (items, reasons, ids): items is a list of param dicts (kit numbers
# only), ids the entry ids assigned through id_fn (so reasons and type lookups name the same object),
# reasons are needs_review strings. All bounds are starting values, calibrated once on the synthetic
# scene and logged (method step 6).

def fit_road(cells, cell, org, pts, label, label_idx, gz, id_fn):
    """Raster -> two-pass close/open -> skeleton -> skan paths -> smoothed edges + widths + junctions."""
    D0 = distance_transform_edt(cells)
    sk0 = skeletonize(cells)
    w0 = 2.0 * float(np.median(D0[sk0])) * cell if sk0.any() else 2.0
    mc1 = binary_closing(cells, disk(max(2, int(round(0.5 * w0 / cell)))))
    D1 = distance_transform_edt(mc1)
    sk1 = skeletonize(mc1)
    w_med = 2.0 * float(np.median(D1[sk1])) * cell if sk1.any() else w0
    r_close = max(2, int(round(0.5 * w_med / cell)))
    r_open = max(1, int(round(0.25 * w_med / cell)))
    mc = binary_closing(cells, disk(r_close))
    op = binary_opening(mc, disk(r_open))
    if op.sum() >= 0.85 * mc.sum():  # a narrow branch must survive the erosion
        mc = op
    skel = skeletonize(mc)
    if not skel.any():
        return [], ["no skeleton after morphology"], []
    g = skan.Skeleton(skel)
    coords = np.asarray(g.coordinates)  # (row, col)
    deg = np.asarray(g.degrees)

    def world(rc):
        return np.array([org[0] + (rc[1] + 0.5) * cell, org[1] + (rc[0] + 0.5) * cell])

    Dm = distance_transform_edt(mc)
    for _ in range(64):  # prune hair-like terminal spurs (short AND thinner than half the local width)
        drop = []
        for pi in g.paths_list():
            if max(deg[pi[0]], deg[pi[-1]]) > 1 or len(pi) * cell >= 0.8 * w_med:
                continue
            if 2.0 * float(np.median(Dm[tuple(np.asarray(g.coordinates)[pi].T)])) * cell < 0.5 * w_med:
                drop.append(int(pi[-1] if deg[pi[0]] <= 1 else pi[0]))
        if not drop:
            break
        skel = skel.copy()
        skel.flat[drop] = False
        g = skan.Skeleton(skel)
        coords = np.asarray(g.coordinates)
        deg = np.asarray(g.degrees)
    edges = []
    for pi in g.paths_list():
        if len(pi) < 2:
            continue
        rc = coords[pi]
        xy = np.array([world(r) for r in rc])
        edges.append({"xy": smooth_poly(xy),
                      "width": 2.0 * float(np.median(Dm[tuple(rc.T)])) * cell, "px": rc})
    juncs = []
    for j in np.nonzero(deg >= 3)[0]:
        rc = coords[j]
        for jn in juncs:
            if np.linalg.norm(jn["pxs"][-1] - rc) <= 2.0:
                jn["pxs"].append(rc)
                break
        else:
            juncs.append({"pxs": [rc]})
    jout = []
    for jn in juncs:
        at = np.mean([world(r) for r in jn["pxs"]], axis=0)
        touching = [e for e in edges if len(e["px"]) and
                    min(np.linalg.norm(e["px"][k] - r) for r in jn["pxs"]
                        for k in (0, len(e["px"]) - 1)) <= 2.0]
        jout.append({"at": at.tolist(), "kind": "X" if len(touching) >= 4 else "T",
                     "width": float(np.median([e["width"] for e in touching])) if touching else w_med})
    rp = pts[label == label_idx]
    surf_abs, surf_rel = _road_surface(rp, edges, gz)
    camber = _camber(rp, edges)
    resid = float(np.median(np.abs(rp[:, 2] - surf_abs))) if len(rp) else 0.0
    params = {"edges": [{"centerline": e["xy"].tolist(), "width": round(e["width"], 3)} for e in edges],
              "junctions": jout, "surface_z": round(surf_rel, 3), "camber": round(camber, 4),
              "residual": round(resid, 3)}
    return [params], [], [id_fn()]


def _road_surface(rp, edges, gz):
    m = np.zeros(len(rp), bool)
    for e in edges:
        m |= dist_pts_poly(rp[:, :2], np.array(e["xy"])) <= e["width"] / 2 + 0.2
    if not m.any():
        return gz, 0.0
    z = rp[m][:, 2]
    lo = z[z < gz + 0.6]
    surf = float(np.median(lo)) if len(lo) else float(np.median(z))
    return surf, surf - gz


def _camber(rp, edges):
    slopes = []
    for e in edges:
        xy = np.array(e["xy"])
        t = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))])
        for s in np.arange(0.0, max(t[-1], 1e-9), 0.5):
            i = min(int(np.searchsorted(t, s)), len(xy) - 1)
            c = xy[i]
            tan = xy[min(i + 1, len(xy) - 1)] - xy[max(i - 1, 0)]
            tan = tan / (np.linalg.norm(tan) + 1e-9)
            nrm = np.array([-tan[1], tan[0]])
            d = rp[:, :2] - c
            lat, ax = d @ nrm, d @ tan
            sel = (np.abs(ax) <= 0.25) & (np.abs(lat) <= e["width"] / 2)
            if sel.sum() >= 4:
                A = np.stack([lat[sel], np.ones(int(sel.sum()))], axis=1)
                try:
                    coef, *_ = np.linalg.lstsq(A, rp[sel][:, 2], rcond=None)
                    slopes.append(float(coef[0]))
                except np.linalg.LinAlgError:
                    pass
    return float(np.median(slopes)) if slopes else 0.0


def fit_curb(pts, label, curb_idx, road_params, gz, mask_frames, lines, id_fn):
    """Cross-section step detections along the fitted road edges, chained; photo agreement required.

    road_params: the fitted site.road entries (param dicts with edges/junctions/surface_z)."""
    if not road_params:
        return [], ["no fitted road edge to anchor the curb"], []
    curb_pts = pts[label == curb_idx]
    if len(curb_pts) < 6:
        return [], [f"curb support {len(curb_pts)} points (< 6): no cloud step"], []
    detections = []  # (median xy of the step points, step height)
    for rp in road_params:
        for e in rp["edges"]:
            xy = resample(np.array(e["centerline"]), 0.5)
            tan = np.gradient(xy, axis=0)
            tan /= (np.linalg.norm(tan, axis=1, keepdims=True) + 1e-9)
            nrm = np.stack([-tan[:, 1], tan[:, 0]], axis=1)
            road_z = gz + rp["surface_z"]   # the fitted road surface, not the band median:
                                            # curb points inside the band would lift it
            for side in (-1, +1):
                edge = xy + side * (e["width"] / 2) * nrm
                for i in range(len(xy)):
                    band = np.linalg.norm(pts[:, :2] - edge[i], axis=1) <= CURB_BAND
                    if band.sum() < 3:
                        continue
                    sel = (band & (label == curb_idx)
                           & (pts[:, 2] >= road_z + CURB_STEP_MIN)
                           & (pts[:, 2] <= road_z + CURB_STEP_MAX))
                    if sel.sum() >= 3:
                        detections.append((np.median(pts[sel][:, :2], axis=0),
                                           float(np.median(pts[sel][:, 2]) - road_z)))
    if not detections:
        return [], ["no cloud step detected along any road edge"], []
    dxy = np.array([d[0] for d in detections])
    steps = np.array([d[1] for d in detections])
    polys = []
    for gidx in clusters_of(dxy, 2.0):  # sections are 0.5 m apart; allow three missing sections
        if len(gidx) < 4:
            continue
        p = dxy[gidx]
        c, ax, mn, _ = pca2(p)
        if np.abs((p - c) @ mn).max() < 0.12 and poly_len(p) > 1.0:
            polys.append(np.array([p[np.argmin((p - c) @ ax)], p[np.argmax((p - c) @ ax)]]))
        else:
            polys.append(resample(p[np.argsort((p - c) @ ax)], 0.5))
    # merge collinear, near-contiguous runs (sparse sections must not fragment one curb);
    # the junction gap is 4.5 m, so a 2.0 m merge never bridges it
    merged = True
    while merged and len(polys) > 1:
        merged = False
        for i in range(len(polys)):
            for j in range(len(polys)):
                if i == j or i >= len(polys) or j >= len(polys):
                    continue
                a, b = polys[i], polys[j]
                best = None
                for pa in (a[0], a[-1]):
                    for pb in (b[0], b[-1]):
                        d = float(np.linalg.norm(pa - pb))
                        if best is None or d < best[0]:
                            best = (d, pa, pb)
                if best[0] <= 2.0:
                    ta = a[-1] - a[0]
                    tb = b[-1] - b[0]
                    cos = float(ta @ tb / (np.linalg.norm(ta) * np.linalg.norm(tb) + 1e-9))
                    if abs(cos) >= 0.94:  # within 20 degrees: one straight curb
                        if best[1] is a[0]:
                            a = a[::-1]
                        if best[2] is b[-1]:
                            b = b[::-1]
                        polys[i] = np.concatenate([a, b[1:]])
                        polys.pop(j)
                        merged = True
                        break
            if merged:
                break
    if not polys:
        return [], ["no chained curb run (>= 4 detections within 2 m)"], []
    # width per polyline: 2 x the median distance of the curb points around it
    d_all = np.min([dist_pts_poly(curb_pts[:, :2], q) for q in polys], axis=0)
    near = d_all <= 0.5
    if near.sum() >= 8:
        width, width_measured = 2.0 * float(np.median(d_all[near])), True
    else:
        width, width_measured = 0.25, False
    step = float(np.median(steps))
    surface = float(np.median([rp["surface_z"] for rp in road_params]))
    photo = len(mask_frames) >= 2
    if not photo and lines:
        for d in detections:
            for p0, _p1 in lines:
                if np.linalg.norm(p0[:2] - d[0]) <= 0.4 and abs(p0[2] - (gz + d[1])) <= 0.15:
                    photo = True
                    break
            if photo:
                break
    reasons = [] if photo else ["curb unconfirmed: cloud step without a photo line or curb mask"]
    if not width_measured:
        reasons.append("curb width is the class default 0.25 m (too few curb points nearby)")
    return [{"polylines": [q.tolist() for q in polys], "width": round(width, 3),
             "width_measured": width_measured, "step_above_road": round(step, 3),
             "top_z": round(surface + step, 3), "residual": round(float(np.median(steps)), 3)}], \
        reasons, [id_fn()]


def fit_area(cells, cell, org, min_cells, pts, label, cls_idx, gz, id_fn):
    """Class cells -> close -> components -> contour polygons; too-little-evidence stays plain ground."""
    mc = binary_closing(cells, disk(3))
    lab, n = cclabel(mc)
    zs = pts[label == cls_idx][:, 2]
    surface_z = round(float(np.median(zs)) - gz, 3) if len(zs) else 0.0
    out, ids = [], []
    for k in range(1, n + 1):
        comp = lab == k
        if comp.sum() < min_cells:
            continue
        contours = find_contours(np.pad(comp, 1).astype(float), 0.5)
        polys = []
        for c in contours:
            rc = c - 1.0
            xy = np.stack([org[0] + (rc[:, 1] + 0.5) * cell, org[1] + (rc[:, 0] + 0.5) * cell], axis=1)
            if len(xy) >= 4:
                polys.append(xy)
        if not polys:
            continue
        out.append({"boundary": [p.tolist() for p in polys],
                    "area_m2": round(float(comp.sum()) * cell * cell, 2),
                    "surface_z": surface_z})
        ids.append(id_fn())
    return out, [], ids


def fit_tree(pts, label, tree_idx, gz, types, id_fn):
    """Clusters -> base, height, crown base, 8 sector radii, sphere-vs-cone profile, leaf type."""
    tp = pts[label == tree_idx]
    if len(tp) < 20:
        return [], [f"tree support {len(tp)} points (< 20)"], []
    items, reasons, ids = [], [], []
    for gidx in clusters_of(tp[:, :2], TREE_CLUSTER_R):
        p = tp[gidx]
        if len(p) < 20:
            continue
        oid = id_fn()
        low = p[p[:, 2] <= gz + 0.5]
        base = low[:, :2].mean(axis=0) if len(low) >= 3 else p[:, :2].mean(axis=0)
        height = float(p[:, 2].max() - gz)
        rel = p[:, :2] - base
        rad = np.linalg.norm(rel, axis=1)
        zb = np.floor((p[:, 2] - gz) / 0.25).astype(int)
        bins = {}
        for b, r in zip(zb, rad):
            if b >= 0:
                bins[b] = max(bins.get(b, 0.0), float(r))
        if not bins:
            continue
        keys = sorted(bins)
        max_r = max(bins.values())
        thr = 0.5 * max_r
        # crown base: lowest bin at half the max radius whose next bin also holds (a leaked
        # ground point near the trunk, alone in its bin, must not pull it down)
        cand = [b for b in keys if bins[b] >= thr and bins.get(b + 1, 0.0) >= thr]
        crown_base = (min(cand) if cand else min(b for b in keys if bins[b] >= thr)) * 0.25
        ang = np.arctan2(rel[:, 1], rel[:, 0])
        crown = (p[:, 2] - gz) >= crown_base - 0.2
        sec = []
        for s in range(8):
            m = crown & (ang >= -np.pi + s * np.pi / 4) & (ang < -np.pi + (s + 1) * np.pi / 4)
            sec.append(float(rad[m].max()) if m.any() else 0.0)
        # profile from the crown bins only (trunk bins are flat and would bias both fits)
        keys = [b for b in keys if b * 0.25 >= crown_base - 0.25]
        zs = np.array([b * 0.25 + 0.125 for b in keys])
        rs = np.array([bins[b] for b in keys])
        A = np.stack([np.ones_like(zs), zs, zs ** 2], axis=1)
        coef, *_ = np.linalg.lstsq(A, rs ** 2, rcond=None)
        res_sphere = float(np.mean((A @ coef - rs ** 2) ** 2))
        A2 = np.stack([np.ones_like(zs), zs], axis=1)
        coef2, *_ = np.linalg.lstsq(A2, rs, rcond=None)
        res_cone = float(np.mean((A2 @ coef2 - rs) ** 2))
        profile = "round" if res_sphere <= res_cone else "conical"
        leaf = type_answer(types, oid, "leaf_type")
        item = {"trunk_base": [round(float(base[0]), 3), round(float(base[1]), 3), round(gz, 3)],
                "height": round(height, 3), "crown_base_height": round(float(crown_base), 3),
                "crown_radius_sectors": [round(s, 3) for s in sec], "profile": profile,
                "leaf_type": leaf or "unknown", "residual": round(min(res_sphere, res_cone), 4)}
        if leaf is None:
            item["_review"] = f"{oid}: leaf_type unknown (closed-choice question unanswered)"
        items.append(item)
        ids.append(oid)
    if not items:
        return [], ["no tree cluster with >= 20 points"], []
    return items, reasons, ids


def fit_hedge_bush(pts, label, cls_idx, gz, kit, id_fn):
    """Clusters -> PCA aspect > 3 hedge (centreline + width + height + top), else bush ellipsoid."""
    hp = pts[label == cls_idx]
    name = kit.split(".")[-1]
    if len(hp) < 30:
        return [], [f"{kit} support {len(hp)} points (< 30)"], []
    items, ids = [], []
    for gidx in clusters_of(hp[:, :2], 0.8):
        p = hp[gidx]
        if len(p) < 30:
            continue
        oid = id_fn()
        c, ax, mn, sv = pca2(p[:, :2])
        aspect = float(sv[0] / max(sv[1], 1e-9))
        height = float(p[:, 2].max() - gz)
        if aspect > 3.0:
            t = (p[:, :2] - c) @ ax
            ends = np.array([c + ax * t.min(), c + ax * t.max()])
            lat = (p[:, :2] - c) @ mn
            width = float(np.percentile(lat, 90) - np.percentile(lat, 10))
            zs = p[:, 2]
            mid = np.abs(t) <= 0.2 * max(t.max() - t.min(), 1e-9)
            top = "flat" if abs(float(np.median(zs[mid]) - np.median(zs))) < 0.15 * height else "rounded"
            items.append({"kind": "hedge", "centerline": ends.tolist(), "width": round(width, 3),
                          "height": round(height, 3), "top": top, "residual": round(aspect, 2)})
        else:
            items.append({"kind": "bush",
                          "centre": [round(float(c[0]), 3), round(float(c[1]), 3), round(gz, 3)],
                          "radii": [round(float(np.percentile((p[:, :2] - c) @ ax, 95)
                                          - np.percentile((p[:, :2] - c) @ ax, 5)) / 2, 3),
                                    round(float(np.percentile((p[:, :2] - c) @ mn, 95)
                                          - np.percentile((p[:, :2] - c) @ mn, 5)) / 2, 3),
                                    round(height / 2, 3)],
                          "residual": round(aspect, 2)})
        ids.append(oid)
    if not items:
        return [], [f"no {name} cluster with >= 30 points"], []
    return items, [], ids


def fit_fence(pts, label, fence_idx, gz, types, id_fn):
    """PCA polyline; height from the top; post spacing only from >= 4 density peaks in the plausible range."""
    fp = pts[label == fence_idx]
    if len(fp) < 8:
        return [], [f"fence support {len(fp)} points (< 8)"], []
    c, ax, _, sv = pca2(fp[:, :2])
    aspect = float(sv[0] / max(sv[1], 1e-9))
    t = (fp[:, :2] - c) @ ax
    if aspect > 3.0:
        line = np.array([c + ax * t.min(), c + ax * t.max()])
    else:
        line = np.array([fp[:, :2].min(axis=0), fp[:, :2].max(axis=0)])
    height = float(fp[:, 2].max() - gz)   # the top rail line; sparse support, so no percentile
    h, edges = np.histogram(t, bins=max(8, int(poly_len(line) / 0.05)))
    centers = (edges[:-1] + edges[1:]) / 2
    peaks = [i for i in range(1, len(h) - 1)
             if h[i] >= 3 and h[i] >= 0.5 * h.max() and h[i] >= h[i - 1] and h[i] >= h[i + 1]]
    spacing = None
    if len(peaks) >= FENCE_MIN_PEAKS:
        pos = np.sort(centers[peaks])
        gaps = np.diff(pos)
        gaps = gaps[(gaps >= FENCE_SPACING_RANGE[0]) & (gaps <= FENCE_SPACING_RANGE[1])]
        if len(gaps) >= 2:
            spacing = float(np.median(gaps))
    oid = id_fn()
    ftype = type_answer(types, oid, "fence_type")
    reasons = []
    if spacing is None:
        reasons.append(f"{oid}: post_spacing unknown ({len(fp)} fence points, no post line tracks)")
    if ftype is None:
        reasons.append(f"{oid}: fence_type unknown (closed-choice question unanswered)")
    return [{"polyline": line.tolist(), "height": round(height, 3),
             "post_spacing": round(spacing, 3) if spacing is not None else None,
             "type": ftype or "unknown", "residual": round(aspect, 2)}], reasons, [oid]


def fit_pole(pts, label, pole_idx, gz, types, id_fn):
    """Base, height, shaft tilt, RANSAC circle radius, head geometry (evidence-barred)."""
    pp = pts[label == pole_idx]
    if len(pp) < 8:
        return [], [f"pole support {len(pp)} points (< 8)"], []
    low = pp[pp[:, 2] <= gz + 0.6]
    base = low[:, :2].mean(axis=0) if len(low) >= 3 else pp[:, :2].mean(axis=0)
    height = float(pp[:, 2].max() - gz)
    rel = pp[:, :2] - base
    rad = np.linalg.norm(rel, axis=1)
    band = (pp[:, 2] - gz >= 0.3) & (pp[:, 2] - gz <= 1.5)
    radius = _circle_radius(pp[band][:, :2]) if band.sum() >= 4 else None
    if radius is None:
        radius = _circle_radius(pp[:, :2])
    shaft = rad <= (radius + 0.15) if radius else rad <= 0.5
    sp = pp[shaft]
    tilt = 0.0
    if len(sp) >= 6:
        zb = np.floor((sp[:, 2] - gz) / 0.5).astype(int)
        cx, cy, cz = [], [], []
        for b in np.unique(zb):
            m = zb == b
            if m.sum() >= 2:
                cx.append(float(sp[m][:, 0].mean()))
                cy.append(float(sp[m][:, 1].mean()))
                cz.append(float(sp[m][:, 2].mean()))
        if len(cx) >= 3:
            A = np.stack([cz, np.ones(len(cz))], axis=1)
            kx, *_ = np.linalg.lstsq(A, cx, rcond=None)
            ky, *_ = np.linalg.lstsq(A, cy, rcond=None)
            tilt = float(np.degrees(np.arctan(np.hypot(kx[0], ky[0]))))
    head_z = arm = None
    r_hi = float(np.percentile(rad, 90))
    hb = pp[(pp[:, 2] - gz) > 0.6 * height]
    hb = hb[np.linalg.norm(hb[:, :2] - base, axis=1) > max(r_hi * 0.8, 0.15)]
    if len(hb) >= POLE_HEAD_MIN_POINTS:
        head_z = float(np.median(hb[:, 2] - gz))
        hc, hax, _, _ = pca2(hb[:, :2])
        proj = (hb[:, :2] - hc) @ hax
        arm = float(proj.max() - proj.min())
    oid = id_fn()
    head = type_answer(types, oid, "head")
    reasons = []
    if head is None:
        reasons.append(f"{oid}: head type unknown (closed-choice question unanswered)")
    if head_z is None:
        reasons.append(f"{oid}: head geometry weak (< {POLE_HEAD_MIN_POINTS} points in the head band)")
    return [{"base": [round(float(base[0]), 3), round(float(base[1]), 3), round(gz, 3)],
             "height": round(height, 3), "tilt_deg": round(tilt, 2),
             "radius": round(radius, 3) if radius else None, "head": head or "unknown",
             "head_z": round(head_z, 3) if head_z is not None else None,
             "arm_length": round(arm, 3) if arm is not None else None,
             "residual": round(tilt, 2)}], reasons, [oid]


def _circle_radius(xy):
    """Seeded RANSAC circle (axis-then-circle; pyRANSAC-3D is the reference tool), algebraic refinement."""
    if len(xy) < 3:
        return None
    rng = np.random.default_rng(0)
    n = len(xy)
    best = None
    for _ in range(256):
        i, j, k = (int(v) for v in rng.integers(0, n, 3))
        if i == j or j == k or i == k:
            continue
        (ax, ay), (bx, by), (cx, cy) = xy[i], xy[j], xy[k]
        dd = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        if abs(dd) < 1e-9:
            continue
        ux = ((ax ** 2 + ay ** 2) * (by - cy) + (bx ** 2 + by ** 2) * (cy - ay)
              + (cx ** 2 + cy ** 2) * (ay - by)) / dd
        uy = ((ax ** 2 + ay ** 2) * (cx - bx) + (bx ** 2 + by ** 2) * (ax - cx)
              + (cx ** 2 + cy ** 2) * (bx - ax)) / dd
        r0 = float(np.hypot(ax - ux, ay - uy))
        if r0 <= 0 or r0 > 2.0:
            continue
        inl = np.abs(np.linalg.norm(xy - np.array([ux, uy]), axis=1) - r0) <= 0.08
        if best is None or int(inl.sum()) > best[0]:
            best = (int(inl.sum()), r0, inl)
    if best is None:
        return None
    _, r0, inl = best
    if inl.sum() >= 3:
        x, y = xy[inl][:, 0], xy[inl][:, 1]
        A = np.stack([x, y, np.ones_like(x)], axis=1)
        try:
            coef, *_ = np.linalg.lstsq(A, x ** 2 + y ** 2, rcond=None)
            cx, cy = coef[0] / 2, coef[1] / 2
            r0 = float(np.sqrt(max(coef[2] + cx ** 2 + cy ** 2, 1e-9)))
        except np.linalg.LinAlgError:
            pass
    return r0


def fit_marking(pts, label, mark_idx, road_params, min_frames, gz):
    """Marking votes inside the fitted road (method 2.9). Unproven without a marking fixture: reports
    needs_review rather than guess."""
    mp = pts[label == mark_idx]
    if len(mp) == 0:
        return [], ["no marking-labeled points"], []
    inside = np.zeros(len(mp), bool)
    for rp in road_params:
        for e in rp["edges"]:
            inside |= dist_pts_poly(mp[:, :2], np.array(e["centerline"])) <= e["width"] / 2 + 0.3
    mp = mp[inside]
    if len(mp) == 0:
        return [], ["no marking points inside the fitted road"], []
    return [{"points": len(mp), "residual": 0.0}], \
        [f"marking fit not proven (fixture carries no marking class); needs per-frame vote attribution "
         f"with >= {min_frames} frames from >= 2 camera positions 5 m apart"], []


# ---------------------------------------------------------------- driver

KIT_ORDER = ("site.road", "site.path", "site.curb", "site.area", "site.tree",
             "site.hedge", "site.bush", "site.fence", "site.pole", "site.marking")


def build_card(lift_dir, raw, types, buildings, lines, min_marking_frames, min_area_cells):
    meta, pts, label, share, grid = load_lift(lift_dir)
    kit_of, _index = load_palette(raw)
    classes = meta["classes"]
    cidx = {c: i for i, c in enumerate(classes)}
    cell = float(grid["cell"])
    org = np.array(grid["origin"])
    shape = tuple(meta["grid_shape"])  # [nx, ny]; labels are rows=y, cols=x
    glab = np.asarray(grid["labels"]).reshape(shape[1], shape[0])
    gz_idx = [cidx[c] for c in classes if kit_of.get(c) in GROUND_AREA_KITS]
    gz_pts = pts[np.isin(label, gz_idx)] if gz_idx else pts[label >= 0]
    gz = float(np.median(gz_pts[:, 2])) if len(gz_pts) else 0.0
    voters = meta.get("voters", [])
    footprints = []
    if buildings:
        with open(buildings, encoding="utf-8") as fh:
            bdoc = json.load(fh)
        footprints = [np.array(f, float) for f in bdoc.get("footprints", [])]
    entries, skipped, notes = [], [], {}
    road_params = []
    counters = {}

    def id_fn(kit_short):
        def _id():
            counters[kit_short] = counters.get(kit_short, 0) + 1
            return f"{kit_short}_{counters[kit_short]}"
        return _id

    def add(items, reasons, ids, kit, cls):
        for params, eid in zip(items, ids):
            ci = cidx[cls]
            m = label == ci
            n = int(m.sum())
            nr = list(reasons)
            own = params.pop("_review", None)   # a fitter's per-object reason (e.g. one tree of many)
            if own:
                nr.append(own)
            entries.append({"id": eid, "kit": kit, "class": cls, "params": params,
                            "evidence": {"frames": list(voters), "points": n,
                                         "share_median": round(float(np.median(share[m])), 3) if n else 0.0},
                            "needs_review": nr or None})

    for kit in KIT_ORDER:
        cls_list = [c for c in classes if kit_of.get(c) == kit]
        if not cls_list:
            continue
        if kit in ("site.road", "site.path"):
            short = "road" if kit == "site.road" else "path"
            for c in cls_list:
                cells = glab == cidx[c]
                if not cells.any():
                    continue
                items, reasons, ids = fit_road(cells, cell, org, pts, label, cidx[c], gz, id_fn(short))
                if kit == "site.road":
                    road_params.extend(items)
                add(items, reasons, ids, kit, c)
        elif kit == "site.curb":
            c = cls_list[0]
            items, reasons, ids = fit_curb(pts, label, cidx[c], road_params, gz,
                                           mask_class_frames(raw, kit), lines, id_fn("curb"))
            if not items and reasons:
                notes["curb"] = reasons
            add(items, reasons, ids, kit, c)
        elif kit == "site.area":
            for c in cls_list:
                cells = glab == cidx[c]
                if not cells.any():
                    continue
                items, reasons, ids = fit_area(cells, cell, org, min_area_cells, pts, label, cidx[c], gz,
                                               id_fn(f"area_{c}"))
                add(items, reasons, ids, kit, c)
        elif kit == "site.tree":
            c = cls_list[0]
            items, reasons, ids = fit_tree(pts, label, cidx[c], gz, types, id_fn("tree"))
            add(items, reasons, ids, kit, c)
        elif kit in ("site.hedge", "site.bush"):
            c = cls_list[0]
            items, reasons, ids = fit_hedge_bush(pts, label, cidx[c], gz, kit, id_fn(kit.split(".")[-1]))
            add(items, reasons, ids, kit, c)
        elif kit == "site.fence":
            c = cls_list[0]
            items, reasons, ids = fit_fence(pts, label, cidx[c], gz, types, id_fn("fence"))
            add(items, reasons, ids, kit, c)
        elif kit == "site.pole":
            c = cls_list[0]
            items, reasons, ids = fit_pole(pts, label, cidx[c], gz, types, id_fn("pole"))
            add(items, reasons, ids, kit, c)
        elif kit == "site.marking":
            c = cls_list[0]
            items, reasons, ids = fit_marking(pts, label, cidx[c], road_params, min_marking_frames, gz)
            add(items, reasons, ids, kit, c)
    kept = []
    for e in entries:
        rep = _representative(e)
        if rep is not None and any(point_in_poly(rep, f) for f in footprints):
            skipped.append(e["id"])
            continue
        kept.append(e)
    return {"schema": "structure-card/1", "domain": "site", "generated_by": "site/site_card.py",
            "ground_z": round(gz, 3), "cell": round(cell, 4), "voters": voters,
            "objects": kept, "skipped": skipped, "notes": notes,
            "params": {"min_marking_frames": min_marking_frames, "min_area_cells": min_area_cells}}


def _representative(e):
    p = e["params"]
    for key in ("trunk_base", "base", "centre"):
        if key in p:
            return np.array(p[key][:2])
    for key in ("polyline", "centerline"):
        if key in p and p[key]:
            return np.mean(np.array(p[key]), axis=0)
    if p.get("edges"):
        return np.mean(np.array(p["edges"][0]["centerline"]), axis=0)
    if p.get("boundary"):
        return np.mean(np.array(p["boundary"][0]), axis=0)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lift", required=True, help="step-2 lift output dir (lift.json, points.npz, grid.npz)")
    ap.add_argument("--raw", required=True, help="scene raw dir (masks/index.json, frames.json)")
    ap.add_argument("--out", required=True, help="site.json path or output dir")
    ap.add_argument("--types", default=None,
                    help='closed-choice VLM answers: {"answers": {id: {key: [value, conf]}}}')
    ap.add_argument("--buildings", default=None,
                    help='built building footprints to skip: {"footprints": [[[x,y],...]]}')
    ap.add_argument("--lines", default=None, help="optional LIMAP/LSD 3D line file for curb confirmation")
    ap.add_argument("--min-marking-frames", type=int, default=3)
    ap.add_argument("--min-area-cells", type=int, default=32)
    args = ap.parse_args(argv)
    card = build_card(os.path.abspath(args.lift), os.path.abspath(args.raw), load_types(args.types),
                      args.buildings, args.lines, args.min_marking_frames, args.min_area_cells)
    out = args.out
    if os.path.isdir(out) or out.endswith(os.sep):
        os.makedirs(out, exist_ok=True)
        out = os.path.join(out, "site.json")
    else:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(card, fh, indent=1)
    built = [o["id"] for o in card["objects"] if not o["needs_review"]]
    review = [o["id"] for o in card["objects"] if o["needs_review"]]
    print(f"site_card: {len(card['objects'])} objects ({len(built)} built, {len(review)} needs_review), "
          f"ground_z {card['ground_z']}")
    for o in card["objects"]:
        tag = "built" if not o["needs_review"] else "REVIEW: " + "; ".join(o["needs_review"])
        print(f"  {o['id']} ({o['kit']}): {tag}")
    if card["skipped"]:
        print(f"  skipped (building footprint): {card['skipped']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())