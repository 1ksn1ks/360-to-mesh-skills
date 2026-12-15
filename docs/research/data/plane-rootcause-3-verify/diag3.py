"""Diagnostic for docs/research/plane-detection-rootcause-3.md section 6 (P1-P3). Writes nothing in the repo."""
import math
import sys
from pathlib import Path

import numpy as np

REPO, PATCH = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402

O = dict(sc.DEFAULTS)
CELL = O["cell"]
SIGMAS = (0.02, 0.05, 0.07, 0.10, 0.15)
NS = dict(po.__dict__)
exec(compile(PATCH.read_text(encoding="utf-8"), str(PATCH), "exec"), NS)   # P3 reads its normals; po is unchanged
SOUTH_N = np.array([0.0, -math.sin(math.radians(40)), math.cos(math.radians(40))])
LEAN_N = np.array([0.0, -math.sin(math.radians(15)), math.cos(math.radians(15))])


def planes_of(P):
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, O)
    raw = sc.roof_planes(R, O)
    unsettled = bool(getattr(raw, "labels_unsettled", False))
    return R, sc.merge_coplanar(R, raw, O), unsettled


def boundaries(R, planes):
    lab, lo = sc.label_grid(R, planes, CELL)
    pairs = {}
    for di, dj in ((1, 0), (0, 1)):
        a = lab[: lab.shape[0] - di, : lab.shape[1] - dj]
        b = lab[di:, dj:]
        m = (a >= 0) & (b >= 0) & (a != b)
        for i, j in zip(*np.nonzero(m)):
            k = tuple(sorted((int(a[i, j]), int(b[i, j]))))
            pairs.setdefault(k, []).append((np.array([i + lo[0], j + lo[1]]) + 0.5 + 0.5 * np.array([di, dj])) * CELL)
    return {k: np.array(v) for k, v in pairs.items() if len(v) >= 2}


def group_areas(R, planes, edges):
    lab, _lo = sc.label_grid(R, planes, CELL)
    out = []
    for g in sc.components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in g])
        touched = len(np.unique(np.floor(R[idx, :2] / CELL).astype(np.int64), axis=0)) * CELL ** 2
        won = int(np.isin(lab, list(g)).sum()) * CELL ** 2
        out.append((list(g), round(touched, 2), round(won, 2)))
    return out


def chimney_report(tag, P):
    R, planes, unsettled = planes_of(P)
    edges = sc.roof_graph(R, planes, O)
    print(f"{tag}: planes {len(planes)}, edges {[e['type'] for e in edges]}, labels unsettled {unsettled}")
    for k, (n, _d, idx, band) in enumerate(planes):
        Q = R[idx]
        t = sc.tilt_deg(n)
        line = f"  plane {k}: points {len(idx)}, tilt {t:.1f}, band {band:.3f}"
        if t < O["flat_deg"]:
            box = (Q[:, 0] > 0.75) & (Q[:, 0] < 2.45) & (Q[:, 1] > 0.75) & (Q[:, 1] < 2.45)
            far = Q[~box]
            line += f", in lid box {int(box.sum())}, outside {len(far)}"
            if len(far):
                line += (f", outside median |y| {np.median(np.abs(far[:, 1])):.3f}"
                         f", x span {far[:, 0].min():.2f}..{far[:, 0].max():.2f}")
        print(line)
    for g, touched, won in group_areas(R, planes, edges):
        print(f"  group {g}: touched-cell area {touched} m2, won-cell area {won} m2 (min_part_m2 {O['min_part_m2']})")
    c = sc.build_card(P, "b01", O)
    print(f"  card kits {T.kits(c)}, minor {c['minor_patches']}")


def outshot_report(tag, P):
    R, planes, unsettled = planes_of(P)
    edges = sc.roof_graph(R, planes, O)
    bnd = boundaries(R, planes)
    c = sc.build_card(P, "b01", O)
    faces = []
    for k, (n, _d, idx, _band) in enumerate(planes):
        Q = R[idx]
        if 30.0 < sc.tilt_deg(n) < 50.0 and float(Q[:, 1].mean()) < 0.0:
            low = Q[Q[:, 1] < -3.5]
            s = f"south face {k}: points {len(Q)}, below y -3.5: {len(low)}"
            if len(low):
                s += f" (median y {np.median(low[:, 1]):.2f})"
            s += f", smaller extent {po._smaller_extent(Q, n):.2f}"
            faces.append(s)
    valleys = []
    for e in edges:
        if e["type"] == "valley":
            xy = bnd.get((min(e["a"], e["b"]), max(e["a"], e["b"])))
            valleys.append(None if xy is None else round(float(np.median(xy[:, 1])), 2))
    raw_yaw = None
    for e in c["graph"]["edges"]:
        if e["type"] == "ridge":
            line = np.cross(planes[e["a"]][0], planes[e["b"]][0])
            raw_yaw = round(math.degrees(math.atan2(line[1], line[0])) % 180.0, 4)
            break
    gp = next((p["params"] for p in c["parts"] if p["kit"] == "building.gable"), {})
    print(f"{tag}: kits {T.kits(c)}; {'; '.join(faces) or 'no south face'}; valley sample median y {valleys}; "
          f"gable width {gp.get('width')} cy {gp.get('cy')} yaw {gp.get('yaw_deg')} raw ridge yaw {raw_yaw}; "
          f"labels unsettled {unsettled}")


def normal_report(tag, P):
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, O)
    M = NS["_m1_normals"](po.require_open3d(), R, np.array([0.0, 0.0, 1.0]))
    lean = (np.abs(R[:, 0]) < 4.0) & (R[:, 1] < -3.7) & (R[:, 1] > -6.2)
    face = (np.abs(R[:, 0]) < 4.8) & (R[:, 1] < -0.6) & (R[:, 1] > -3.2)

    def ang(m, n):
        return np.degrees(np.arccos(np.clip(np.abs(m @ n), 0.0, 1.0)))
    a_face = ang(M[face], SOUTH_N)
    a_lean = ang(M[lean], LEAN_N)
    near_face = ang(M[lean], SOUTH_N) <= 15.0
    print(f"{tag}: south face median angle {np.median(a_face):.1f} deg (p95 {np.percentile(a_face, 95):.1f}); "
          f"lean-to median {np.median(a_lean):.1f} (p95 {np.percentile(a_lean, 95):.1f}); "
          f"lean-to points within 15 deg of the face normal {near_face.mean():.1%} of {int(lean.sum())}")


print("== P1 chimney: B8 seeds 0-4 and the small-patch fixture, sigma 0.02")
for s in range(5):
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(9000 + s))
    h = T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(9100 + s))
    chimney_report(f"B8 seed {s}", T.scene(h, chim, rng=T._rng(9200 + s)))
chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(83))
chimney_report("small patch", T.scene(T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(84)), chim, rng=T._rng(85)))

name, make = T._kit_fixtures()[3][:2]
assert name == "outshot", name
print("== P2 outshot: G2 seeds 0-4")
for s in range(5):
    for k, sigma in enumerate((0.02, 0.07)):
        P = T.scene(*make(T._rng(2300 + s)), rng=T._rng(3300 + 10 * s + k), sigma=sigma)
        outshot_report(f"G2 seed {s} sigma {sigma}", P)
fname, fmake = T._fixture_clouds()[3][:2]
assert fname == "outshot", fname
print("== P2 outshot: the noise-sweep clouds")
for j, sigma in enumerate(SIGMAS):
    P = T.scene(*fmake(np.random.default_rng(1030 + j)), rng=np.random.default_rng(2030 + j), sigma=sigma)
    outshot_report(f"noise sweep sigma {sigma}", P)
print("== P2 outshot: the 20-seed sweep clouds")
for si, sigma in enumerate(SIGMAS):
    for s in range(20):
        P = T.scene(*make(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s), sigma=sigma)
        outshot_report(f"sweep seed {s} sigma {sigma}", P)
print("== P3 normals on the outshot sweep clouds, seeds 0-4")
for si, sigma in enumerate(SIGMAS):
    for s in range(5):
        P = T.scene(*make(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s), sigma=sigma)
        normal_report(f"sigma {sigma} seed {s}", P)
