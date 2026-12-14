#!/usr/bin/env python3
"""Site-card test (no Blender, no models): runs site/site_lift.py + site/site_card.py on the
synthetic_site fixture and scores the card against truth.json - the method's steps 3-4 (identify +
measure, one fitter per kit), proved on the known-truth scene.

  good              every truth object gets a card entry whose numbers match truth within the
                    splat-aware calibration tolerances (centerlines on truth, widths within 10 %,
                    curb step/width/top, tree base/height/crown/radii/profile, hedge, fence, pole,
                    area); objects below their evidence bar (fence post spacing, pole head, tree
                    leaf type) are honestly listed under needs_review. PASSES.
  shifted-road      the road centerlines fall off truth (coverage and precision bars); only the
                    road checks fail - the curb, anchored to the fitted road, still comes back. FAILS.
  missing-curb      truth lists the curb, the card has no curb entry (no cloud step); only curb fails. FAILS.
  wrong-tree-height tree_2's fitted height exceeds truth + 10 %; only that check fails. FAILS.
  types             closed-choice answers (--types) fill leaf_type/fence_type/head; a confidence
                    below 0.7 stays unknown and needs_review.

Run: python tests/test_site_card.py   (exit 0 = all pass). numpy/scipy/scikit-image/skan/Pillow only.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "examples", "synthetic_site")
LIFT = os.path.join(ROOT, "site", "site_lift.py")
CARD = os.path.join(ROOT, "site", "site_card.py")
VARIANTS = {"good": "scene", "shifted-road": "variants/shifted-road",
            "missing-curb": "variants/missing-curb", "wrong-tree-height": "variants/wrong-tree-height"}
FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def dist_poly(pts, polys):
    """Min distance from each (N,2) point to any of the (M,2) polylines."""
    best = np.full(len(pts), np.inf)
    for poly in polys:
        a, b = np.asarray(poly, float)[:-1], np.asarray(poly, float)[1:]
        ab = b - a
        L2 = (ab * ab).sum(axis=1)
        for k in range(len(ab)):
            if L2[k] <= 0:
                best = np.minimum(best, np.linalg.norm(pts - a[k], axis=1))
                continue
            tt = np.clip(((pts - a[k]) @ ab[k]) / L2[k], 0, 1)
            best = np.minimum(best, np.linalg.norm(pts - (a[k] + tt[:, None] * ab[k]), axis=1))
    return best


def poly_len(p):
    return float(np.sum(np.linalg.norm(np.diff(p, axis=0), axis=1))) if len(p) > 1 else 0.0


def resample_poly(poly, step=1.0):
    p = np.asarray(poly, float)
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    t = np.concatenate([[0.0], np.cumsum(seg)])
    s = np.arange(0.5 * step, t[-1], step)
    return np.stack([np.interp(s, t, p[:, 0]), np.interp(s, t, p[:, 1])], axis=1)


def run_card(vdir, lift_out, card_out, extra=()):
    r = subprocess.run([sys.executable, CARD, "--lift", lift_out, "--raw", vdir,
                        "--out", card_out, *extra], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"site_card failed:\n{r.stdout}\n{r.stderr}")
    with open(card_out, encoding="utf-8") as fh:
        return json.load(fh)


def run_variant(name, tmp):
    vdir = os.path.join(SITE, VARIANTS[name], "raw")
    lift_out = os.path.join(tmp, "lift_" + name)
    subprocess.run([sys.executable, LIFT, "--raw", vdir, "--out", lift_out],
                   check=True, capture_output=True)
    card = run_card(vdir, lift_out, os.path.join(tmp, "card_" + name + ".json"))
    with open(os.path.join(vdir, "truth.json"), encoding="utf-8") as fh:
        truth = json.load(fh)
    pts = np.load(os.path.join(vdir, "reconstruction", "points.npz"))["xyz"]
    meta = json.load(open(os.path.join(lift_out, "lift.json")))
    label = np.load(os.path.join(lift_out, "points.npz"))["label"]
    return truth, card, pts, label, meta


def score(truth, card, pts, label, meta):
    """Score the card against truth.json per kit. Returns (fails, passes) message lists."""
    fails, passes = [], []
    cidx = {c: i for i, c in enumerate(meta["classes"])}
    objs = {o["id"]: o for o in truth["objects"]}
    by_id = {o["id"]: o for o in card["objects"]}

    if card.get("schema") != "structure-card/1" or card.get("domain") != "site":
        fails.append(f"card schema {card.get('schema')}/{card.get('domain')} != structure-card/1/site")
    else:
        passes.append("schema structure-card/1 domain site")

    # ---- road: centerlines on truth, supported coverage, widths, junction, surface
    t_road = objs["road"]["params"]
    roads = [o for o in card["objects"] if o["kit"] == "site.road" and not o["needs_review"]]
    if not roads:
        fails.append("road: no built site.road entry")
    else:
        p = roads[0]["params"]
        card_cls = [np.asarray(e["centerline"], float) for e in p["edges"]]
        truth_cls = [np.asarray(e["centerline"], float) for e in t_road["edges"]]
        d_c2t = dist_poly(np.vstack(card_cls), truth_cls)
        med, p90 = float(np.median(d_c2t)), float(np.percentile(d_c2t, 90))
        if med <= 0.4 and p90 <= 0.6:
            passes.append(f"road: centerlines on truth (median {med:.3f}, p90 {p90:.3f})")
        else:
            fails.append(f"road: centerlines off truth (median {med:.3f}, p90 {p90:.3f})")
        sup = pts[label == cidx[objs["road"]["class"]]]
        for e in t_road["edges"]:
            samp = resample_poly(e["centerline"])
            n_near = np.array([int((np.linalg.norm(sup[:, :2] - q, axis=1) <= 0.6).sum()) for q in samp])
            m = n_near >= 3
            if m.sum() < 3:
                continue
            d = float(np.median(dist_poly(samp[m], card_cls)))
            if d <= 0.35:
                passes.append(f"road edge {e['id']}: supported coverage median {d:.3f}")
            else:
                fails.append(f"road edge {e['id']}: supported coverage median {d:.3f} > 0.35")
        for e in t_road["edges"]:
            dw = min(abs(e["width"] - cw["width"]) for cw in p["edges"])
            if dw <= 0.1 * e["width"]:
                passes.append(f"road edge {e['id']}: width within 10 % (delta {dw:.2f})")
            else:
                fails.append(f"road edge {e['id']}: width off by {dw:.2f} > 10 %")
        for tj in t_road["junctions"]:
            at = np.asarray(tj["at"], float)
            if any(np.linalg.norm(np.asarray(j["at"], float) - at) <= 0.5 and j["kind"] == tj["kind"]
                   for j in p["junctions"]):
                passes.append(f"junction {tj['kind']} found at truth position")
            else:
                fails.append(f"road: junction {tj['kind']} at {tj['at']} not found (<= 0.5 m)")
        if abs(p["surface_z"] - t_road["surface_z"]) <= 0.15 and abs(p["camber"]) <= 0.05:
            passes.append(f"road surface_z {p['surface_z']} / camber {p['camber']}")
        else:
            fails.append(f"road surface_z {p['surface_z']} (truth {t_road['surface_z']}) / camber {p['camber']}")

    # ---- curb: entry built, on the truth curb, right step/width/top
    t_curb = objs["curb"]["params"]
    curbs = [o for o in card["objects"] if o["kit"] == "site.curb"]
    if not curbs or curbs[0]["needs_review"]:
        fails.append(f"curb: no built entry (truth lists {len(t_curb['polylines'])} polylines)")
    else:
        p = curbs[0]["params"]
        card_polys = [np.asarray(q, float) for q in p["polylines"]]
        d = float(np.median(dist_poly(np.vstack(card_polys), t_curb["polylines"])))
        if d <= 0.4:
            passes.append(f"curb: polylines on truth (median {d:.3f})")
        else:
            fails.append(f"curb: polylines off truth (median {d:.3f})")
        for key, tol in (("step_above_road", 0.06), ("width", 0.15), ("top_z", 0.10)):
            if abs(p[key] - t_curb[key]) <= tol:
                passes.append(f"curb: {key} {p[key]} vs truth {t_curb[key]}")
            else:
                fails.append(f"curb: {key} {p[key]} off truth {t_curb[key]}")

    # ---- trees
    for oid in ("tree_1", "tree_2"):
        t = objs[oid]["params"]
        c = by_id.get(oid)
        if c is None:
            fails.append(f"{oid}: no entry")
            continue
        p = c["params"]
        base_err = float(np.linalg.norm(np.asarray(p["trunk_base"][:2]) - np.asarray(t["trunk_base"][:2])))
        if base_err <= 0.5:
            passes.append(f"{oid}: trunk base within 0.5 m ({base_err:.3f})")
        else:
            fails.append(f"{oid}: trunk base off by {base_err:.3f}")
        if abs(p["height"] - t["height"]) <= 0.1 * t["height"]:
            passes.append(f"{oid}: height {p['height']} vs truth {t['height']}")
        else:
            fails.append(f"{oid}: height {p['height']} off truth {t['height']} (> 10 %)")
        if abs(p["crown_base_height"] - t["crown_base_height"]) <= 0.6:
            passes.append(f"{oid}: crown base {p['crown_base_height']} vs truth {t['crown_base_height']}")
        else:
            fails.append(f"{oid}: crown base {p['crown_base_height']} off truth {t['crown_base_height']}")
        rad = p["crown_radius_sectors"]
        if min(rad) >= t["crown_radius_sectors"][0] - 0.1 and max(rad) <= t["crown_radius_sectors"][0] + 0.35:
            passes.append(f"{oid}: sector radii [{min(rad):.2f},{max(rad):.2f}] within -0.1/+0.35 of "
                          f"{t['crown_radius_sectors'][0]}")
        else:
            fails.append(f"{oid}: sector radii [{min(rad):.2f},{max(rad):.2f}] off {t['crown_radius_sectors'][0]}")
        if p["profile"] == t["profile"]:
            passes.append(f"{oid}: profile {p['profile']}")
        else:
            fails.append(f"{oid}: profile {p['profile']} != truth {t['profile']}")

    # ---- hedge
    t = objs["hedge_1"]["params"]
    c = by_id.get("hedge_1")
    if c is None or c["needs_review"]:
        fails.append("hedge_1: no built entry")
    else:
        p = c["params"]
        ends = min(float(np.linalg.norm(np.asarray(a) - np.asarray(b)))
                   for a in p["centerline"] for b in t["centerline"])
        if ends <= 0.5 and abs(p["width"] - t["width"]) <= 0.45 and abs(p["height"] - t["height"]) <= 0.25 \
                and p["top"] == t["top"]:
            passes.append(f"hedge_1: ends {ends:.2f}, width {p['width']}, height {p['height']}, top {p['top']}")
        else:
            fails.append(f"hedge_1: ends {ends:.2f}, width {p['width']} (truth {t['width']}), "
                         f"height {p['height']} (truth {t['height']}), top {p['top']} (truth {t['top']})")

    # ---- fence
    t = objs["fence_1"]["params"]
    c = by_id.get("fence_1")
    if c is None:
        fails.append("fence_1: no entry")
    else:
        p = c["params"]
        ends = min(float(np.linalg.norm(np.asarray(a) - np.asarray(b)))
                   for a in p["polyline"] for b in t["polyline"])
        if ends <= 0.5 and abs(p["height"] - t["height"]) <= 0.35:
            passes.append(f"fence_1: ends {ends:.2f}, height {p['height']} vs truth {t['height']}")
        else:
            fails.append(f"fence_1: ends {ends:.2f}, height {p['height']} off truth {t['height']}")
        if p["post_spacing"] is None and c["needs_review"] and any("post_spacing" in r for r in c["needs_review"]):
            passes.append("fence_1: post spacing honestly unknown (no post line tracks in the fixture)")
        else:
            fails.append(f"fence_1: post spacing {p['post_spacing']} without an honest needs_review")

    # ---- pole
    t = objs["pole_1"]["params"]
    c = by_id.get("pole_1")
    if c is None:
        fails.append("pole_1: no entry")
    else:
        p = c["params"]
        base_err = float(np.linalg.norm(np.asarray(p["base"][:2]) - np.asarray(t["base"][:2])))
        if base_err <= 0.3 and abs(p["height"] - t["height"]) <= max(0.05 * t["height"], 0.4) \
                and p["tilt_deg"] <= 2.0 and abs(p["radius"] - t["radius_base"]) <= 0.25:
            passes.append(f"pole_1: base {base_err:.2f}, height {p['height']}, tilt {p['tilt_deg']}, radius {p['radius']}")
        else:
            fails.append(f"pole_1: base {base_err:.2f}, height {p['height']} (truth {t['height']}), "
                         f"tilt {p['tilt_deg']}, radius {p['radius']} (truth base {t['radius_base']})")

    # ---- area
    t = objs["lawn"]["params"]
    areas = [o for o in card["objects"] if o["kit"] == "site.area" and not o["needs_review"]]
    if not areas:
        fails.append("area: no built site.area entry")
    else:
        tot = sum(o["params"]["area_m2"] for o in areas)
        sb = truth["site_bounds"]
        ox, oy = truth["origin"]
        rect = (sb[2] - sb[0]) * (sb[3] - sb[1])
        road_area = sum(e["width"] * poly_len(np.asarray(e["centerline"], float)) for e in t_road["edges"])
        expect = rect - road_area
        bounds_ok = all(np.all(np.asarray(q, float)[:, 0] >= sb[0] + ox - 0.5)
                        and np.all(np.asarray(q, float)[:, 0] <= sb[2] + ox + 0.5)
                        and np.all(np.asarray(q, float)[:, 1] >= sb[1] + oy - 0.5)
                        and np.all(np.asarray(q, float)[:, 1] <= sb[3] + oy + 0.5)
                        for o in areas for q in o["params"]["boundary"])
        if 0.4 * expect <= tot <= 1.05 * expect and bounds_ok \
                and abs(areas[0]["params"]["surface_z"] - t["surface_z"]) <= 0.15:
            passes.append(f"area: {len(areas)} faces, {tot:.0f} m2 of ~{expect:.0f} expected, on bounds, "
                          f"surface {areas[0]['params']['surface_z']}")
        else:
            fails.append(f"area: {len(areas)} faces, {tot:.0f} m2 (expected ~{expect:.0f}), bounds_ok {bounds_ok}, "
                         f"surface {areas[0]['params']['surface_z']} (truth {t['surface_z']})")
    return fails, passes


def main():
    tmp = tempfile.mkdtemp(prefix="site_card_")
    try:
        results = {}
        for name in VARIANTS:
            truth, card, pts, label, meta = run_variant(name, tmp)
            fails, passes = score(truth, card, pts, label, meta)
            results[name] = (truth, card, fails, passes)
            print(f"== {name}: {len(fails)} failure(s), {len(passes)} pass(es)")
            for f in fails:
                print("  FAIL  " + f)

        g_truth, g_card, g_fails, g_pass = results["good"]
        check(not g_fails, f"good: card passes every check ({len(g_pass)} passes)")

        # honest needs_review on the good card (no VLM answers, no line tracks)
        by_id = {o["id"]: o for o in g_card["objects"]}
        check(by_id["tree_1"]["needs_review"] and any("leaf_type" in r for r in by_id["tree_1"]["needs_review"]),
              "good: tree_1 leaf_type honestly needs_review (closed-choice question unanswered)")
        check(all("tree_1" not in r for r in by_id["tree_2"]["needs_review"]),
              "good: tree_2 review names only tree_2 (no leak between entries)")
        check(by_id["fence_1"]["params"]["post_spacing"] is None
              and any("post_spacing" in r for r in by_id["fence_1"]["needs_review"]),
              "good: fence post spacing honestly needs_review (no post line tracks)")
        check(by_id["pole_1"]["params"]["head"] == "unknown"
              and any("head" in r for r in by_id["pole_1"]["needs_review"]),
              "good: pole head honestly needs_review")

        # closed-choice type answers fill the kit fields (reuse the good lift)
        vdir = os.path.join(SITE, VARIANTS["good"], "raw")
        lift_out = os.path.join(tmp, "lift_good")
        types_path = os.path.join(tmp, "types.json")
        with open(types_path, "w", encoding="utf-8") as fh:
            json.dump({"answers": {"tree_1": {"leaf_type": ["broadleaf", 0.95]},
                                   "tree_2": {"leaf_type": ["conifer", 0.9]},
                                   "fence_1": {"fence_type": ["rail", 0.9]},
                                   "pole_1": {"head": ["crossarm", 0.85]}}}, fh)
        card_t = run_card(vdir, lift_out, os.path.join(tmp, "card_types.json"), ("--types", types_path))
        by_t = {o["id"]: o for o in card_t["objects"]}
        check(by_t["tree_1"]["needs_review"] is None and by_t["tree_1"]["params"]["leaf_type"] == "broadleaf",
              "types: tree_1 built with leaf_type broadleaf")
        check(by_t["tree_2"]["params"]["leaf_type"] == "conifer", "types: tree_2 leaf_type conifer")
        check(by_t["fence_1"]["params"]["type"] == "rail", "types: fence type rail")
        check(by_t["pole_1"]["params"]["head"] == "crossarm", "types: pole head crossarm")
        # confidence below 0.7 stays unknown
        low_path = os.path.join(tmp, "types_low.json")
        with open(low_path, "w", encoding="utf-8") as fh:
            json.dump({"answers": {"tree_1": {"leaf_type": ["broadleaf", 0.5]}}}, fh)
        card_l = run_card(vdir, lift_out, os.path.join(tmp, "card_lowtypes.json"), ("--types", low_path))
        by_l = {o["id"]: o for o in card_l["objects"]}
        check(by_l["tree_1"]["params"]["leaf_type"] == "unknown"
              and any("leaf_type" in r for r in by_l["tree_1"]["needs_review"]),
              "types: confidence 0.5 < 0.7 stays unknown and needs_review")

        for name, must in (("shifted-road", "road"), ("missing-curb", "curb"),
                           ("wrong-tree-height", "tree_2")):
            fails, _ = results[name][2], results[name][3]
            check(bool(fails) and all(must in f for f in fails),
                  f"{name}: fails exactly its injected error ({must}): " + ("; ".join(fails) or "no failure"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("test_site_card:", "PASS" if not FAILS else f"FAIL ({len(FAILS)})")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())