#!/usr/bin/env python3
"""sil_ref.py - the outline fit's photo-side silhouette without splat growth and without the model, plus a 3D audit.

pf_fit.py scores IoU against the building's cloud points splatted into each frame. Before spec 009 that reference:
  * grew by a full splat radius on every side (dilate r, then close 2r): a correct model read too short, base
    above and too narrow at once, and IoU >= 0.9 was out of reach for a small or far building;
  * held only cloud points inside the MODEL's own hull + 0.3 m: a missing wing never showed;
  * was cut at a flat z while ground.json is a sloped plane: the uphill ground ring joined it.
Research: docs/research/shell-fit-rootcause.md

    splat_silhouette(uv, z, W, H, spacing_m, radius_m, fx, legacy=False) -> (mask, bridge_px, grow_px)
    band_iou(model_mask, ref_mask, u)      -> (IoU outside a +-u px band around the photo-side outline, band px)
    make_cut(G, explicit_z, base_z)        -> Cut (keep points with X . n + c >= 0)
    clip_plane(poly, n, c)                 -> the part of a planar polygon on the kept side
    ground_rise(G, xy)                     -> metres the ground plane rises across xy
    find_card(model_path, M, explicit)     -> structure.json path or None
    card_prisms(card)                      -> ([(plan outline, ztop)], why, skipped part ids)
    in_card(prisms, A)                     -> bool per point
    cloud_audit(Fw, pts)                   -> {"n", "outside", "outside_max_m", "outside_dx", "outside_dy",
                                               "above", "above_max_m", "tol_m"}

Numbers (none new): CUT_H 0.3 m is the outline-fit silhouette cut height; MARGIN 0.3 m and TOP_MARGIN 0.5 m are the
old hull grow and top margin of the reference; the audit tolerance is MARGIN (2.5 x the card's 0.12 m inlier
distance). numpy + scipy (+ OpenCV for the splat).
"""
import math
import os
from collections import namedtuple

import numpy as np

CUT_H = 0.3
MARGIN = 0.3
TOP_MARGIN = 0.5
AUDIT_CELL = 0.1
SPLAT_MAX_PX = 40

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


# ----------------------------------------------------------------------------- the card as the reference
def find_card(model_path, M=None, explicit=None):
    """structure.json for this model: --card, else the model's CARD (relative to model.py), else model.py's folder
    and the building folder above planefit/scripts/fit/outline. None when there is none."""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    d = os.path.dirname(os.path.abspath(model_path))
    rel = getattr(M, "CARD", None) if M is not None else None
    if rel:
        p = rel if os.path.isabs(rel) else os.path.join(d, rel)
        return os.path.normpath(p) if os.path.isfile(p) else None
    for _ in range(4):
        p = os.path.join(d, "structure.json")
        if os.path.isfile(p):
            return p
        if os.path.basename(d) not in ("planefit", "scripts", "fit", "outline") or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    return None


def card_prisms(card):
    """Selection regions from the card: ([(convex plan outline CCW (K x 2), top z)], why, skipped ids).

    A part with kit numbers: its roof outline in plan (card_outline.plan_outline: a rectangle with its overhangs, the
    eave outline of a pyramid / N-gon / round cone or dome) and top = part_top + TOP_MARGIN. A kit null part: the
    outline and top its points were found in (fit.outline, fit.z_top; structure_card writes them). in_card grows the
    outline by MARGIN. Parts with neither are listed in `skipped` and pf_fit selects their points by the model's hull,
    so one unsupported part no longer drops the card for the others (docs/research/roof-kit-primitives.md R2).
    why is None when there is at least one region."""
    import card_outline
    from pflib import convex_hull_2d
    parts = (card or {}).get("parts") or []
    if not parts:
        return [], "the card has no parts", []
    out, skipped, why = [], [], []
    for p in parts:
        try:
            v = card_outline.part_values(p, card)
            poly, top = card_outline.plan_outline(v), card_outline.part_top(v) + TOP_MARGIN
        except (KeyError, TypeError, ValueError) as exc:
            f = p.get("fit") or {}
            if len(f.get("outline") or []) >= 3 and f.get("z_top") is not None:
                poly, top = np.asarray(f["outline"], float), float(f["z_top"]) + TOP_MARGIN
            else:
                skipped.append(str(p.get("id")))
                why.append("part {} has no kit numbers ({})".format(p.get("id"), exc))
                continue
        hull = convex_hull_2d(poly)
        if len(hull) < 3:
            skipped.append(str(p.get("id")))
            why.append("part {} has no plan area".format(p.get("id")))
            continue
        out.append((np.asarray(hull, float), float(top)))
    return out, (None if out else "; ".join(why)), skipped


def in_card(prisms, A):
    """points inside any region: within MARGIN of its plan outline and not above its top."""
    from pflib import in_convex
    A = np.asarray(A, float).reshape(-1, 3)
    ins = np.zeros(len(A), bool)
    for hull, ztop in prisms:
        ins |= in_convex(hull, A[:, :2], MARGIN) & (A[:, 2] <= ztop)
    return ins


# ----------------------------------------------------------------------------- 3D audit
def surface_samples(Fw, step):
    """Points on every face of the model (fan triangles), at most `step` apart along the triangle's longest edge."""
    out = []
    for _nm, v in Fw:
        v = np.asarray(v, float)
        for i in range(1, len(v) - 1):
            a, b, c = v[0], v[i], v[i + 1]
            L = max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b))
            k = max(1, int(math.ceil(L / step)))
            ii, jj = np.meshgrid(np.arange(k + 1), np.arange(k + 1))
            m = ii + jj <= k
            s, t = ii[m] / k, jj[m] / k
            out.append(a + s[:, None] * (b - a) + t[:, None] * (c - a))
    return np.vstack(out) if out else np.zeros((0, 3))


def cloud_audit(Fw, pts, tol=MARGIN, cell=AUDIT_CELL):
    """The building's own cloud points (chosen without the model) against the model, in world metres.

    The model's plan footprint and top surface are a height grid of `cell` from samples on its faces. A point is
    outside when it lies more than tol from the footprint, above when it is inside but more than tol over the top
    within tol around it. Offsets: centre of those points minus the footprint centre (world x, y)."""
    from scipy import ndimage
    pts = np.asarray(pts, float).reshape(-1, 3)
    S = surface_samples(Fw, 0.7 * cell)
    res = {"n": int(len(pts)), "tol_m": tol}
    if not len(pts) or not len(S):
        return res
    pad = tol + 3 * cell
    lo = np.minimum(S[:, :2].min(0), pts[:, :2].min(0)) - pad
    hi = np.maximum(S[:, :2].max(0), pts[:, :2].max(0)) + pad
    shape = tuple(np.ceil((hi - lo) / cell).astype(int) + 1)
    top = np.full(shape, -np.inf)
    si = np.floor((S[:, :2] - lo) / cell).astype(int)
    np.maximum.at(top, (si[:, 0], si[:, 1]), S[:, 2])
    foot = ndimage.binary_fill_holes(np.isfinite(top))
    k = 2 * int(math.ceil(tol / cell)) + 1
    topf = ndimage.maximum_filter(np.where(np.isfinite(top), top, -1e9), size=k)
    topf = np.where(foot & (topf < -1e8), S[:, 2].max(), topf)
    dist = ndimage.distance_transform_edt(~foot) * cell
    pi = np.floor((pts[:, :2] - lo) / cell).astype(int)
    d = dist[pi[:, 0], pi[:, 1]]
    out = d > tol
    above = ~out & (pts[:, 2] > topf[pi[:, 0], pi[:, 1]] + tol)
    fc = (np.argwhere(foot).mean(0) + 0.5) * cell + lo
    res.update(outside=round(float(out.mean()), 3), above=round(float(above.mean()), 3),
               outside_max_m=round(float(d[out].max()), 2) if out.any() else 0.0,
               above_max_m=round(float((pts[above, 2] - topf[pi[above, 0], pi[above, 1]]).max()), 2)
               if above.any() else 0.0)
    if out.any():
        c = pts[out, :2].mean(0) - fc
        res.update(outside_dx=round(float(c[0]), 2), outside_dy=round(float(c[1]), 2))
    return res
