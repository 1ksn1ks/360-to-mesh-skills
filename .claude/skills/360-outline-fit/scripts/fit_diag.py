#!/usr/bin/env python3
"""fit_diag.py - why an outline-fit frame failed, in numbers and a direction.

pf_fit stores per frame `edge_med`, `iou`, `parts`, and (from this module) `sil`, `limits` and `why`. The stage
failure line and the end of fit.log come from `summary`, so a repair session knows which limit failed, by how much,
which way the model is off, and whether the photo-side silhouette (cloud splat or --sil-dir mask) is the suspect.

    sil_diag(model_mask, ref_mask)  -> {"model_px", "ref_px", "ref_empty", "area_ratio", "top", "bottom", "left",
                                        "right", "dx", "dy"}   (numpy; image rows grow downwards)
    frame_why(rec)   -> ["edge 7.3 > 4 px", "IoU 0.62 < 0.9"]
    frame_cause(rec) -> "mask" | "mask?" | "edge" | "both" | "pass"
    summary(frames)  -> lines (empty when every frame passes)

Side offsets are in pixels and positive when the MODEL reaches past the photo-side silhouette on that side (top:
higher, bottom: lower, left / right: further out). A side is systematic when its offset is beyond the edge limit with
the same sign in more than half of the failing frames. The limit is the outline-fit edge limit (4 px, AGENTS.md);
nothing here is a new threshold. Research: docs/research/shell-fit-and-infill-support.md
Spec 009 (docs/research/shell-fit-rootcause.md): `cloud_lines` turns pf_fit's per-record `cloud` (the 3D audit of the
card's building points against the model, the cut-off kind and the ground rise) into a ground line and a 3D line,
printed ahead of the pixel directions; `sil.grow_px` (photo silhouette growth) is shown with each worst frame.
summary() uses the standard library only.
"""
import statistics

EDGE_OK = 4.0
IOU_OK = 0.9
FIT_SCOPE_NOTE = ("fit scores the outline model (model.py + params.json) in pf_fit, not the Blender shell: mesh and "
                  "card:shell passing does not make the outline fit. Fix model.py or its bounds, re-run pf_fit, then "
                  "rebuild the shell from params.json")


def sil_diag(model, ref):
    """Model silhouette vs the photo-side silhouette (cloud splat or mask). Both are boolean images of one size."""
    import numpy as np
    m = np.asarray(model, bool)
    r = np.asarray(ref, bool)
    out = {"model_px": int(m.sum()), "ref_px": int(r.sum())}
    out["ref_empty"] = out["ref_px"] == 0
    if not (out["model_px"] and out["ref_px"]):
        return out
    my, mx = np.nonzero(m)
    ry, rx = np.nonzero(r)
    out["area_ratio"] = round(out["model_px"] / float(out["ref_px"]), 3)
    out["top"] = int(ry.min() - my.min())
    out["bottom"] = int(my.max() - ry.max())
    out["left"] = int(rx.min() - mx.min())
    out["right"] = int(mx.max() - rx.max())
    out["dx"] = round(float(mx.mean() - rx.mean()), 1)
    out["dy"] = round(float(my.mean() - ry.mean()), 1)
    return out


def limits_of(rec):
    lim = rec.get("limits") if isinstance(rec, dict) else None
    if isinstance(lim, (list, tuple)) and len(lim) == 2:
        try:
            return float(lim[0]), float(lim[1])
        except (TypeError, ValueError):
            pass
    return EDGE_OK, IOU_OK


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _flags(rec):
    eo, io = limits_of(rec)
    e, i = _num(rec.get("edge_med")), _num(rec.get("iou"))
    scored = "edge_med" in rec
    edge_bad = scored and (e is None or e > eo or bool(rec.get("volumes_bad")))
    iou_bad = i is not None and i < io
    return edge_bad, iou_bad


def _volumes_bad(rec):
    return [q for q in (rec.get("volumes_bad") or []) if isinstance(q, (list, tuple)) and len(q) >= 3]


def frame_why(rec):
    """Which limit failed, with the numbers."""
    eo, io = limits_of(rec)
    e, i = _num(rec.get("edge_med")), _num(rec.get("iou"))
    edge_bad, iou_bad = _flags(rec)
    out = []
    if edge_bad and (e is None or e > eo):
        out.append("no visible model edges" if e is None else "edge {:g} > {:g} px".format(e, eo))
    for vn, med, cnt in (q[:3] for q in _volumes_bad(rec)):
        out.append("volume {} edge {:g} > {:g} px ({} samples)".format(vn, med, eo, cnt))
    if iou_bad:
        out.append("IoU {:g} < {:g}".format(i, io))
    return out


def frame_cause(rec):
    """mask: the photo-side silhouette is empty. mask?: edges pass, IoU fails. edge / both / pass."""
    if (rec.get("sil") or {}).get("ref_empty"):
        return "mask"
    edge_bad, iou_bad = _flags(rec)
    if iou_bad and not edge_bad:
        return "mask?"
    if edge_bad and iou_bad:
        return "both"
    if edge_bad:
        return "edge"
    return "pass"


def _systematic(values, n, limit):
    """(+1 | -1, count, median) when more than half of n values are beyond the limit with one sign, else None."""
    pos = [v for v in values if v > limit]
    neg = [v for v in values if v < -limit]
    if n and 2 * len(pos) > n:
        return 1, len(pos), statistics.median(pos)
    if n and 2 * len(neg) > n:
        return -1, len(neg), statistics.median(neg)
    return None


def _badness(rec):
    eo, io = limits_of(rec)
    e, i = _num(rec.get("edge_med")), _num(rec.get("iou"))
    a = (e / eo) if e is not None else 99.0
    b = io / max(i, 1e-3) if i is not None else 0.0
    return max(a, b)


def _sides_text(sil):
    if "top" not in sil:
        return ""
    grow = ", photo silhouette grown {} px, scored outside a +-{} px band (plain IoU {})".format(
        sil["grow_px"], sil.get("band_px", 0), sil.get("iou_plain")) if _num(sil.get("grow_px")) is not None else ""
    return " | model vs photo silhouette: top {:+d}, bottom {:+d}, left {:+d}, right {:+d} px, area x{}{}".format(
        sil["top"], sil["bottom"], sil["left"], sil["right"], sil.get("area_ratio"), grow)


def cloud_lines(cloud):
    """The ground and 3D lines from pf_fit's `cloud` record (sil_ref.py; docs/research/shell-fit-rootcause.md).
    3D comes first because the pixel directions below are projections of it and change sign between views."""
    if not isinstance(cloud, dict):
        return []
    out = []
    if cloud.get("ground_warn"):
        out.append("ground: the silhouette cut-off is a flat z (SIL_Z0 / --sil-z0) but the local ground rises "
                   "{} m across the footprint (more than the 0.3 m cut height): uphill ground joins the photo-side "
                   "silhouette; drop SIL_Z0 so the cut follows ground.json".format(cloud.get("rise_m")))
    if str(cloud.get("ref", "")).startswith("card") and _num(cloud.get("outside")) is not None:
        txt = ("3D (the building's points from {} vs the model, world metres, the same in every view): {:.0%} of {} "
               "lie outside the model footprint by more than {} m (up to {} m").format(
            cloud.get("card", "structure.json"), cloud["outside"], cloud.get("n"), cloud.get("tol_m", 0.3),
            cloud.get("outside_max_m"))
        if _num(cloud.get("outside_dx")) is not None:
            txt += "; their centre is x {:+.1f} m, y {:+.1f} m from the model footprint's".format(
                cloud["outside_dx"], cloud["outside_dy"])
        txt += "), {:.0%} above the model top by more than {} m (up to {} m). Pixel directions are projections of " \
               "this and change sign between views".format(cloud.get("above", 0.0), cloud.get("tol_m", 0.3),
                                                            cloud.get("above_max_m"))
        out.append(txt)
        if cloud.get("skipped"):
            out.append("3D: card part(s) {} have no kit numbers and no recorded outline: their points are selected by "
                       "the model's hull + 0.3 m, so a model too small THERE does not show; every other part is "
                       "audited (docs/research/roof-kit-primitives.md)".format(", ".join(cloud["skipped"])))
    elif cloud.get("ref") == "hull":
        out.append("3D: no audit ({}): the photo-side silhouette is cut to the model's own hull + 0.3 m, so it cannot "
                   "show a model too small by more than that; write model.py from the card with card_model.py".format(
                       cloud.get("why", "no structure card")))
    return out


def summary(frames, worst=5):
    """Lines that say why the failing frames failed. frames: {name: record}. Empty when nothing fails."""
    recs = {k: v for k, v in (frames or {}).items() if isinstance(v, dict) and "pass" in v}
    bad = {k: v for k, v in recs.items() if not v.get("pass")}
    if not bad:
        return []
    n = len(bad)
    eo, io = limits_of(next(iter(bad.values())))
    flags = [_flags(r) for r in bad.values()]
    lines = ["limits: edge > {:g} px in {}, IoU < {:g} in {} of {} failing frame(s)".format(
        eo, sum(f[0] for f in flags), io, sum(f[1] for f in flags), n)]

    causes = {}
    for r in bad.values():
        c = frame_cause(r)
        causes[c] = causes.get(c, 0) + 1
    if causes.get("mask"):
        lines.append("mask: the photo-side silhouette is EMPTY in {}/{}: no cloud point inside the model footprint, "
                     "so the model is not over the cloud (another coordinate frame or box) or --sil-z0 is above it; "
                     "fix that before editing model.py".format(causes["mask"], n))
    if 2 * causes.get("mask?", 0) > n:
        lines.append("silhouette suspect: edges pass but IoU fails in {}/{}: the model lines sit on photo lines, so "
                     "check the magenta (cloud) contour in the overlays first (trees, a neighbour, sparse cloud); "
                     "give --sil-dir masks or exclude_points before moving the model".format(causes["mask?"], n))
    if 2 * causes.get("edge", 0) > n:
        lines.append("edges only: IoU passes but edges fail in {}/{}: the area is right and the outline lines are "
                     "off: check yaw, footprint offset and the parts below".format(causes["edge"], n))
    vols = {}
    for r in bad.values():
        for vn, med, _cnt in (q[:3] for q in _volumes_bad(r)):
            vols.setdefault(str(vn), []).append(float(med))
    for vn in sorted(vols, key=lambda k: -len(vols[k])):
        lines.append("volume {}: its own edges are off by more than {:g} px in {}/{} (median {:.1f} px) while the "
                     "building's median may pass: that card volume's height, size or position is wrong; check "
                     "its numbers in structure.json".format(vn, eo, len(vols[vn]), n, statistics.median(vols[vn])))
    lines += cloud_lines(next((r.get("cloud") for r in bad.values() if isinstance(r.get("cloud"), dict)), None))

    sils = [r.get("sil") or {} for r in bad.values()]
    sils = [s for s in sils if "top" in s]
    if sils:
        k = len(sils)
        top = _systematic([s["top"] for s in sils], k, eo)
        bot = _systematic([s["bottom"] for s in sils], k, eo)
        wid = _systematic([s["left"] + s["right"] for s in sils], k, eo)
        dx = _systematic([s["dx"] for s in sils], k, eo)
        if top and bot and top[0] != bot[0]:
            word = "shifted UP (model too high)" if top[0] > 0 else "shifted DOWN (model too low)"
            lines.append("direction: {} in {}/{}: top {:+.0f} px, bottom {:+.0f} px (median)".format(
                word, min(top[1], bot[1]), k, top[2], bot[2]))
        else:
            if top:
                word = "TOO TALL (top above the photo silhouette)" if top[0] > 0 else \
                    "TOO SHORT (top below the photo silhouette)"
                lines.append("direction: {} in {}/{}, median {:+.0f} px".format(word, top[1], k, top[2]))
            if bot:
                word = "base BELOW the photo silhouette" if bot[0] > 0 else "base ABOVE the photo silhouette"
                lines.append("direction: {} in {}/{}, median {:+.0f} px".format(word, bot[1], k, bot[2]))
        if wid:
            word = "TOO WIDE" if wid[0] > 0 else "TOO NARROW"
            lines.append("direction: {} in the image in {}/{}, median {:+.0f} px (left + right)".format(
                word, wid[1], k, wid[2]))
        if dx:
            lines.append("direction: shifted sideways in {}/{} (median centroid {:+.0f} px; + = right): footprint "
                         "position or yaw".format(dx[1], k, dx[2]))

    off = {}
    for r in bad.values():
        for pn, v in (r.get("parts") or {}).items():
            if isinstance(v, (list, tuple)) and v and _num(v[0]) is not None and v[0] > eo:
                off.setdefault(pn, []).append(float(v[0]))
    parts = sorted(((pn, v) for pn, v in off.items() if 2 * len(v) > n), key=lambda kv: (-len(kv[1]), -max(kv[1])))
    if parts:
        lines.append("parts off: " + ", ".join("{} > {:g} px in {}/{} (median {:.1f})".format(
            pn, eo, len(v), n, statistics.median(v)) for pn, v in parts[:4]))

    for name, r in sorted(bad.items(), key=lambda kv: -_badness(kv[1]))[:worst]:
        why = ", ".join(frame_why(r)) or "FAIL"
        lines.append("{}: {}{}".format(name, why, _sides_text(r.get("sil") or {})))
    return lines
