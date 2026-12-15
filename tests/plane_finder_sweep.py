#!/usr/bin/env python3
"""Seed sweep of the roof plane finder. Ubuntu only. Not run in CI.

    python tests/plane_finder_sweep.py --finder segment_plane --seeds 20 --out sweep.json
    python tests/plane_finder_sweep.py --finder current --scripts DIR --seeds 20 --out sweep.json
    python tests/plane_finder_sweep.py --finder cgal_region_growing --seeds 20 --out sweep.json
    python tests/plane_finder_sweep.py --finder cgal_efficient_ransac --seeds 20 --out sweep.json
    python tests/plane_finder_sweep.py --table sweep-a.json sweep-b.json

--scripts is the directory that holds structure_card.py. The default is this
repo's outline-fit scripts. CGAL is imported only for the two cgal_* finders.
A missing CGAL install is "not installed", not a failed shape. GPL code is never
copied here. plane-detection-rootcause.md sections 3.3 and 5.

Pass rule (fixed, not tuned): at sigma <= 0.07 m the expected kits in at least
19 of 20 seeds (one miss per 20 seeds), never a wrong kit at any sigma, and
eave_over within 0.1 m of the fixture at sigma <= 0.05 m. A finished run exits 0
even when the rule fails, so a comparison of several finders can finish. The
JSON field "pass" is the verdict. Usage errors exit 2.
"""
import argparse
import importlib.util
import inspect
import io
import json
import math
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
FINDERS = ("current", "segment_plane", "cgal_region_growing", "cgal_efficient_ransac")
SIGMAS = (0.02, 0.05, 0.07, 0.10, 0.15)
EAVE_SIGMA = 0.05
KIT_SIGMA = 0.07
CORE_DEG = 15.0
MIN_PLANE_PTS = 40


def _help_text(fn):
    """Keyword names as help() prints them. plane-detection-rootcause.md section 5."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        help(fn)
    return buf.getvalue() + "\n" + (getattr(fn, "__doc__", None) or "")


def _pick(text, names):
    for name in names:
        if re.search(r"\b%s\b" % re.escape(name), text):
            return name
    return None


def _load_planes_from(path):
    spec = importlib.util.spec_from_file_location("planes_o3d_sweep", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bind_card(scripts):
    """Import the fixture helpers, then point them at --scripts when asked."""
    sys.path.insert(0, str(ROOT / "tests"))
    sys.path.insert(0, str(SCRIPTS))
    import test_structure_card as tsc

    if scripts:
        sys.path.insert(0, scripts)
        for name in ("structure_card", "planes_o3d"):
            sys.modules.pop(name, None)
        import structure_card
        tsc.sc = structure_card
    return tsc


def _cgal_modules():
    import CGAL.CGAL_Kernel as kernel
    import CGAL.CGAL_Point_set_3 as pset
    import CGAL.CGAL_Shape_detection as shape
    return shape, pset, kernel


def _smaller_extent(Q, n, lo=2.0, hi=98.0):
    n = np.asarray(n, float)
    n = n / (np.linalg.norm(n) or 1.0)
    tmp = np.array([1.0, 0.0, 0.0]) if abs(float(n[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    ax = np.cross(n, tmp)
    ax = ax / (np.linalg.norm(ax) or 1.0)
    ay = np.cross(n, ax)
    if len(Q) < 2:
        return 0.0
    u, v = Q @ ax, Q @ ay
    scale = (hi - lo) / 100.0
    du = (float(np.percentile(u, hi)) - float(np.percentile(u, lo))) / scale
    dv = (float(np.percentile(v, hi)) - float(np.percentile(v, lo))) / scale
    return float(min(du, dv))


def _fit_plane(Q, up):
    c = np.asarray(Q, float).mean(0)
    _, _, vt = np.linalg.svd(Q - c, full_matrices=False)
    n = np.asarray(vt[-1], float)
    n = n / (np.linalg.norm(n) or 1.0)
    if up is not None and float(n @ np.asarray(up, float)) < 0.0:
        n = -n
    return n, -float(n @ c)


def _robust_sigma(residual):
    med = float(np.median(residual))
    return 1.4826 * float(np.median(np.abs(residual - med)))


def _labels_of(points, plane_map):
    return np.asarray([int(v) for v in points.range(plane_map)], dtype=np.int64)


def make_cgal_detect(planes, kind):
    """Replace detect with one CGAL finder. Same band, 15 degree core, eps and min points as 3.3."""
    shape, pset, kernel = _cgal_modules()
    fn = shape.region_growing if kind == "cgal_region_growing" else shape.efficient_RANSAC
    text = _help_text(fn)
    angle_names = ("normal_treshold", "normal_threshold")
    if kind == "cgal_efficient_ransac":
        angle_names = ("normal_threshold", "normal_treshold")
    names = {
        "min_points": _pick(text, ("min_points",)),
        "epsilon": _pick(text, ("epsilon",)),
        "cluster_epsilon": _pick(text, ("cluster_epsilon",)),
        "angle": _pick(text, angle_names),
    }
    missing = [key for key, value in names.items() if value is None]
    if missing:
        raise RuntimeError("help(%s) has no %s" % (fn.__name__, ", ".join(missing)))
    k_name = _pick(text, ("k",)) if kind == "cgal_region_growing" else None

    def detect(X, mode="roof", split_deg=None, seed=0):
        cfg = planes.ROOF if mode == "roof" else planes.ROOM
        X = np.asarray(X, np.float64)
        if len(X) < 3:
            return []
        sigma = planes.noise_sigma(X, k=20)
        band = max(3.0 * float(sigma), 0.02)
        angle = CORE_DEG if split_deg is None else float(split_deg)
        o3d = planes.require_open3d()
        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(np.ascontiguousarray(X, dtype=np.float64))
        radius = float(np.clip(10.0 * sigma, 3.0 * float(cfg["voxel"]), float(cfg["r_max"])))
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=30))
        up = None if cfg["up"] is None else np.asarray(cfg["up"], dtype=np.float64)
        if up is not None:
            cloud.orient_normals_to_align_with_direction(up)
        normals = np.asarray(cloud.normals, dtype=np.float64)
        points = pset.Point_set_3(True)
        for i in range(len(X)):
            points.insert(kernel.Point_3(float(X[i, 0]), float(X[i, 1]), float(X[i, 2])),
                          kernel.Vector_3(float(normals[i, 0]), float(normals[i, 1]), float(normals[i, 2])))
        plane_map = points.add_int_map("plane_id", -1)
        kwargs = {
            names["min_points"]: 3,
            names["epsilon"]: float(band),
            names["angle"]: float(math.cos(math.radians(angle))),
        }
        if cfg["eps"] is not None:
            kwargs[names["cluster_epsilon"]] = float(cfg["eps"])
        if k_name:
            kwargs[k_name] = 0
        fn(points, plane_map, **kwargs)
        labels = _labels_of(points, plane_map)
        if labels.shape[0] != len(X):
            raise RuntimeError("CGAL plane map has %d values for %d points" % (labels.shape[0], len(X)))
        out = []
        for lab in sorted(set(int(v) for v in labels if int(v) >= 0)):
            idx = np.flatnonzero(labels == lab).astype(np.int64)
            if len(idx) < MIN_PLANE_PTS:
                continue
            n, d = _fit_plane(X[idx], up)
            if _smaller_extent(X[idx], n) < float(cfg["min_edge"]):
                continue
            b_p = max(3.0 * _robust_sigma(X[idx] @ n + d), 0.02)
            out.append({"n": np.asarray(n, float), "d": float(d), "idx": idx,
                        "sigma": float(_robust_sigma(X[idx] @ n + d)), "band": float(b_p)})
        out.sort(key=lambda p: (round(float(X[p["idx"]].mean(0)[0]), 4),
                                round(float(X[p["idx"]].mean(0)[1]), 4),
                                round(float(X[p["idx"]].mean(0)[2]), 4),
                                -int(len(p["idx"]))))
        return out

    return detect


def _install_finder(tsc, finder):
    """Point the loaded card at the requested finder. Return a status or None."""
    sc = tsc.sc
    if finder == "current":
        return None
    if finder == "segment_plane":
        fresh = _load_planes_from(SCRIPTS / "planes_o3d.py")
        sc.planes_o3d.detect = fresh.detect
        return None
    try:
        sc.planes_o3d.detect = make_cgal_detect(sc.planes_o3d, finder)
    except ImportError as exc:
        return str(exc)
    return None


def _call_detect(fn, R, sc):
    params = []
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = []
    kwargs = {}
    if not params or "split_deg" in params:
        kwargs["split_deg"] = sc.DEFAULTS["merge_deg"]
    if "seed" in params:
        kwargs["seed"] = sc.DEFAULTS.get("seed", 0)
    try:
        return fn(R, "roof", **kwargs)
    except TypeError:
        return fn(R, "roof")


def _print_planes(sc, P):
    """Per failure: each plane's points, tilt and smaller extent. Section 6, check 1.4c."""
    try:
        R = sc.top_points(P, sc.ground_level(P), dict(sc.DEFAULTS))
        found = _call_detect(sc.planes_o3d.detect, R, sc)
    except Exception as exc:  # noqa: BLE001 — the sweep reports the finder error and continues
        print("    planes: %s" % exc, flush=True)
        return
    for p in found:
        n = np.asarray(p["n"], float)
        tilt = math.degrees(math.acos(min(1.0, abs(float(n[2])))))
        ext = _smaller_extent(R[p["idx"]], n)
        print("    plane points=%d tilt_deg=%.1f smaller_extent_m=%.3f" % (len(p["idx"]), tilt, ext), flush=True)


def _eave_ok(card, parts):
    got = sorted(card["parts"], key=lambda p: (p["kit"] or "", p["params"].get("cx", 0), p["params"].get("cy", 0)))
    want = sorted(parts, key=lambda d: (d["kit"], d.get("cx", 0), d.get("cy", 0)))
    if len(got) != len(want):
        return True
    ok = True
    for g, w in zip(got, want):
        if "eave" not in w or g["kit"] != w["kit"]:
            continue
        if abs(float(g["params"]["eave_over"]) - float(w["eave"])) > 0.1:
            ok = False
    return ok


def _run(tsc, finder, seeds):
    rows = []
    hits = {}
    wrong = []
    eave_miss = []
    for fi, (name, make, expected, parts) in enumerate(tsc._kit_fixtures()):
        allowed = {k for k in expected}
        for si, sigma in enumerate(SIGMAS):
            got_hits = 0
            for s in range(seeds):
                vols = make(np.random.default_rng(10000 + 100 * fi + s))
                P = tsc.scene(*vols, rng=np.random.default_rng(50000 + 100 * fi + 10 * si + s), sigma=sigma)
                row = {"fixture": name, "seed": s, "sigma": sigma, "kits": None, "error": None}
                try:
                    card = tsc.card_of(P)
                    got = tsc.kits(card)
                    row["kits"] = got
                    bad = [p["kit"] for p in card["parts"] if p["kit"] and p["kit"] not in allowed]
                    kits_ok = got == expected
                    eave_bad = sigma <= EAVE_SIGMA + 1e-9 and kits_ok and not _eave_ok(card, parts)
                    if bad:
                        wrong.append({"fixture": name, "seed": s, "sigma": sigma, "kits": got})
                    if kits_ok:
                        got_hits += 1
                    if eave_bad:
                        eave_miss.append({"fixture": name, "seed": s, "sigma": sigma, "kits": got})
                    # A miss at sigma > 0.07 m is allowed unless the kit is a wrong one.
                    if bad or eave_bad or (sigma <= KIT_SIGMA + 1e-9 and not kits_ok):
                        print("FAIL %s seed %d sigma %.2f kits %s" % (name, s, sigma, got), flush=True)
                        _print_planes(tsc.sc, P)
                except Exception as exc:  # noqa: BLE001 — one cloud must not drop the rest of the sweep
                    row["error"] = "%s: %s" % (type(exc).__name__, exc)
                    print("FAIL %s seed %d sigma %.2f %s" % (name, s, sigma, row["error"]), flush=True)
                rows.append(row)
            hits.setdefault(name, {})[str(sigma)] = got_hits
            print("%s sigma %.2f: %d/%d expected kits" % (name, sigma, got_hits, seeds), flush=True)
    need = seeds - max(1, seeds // 20)
    short = []
    for name, by_sigma in hits.items():
        for sigma, count in by_sigma.items():
            if float(sigma) <= KIT_SIGMA + 1e-9 and count < need:
                short.append({"fixture": name, "sigma": float(sigma), "hits": count, "need": need})
    passed = not short and not wrong and not eave_miss
    return {
        "finder": finder,
        "status": "ran",
        "seeds": seeds,
        "sigmas": list(SIGMAS),
        "need_at_most_0.07": need,
        "hits": hits,
        "short": short,
        "wrong_kit": wrong,
        "eave_miss": eave_miss,
        "pass": passed,
        "rows": rows,
    }


def _print_table(paths):
    print("%-28s %-16s %s" % ("finder", "status", "pass"))
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        print("%-28s %-16s %s" % (data.get("finder", path), data.get("status", ""), data.get("pass")))
        for name, by_sigma in (data.get("hits") or {}).items():
            low = {k: v for k, v in by_sigma.items() if float(k) <= KIT_SIGMA + 1e-9}
            text = " ".join("%s:%s" % (k, v) for k, v in sorted(low.items()))
            print("  %s %s" % (name, text))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--finder", choices=FINDERS)
    ap.add_argument("--scripts", help="directory to import structure_card from")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--out")
    ap.add_argument("--table", nargs="+", metavar="JSON")
    args = ap.parse_args(argv)
    if args.table:
        return _print_table(args.table)
    if not args.finder or not args.out:
        ap.error("--finder and --out are required (or --table JSON...)")
    if args.seeds < 1:
        ap.error("--seeds must be at least 1")
    tsc = _bind_card(args.scripts)
    missing = _install_finder(tsc, args.finder)
    if missing is not None:
        report = {"finder": args.finder, "status": "not installed", "pass": None, "reason": missing, "rows": []}
        Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
        print("not installed: %s" % missing, flush=True)
        return 0
    report = _run(tsc, args.finder, args.seeds)
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("PASS" if report["pass"] else "FAIL", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
