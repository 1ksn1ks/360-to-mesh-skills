#!/usr/bin/env python3
"""Per-case trace of the four CI-run-49539261877 failures. Report-only.

Wraps (monkey-patches in this process only) the existing functions to log, then
calls them unchanged: no file under test is edited.

    python docs/research/data/plane-rootcause-3-ubuntu/trace_case.py <case>

Cases (exact clouds of the failing assertions in tests/test_structure_card.py):
  chimney            test_known_bad_chimney_is_not_a_part, seed 0 (rng 9000/9100/9200)
  small_patches      test_small_patches_are_not_parts (rng 83/84/85)
  noise_outshot010   test_noise_sweep, outshot (fixture i=3), sigma 0.10 (rng 1034/2034)
  shapes_outshot_s2  test_shapes_on_five_seeds, outshot (i=3), seed 2, sigma 0.07
                     (house rng 2302, scene rng 3321)

Writes case_<name>.txt (the trace) and case_<name>.json (the final card).
"""
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / ".claude" / "skills" / "360-outline-fit" / "scripts"))

import planes_o3d  # noqa: E402
import structure_card as sc  # noqa: E402
import test_structure_card as T  # noqa: E402

LOG = []
ST = {}  # tracer state


def tilt(n):
    return round(math.degrees(math.acos(min(1.0, abs(float(np.asarray(n)[2]))))), 2)


def nstr(n):
    return "[" + ", ".join(f"{float(v): .4f}" for v in np.asarray(n)) + "]"


# ---------------------------------------------------------------- wrappers (call the originals)
orig_assign = planes_o3d._assign_nearest
orig_refit = planes_o3d._refit_assigned
orig_detect = planes_o3d.detect
orig_roof_planes = sc.roof_planes
orig_drop_under = sc.drop_under
orig_absorb = sc.absorb_on_larger
orig_merge = sc.merge_coplanar
orig_edge_type = sc.edge_type
orig_ridge_ok = sc.ridge_ok
orig_volume_part = sc.volume_part


def w_assign(X, planes):
    labels = orig_assign(X, planes)
    r = ST.get("round", -1) + 1
    ST["round"] = r
    ST["refits"] = 0
    counts = [int(np.count_nonzero(labels == k)) for k in range(len(planes))]
    unassigned = int(np.count_nonzero(labels == -1))
    prev = ST.get("prev")
    changed = int(np.count_nonzero(labels != prev)) if prev is not None and len(prev) == len(labels) else None
    ST["prev"] = labels.copy()
    LOG.append(f"[round {r}] planes in: {len(planes)}")
    for k, p in enumerate(planes):
        LOG.append(f"[round {r}]   plane {k}: n={nstr(p['n'])} d={float(p['d']): .4f} "
                   f"tilt={tilt(p['n'])} band={float(p['band']): .4f} pts={counts[k]}")
    LOG.append(f"[round {r}] labels: per-plane {counts}, unassigned {unassigned}, "
               f"changed vs previous round: {changed if changed is not None else 'n/a (first round)'}")
    return labels


def w_refit(o3d, X, idx, up, eps):
    k = ST.get("refits", 0)
    res = orig_refit(o3d, X, idx, up, eps)
    ST["refits"] = k + 1
    r = ST.get("round", 0)
    if res is None:
        LOG.append(f"[round {r}]   refit plane {k}: None (fewer than 3 points after DBSCAN; kept previous equation)")
    else:
        LOG.append(f"[round {r}]   refit plane {k}: in {len(idx)} -> out {len(res['idx'])} pts, "
                   f"n={nstr(res['n'])} d={float(res['d']): .4f} tilt={tilt(res['n'])} "
                   f"sigma={res['sigma']:.4f} band={res['band']:.4f}")
    return res


def _key(p):
    """Identity of a plane by its idx array buffer (the guards rebuild the list, not the arrays)."""
    return p[2].__array_interface__["data"][0]


def w_detect(X, mode, split_deg=None, seed=0):
    out = orig_detect(X, mode, split_deg=split_deg, seed=seed)
    LOG.append(f"[detect] mode={mode}: {len(out)} planes after the label loop, "
               f"labels_unsettled={bool(getattr(out, 'labels_unsettled', False))}")
    for i, p in enumerate(out):
        LOG.append(f"[detect]   plane {i}: n={nstr(p['n'])} d={float(p['d']): .4f} tilt={tilt(p['n'])} "
                   f"pts={len(p['idx'])} band={float(p['band']): .4f}")
    return out


def w_roof_planes(R, o):
    # same body as sc.roof_planes, but through the logged wrappers
    found = planes_o3d.detect(R, "roof", split_deg=o["merge_deg"], seed=o["seed"])
    kept = [p for p in found if tilt(p["n"]) <= o["max_slope_deg"]]
    LOG.append(f"[roof_planes] tilt filter (max_slope_deg={o['max_slope_deg']}): "
               f"{len(found)} -> {len(kept)} planes")
    planes = [[np.asarray(p["n"], float), float(p["d"]), np.asarray(p["idx"], np.int64), float(p["band"])]
              for p in kept]
    planes = sc.absorb_on_larger(R, sc.drop_under(R, planes, o), o)
    flagged = planes_o3d._PlaneList(planes)
    flagged.labels_unsettled = bool(getattr(found, "labels_unsettled", False))
    return flagged


def w_drop_under(R, planes, o):
    out = orig_drop_under(R, planes, o)
    kept = {_key(p) for p in out}
    dropped = [i for i, p in enumerate(planes) if _key(p) not in kept]
    LOG.append(f"[drop_under] {len(planes)} -> {len(out)} planes; dropped idx {dropped} "
               f"(tilts {[tilt(planes[i][0]) for i in dropped]}, "
               f"points {[len(planes[i][2]) for i in dropped]})")
    return out


def w_absorb(R, planes, o):
    pre = [(tilt(p[0]), len(p[2])) for p in planes]
    out = orig_absorb(R, planes, o)
    post = [(tilt(p[0]), len(p[2])) for p in out]
    LOG.append(f"[absorb_on_larger] {len(pre)} -> {len(post)} planes; before (tilt, points) {pre}; after {post}")
    return out


def w_merge(R, planes, o):
    pre = [(tilt(p[0]), len(p[2])) for p in planes]
    out = orig_merge(R, planes, o)
    LOG.append(f"[merge_coplanar] {len(pre)} -> {len(out)} planes; before (tilt, points) {pre}; "
               f"after {[(tilt(p[0]), len(p[2])) for p in out]}")
    return out


def w_edge_type(pa, pb, boundary_xy, o):
    t = orig_edge_type(pa, pb, boundary_xy, o)
    (na, da, ca), (nb, db, cb) = pa, pb
    za, zb = sc.plane_z(na, da, boundary_xy), sc.plane_z(nb, db, boundary_xy)
    med = float(np.median(np.abs(za - zb)))
    line = np.cross(na, nb)
    ln = float(np.linalg.norm(line))
    lvl = round(math.degrees(math.asin(min(1.0, abs(line[2] / ln)))), 2) if ln > 1e-6 else None
    d = np.asarray(ca, float) - np.asarray(cb, float)
    LOG.append(f"[edge_type] step test: median|za-zb|={med:.3f} vs step_m={o['step_m']} -> "
               f"{'step' if med > o['step_m'] else 'continue'}; tilts {tilt(na)}/{tilt(nb)} vs flat_deg={o['flat_deg']}; "
               f"intersection level={lvl} deg vs level_deg={o['level_deg']}; "
               f"convexity na.d={float(na @ d):.3f} vs nb.d={float(nb @ d):.3f}; result={t}")
    return t


def w_ridge_ok(R, planes, a, b, o, tol=0.4):
    ok = orig_ridge_ok(R, planes, a, b, o, tol)
    (na, da, ia, _ba), (nb, db, ib, _bb) = planes[a], planes[b]
    ta, tb = tilt(na), tilt(nb)
    ha, hb = na[:2] / (np.linalg.norm(na[:2]) + 1e-12), nb[:2] / (np.linalg.norm(nb[:2]) + 1e-12)
    line = np.cross(na, nb)
    lvl = math.degrees(math.asin(min(1.0, abs(line[2]) / (np.linalg.norm(line) + 1e-12))))
    gaps = []
    for idx in (ia, ib):
        Q = R[idx]
        top = Q[Q[:, 2] >= np.percentile(Q[:, 2], 95)]
        gaps.append(float(np.median(np.abs(sc.plane_z(na, da, top[:, :2]) - sc.plane_z(nb, db, top[:, :2])))))
    LOG.append(f"[ridge_ok] ({a},{b}): tilts {ta}/{tb} vs flat_deg={o['flat_deg']}; ha.hb={float(ha @ hb):.3f} vs -0.94; "
               f"intersection level={lvl:.2f} deg vs level_deg={o['level_deg']}; "
               f"top-edge gaps {[round(g, 3) for g in gaps]} vs tol={tol}; result={ok}")
    return ok


def w_volume_part(pid, R, P, planes, group, edges, ground, o):
    part = orig_volume_part(pid, R, P, planes, group, edges, ground, o)
    idx = np.concatenate([planes[k][2] for k in group])
    XY = R[idx, :2]
    tilts = [tilt(planes[k][0]) for k in group]
    sloped = [k for k, t in zip(group, tilts) if t >= o["flat_deg"]]
    inner = [e for e in edges if e["a"] in group and e["b"] in group]
    types = sorted(e["type"] for e in inner)
    area = len(np.unique(np.floor(XY / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
    LOG.append(f"[volume_part] {pid}: group {list(group)}, tilts {tilts}, sloped {len(sloped)}/{len(group)}, "
               f"inner edge types {types} (ridge x{types.count('ridge')}, hip x{types.count('hip')}, "
               f"valley x{types.count('valley')}, step x{types.count('step')}), area_m2={area:.2f} vs min_part_m2={o['min_part_m2']}")
    LOG.append(f"[volume_part] {pid}: decision -> kit={part['kit']!r} why={part['fit'].get('needs_review', '')!r} "
               f"params={json.dumps({k: (round(float(v), 3) if isinstance(v, (int, float, np.floating)) else v) for k, v in part['params'].items()})}")
    return part


def install():
    planes_o3d._assign_nearest = w_assign
    planes_o3d._refit_assigned = w_refit
    planes_o3d.detect = w_detect
    sc.roof_planes = w_roof_planes
    sc.drop_under = w_drop_under
    sc.absorb_on_larger = w_absorb
    sc.merge_coplanar = w_merge
    sc.edge_type = w_edge_type
    sc.ridge_ok = w_ridge_ok
    sc.volume_part = w_volume_part


def uninstall():
    planes_o3d._assign_nearest = orig_assign
    planes_o3d._refit_assigned = orig_refit
    planes_o3d.detect = orig_detect
    sc.roof_planes = orig_roof_planes
    sc.drop_under = orig_drop_under
    sc.absorb_on_larger = orig_absorb
    sc.merge_coplanar = orig_merge
    sc.edge_type = orig_edge_type
    sc.ridge_ok = orig_ridge_ok
    sc.volume_part = orig_volume_part


# ---------------------------------------------------------------- cases (exact clouds of the failing asserts)
def case_chimney():
    s = 0
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(9000 + s))
    h = T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(9100 + s))
    return T.scene(h, chim, rng=T._rng(9200 + s))


def case_small_patches():
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(83))
    return T.scene(T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(84)), chim, rng=T._rng(85))


def case_noise_outshot010():
    vols = T._fixture_clouds()[3][1](np.random.default_rng(1000 + 10 * 3 + 4))
    return T.scene(*vols, rng=np.random.default_rng(2000 + 10 * 3 + 4), sigma=0.10)


def case_shapes_outshot_s2():
    vols = T._kit_fixtures()[3][1](T._rng(2000 + 100 * 3 + 2))
    return T.scene(*vols, rng=T._rng(3000 + 100 * 3 + 10 * 2 + 1), sigma=0.07)


CASES = {
    "chimney": (case_chimney, "test_known_bad_chimney_is_not_a_part seed 0"),
    "small_patches": (case_small_patches, "test_small_patches_are_not_parts"),
    "noise_outshot010": (case_noise_outshot010, "test_noise_sweep outshot sigma 0.10"),
    "shapes_outshot_s2": (case_shapes_outshot_s2, "test_shapes_on_five_seeds outshot seed 2 sigma 0.07"),
}


def main(name):
    make, label = CASES[name]
    P = make()
    o = dict(sc.DEFAULTS)
    LOG.clear()
    ST.clear()
    install()
    try:
        card = sc.build_card(P, "b01", o)
    finally:
        uninstall()
    txt = [f"== case {name}: {label}",
           f"cloud: {len(P)} points; ground_z={card['ground_z']}; roof points={card['points']['roof']}",
           ""]
    txt += LOG
    txt += ["",
            f"final card: kits={T.kits(card)}",
            f"needs_review={json.dumps(card['needs_review'])}",
            f"minor_patches={json.dumps(card.get('minor_patches'))}",
            f"graph planes={json.dumps(card['graph']['planes'])}",
            f"graph edges={json.dumps(card['graph']['edges'])}",
            f"parts={json.dumps(card['parts'], default=str)}",
            f"fit={json.dumps(card.get('fit'))}"]
    out = "\n".join(txt)
    (HERE / f"case_{name}.txt").write_text(out + "\n", encoding="utf-8")
    (HERE / f"case_{name}.json").write_text(json.dumps(card, indent=1, default=str), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))