#!/usr/bin/env python3
"""terrain_paths.py - roads and paths as continuous strips: centrelines, widths, bridged gaps, dirt paths.

    terrain_paths.py --zones zones.npz [--bases terrain/bases.json] [--min-elong 4] [--min-width 0.8]
                     [--max-width 8] [--max-angle 30] [--gap-widths 3] [--gap-min 2] [--max-conf-other 0.5]
                     [--dirt-max-width 4] [--simplify 0.4] --out zones_paths.npz

One rule set for every scene. Roads are continuous; the evidence is broken by cars, trees and shadows.
1. Per path-capable class (asphalt, gravel, paving, concrete, soil): Zhang-Suen thinning (Zhang & Suen 1984,
   CACM 27(3)) of the class mask, width = 2 x the Euclidean distance to the class border along the skeleton.
2. The skeleton becomes a graph (end points, junctions, edges); spurs (an end edge shorter than 1.5 x its
   width that meets a junction) are pruned; edges are simplified (Ramer-Douglas-Peucker, --simplify m).
3. A component is a strip when its skeleton length / median width >= --min-elong and its median width lies
   in [--min-width, --max-width] m.
4. Gaps: two strip end points of the same class are bridged when the gap is at most
   max(--gap-min, --gap-widths x their mean width), both end directions point at each other within
   --max-angle, the straight gap crosses no building base box and at most --max-conf-other of its cells
   are confidently (prob >= 0.8) another class. Greedy by length, each end used once. The bridge is drawn
   at the mean width of its ends.
5. Soil strips no wider than --dirt-max-width become `dirt_path` (shape decides, not colour).
Checks (paths.json): strips and components per class before/after, bridges (count, length, share of strip
length; every bridge listed), dangling ends away from the mesh edge / a building / another strip, width
variation per edge (CV), strip cells inside base boxes (must be 0 for bridges).
Out: zones_paths.npz (zones.npz keys, labels/classes updated, `bridged` mask) + paths.json
{strips: [{class, edges: [{points [[x,y]...], widths [...]}]}], bridges, checks}. numpy + scipy.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from scipy import ndimage

PATH_CAPABLE = ("asphalt", "gravel", "paving", "concrete", "soil")
N8 = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]   # P2..P9 clockwise from north


def thin(mask):
    """Zhang-Suen thinning, vectorised."""
    m = np.pad(mask.astype(np.uint8), 1)
    while True:
        changed = False
        for step in (0, 1):
            P = [np.roll(np.roll(m, -dy, 0), -dx, 1) for dy, dx in N8]
            B = P[0] + P[1] + P[2] + P[3] + P[4] + P[5] + P[6] + P[7]
            seq = P + [P[0]]
            A = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.uint8) for i in range(8))
            p2, p4, p6, p8 = P[0], P[2], P[4], P[6]
            if step == 0:
                c = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
            else:
                c = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
            kill = (m == 1) & (B >= 2) & (B <= 6) & (A == 1) & c
            if kill.any():
                m[kill] = 0
                changed = True
        if not changed:
            break
    return m[1:-1, 1:-1].astype(bool)


def nbr_count(sk):
    k = np.ones((3, 3), int)
    k[1, 1] = 0
    return ndimage.convolve(sk.astype(int), k, mode="constant") * sk


def trace_edges(sk):
    """-> list of ordered pixel paths (iy, ix) between nodes; junction pixels end edges."""
    cnt = nbr_count(sk)
    junction = sk & (cnt >= 3)
    body = sk & ~junction
    lab, n = ndimage.label(body, structure=np.ones((3, 3)))
    edges = []
    objs = ndimage.find_objects(lab)
    for i, sl in enumerate(objs, 1):
        if sl is None:
            continue
        ys, xs = np.nonzero(lab[sl] == i)
        ys, xs = ys + sl[0].start, xs + sl[1].start
        pts = set(zip(ys.tolist(), xs.tolist()))
        # start at a pixel with <= 1 neighbour inside the edge
        def inner_deg(p):
            return sum((p[0] + dy, p[1] + dx) in pts for dy, dx in N8)
        start = next((p for p in pts if inner_deg(p) <= 1), next(iter(pts)))
        path, seen, cur = [start], {start}, start
        while True:
            nxt = [(cur[0] + dy, cur[1] + dx) for dy, dx in N8 if (cur[0] + dy, cur[1] + dx) in pts
                   and (cur[0] + dy, cur[1] + dx) not in seen]
            if not nxt:
                break
            nxt.sort(key=lambda q: abs(q[0] - cur[0]) + abs(q[1] - cur[1]))     # 4-neighbours first
            cur = nxt[0]
            seen.add(cur)
            path.append(cur)
        ends_at_junction = []
        for p in (path[0], path[-1]):
            ends_at_junction.append(any(0 <= p[0] + dy < sk.shape[0] and 0 <= p[1] + dx < sk.shape[1]
                                        and junction[p[0] + dy, p[1] + dx] for dy, dx in N8))
        edges.append({"pix": np.array(path), "junction": ends_at_junction})
    return edges, junction


def rdp(P, tol):
    if len(P) < 3:
        return np.arange(len(P))
    a, b = P[0], P[-1]
    ab = b - a
    L = np.linalg.norm(ab)
    if L < 1e-9:
        d = np.linalg.norm(P - a, axis=1)
    else:
        d = np.abs(ab[0] * (P[:, 1] - a[1]) - ab[1] * (P[:, 0] - a[0])) / L
    i = int(d.argmax())
    if d[i] <= tol:
        return np.array([0, len(P) - 1])
    left = rdp(P[:i + 1], tol)
    right = rdp(P[i:], tol) + i
    return np.r_[left[:-1], right]


def line_cells(p, q, shape):
    n = int(max(abs(q[0] - p[0]), abs(q[1] - p[1]))) + 1
    t = np.linspace(0, 1, n)
    ys = np.round(p[0] + (q[0] - p[0]) * t).astype(int)
    xs = np.round(p[1] + (q[1] - p[1]) * t).astype(int)
    ok = (ys >= 0) & (ys < shape[0]) & (xs >= 0) & (xs < shape[1])
    return ys[ok], xs[ok]


def box_mask(shape, x0, y0, G, bases_path):
    m = np.zeros(shape, bool)
    if not bases_path:
        return m
    xs = x0 + (np.arange(shape[1]) + 0.5) * G
    ys = y0 + (np.arange(shape[0]) + 0.5) * G
    for b in json.load(open(bases_path, encoding="utf-8"))["bases"]:
        bx0, by0, bx1, by1 = b["box"]
        m |= ((ys >= min(by0, by1)) & (ys <= max(by0, by1)))[:, None] & \
             ((xs >= min(bx0, bx1)) & (xs <= max(bx0, bx1)))[None, :]
    return m


def analyse(mask, G, a):
    """skeleton graph of one class mask -> (edges with widths, per-component strip flag, end points)."""
    sk = thin(mask)
    dist = ndimage.distance_transform_edt(mask) * G
    edges, junction = trace_edges(sk)
    kept = []
    for e in edges:
        pix = e["pix"]
        w = 2.0 * dist[pix[:, 0], pix[:, 1]]
        length = len(pix) * G
        is_end = [not j for j in e["junction"]]
        if any(is_end) and not all(is_end) and length < 1.5 * float(np.median(w)):
            continue                                            # spur
        e["w"] = w
        e["len"] = length
        e["is_end"] = is_end
        kept.append(e)
    comp, n = ndimage.label(mask, structure=np.ones((3, 3)))
    comp_len = np.zeros(n + 1)
    comp_w = [[] for _ in range(n + 1)]
    for e in kept:
        c = comp[e["pix"][0, 0], e["pix"][0, 1]]
        e["comp"] = int(c)
        comp_len[c] += e["len"]
        comp_w[c].extend(e["w"].tolist())
    strip = np.zeros(n + 1, bool)
    medw = np.zeros(n + 1)
    for c in range(1, n + 1):
        if comp_w[c]:
            medw[c] = float(np.median(comp_w[c]))
            strip[c] = (a.min_width <= medw[c] <= a.max_width) and comp_len[c] / max(medw[c], 1e-6) >= a.min_elong
    return kept, comp, strip, medw


def end_points(edges, strip, G, look=3.0):
    """strip end points with outward direction (unit, in cell coords) and local width."""
    out = []
    for e in edges:
        if not strip[e["comp"]]:
            continue
        pix = e["pix"].astype(float)
        k = max(2, int(look / G))
        for side, flag in ((0, e["is_end"][0]), (1, e["is_end"][1])):
            if not flag:
                continue
            if side == 0:
                p, q = pix[0], pix[min(k, len(pix) - 1)]
                w = float(np.median(e["w"][:k]))
            else:
                p, q = pix[-1], pix[max(-k - 1, -len(pix))]
                w = float(np.median(e["w"][-k:]))
            d = p - q
            nrm = np.linalg.norm(d)
            if nrm < 1e-9:
                continue
            out.append({"p": p, "dir": d / nrm, "w": w, "comp": e["comp"]})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zones", required=True)
    ap.add_argument("--bases", default="")
    ap.add_argument("--min-elong", type=float, default=4.0)
    ap.add_argument("--min-width", type=float, default=0.8)
    ap.add_argument("--max-width", type=float, default=8.0)
    ap.add_argument("--max-angle", type=float, default=30.0)
    ap.add_argument("--gap-widths", type=float, default=3.0)
    ap.add_argument("--gap-min", type=float, default=2.0)
    ap.add_argument("--max-conf-other", type=float, default=0.5)
    ap.add_argument("--dirt-max-width", type=float, default=4.0)
    ap.add_argument("--simplify", type=float, default=0.4)
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", default="")
    a = ap.parse_args(argv)

    z = np.load(a.zones)
    labels = z["labels"].astype(np.int16).copy()
    classes = [str(c) for c in z["classes"]]
    x0, y0, G = float(z["x0"]), float(z["y0"]), float(z["G"])
    prob = z["prob_max"].astype(float) if "prob_max" in z.files else np.zeros(labels.shape)
    mesh = labels >= 0
    boxes = box_mask(labels.shape, x0, y0, G, a.bases)
    edge_of_mesh = mesh & ~ndimage.binary_erosion(mesh, iterations=max(1, int(2.0 / G)))
    bridged = np.zeros(labels.shape, bool)
    strips_out, bridges_out = [], []
    before, after = {}, {}
    total_strip_len = 0.0
    dangling = 0
    cvs = []
    all_strip = np.zeros(labels.shape, bool)
    per_class = {}
    for ci, cname in enumerate(classes):
        if cname not in PATH_CAPABLE:
            continue
        mask = labels == ci
        if mask.sum() < 20:
            continue
        before[cname] = int(ndimage.label(mask, structure=np.ones((3, 3)))[1])
        edges, comp, strip, medw = analyse(mask, G, a)
        ends = end_points(edges, strip, G)
        # candidate bridges
        cands = []
        for i in range(len(ends)):
            for j in range(i + 1, len(ends)):
                e1, e2 = ends[i], ends[j]
                v = e2["p"] - e1["p"]
                dist = np.linalg.norm(v) * G
                wmean = 0.5 * (e1["w"] + e2["w"])
                if dist < 1e-6 or dist > max(a.gap_min, a.gap_widths * wmean):
                    continue
                u = v / np.linalg.norm(v)
                ang1 = math.degrees(math.acos(float(np.clip(e1["dir"] @ u, -1, 1))))
                ang2 = math.degrees(math.acos(float(np.clip(e2["dir"] @ -u, -1, 1))))
                if ang1 > a.max_angle or ang2 > a.max_angle:
                    continue
                ys, xs = line_cells(e1["p"], e2["p"], labels.shape)
                if boxes[ys, xs].any():
                    continue
                other = (labels[ys, xs] != ci) & (prob[ys, xs] >= 0.8)
                if other.mean() > a.max_conf_other:
                    continue
                cands.append((dist, i, j, wmean))
        used = set()
        for dist, i, j, wmean in sorted(cands):
            if i in used or j in used:
                continue
            used.update((i, j))
            p, q = ends[i]["p"], ends[j]["p"]
            ys, xs = line_cells(p, q, labels.shape)
            line = np.zeros(labels.shape, bool)
            line[ys, xs] = True
            r = max(1, int(round(wmean / 2.0 / G)))
            sl = (slice(max(0, ys.min() - r - 1), ys.max() + r + 2), slice(max(0, xs.min() - r - 1), xs.max() + r + 2))
            band = ndimage.distance_transform_edt(~line[sl]) <= r
            fill = np.zeros(labels.shape, bool)
            fill[sl] = band
            fill &= mesh & ~boxes
            labels[fill] = ci
            bridged |= fill
            bridges_out.append({"class": cname, "from": [round(x0 + (p[1] + .5) * G, 2), round(y0 + (p[0] + .5) * G, 2)],
                                "to": [round(x0 + (q[1] + .5) * G, 2), round(y0 + (q[0] + .5) * G, 2)],
                                "length_m": round(dist, 2), "width_m": round(wmean, 2)})
        # re-analyse after bridging for the final strips
        mask = labels == ci
        edges, comp, strip, medw = analyse(mask, G, a)
        after[cname] = int(comp.max())
        per_class[cname] = (edges, comp, strip, medw)
        for c in np.flatnonzero(strip):
            all_strip |= comp == c
    # dirt paths: soil strips no wider than --dirt-max-width
    if "soil" in per_class:
        edges, comp, strip, medw = per_class["soil"]
        dirt = np.zeros(labels.shape, bool)
        for c in np.flatnonzero(strip):
            if medw[c] <= a.dirt_max_width:
                dirt |= comp == c
        if dirt.any():
            if "dirt_path" not in classes:
                classes.append("dirt_path")
            labels[dirt] = classes.index("dirt_path")
    # strip polylines + checks
    for cname, (edges, comp, strip, medw) in per_class.items():
        dn = "dirt_path" if cname == "soil" else cname
        for c in np.flatnonzero(strip):
            if cname == "soil" and medw[c] > a.dirt_max_width:
                continue
            es = []
            for e in (e for e in edges if e["comp"] == c):
                pix = e["pix"].astype(float)
                xy = np.column_stack([x0 + (pix[:, 1] + 0.5) * G, y0 + (pix[:, 0] + 0.5) * G])
                keep = rdp(xy, a.simplify)
                w = e["w"]
                if len(w) >= 3:
                    cvs.append(float(np.std(w) / max(np.mean(w), 1e-6)))
                total_strip_len += e["len"]
                es.append({"points": np.round(xy[keep], 2).tolist(), "widths": np.round(w[keep], 2).tolist()})
                for side, flag in enumerate(e["is_end"]):
                    if not flag:
                        continue
                    py, px = e["pix"][0] if side == 0 else e["pix"][-1]
                    r = max(2, int(round(2.0 / G)))
                    win = (slice(max(0, py - r), py + r + 1), slice(max(0, px - r), px + r + 1))
                    near_ok = edge_of_mesh[win].any() or boxes[win].any() or \
                        ((all_strip[win]) & ~(comp[win] == c)).any() or (labels[win] < 0).any()
                    if not near_ok:
                        dangling += 1
            strips_out.append({"class": dn, "median_width_m": round(float(medw[c]), 2), "edges": es})
    bridged_len = sum(b["length_m"] for b in bridges_out)
    checks = {"components_before": before, "components_after": after,
              "strips": len(strips_out), "strip_length_m": round(total_strip_len, 1),
              "bridges": len(bridges_out), "bridged_length_m": round(bridged_len, 1),
              "bridged_share": round(bridged_len / max(total_strip_len, 1e-6), 3),
              "dangling_ends": dangling,
              "width_cv_median": round(float(np.median(cvs)), 3) if cvs else None,
              "bridge_cells_in_boxes": int((bridged & boxes).sum())}
    out = dict(z)
    out.update(labels=labels, classes=np.array(classes), bridged=bridged)
    np.savez_compressed(a.out, **out)
    jpath = os.path.join(os.path.dirname(os.path.abspath(a.out)), "paths.json")
    with open(jpath, "w", encoding="utf-8") as fh:
        json.dump({"classes": classes, "strips": strips_out, "bridges": bridges_out, "checks": checks,
                   "meta": {k: getattr(a, k) for k in ("min_elong", "min_width", "max_width", "max_angle",
                                                       "gap_widths", "gap_min", "max_conf_other",
                                                       "dirt_max_width", "simplify")}}, fh, indent=1)
    if a.preview:
        from PIL import Image
        pal = np.array([(230, 25, 25), (25, 160, 25), (30, 70, 230), (240, 200, 20), (230, 20, 200),
                        (20, 200, 200), (240, 120, 20), (120, 60, 200)], np.uint8)
        img = np.zeros(labels.shape + (3,), np.uint8)
        for i in range(len(classes)):
            img[labels == i] = pal[i % len(pal)]
        img[bridged] = (255, 255, 255)
        Image.fromarray(img[::-1]).save(a.preview)
    print(f"terrain_paths: classes {classes}")
    print(f"terrain_paths: {json.dumps(checks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
