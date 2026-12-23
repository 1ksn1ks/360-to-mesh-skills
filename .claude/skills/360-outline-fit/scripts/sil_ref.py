#!/usr/bin/env python3
"""sil_ref.py - which cloud points are the object, whether the model covers them, and the photo-side silhouette of the fit.

    Region(region.json, frames)            the object's points, from boxes drawn in its photos before any model exists
      .points(pts, ok)                     -> (their indices, the object sets, the `not` sets each is in)
      .coverage(pts, ok, T)                -> (True when a part of the object is missing in the model, one line)
    near(P, T, r)                          -> bool per point: within r of a triangle
    splat_silhouette(uv, z, W, H, spacing_m, radius_m, fx, legacy=False) -> (mask, bridge_px, grow_px)
    band_iou(model_mask, ref_mask, u)      -> (IoU outside a +-u px band around the photo-side outline, band px)
    make_cut(G, explicit_z, base_z)        -> Cut (keep points with X . n + c >= 0)
    clip_plane(poly, n, c)                 -> the part of a planar polygon on the kept side
    ground_rise(G, xy)                     -> metres the ground plane rises across xy

Region: docs/research/022-universal-contact-region.md. Silhouette and cut: docs/research/shell-fit-rootcause.md (before it
the outline grew by a full splat radius on every side, and a flat cut let uphill ground join it).
CUT_H 0.3 m is the silhouette cut height, MARGIN 0.3 m and TOP_MARGIN 0.5 m the hull grow and top margin of the fit's
reference. numpy; OpenCV and scipy only for the splat, so mesh_check.py can use the rest inside Blender.
"""
import json
import os
import sys
from collections import namedtuple

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import proj  # noqa: E402

CUT_H = 0.3
MARGIN = 0.3
TOP_MARGIN = 0.5
SPLAT_MAX_PX = 40
PAD, MIN_PHOTOS, AGREE, MIN_APART = 0.05, 4, 0.5, 30.0      # a photo box grows 5 % per side; photos, agreement, degrees
NEAR_M, COVER_FRAC, MIN_POINTS, SAMPLE = 0.5, 0.04, 30, 4000
NOT_RUN = "coverage not run"

Cut = namedtuple("Cut", "n c kind z_centre")


# ----------------------------------------------------------------------------- splat
def _disc(k):
    import cv2
    k = max(int(k), 0)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1))


def splat_silhouette(uv, z, W, H, spacing_m, radius_m, fx, legacy=False):
    """Boolean H x W photo-side silhouette of projected cloud points, and (bridge_px, grow_px).

    r = radius_m in px at the median depth (1..40, as before). legacy: dilate(r) then close(2r), the pre-009 splat;
    its outline sits r px outside the outermost points. Default: close(3r), the same reach, so the same gaps are
    bridged, then grow by half the sample spacing in px (a sample covers half the spacing around it; Zwicker et al.
    2001), never more than r. Holes are filled in both."""
    import cv2
    from scipy import ndimage
    uv = np.asarray(uv, float).reshape(-1, 2)
    z = np.asarray(z, float).reshape(-1)
    out = np.zeros((H, W), bool)
    ok = (z > 0.5) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
    if not ok.any():
        return out, 0, 0
    zmed = max(float(np.median(z[ok])), 0.5)
    r = int(np.clip(round(radius_m * fx / zmed), 1, SPLAT_MAX_PX))
    if legacy:
        bridge, grow = 3 * r, r
    else:
        bridge = 3 * r
        grow = int(min(r, max(0, round(0.5 * spacing_m * fx / zmed))))
    xs, ys = uv[ok, 0].astype(int), uv[ok, 1].astype(int)
    pad = bridge + grow + 2
    x0, y0 = max(xs.min() - pad, 0), max(ys.min() - pad, 0)
    x1, y1 = min(xs.max() + pad + 1, W), min(ys.max() + pad + 1, H)
    mk = np.zeros((y1 - y0, x1 - x0), np.uint8)
    mk[ys - y0, xs - x0] = 1
    if legacy:
        mk = cv2.morphologyEx(cv2.dilate(mk, _disc(r)), cv2.MORPH_CLOSE, _disc(2 * r))
    else:
        mk = cv2.morphologyEx(mk, cv2.MORPH_CLOSE, _disc(bridge))
        if grow:
            mk = cv2.dilate(mk, _disc(grow))
    out[y0:y1, x0:x1] = ndimage.binary_fill_holes(mk > 0)
    return out, bridge, grow


def band_iou(model, ref, u):
    """(IoU, band px) outside a band of +-u px around the photo-side outline; u = 0 is the plain IoU.

    The photo-side outline is only known to half a sample spacing either way: the true edge lies somewhere between
    the outermost sample and one spacing beyond it, and the splat puts the outline in the middle. Pixels in that band
    are scored neither way (the 'void' border of PASCAL VOC segmentation ground truth, Everingham et al. 2010), so a
    model edge anywhere inside it is not counted wrong, and a model off by more than u still is."""
    import cv2
    m = np.asarray(model, bool)
    r = np.asarray(ref, bool)
    if u <= 0 or not r.any():
        return float((m & r).sum() / max((m | r).sum(), 1)), 0
    ys, xs = np.nonzero(r | m)
    pad = int(u) + 2
    y0, y1 = max(ys.min() - pad, 0), min(ys.max() + pad + 1, r.shape[0])
    x0, x1 = max(xs.min() - pad, 0), min(xs.max() + pad + 1, r.shape[1])
    rc = r[y0:y1, x0:x1].astype(np.uint8)
    mc = m[y0:y1, x0:x1]
    k = _disc(u)
    band = (cv2.dilate(rc, k) > 0) & ~(cv2.erode(rc, k) > 0)
    rb = rc > 0
    inter = int((mc & rb & ~band).sum())
    union = int(((mc | rb) & ~band).sum())
    return float(inter / max(union, 1)), int(band.sum())


# ----------------------------------------------------------------------------- cut-off
def make_cut(G, explicit_z=None, base_z=0.0):
    """The silhouette cut-off. explicit_z (SIL_Z0 / --sil-z0): a flat world z. Else with ground.json: CUT_H above the
    sloped plane z = a + bx (x - cx) + by (y - cy). Else flat at base_z + CUT_H (the model's lowest point)."""
    if explicit_z is not None:
        return Cut(np.array([0.0, 0.0, 1.0]), -float(explicit_z), "flat", float(explicit_z))
    if G is None:
        z0 = float(base_z) + CUT_H
        return Cut(np.array([0.0, 0.0, 1.0]), -z0, "flat", z0)
    cx, cy = G["center"]
    a, bx, by = float(G["a"]), float(G.get("bx", 0.0)), float(G.get("by", 0.0))
    n = np.array([-bx, -by, 1.0])
    c = -(a - bx * cx - by * cy) - CUT_H
    return Cut(n, c, "slope", a + CUT_H)


def keep(cut, A):
    A = np.asarray(A, float).reshape(-1, 3)
    return A @ cut.n + cut.c >= 0


def clip_plane(v, n, c):
    """Sutherland-Hodgman against one plane: the part of polygon v (N x 3) with v . n + c >= 0."""
    v = np.asarray(v, float)
    out, m = [], len(v)
    f = v @ np.asarray(n, float) + c
    for i in range(m):
        a, b, fa, fb = v[i], v[(i + 1) % m], f[i], f[(i + 1) % m]
        if fa >= 0:
            out.append(a)
        if fa * fb < 0:
            out.append(a + (b - a) * (fa / (fa - fb)))
    return np.array(out).reshape(-1, 3)


def ground_rise(G, xy):
    """How many metres the ground plane rises across the points xy (0 without ground.json)."""
    if G is None or not len(xy):
        return 0.0
    xy = np.asarray(xy, float).reshape(-1, 2)
    cx, cy = G["center"]
    g = float(G.get("bx", 0.0)) * (xy[:, 0] - cx) + float(G.get("by", 0.0)) * (xy[:, 1] - cy)
    return float(g.max() - g.min())


# ----------------------------------------------------------------------------- which cloud points are the object
def _pair_distance(p, t):
    """distance of point p[k] to triangle t[k] (N x 3, N x 3 x 3)."""
    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)
    a, u, v = t[:, 0], t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    w, n = p - a, np.cross(u, v)
    nn = np.maximum(dot(n, n), 1e-18)
    s, r = dot(np.cross(w, v), n) / nn, dot(np.cross(u, w), n) / nn
    best = np.where((s >= 0) & (r >= 0) & (s + r <= 1) & (nn > 1e-16), np.abs(dot(w, n)) / np.sqrt(nn), np.inf)
    for i in range(3):
        b, e = t[:, i], t[:, (i + 1) % 3] - t[:, i]
        k = np.clip(dot(p - b, e) / np.maximum(dot(e, e), 1e-18), 0, 1)
        best = np.minimum(best, np.linalg.norm(p - b - k[:, None] * e, axis=1))
    return best


def near(P, T, r):
    """bool per point: within r of one of the triangles T (k x 3 x 3). r: one number, or one per point."""
    P, T = np.asarray(P, float).reshape(-1, 3), np.asarray(T, float).reshape(-1, 3, 3)
    r, out = np.broadcast_to(np.asarray(r, float), (len(P),)), np.zeros(len(P), bool)
    if not len(P) or not len(T):
        return out
    lo, hi = T.min(1), T.max(1)
    cell = np.floor((P - P.min(0)) / (np.ptp(P, axis=0) / 8 + 1e-9))
    for k in np.array_split(np.lexsort(cell.T), len(P) // 64 + 1):               # neighbours together: few triangles each
        p, q = P[k], r[k][:, None, None]
        t = np.nonzero(((lo <= p.max(0) + q.max()) & (hi >= p.min(0) - q.max())).all(1))[0]
        i, j = np.nonzero(((p[:, None] >= lo[t] - q) & (p[:, None] <= hi[t] + q)).all(2))
        out[k[i[_pair_distance(p[i], T[t[j]]) <= r[k[i]]]]] = True
    return out


def _in_photo(f, T):
    """triangles T as photo f shows them (px, third coordinate 0), without what is behind the camera."""
    C = T @ f["w2c"][:3, :3].T + f["w2c"][:3, 3]
    front = C[..., 2] > 0.1
    out = [C[front.all(1)]]
    for t in C[front.any(1) & ~front.all(1)]:
        q = clip_plane(t, (0, 0, 1), -0.1)
        out.append(np.array([(q[0], q[i], q[i + 1]) for i in range(1, len(q) - 1)]).reshape(-1, 3, 3))
    C = np.concatenate(out)
    return np.stack([f["fx"] * C[..., 0] / C[..., 2] + f["cx"], f["fy"] * C[..., 1] / C[..., 2] + f["cy"],
                     np.zeros(C.shape[:2])], -1)


def _largest_group(P, link):
    """indices of the largest set of points that are joined by steps of at most `link`."""
    left, best = np.ones(len(P), bool), []
    while left.any():
        todo, group = [int(np.argmax(left))], []
        left[todo[0]] = False
        while todo:
            i = todo.pop()
            group.append(i)
            new = np.nonzero(left & (((P - P[i]) ** 2).sum(1) <= link ** 2))[0]
            left[new] = False
            todo.extend(new.tolist())
        best = max(best, group, key=len)
    return np.array(best, int)


class RegionError(ValueError):
    """region.json cannot be used. The text says what to change."""


class Region:
    """Which points of the cloud are the object: boxes drawn in its photos before a model exists (wiki/<id>/region.json).

    {"object": [{"<photo>": [left, top, right, bottom], ... at least 4 photos}, ...], "not": [{...}, ...]}
    Boxes are in % of the photo. One set of boxes is one place; a ring or an L has one set per straight side. `not` holds
    what else stands in the boxes. A side on the photo's edge is open: the object may go on outside the photo.
    frames: pflib.load_frames."""

    def __init__(self, path, frames):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            raise RegionError(f"region: {path} cannot be read ({exc})")
        if not isinstance(doc, dict) or not isinstance(doc.get("object"), list) or not doc["object"]:
            raise RegionError(f"region: {path} has no \"object\" list with a set of photo boxes")
        self.sets = {kind: [self._boxes(f"{kind} set {i}", s, frames) for i, s in enumerate(doc.get(kind) or [], 1)]
                     for kind in ("object", "not")}

    @staticmethod
    def _boxes(where, boxes, frames):
        if not isinstance(boxes, dict) or len(boxes) < MIN_PHOTOS:
            raise RegionError(f"region: {where} has {len(boxes or ())} photo(s); draw the box in at least {MIN_PHOTOS}")
        out = []
        for photo, box in boxes.items():
            stem = os.path.splitext(os.path.basename(photo))[0]
            hit = [photo] if photo in frames else [n for n, f in frames.items() if stem in
                                                   (n, os.path.splitext(os.path.basename(f.get("file") or ""))[0])]
            if len(hit) != 1:
                raise RegionError(f"region: {where}: photo '{photo}' is {len(hit)} times in raw/frames.json; use its name "
                                  "there")
            b = np.array(box, float) if isinstance(box, (list, tuple)) and len(box) == 4 else np.full(4, np.nan)
            if not np.isfinite(b).all() or b[2] <= b[0] or b[3] <= b[1]:
                raise RegionError(f"region: {where}: the box in '{photo}' is not [left, top, right, bottom] in %")
            f, grow = frames[hit[0]], PAD * (b[2:] - b[:2])
            size = f["W"] / 100, f["H"] / 100
            out.append((hit[0], f, np.where(b[:2] <= 1, -np.inf, b[:2] - grow) * size,
                        np.where(b[2:] >= 99, np.inf, b[2:] + grow) * size))
        return out

    @staticmethod
    def _inside(where, boxes, pts):
        """bool per point: in every box of one set. Refuses a set whose boxes do not show one place."""
        ins = np.zeros((len(boxes), len(pts)), bool)
        for j, (_photo, f, lo, hi) in enumerate(boxes):
            uv, z = proj(f, pts)
            ins[j] = (z > 0.3) & (uv >= lo).all(1) & (uv <= hi).all(1)
        every, others = ins.all(0), [int(np.delete(ins, j, 0).all(0).sum()) for j in range(len(ins))]
        share = [every.sum() / o if o >= MIN_POINTS else 1.0 for o in others]
        j = int(np.argmin(share))
        if share[j] < AGREE:
            raise RegionError(f"region: {where}: the box in '{boxes[j][0]}' holds {share[j]:.0%} of what the other boxes "
                              "agree on; draw it again around the same thing")
        if every.any():
            d = np.array([f["c2w"][:3, 3] for _photo, f, _lo, _hi in boxes]) - np.median(pts[every], 0)
            d /= np.linalg.norm(d, axis=1)[:, None]
            wide = float(np.degrees(np.arccos(np.clip(d @ d.T, -1, 1))).max())
            if wide < MIN_APART:
                raise RegionError(f"region: {where}: the photos look from one side (within {wide:.0f} degrees); two must be "
                                  f"{MIN_APART:g} degrees apart")
        return every

    def points(self, pts, ok):
        """(indices of the points in the object's boxes, the object sets each is in, the `not` sets each is in).
        ok: bool per point, above the ground cut."""
        idx = np.nonzero(ok)[0]
        own, other = (np.array([self._inside(f"{kind} set {i}", s, pts[idx]) for i, s in enumerate(self.sets[kind], 1)]
                               or [np.zeros(len(idx), bool)]).T for kind in ("object", "not"))
        mine = own.any(1)
        return idx[mine], own[mine], other[mine]

    def coverage(self, pts, ok, T):
        """Does the model (triangles T) cover the object's points? -> (True when a part is missing, one line).

        Covered: within NEAR_M of the model, or inside its outline grown by NEAR_M in every photo of the point's sets.
        What stays open counts as a group: points closer than NEAR_M, or than twice the median distance to the 4th neighbour
        in a thinner cloud. A `not` box leaves out only points that the model does not cover."""
        idx, own, other = self.points(pts, ok)
        step = max(1, -(-len(idx) // SAMPLE))
        P, own, other = pts[idx[::step]], own[::step], other[::step]
        if len(P) < MIN_POINTS:
            return False, f"{NOT_RUN}: only {len(P)} photo points on the object"
        away, seen = np.nonzero(~near(P, T, NEAR_M))[0], []           # seen: photo, its frame, the points it shows open
        for k, boxes in enumerate(self.sets["object"]):
            m = away[own[away, k]]
            for photo, f, _lo, _hi in boxes:
                uv, z = proj(f, P[m])
                r = NEAR_M * f["fx"] / np.maximum(z, 0.3)
                seen.append((photo, f, m[~near(np.column_stack([uv, 0 * z]), _in_photo(f, T), r)]))
        is_open = np.zeros(len(P), bool)
        is_open[np.concatenate([m for _photo, _f, m in seen])] = True
        for i, share in enumerate(other[~is_open].mean(0) if not is_open.all() else (), 1):
            if share > 1 - AGREE:
                raise RegionError(f"region: not set {i} holds {share:.0%} of the points that the model covers: it is drawn "
                                  "around the object, not beside it; draw one set per side")
        left_out = is_open & other.any(1)
        bad, n = np.nonzero(is_open & ~left_out)[0], int((~left_out).sum())
        rest = f"; {int(left_out.sum())} points in `not` boxes left out" if left_out.any() else ""
        group = bad[:0]
        if len(bad):
            d4 = [np.sqrt(np.partition(((p[:, None] - P[None]) ** 2).sum(2), 4, 1)[:, 4])
                  for p in np.array_split(P, len(P) // 500 + 1)]
            group = bad[_largest_group(P[bad], max(NEAR_M, 2 * float(np.median(np.concatenate(d4)))))]
        share = len(group) / n if n else 0.0
        if share < COVER_FRAC or len(group) < 5:
            return False, f"coverage: the model covers the object's {n} photo points (largest open group {share:.1%}){rest}"
        photo, f, _m = max(seen, key=lambda s: len(np.intersect1d(s[2], group)))
        uv = proj(f, P[group])[0] / (f["W"] / 100, f["H"] / 100)
        return True, ("coverage: {:.0%} of the object's {} photo points are not in the model: a group of {:.1f} x {:.1f} x "
                      "{:.1f} m at {:.1f}, {:.1f}, {:.1f}, in photo {} at {} %. Model it, or name it under \"not\" in "
                      "region.json{}").format(
            share, n, *np.ptp(P[group], axis=0), *np.median(P[group], 0), photo,
            np.clip(np.r_[uv.min(0), uv.max(0)], 0, 100).round().astype(int).tolist(), rest)
