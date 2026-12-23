#!/usr/bin/env python3
"""View budget and bounded line matching. Synthetic only: no drone photos, no place names, no Blender.

    python tests/test_view_budget.py

Known-good: a small view list is unchanged; 300 views give the same 24 every time, spread over every sector;
the vectorised votes, point-to-segment distance and raster equal the plain per-element code.
Known-bad (docs/research/line-edges-view-budget.md, section 4): 300 views of one building through
audit_building must audit at most 24 and finish in seconds; a zero-baseline pair must not be triangulated;
a cached 90-frame frames_used.json must not keep 90 frames.
"""
import json
import math
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OF = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
sys.path.insert(0, str(OF))
sys.path.insert(0, str(ROOT / "tests"))
import line_edges as le  # noqa: E402
import view_budget as vb  # noqa: E402
from test_line_edges import box, frame, look, shade  # noqa: E402

MODEL = '''import numpy as np
PARAMS = [("w", 12.0, 6.0, 20.0), ("d", 8.0, 4.0, 12.0), ("h", 4.0, 2.0, 8.0)]


def pose(P):
    return np.eye(3), np.zeros(3)


def build(P):
    w, d, h = P["w"], P["d"], P["h"]
    def q(name, pts):
        return (name, np.array(pts, float))
    F = [q("walls_s", [(0, 0, 0), (w, 0, 0), (w, 0, h), (0, 0, h)]),
         q("walls_n", [(w, d, 0), (0, d, 0), (0, d, h), (w, d, h)]),
         q("walls_w", [(0, d, 0), (0, 0, 0), (0, 0, h), (0, d, h)]),
         q("walls_e", [(w, 0, 0), (w, d, 0), (w, d, h), (w, 0, h)]),
         q("roof_top", [(0, 0, h), (w, 0, h), (w, d, h), (0, d, h)])]
    return F, []
'''


def _must(cond, detail):
    if not cond:
        raise AssertionError(detail)


# ----------------------------------------------------------------------------- the budget itself
def _ring(n_positions, per_position, radius=30.0):
    """Rig-like items: several views share one centre; positions spread around the building."""
    items = []
    for p in range(n_positions):
        ang = 2 * math.pi * p / n_positions
        c = [radius * math.cos(ang), radius * math.sin(ang), 10.0]
        for v in range(per_position):
            items.append({"name": f"p{p:03d}_v{v:02d}", "az": vb.azimuth_deg(c[:2], (0, 0)),
                          "score": 1.0 + ((p * 7 + v * 3) % 11) / 10.0, "centre": c})
    return items


def test_constants_follow_the_derivation():
    _must(vb.SECTOR_DEG == 2 * le.PARALLEL_DEG, "sector = 2 x the module's 15 deg")
    _must(vb.N_SECTORS == 12 and vb.PER_SECTOR == 2 and vb.VIEW_BUDGET == 24, vb.VIEW_BUDGET)
    _must(vb.VIEW_BUDGET - 1 >= 20, "LIMAP n_neighbors 20")
    _must((180 // vb.SECTOR_DEG) * vb.PER_SECTOR >= 4, "LIMAP n_visible_views 4")


def test_small_list_is_unchanged():
    items = _ring(6, 4)                              # 24 items: at the budget
    _must(vb.select(items) == items, "a list at the budget must come back unchanged")
    _must(vb.select(items[:5]) == items[:5], "a short list must come back unchanged")


def test_dense_ring_gives_24_spread_and_stable():
    """Known-bad shape: 300 views (25 rig positions x 12 views)."""
    items = _ring(25, 12)
    a, b = vb.select(items), vb.select(list(items))
    _must(len(a) == 24 and [x["name"] for x in a] == [x["name"] for x in b], "not deterministic")
    sectors = {}
    for it in a:
        sectors.setdefault(vb.sector_of(it["az"]), []).append(it)
    _must(len(sectors) == 12 and all(len(v) == 2 for v in sectors.values()), {k: len(v) for k, v in sectors.items()})
    for s, picked in sectors.items():
        avail = {tuple(it["centre"]) for it in items if vb.sector_of(it["az"]) == s}
        if len(avail) >= 2:
            _must(picked[0]["centre"] != picked[1]["centre"], f"sector {s}: two views of one centre")
    order = [it["name"] for it in items]
    _must([order.index(x["name"]) for x in a] == sorted(order.index(x["name"]) for x in a), "caller order lost")


def test_one_sided_building_fills_from_its_sectors():
    items = [it for it in _ring(60, 2) if vb.sector_of(it["az"]) in (0, 1, 2)]
    got = vb.select(items)
    _must(len(got) == 24 and {vb.sector_of(it["az"]) for it in got} == {0, 1, 2}, len(got))


# ----------------------------------------------------------------------------- pf_fit
def test_pf_fit_small_list_matches_old_selection_and_cache_is_capped():
    import pf_fit
    rng = np.random.default_rng(3)
    FR = {}
    frames = []
    for i in range(90):
        ang = 2 * math.pi * i / 90
        c2w = np.eye(4)
        c2w[:3, 3] = [40 * math.cos(ang), 40 * math.sin(ang), 12]
        FR[f"f{i:03d}"] = {"c2w": c2w}
        frames.append({"frame": f"f{i:03d}", "size": float(rng.uniform(400, 1200)), "vis": float(rng.uniform(.5, 1)),
                       "sharp": float(rng.uniform(60, 300)), "az": round(math.degrees(ang), 1)})
    small = sorted(frames[:20], key=lambda o: -pf_fit.frame_score(o))
    old = sorted(frames[:20], key=lambda o: -o["sharp"] * o["vis"] * min(o["size"] / 900, 1))[:90]
    _must(pf_fit.budget_frames(small, FR, 24) == old, "a small candidate list changed")
    ranked = sorted(frames, key=lambda o: -pf_fit.frame_score(o))
    capped = pf_fit.budget_frames(ranked, FR, 24)
    _must(len(capped) == 24, len(capped))                              # known-bad: the 90-frame cache
    _must(pf_fit.parse(["--model", "m", "--frames", "f", "--out-dir", "o"]).max_frames == vb.VIEW_BUDGET,
          "pf_fit default must be the view budget")
    _must(pf_fit.budget_frames(ranked, FR, 90) == ranked, "an explicit --max-frames must still win")


# ----------------------------------------------------------------------------- vectorised = the plain rule
def _plain_along(a, b, segs):
    """line_edges' vote written out for one image line: the nearest photo line within PARALLEL_DEG and ON_PX that
    runs along at least half of it, or -1."""
    L = np.linalg.norm(b - a)
    d = (b - a) / L
    n = np.array([-d[1], d[0]])
    best, hit = np.inf, -1
    for i, s in enumerate(segs):
        (t1, o1), (t2, o2) = [((p - a) @ d, (p - a) @ n) for p in (s[:2], s[2:])]
        if abs(t2 - t1) < math.cos(math.radians(le.PARALLEL_DEG)) * np.linalg.norm(s[2:] - s[:2]):
            continue
        lo, hi = max(min(t1, t2), 0.0), min(max(t1, t2), L)
        if hi - lo < 0.5 * L:
            continue
        off = max(abs(o1 + (o2 - o1) * (t - t1) / (t2 - t1)) for t in (lo, hi))
        if off <= le.ON_PX and off < best:
            best, hit = off, i
    return hit


def test_vectorised_matches_the_plain_rules():
    rng = np.random.default_rng(7)
    A = rng.uniform(0, 300, (150, 2))
    B = A + rng.normal(0, 40, (150, 2))
    near = np.hstack([A[:100], B[:100]]) + rng.normal(0, 1.0, (100, 4))      # along the lines, half of them reversed
    near[50:] = near[50:][:, [2, 3, 0, 1]]
    segs = np.vstack([near, rng.uniform(0, 300, (100, 4))])
    got = le._along_segment(A, B, segs)
    _must((got == [_plain_along(a, b, segs) for a, b in zip(A, B)]).all() and (got >= 0).sum() > 30, got)
    _must((le._along_segment(A, B, np.zeros((0, 4))) == -1).all(), "no photo line must give no vote")
    P, S = rng.uniform(0, 100, (5, 2)), np.vstack([rng.uniform(0, 100, (6, 4)), [[3, 3, 3, 3]]])
    D = le._pts_seg_dist(P, S)
    for i in range(len(P)):
        for j in range(len(S)):
            _must(abs(D[i, j] - le._seg_dist_point(P[i], S[j, :2], S[j, 2:])[0]) < 1e-9, (i, j))


def _old_raster_zinv(faces, frame_, ras):
    x0, y0, x1, y1 = ras["box"]
    hh, ww = y1 - y0, x1 - x0
    zinv = np.zeros((hh, ww), np.float32)
    gu, gv = np.meshgrid(np.arange(ww) + x0, np.arange(hh) + y0)
    for _name, poly in faces:
        p = np.asarray(poly, float)
        for t in range(1, len(p) - 1):
            tri = p[[0, t, t + 1]]
            uv, z = le.proj(frame_, tri)
            if np.any(z < 0.3):
                continue
            coef = np.linalg.lstsq(np.c_[uv, np.ones(3)], 1.0 / z, rcond=None)[0]
            mask = np.zeros((hh, ww), np.uint8)
            cv2.fillConvexPoly(mask, np.round(uv - [x0, y0]).astype(np.int32), 1)
            k = mask.astype(bool)
            if not k.any():
                continue
            zi = (coef[0] * gu[k] + coef[1] * gv[k] + coef[2]).astype(np.float32)
            closer = zi > zinv[k]
            idx = np.flatnonzero(k.ravel())[closer]
            zinv.ravel()[idx] = zi[closer]
    return zinv


def test_raster_equals_the_full_crop_fill():
    faces = box("tall", 0, 0, 0, 6, 8, 4) + box("low", 6, 0, 0, 12, 8, 2.5)
    for loc in ((18, -10, 12), (-6, -8, 11), (8, 18, 12), (6, -3, 2)):    # the last one is close: parts leave the image
        cam = frame("c", look(loc, (6, 4, 2)), "c.png", 640, 480, 700.0)
        ras = le.raster_model(faces, cam)
        if ras is None:
            continue
        _must(np.array_equal(ras["zinv"], _old_raster_zinv(faces, cam, ras)), f"raster changed at {loc}")


# ----------------------------------------------------------------------------- known-bad: the hang
def test_zero_baseline_pair_is_not_triangulated():
    faces = box("one", 0, 0, 0, 12, 8, 4)
    views = []
    for k in range(5):                                                       # 5 rig positions, two directions each
        ang = 2 * math.pi * k / 5
        centre = (6 + 24 * math.cos(ang), 4 + 24 * math.sin(ang), 10.0)
        for j, target in enumerate(((6, 4, 2), (4, 2, 3))):
            cam = frame(f"r{k}{j}", look(centre, target), f"r{k}{j}.png", 640, 480, 700.0)
            gray = cv2.cvtColor(shade(faces, cam), cv2.COLOR_BGR2GRAY)
            views.append({"name": cam["name"], "frame": cam, "segs": le.detect_segments(gray)[1]})
    _must(all(len(v["segs"]) for v in views), "the detector found nothing to match")
    lo, hi = np.array([-12.0, -8.0, -1.0]), np.array([24.0, 16.0, 8.0])
    base = []
    real = le._pair_lines
    le._pair_lines = lambda a, b, *rest: base.append(float(np.linalg.norm(a[0] - b[0]))) or real(a, b, *rest)
    try:
        few = [le.triangulate_matches(views[:n], lo, hi) for n in (2, 6)]    # 1 and 3 positions: nothing to verify with
        _must(few == [[], []] and not base, f"{len(base)} pairs, {[len(f) for f in few]} lines")
        lines = le.triangulate_matches(views, lo, hi)
    finally:
        le._pair_lines = real
    _must(base and min(base) > vb.SAME_CENTRE_M, "a zero-baseline pair was matched")
    _must(all(len({f[:2] for f in ln["frames"]}) >= le.MIN_SUPPORT for ln in lines), "two views of one centre are one vote")


def _dense_scene(root, n_views, with_metrics):
    b = root / "wiki" / "b01"
    (b / "scripts" / "planefit").mkdir(parents=True)
    (b / "scripts" / "planefit" / "model.py").write_text(MODEL, encoding="utf-8")
    (root / "raw" / "frames").mkdir(parents=True)
    faces = box("one", 0, 0, 0, 12, 8, 4)
    rows = []
    for i in range(n_views):
        ang = 2 * math.pi * i / n_views
        r = 26.0 + 4.0 * ((i * 7) % 5)
        loc = (6 + r * math.cos(ang), 4 + r * math.sin(ang), 8.0 + (i % 3) * 3.0)
        cam = frame(f"v{i:03d}", look(loc, (6, 4, 2)), root / "raw" / "frames" / f"v{i:03d}.png", 480, 360, 520.0)
        cv2.imwrite(str(cam["file"]), shade(faces, cam))
        rows.append({"name": cam["name"], "file": f"frames/v{i:03d}.png", "width": 480, "height": 360,
                     "fx": 520.0, "fy": 520.0, "cx": 240.0, "cy": 180.0, "c2w": np.asarray(cam["c2w"]).tolist()})
    (root / "raw" / "frames.json").write_text(json.dumps({"frames": rows}), encoding="utf-8")
    if with_metrics:
        pf = root / "work" / "planefit" / "b01"
        pf.mkdir(parents=True)
        (pf / "metrics.json").write_text(json.dumps({r["name"]: {"pass": True, "edge_med": 1.0, "iou": 0.95}
                                                     for r in rows}), encoding="utf-8")
    return b


def test_dense_scene_audits_24_views_in_seconds():
    """Known-bad: 300 views that all see one building. The old audit read every image and matched every pair."""
    for with_metrics in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            b = _dense_scene(Path(tmp), 300, with_metrics)
            reads = []
            real = le._read_image
            le._read_image = lambda f: reads.append(f["name"]) or real(f)
            logs = []
            t0 = time.time()
            try:
                report = le.audit_building(str(b), "warn", log=logs.append)
            finally:
                le._read_image = real
            took = time.time() - t0
            print(f"    dense scene, metrics={with_metrics}: {took:.1f} s, {len(reads)} images read, "
                  f"{len(report['views'])} views audited", flush=True)
            _must(report.get("views_total") == 300 and report.get("views_budget") == 24, report.get("views_total"))
            _must(len(reads) <= 24 and len(report["views"]) <= 24, (len(reads), len(report["views"])))
            _must(report["overlay_ok"], "\n".join(logs[-30:]))
            _must(any("view budget 24 of 300" in ln for ln in logs), logs[:5])
            doc = json.loads((b / "qa" / "line_edges.json").read_text(encoding="utf-8"))
            _must(doc["views_total"] == 300 and doc["views_budget"] == 24, doc.get("views_total"))
            # an order-of-magnitude bound, not a tuned number: the old path was hours on this input
            _must(took < 120.0, f"{took:.1f} s")


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__, flush=True)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:800], flush=True)
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
