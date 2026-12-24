#!/usr/bin/env python3
"""thin_width.py - metric width of a thin part (pipe, post, rail, leg, mast) from photo profiles across it.

    thin_width.py --frames raw/frames.json --p0 x,y,z --p1 x,y,z --part <part> --out wiki/<id>/scripts/planefit/<part>.thin.json
                  [--radius 0.05] [--section round|box --side-dir x,y,z --aspect 1.0]
                  [--points raw/reconstruction/points.ply] [--only-frames f1,f2] [--search 24]

p0, p1: the two ends of the part's straight centre line, world metres. They need not be exact: the bar is looked for
within --search px of the line (with --radius: within 3 projected radii when that is more).
Per frame, short averaged profiles across the projected axis are fitted with a blurred two-edge bar, so the image blur
does not widen the answer. A frame counts when most profiles agree on one bar parallel to the axis. Frames must agree
on one 3D position of the bar. The width is the median over the clean frames.
--section round: a round part. box: --side-dir is the direction of one side (square to the axis), --aspect the other
side divided by it; width_m is then the side along --side-dir.

JSON: status ok | inconsistent | no_measurement, width_m, radius_m, px_radius_median, pin_width, axis_shift_m, and per
frame its status, reason, width_m, px_width, px_radius. pin_width is true below 2.5 px radius: the width is then never
fitted. Put the file into the model: THIN_WIDTHS = {"r": ("<part>.thin.json", "radius")}; pf_fit.py holds the pin.
Exit 0 = measured, 1 = no trustworthy width (never type one instead), 2 = usage error.
Requires numpy, scipy, opencv-python(-headless). Research note: docs/research/thin-curved-tools.md
"""
import argparse
import itertools
import json
import math
import os
import sys

import cv2
import numpy as np
from scipy import ndimage
from scipy.optimize import least_squares
from scipy.special import ndtr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import load_frames, load_points, proj  # noqa: E402
import split_frames as view_budget  # noqa: E402

MIN_FIT_RADIUS_PX = 2.5     # the method's rule: below it a width is never fitted (research note, Thresholds)
STATION_PX = 8              # profiles averaged along the part
STEP = 0.5                  # px between profile samples, as pf_fit
GRAD_MIN = 4.0              # grey levels per px, pf_fit's floor for an edge
LINE_TOL = 1.5              # px, pf_fit's straight-line tolerance
AGREE_PX = 4.0              # px, pf_fit's edge limit: how far a solved camera may be off
MAX_TILT = math.radians(8)  # 1 - cos(8 deg) = 1 % of width
MIN_STATIONS, MIN_FRAMES = 3, 3
MAX_SPREAD = 0.05           # the accuracy wanted from the width; a square bar measured as round spreads by 10.4 %
MAX_SPREAD_PX = 0.5         # but never asked finer than one profile sample


# ----------------------------------------------------------------------------- one profile
def bar_model(q, s, sloped):
    """blurred bar: left level, right level, bar level (+ slope), edges a < b, blur sigma."""
    bl, br, c, a, b, sg = q[:6]
    A, B = ndtr((s - a) / sg), ndtr((s - b) / sg)
    top = c + (q[6] * (s - (a + b) / 2) if sloped else 0.0)
    return bl * (1 - A) + top * (A - B) + br * B


def fit_bar(s, y, centre_sigma):
    """(a, b, sigma) of the bar nearest the axis in the profile y(s), or a reason string."""
    g = ndimage.gaussian_filter1d(y, 1.0 / STEP, order=1) / STEP
    e = np.abs(g)
    pk = np.flatnonzero((e[1:-1] >= e[:-2]) & (e[1:-1] > e[2:]) & (e[1:-1] > GRAD_MIN)) + 1
    best = None
    for i, j in itertools.combinations(pk, 2):
        if g[i] * g[j] >= 0:
            continue
        w = min(e[i], e[j]) * math.exp(-0.5 * ((s[i] + s[j]) / 2 / centre_sigma) ** 2)
        if best is None or w > best[0]:
            best = (w, i, j)
    if best is None:
        return "no two opposing edges"
    _, i, j = best
    a, b = s[i], s[j]
    pad = 4.0                                              # 3 sigma of the usual blur (about 1.3 px) past each edge
    m = (s >= a - pad) & (s <= b + pad) & ((s <= a + pad) | (s >= b - pad))
    sloped = b - a > 2 * pad                               # wide enough to see shading across the bar
    lo, hi = float(y.min()) - 255, float(y.max()) + 255
    q0 = [y[m][0], y[m][-1], y[(s > a) & (s < b)].mean() if ((s > a) & (s < b)).any() else y[i], a, b, 1.0]
    lb, ub = [lo, lo, lo, a - pad, a, 0.25], [hi, hi, hi, b, b + pad, pad]
    if sloped:
        q0, lb, ub = q0 + [0.0], lb + [-50], ub + [50]
    r = least_squares(lambda q: bar_model(q, s[m], sloped) - y[m], np.clip(q0, np.add(lb, 1e-6), np.subtract(ub, 1e-6)),
                      bounds=(lb, ub), x_scale=[50, 50, 50, 1, 1, 1] + ([5] if sloped else []))
    a, b, sg = r.x[3:6]
    if b - a < 2 * sg:                                     # Steger: the edges of a bar never show closer than this
        return "narrower than the blur can resolve"
    if not lo < r.x[2] < hi or min(abs(r.x[2] - r.x[0]), abs(r.x[2] - r.x[1])) < GRAD_MIN:
        return "no contrast"
    return float(a), float(b), float(sg)


# ----------------------------------------------------------------------------- one frame
def bilinear(im, x, y):
    return ndimage.map_coordinates(im, [y, x], order=1, mode="nearest")


def lateral(C, X, axis):
    """unit direction in 3D square to the axis and to the view ray at X, or None when looking along the axis."""
    m = np.cross(axis, X - C)
    n = np.linalg.norm(m)
    return None if n < 0.17 * np.linalg.norm(X - C) else m / n      # within 10 deg of the axis: no side view


def measure_frame(f, im, P0, P1, a, cloud=None):
    """one frame's record; `status` ok or rejected with a reason."""
    axis = (P1 - P0) / np.linalg.norm(P1 - P0)
    C = f["c2w"][:3, 3]

    def no(why, **kw):
        return dict(status="rejected", reason=why, **kw)
    T = np.linspace(0, 1, 401)
    X = P0 + T[:, None] * (P1 - P0)
    uv, z = proj(f, X)
    ok = (z > 0.3) & (uv[:, 0] > 2) & (uv[:, 0] < f["W"] - 3) & (uv[:, 1] > 2) & (uv[:, 1] < f["H"] - 3)
    if ok.sum() < 2:
        return no("the axis is not in this picture")
    run = np.flatnonzero(ok)
    run = run[:np.argmax(np.diff(np.r_[run, 10 ** 6]) > 1) + 1]     # the first unbroken stretch in view
    uv, X, T = uv[run], X[run], T[run]
    L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(uv, axis=0), axis=1))]
    n = int(L[-1] // STATION_PX)
    if n < MIN_STATIONS:
        return no("shorter than {} px".format(MIN_STATIONS * STATION_PX))
    d = (uv[-1] - uv[0]) / np.linalg.norm(uv[-1] - uv[0])
    nr = np.array([-d[1], d[0]])
    idx = np.unique(np.round(np.linspace(0, n - 1, min(n, 40))).astype(int))
    got, why = [], {}
    for k in idx:
        t = np.interp((k + 0.5) * STATION_PX, L, T)
        Xk = P0 + t * (P1 - P0)
        m = lateral(C, Xk, axis)
        if m is None:
            return no("looks along the part")
        dist = float(np.linalg.norm(Xk - C))
        ck = proj(f, Xk)[0]
        h = 0.01 * dist
        ppm = float((proj(f, Xk + h * m)[0] - proj(f, Xk - h * m)[0]) @ nr) / (2 * h)       # signed px per metre
        reach = max(a.search, 3 * a.radius * abs(ppm)) if a.radius else a.search
        s = np.arange(-reach - 6, reach + 6 + 1e-9, STEP)
        along = np.arange(STATION_PX) - (STATION_PX - 1) / 2
        px = ck + s[:, None, None] * nr + along[None, :, None] * d
        if px.min() < 0 or (px[..., 0] > f["W"] - 1).any() or (px[..., 1] > f["H"] - 1).any():
            why["at the picture's border"] = why.get("at the picture's border", 0) + 1
            continue
        if cloud is not None and hidden(f, cloud, ck, dist):
            why["behind the point cloud"] = why.get("behind the point cloud", 0) + 1
            continue
        r = fit_bar(s, bilinear(im, px[..., 0], px[..., 1]).mean(1), reach / 2)
        if isinstance(r, str):
            why[r] = why.get(r, 0) + 1
            continue
        got.append(((k + 0.5) * STATION_PX, r[0], r[1], r[2], ppm, dist, Xk, m))
    need = max(MIN_STATIONS, math.ceil(len(idx) / 2))
    base = dict(stations=len(idx), stations_ok=len(got))
    if len(got) < need:
        return no(max(why, key=why.get) if why else "too few profiles", **base)
    st = np.array([g[0] for g in got])
    mid = np.array([(g[1] + g[2]) / 2 for g in got])
    line, keep = None, None
    for i, j in itertools.combinations(range(len(got)), 2):          # the straight line most stations agree on
        k1 = (mid[j] - mid[i]) / (st[j] - st[i])
        inl = np.abs(mid - mid[i] - k1 * (st - st[i])) < LINE_TOL
        if keep is None or inl.sum() > keep.sum():
            line, keep = k1, inl
    if keep.sum() < need:
        return no("the profiles do not agree on one bar", **base)
    line = np.polyfit(st[keep], mid[keep], 1)[0]
    if abs(math.atan(line)) > MAX_TILT:
        return no("the bar is not parallel to the axis", tilt_deg=round(math.degrees(math.atan(line)), 1), **base)
    q = [g for g, k in zip(got, keep) if k]
    apparent = []
    for _, lo, hi, _, ppm, dist, Xk, m in q:
        half = (hi - lo) / 2 * math.cos(math.atan(line)) / abs(ppm)
        if a.section == "round":                                     # the outline touches the round part in front of its axis
            D = float(np.linalg.norm(np.cross(Xk - C, axis)))
            apparent.append(2 * D * math.sin(math.atan(half / D)))
        else:
            v = np.cross(axis, a.side)
            apparent.append(2 * half / (abs(m @ a.side) + a.aspect * abs(m @ v)))
    w = float(np.median(apparent))
    c = len(q) // 2
    pxw = float(np.median([g[2] - g[1] for g in q]))
    return dict(status="ok", width_m=round(w, 5), px_width=round(pxw, 2), px_radius=round(pxw / 2, 2),
                blur_px=round(float(np.median([g[3] for g in q])), 2), offset_px=round(float(np.median(mid[keep])), 2),
                dist_m=round(q[c][5], 2), stations=len(idx), stations_ok=len(q), _ppm=q[c][4], _m=q[c][7])


def hidden(f, cloud, uv, dist):
    """a cloud point within 2 px of uv and clearly nearer than the part (pf_fit's occlusion margin)."""
    q, d = cloud
    near = (np.abs(q - uv).max(1) < 2) & (d < dist - (0.3 + 0.01 * dist))
    return bool(near.any())


# ----------------------------------------------------------------------------- all frames
def one_bar(recs):
    """reject the frames whose bar is not the same 3D bar: one shift of the axis must explain every frame's sideways
    offset within AGREE_PX. Returns the shift (m)."""
    ok = [r for r in recs.values() if r["status"] == "ok"]
    if len(ok) < 2:
        return np.zeros(3)
    A = np.array([r["_m"] * r["_ppm"] for r in ok])
    b = np.array([r["offset_px"] for r in ok])
    solve = lambda i: np.linalg.lstsq(A[i], b[i], rcond=0.05)[0]     # noqa: E731  minimum-norm: no shift along the axis
    best = None
    for pair in itertools.combinations(range(len(ok)), 2):
        inl = np.abs(A @ solve(list(pair)) - b) <= AGREE_PX
        if best is None or inl.sum() > best.sum():
            best = inl
    if best.sum() < 2:
        best[:] = False
    for r, k in zip(ok, best):
        if not k:
            r.update(status="rejected", reason="a different bar than in the other frames")
    return solve(best) if best.any() else np.zeros(3)


def summary(recs, part, a, P0, P1, shift):
    ok = {n: r for n, r in recs.items() if r["status"] == "ok"}
    doc = {"schema": "thin-width/1", "part": part, "section": a.section, "axis": [P0.tolist(), P1.tolist()],
           "status": "no_measurement", "reason": "", "width_m": None, "radius_m": None, "spread_rel": None,
           "px_radius_median": None, "min_fit_radius_px": MIN_FIT_RADIUS_PX, "pin_width": True,
           "clean_frames": len(ok), "axis_shift_m": None,
           "frames": {n: {k: v for k, v in r.items() if not k.startswith("_")} for n, r in recs.items()}}
    if a.section == "box":
        doc["side_dir"], doc["aspect"] = a.side.tolist(), a.aspect
    if len(ok) < MIN_FRAMES:
        doc["reason"] = "{} clean frame(s), {} needed".format(len(ok), MIN_FRAMES)
        return doc
    w = np.array([r["width_m"] for r in ok.values()])
    med = float(np.median(w))
    spread = 1.4826 * float(np.median(np.abs(w - med))) / med
    pr = float(np.median([r["px_radius"] for r in ok.values()]))
    doc.update(spread_rel=round(spread, 4), px_radius_median=round(pr, 2), axis_shift_m=[round(float(v), 4) for v in shift])
    if spread > max(MAX_SPREAD, MAX_SPREAD_PX / (2 * pr)):
        doc.update(status="inconsistent", reason="the width varies by {:.0%} between frames: wrong --section, a tapered "
                                                 "part, or a neighbour's edge".format(spread))
        return doc
    doc.update(status="ok", width_m=round(med, 5), radius_m=round(med / 2, 5), pin_width=pr < MIN_FIT_RADIUS_PX)
    return doc


def measure(frames, P0, P1, a, read=None):
    P0, P1 = np.asarray(P0, float), np.asarray(P1, float)
    names = sorted(frames)
    if a.only_frames:
        names = [n for n in a.only_frames.split(",") if n]
        lost = [n for n in names if n not in frames]
        if lost:
            raise SystemExit2("unknown frame(s): " + ", ".join(lost))
    mid, seen = (P0 + P1) / 2, []
    for n in names:                                                  # frames that look at the middle, closest first
        f = frames[n]
        uv, z = proj(f, mid)
        if z > 0.3 and 0 < uv[0] < f["W"] and 0 < uv[1] < f["H"]:
            dv = f["c2w"][:3, 3] - mid
            seen.append({"frame": n, "px_per_m": f["fx"] / float(z), "az": math.degrees(math.atan2(dv[1], dv[0])),
                         "C": f["c2w"][:3, 3].tolist()})
    seen.sort(key=lambda o: -o["px_per_m"])
    picked = view_budget.select(seen, view_budget.VIEW_BUDGET, name=lambda o: o["frame"], az=lambda o: o["az"],
                                score=lambda o: o["px_per_m"], centre=lambda o: o["C"])
    pts = load_points(a.points) if a.points else None
    recs = {}
    for o in picked:
        f = frames[o["frame"]]
        im = cv2.imread(f["file"], cv2.IMREAD_GRAYSCALE) if read is None else read(f)
        if im is None:
            raise SystemExit2("cannot read image " + str(f["file"]))
        cloud = None
        if pts is not None:
            uv, z = proj(f, pts)
            k = (z > 0.3) & (np.abs(uv[:, 0]) < 2 * f["W"]) & (np.abs(uv[:, 1]) < 2 * f["H"])
            cloud = uv[k], np.linalg.norm(pts[k] - f["c2w"][:3, 3], axis=1)
        recs[o["frame"]] = measure_frame(f, im.astype(float), P0, P1, a, cloud)
    shift = one_bar(recs)
    return summary(recs, a.part, a, P0, P1, shift)


class SystemExit2(Exception):
    """a usage error: exit code 2."""


def vec(s):
    v = [float(q) for q in s.split(",")]
    if len(v) != 3 or not all(map(math.isfinite, v)):
        raise argparse.ArgumentTypeError("give x,y,z")
    return np.array(v)


def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--p0", required=True, type=vec, help="one end of the centre line, x,y,z (write --p0=-1,2,0)")
    ap.add_argument("--p1", required=True, type=vec)
    ap.add_argument("--part", default="part")
    ap.add_argument("--out")
    ap.add_argument("--radius", type=float, help="rough radius in metres; only widens the search window")
    ap.add_argument("--section", choices=("round", "box"), default="round")
    ap.add_argument("--side-dir", dest="side", type=vec)
    ap.add_argument("--aspect", type=float, default=1.0)
    ap.add_argument("--points", help="point cloud: profiles hidden behind it are skipped")
    ap.add_argument("--only-frames")
    ap.add_argument("--search", type=float, default=24.0, help="px around the axis (default 24, pf_fit's first radius)")
    a = ap.parse_args(argv)
    if np.linalg.norm(a.p1 - a.p0) < 1e-6:
        ap.error("--p0 and --p1 are the same point")
    if a.radius is not None and not a.radius > 0:
        ap.error("--radius must be > 0")
    if a.section == "box":
        if a.side is None or not a.aspect > 0:
            ap.error("--section box needs --side-dir x,y,z and --aspect > 0")
        ax = (a.p1 - a.p0) / np.linalg.norm(a.p1 - a.p0)
        v = a.side - (a.side @ ax) * ax
        if np.linalg.norm(v) < 1e-6:
            ap.error("--side-dir is along the axis")
        a.side = v / np.linalg.norm(v)
    return a


def main(argv=None):
    a = parse(argv)
    try:
        doc = measure(load_frames(a.frames), a.p0, a.p1, a)
    except SystemExit2 as exc:
        print("thin_width:", exc)
        return 2
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
    for n, r in doc["frames"].items():
        print("  {:24s} {}".format(n, "width {width_m:.4f} m  radius {px_radius} px  offset {offset_px} px".format(**r)
                                   if r["status"] == "ok" else "rejected: " + r["reason"]))
    if doc["status"] != "ok":
        print("thin_width: {} {}: {}".format(doc["part"], doc["status"], doc["reason"]))
        return 1
    print("thin_width: {} width {:.4f} m (radius {:.4f} m), {} clean frames, spread {:.1%}, {} px radius -> {}".format(
        doc["part"], doc["width_m"], doc["radius_m"], doc["clean_frames"], doc["spread_rel"], doc["px_radius_median"],
        "PIN the width, fit only the axis" if doc["pin_width"] else "wide enough to fit"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
