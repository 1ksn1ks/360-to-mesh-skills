#!/usr/bin/env python3
"""Spec 014: the watertight builder (research note section 16.4).

    python tests/test_udecomp_build.py          # needs numpy, scipy and manifold3d (Apache-2.0)

Known-good: G1 box; B8 gate array of 14 with bars 5-7 missing; G8 tower + N = 8 helm + dormers with the helm
1.5 sigma_bar above the tower (the weld closes it); G8 from its raw cloud through pipeline.run; G10 open half-dome
wrapped as one closed genus-0 shell; N-gon corners where the card puts them; a subtract join; sweep and loft;
OBJ / GLB / PLY read back watertight at 5e5 m coordinates.
Known-bad: the helm 10 sigma_bar above the tower is reported as not welded and is not moved; broken cards
(invalid, unknown family, no model, NaN, mesh part without points, cutter in a union, degenerate part) are
refused with BuildError. Every solid is checked by meshio.mesh_report, never by manifold3d's own status.
Research note: docs/research/universal-decomposition.md
"""
import math
import tempfile
from pathlib import Path

import numpy as np

from udecomp_testlib import check, run
from udecomp import build as B, card as CD, cases, meshio, pipeline, synth as S
from udecomp.models import Array, Extrusion, Loft, Mesh, Prism, Revolve, Sweep

SB = 0.01


def card_of(parts, joins=None, order=None, sigma_bar=SB):
    return CD.make_card(parts, sigma_bar, joins=joins, order=order)


def g1_card():
    return card_of([("p0", Prism([0, 0, 1.25], [4, 3, 2.5], S.rot_z(math.radians(17))), None)])


def g8_parts(helm_gap=0.0, shift=(0.0, 0.0, 0.0)):
    """The G8 generator's true solids: 5 x 5 x 12 m tower, N = 8 helm (theta0 22.5 deg, R 3.65 -> 0.05 m over
    6 m), four 1.6 m gabled dormers on the helm."""
    s = np.asarray(shift, float)
    tower = Prism(s + [0, 0, 6], [5, 5, 12], np.eye(3))
    helm = Revolve(s + [0, 0, 12 + helm_gap], [0, 0, 1], [0, 6], [3.65, 0.05], N=8, theta0=math.radians(22.5))
    frame0 = np.array([[0, 1.0, 0], [0, 0, 1.0], [1.0, 0, 0]]).T
    dormer = [(-0.5, 0.0), (0.5, 0.0), (0.5, 0.6), (0.0, 1.0), (-0.5, 0.6)]
    parts = [("tower", tower, None), ("helm", helm, None)]
    for d in range(4):
        R = S.rot_z(d * math.pi / 2)
        Fm = R @ frame0
        parts.append((f"dormer{d}", Extrusion(s + R @ np.array([2.2, 0, 12.6]), Fm[:, 2], Fm[:, 0], 1.6, "polygon",
                                              dormer), None))
    return parts


def g8_card(helm_gap=0.0, shift=(0.0, 0.0, 0.0), colours=False):
    parts = g8_parts(helm_gap, shift)
    joins = [CD.make_join("tower", "helm", SB)] + [CD.make_join("helm", f"dormer{d}", SB) for d in range(4)]
    crd = card_of(parts, joins=joins, order=[p[0] for p in parts])
    if colours:
        rgb = {"tower": [0.82, 0.78, 0.70], "helm": [0.18, 0.32, 0.22]}
        for e in crd["parts"]:
            e["material"] = {"base_color_srgb": rgb.get(e["id"], [0.55, 0.30, 0.25]), "roughness": 0.6,
                             "metallic": 0.2 if e["id"] == "helm" else 0.0, "colour_source": "test value",
                             "pbr_source": "test value"}
    return crd


GATE_X = 0.12 * np.arange(14)


def gate_card(missing=(5, 6, 7)):
    left, right = GATE_X[0] - 0.26, GATE_X[-1] + 0.26
    post_l = Prism([left, 0, 1.0], [0.4, 0.4, 2.0], np.eye(3))
    post_r = Prism([right, 0, 1.0], [0.4, 0.4, 2.0], np.eye(3))
    rail = Prism([0.5 * (left + right), 0, 1.97], [right - left - 0.4, 0.06, 0.06], np.eye(3))
    bar = Extrusion([0, 0, 0], [0, 0, 1], [1, 0, 0], 1.94, "circle", 0.012)
    present = np.ones(14, bool)
    present[list(missing)] = False
    bars = Array(bar, 14, generator=[0.12, 0, 0], present=present)
    parts = [("post_l", post_l, None), ("post_r", post_r, None), ("bars", bars, None), ("rail", rail, None)]
    joins = [CD.make_join("post_l", "rail", SB), CD.make_join("post_r", "rail", SB), CD.make_join("bars", "rail", SB)]
    return card_of(parts, joins=joins, order=["post_l", "post_r", "bars", "rail"])


def g10_card():
    """G10 as a card: one `mesh` part (the octree proxy prices it) whose points the builder wraps."""
    c = cases.make("G10")
    P = c["points"][c["labels"] >= 0]
    proxy = Mesh.proxy(P, SB, 0.02)
    return card_of([("dome", proxy, None)]), {"dome": P}, c


def solid_ok(s, tag):
    r = s["report"]
    check(r["ok"] and r["boundary_edges"] == 0 and r["nonmanifold_edges"] == 0 and all(v > 0 for v in r["volumes"]),
          f"{tag}: not watertight / outward: {r}")
    again = meshio.mesh_report(s["V"], s["F"])           # independent recount on the returned arrays
    check(again["ok"], f"{tag}: recount failed {again}")


def test_g1_box():
    res = B.build_card(g1_card())
    check(len(res["solids"]) == 1, f"G1: {len(res['solids'])} solids")
    s = res["solids"][0]
    solid_ok(s, "G1")
    r = s["report"]
    check(r["components"] == 1 and r["genus"] == [0.0], f"G1: components {r['components']} genus {r['genus']}")
    check(abs(r["volume"] - 30.0) <= 30.0 * 1e-6, f"G1: volume {r['volume']}")
    check(len(s["F"]) == 12, f"G1: {len(s['F'])} triangles")


def test_b8_array_missing_bars():
    res = B.build_card(gate_card())
    for s in res["solids"]:
        solid_ok(s, "B8")
    check(res["joins_ok"], f"B8 joins: {res['joins']}")
    check(len(res["solids"]) == 1, f"B8: {len(res['solids'])} solids (posts, bars and rail must be one)")
    import manifold3d
    s = res["solids"][0]
    sol = manifold3d.Manifold(manifold3d.Mesh64(vert_properties=np.ascontiguousarray(s["V"]),
                                                tri_verts=np.ascontiguousarray(s["F"], np.uint64)))
    mid = np.column_stack([GATE_X, np.zeros(14), np.full(14, 0.97)])
    inside = np.asarray(sol.winding_number(mid)) != 0
    want = np.ones(14, bool)
    want[[5, 6, 7]] = False
    check(np.array_equal(inside, want), f"B8: bars built at {np.flatnonzero(inside).tolist()}")


def test_g8_weld_closes_gap():
    ref = B.build_card(g8_card(0.0))
    res = B.build_card(g8_card(1.5 * SB))
    check(len(res["solids"]) == 1, f"G8 weld: {len(res['solids'])} solids")
    s = res["solids"][0]
    solid_ok(s, "G8 weld")
    check(s["report"]["components"] == 1, f"G8 weld: {s['report']['components']} shells")
    j = [x for x in res["joins"] if x["b"] == "helm"][0]
    check(j["result"] == "welded" and abs(j["gap_m"] - 1.5 * SB) < 1e-6, f"G8 weld join {j}")
    check(all("moved_m" not in i for i in res["parts"].values()), "G8 weld: a part was moved")
    v0 = sum(x["report"]["volume"] for x in ref["solids"])
    check(abs(s["report"]["volume"] - v0) <= 0.005 * v0, f"G8 weld volume {s['report']['volume']:.3f} vs {v0:.3f}")


def test_g8_gap_too_large_not_welded():
    res = B.build_card(g8_card(10 * SB))
    j = [x for x in res["joins"] if x["b"] == "helm"][0]
    check(j["result"] == "not welded" and not j["joined"] and abs(j["gap_m"] - 10 * SB) < 1e-6, f"G8 10 sigma {j}")
    check("moved_m" not in res["parts"]["helm"], "G8 10 sigma: the helm was moved")
    check(not res["joins_ok"] and len(res["solids"]) == 2, f"G8 10 sigma: {len(res['solids'])} solids")
    for s in res["solids"]:
        solid_ok(s, "G8 10 sigma")


def test_g8_from_raw_cloud():
    c = cases.make("G8")
    out = pipeline.run(c)
    check(not out["errors"], f"G8 card errors {out['errors']}")
    res = B.build_card(out["card"])
    for s in res["solids"]:
        solid_ok(s, "G8 pipeline")
    bad = [j for j in res["joins"] if j["op"] == "union" and not j["joined"]]
    check(not bad, f"G8 pipeline: joins not closed {bad}")
    big = max(res["solids"], key=lambda s: s["report"]["volume"])
    check(big["report"]["components"] == 1, f"G8 pipeline: compound has {big['report']['components']} shells")
    print(f"   G8 pipeline: {len(out['card']['parts'])} parts, {len(res['solids'])} solid(s), joins "
          + ", ".join(f"{j['a']}-{j['b']} {j['result']}" for j in res["joins"]))


def test_g10_wrap_closed_shell():
    crd, pts, c = g10_card()
    res = B.build_card(crd, points=pts)
    s = res["solids"][0]
    solid_ok(s, "G10")
    r = s["report"]
    check(r["components"] == 1 and r["genus"] == [0.0], f"G10: components {r['components']} genus {r['genus']}")
    info = res["parts"]["dome"]["wrap"]
    P = pts["dome"]
    _, d, _, _ = B._vertex_to_mesh(P[::7], s["V"], s["F"], np.random.default_rng(0))
    near = float(np.mean(d <= info["offset_m"] + 3 * 0.01))
    check(near >= 0.95, f"G10: {near:.3f} of the points within offset + 3 sigma of the wrap")
    import manifold3d
    sol = manifold3d.Manifold(manifold3d.Mesh64(vert_properties=np.ascontiguousarray(s["V"]),
                                                tri_verts=np.ascontiguousarray(s["F"], np.uint64)))
    wn = np.asarray(sol.winding_number([[0, 0, 0.0], [0, 0, 0.75], [0.3, 0.2, 0.4]]))
    check(np.all(wn == 0), f"G10: the open base or the inside was closed (winding {wn.tolist()})")
    print(f"   G10: offset {info['offset_m']:.4f} m, grid {info['grid_e']:.4f} m, {r['n_faces']} faces, "
          f"{near:.3f} within offset + 3 sigma, {info['seconds']} s")


def test_ngon_corners_and_tolerance():
    th = math.radians(10.0)
    crd = card_of([("r", Revolve([1, 2, 0], [0, 0, 1], [0, 2], [1.5, 1.5], N=8, theta0=th), None),
                   ("c", Revolve([9, 2, 0], [0, 0, 1], [0, 2], [1.5, 1.5], N=0), None)], joins=[])
    res = B.build_card(crd)
    for s in res["solids"]:
        solid_ok(s, "revolve")
    s8 = [s for s in res["solids"] if s["parts"] == ["r"]][0]
    q = s8["V"] - [1, 2, 0]
    rad = np.hypot(q[:, 0], q[:, 1])
    corners = np.degrees(np.arctan2(q[rad > 1.0, 1], q[rad > 1.0, 0]))
    want = (10.0 + 45.0 * np.arange(8) + 180) % 360 - 180
    got = np.unique(np.round(corners, 6))
    check(len(got) == 8 and np.allclose(np.sort(got), np.sort(want), atol=1e-6), f"N = 8 corners at {got}")
    check(np.allclose(rad[rad > 1.0], 1.5, atol=1e-9), "N-gon circumradius is not R")
    sc = [s for s in res["solids"] if s["parts"] == ["c"]][0]
    q = sc["V"] - [9, 2, 0]
    rr = np.hypot(q[:, 0], q[:, 1])
    n = int(np.sum((rr > 1.0) & (np.abs(q[:, 2]) < 1e-9)))
    check(1.5 * (1 - math.cos(math.pi / n)) <= SB, f"smooth revolve: {n} segments leave a chord error above sigma_bar")


def test_subtract_sweep_loft():
    wall = Prism([0, 0, 1.5], [4, 0.4, 3], np.eye(3))
    hole = Prism([0, 0, 1.2], [1.0, 1.0, 1.4], np.eye(3))
    crd = card_of([("wall", wall, None), ("hole", hole, None)], joins=[CD.make_join("wall", "hole", SB, op="subtract")],
                  order=["wall", "hole"])
    res = B.build_card(crd)
    check(res["cutters"] == ["hole"] and len(res["solids"]) == 1, f"subtract: {res['cutters']}")
    s = res["solids"][0]
    solid_ok(s, "subtract")
    check(abs(s["report"]["volume"] - (4 * 0.4 * 3 - 1.0 * 0.4 * 1.4)) < 1e-6, f"subtract volume {s['report']['volume']}")
    check(s["report"]["genus"] == [1.0], f"wall with an opening must have genus 1, got {s['report']['genus']}")
    helix = Sweep([0, 0, 0], [0, 0, 1], 1.2, 3.0, 0.0, 0.0, 6.0, 0.025)
    r = np.array([[0.5] * 8, [0.8, 0.7] * 4, [0.0] * 8])
    loft = Loft([5, 0, 0], [0, 0, 1], [0, 1, 2], r)
    res = B.build_card(card_of([("helix", helix, None), ("loft", loft, None)], joins=[]))
    for s in res["solids"]:
        solid_ok(s, "sweep/loft")
        check(res["parts"][s["parts"][0]]["fallback"] is None, f"{s['parts']}: fell back to the wrap")
    sh = [s for s in res["solids"] if s["parts"] == ["helix"]][0]
    L = helix._curve(0.001)[2]                        # meshed at the sigma_bar tolerance: within sigma_bar inside
    lo, hi = math.pi * (0.025 - SB) ** 2 * L, math.pi * 0.025 ** 2 * L
    check(lo <= sh["report"]["volume"] <= hi, f"helix volume {sh['report']['volume']:.5f} not in [{lo:.5f}, {hi:.5f}]")
    ends = np.array([[1.2, 0, 0], [1.2, 0, 6.0]])
    Vh, Fh = sh["V"], sh["F"]
    cent = Vh[Fh].mean(1)
    side = np.linalg.norm(cent[:, None, :] - ends[None], axis=2).min(1) > 0.03       # not the end caps
    dev = helix.residual(cent[side])
    check(np.max(dev) <= SB, f"helix faces leave the tube by {np.max(dev):.4f} m > sigma_bar")


def _dome_on_tower(rng):
    """A 2 x 2 x 2 m tower (analytic, locked) with a fallback dome of radius 1 m on its top: dome points with
    sigma noise, plus 400 tower-top points the segmenter gave to the dome (0.2 m deep inside the tower)."""
    tower = Prism([0, 0, 1.0], [2, 2, 2], np.eye(3))
    n = 8000
    k = np.arange(n) + 0.5
    z = k / n                                             # upper hemisphere, even area
    phi = math.pi * (1 + 5 ** 0.5) * k
    r = np.sqrt(1 - z * z)
    P = np.column_stack([r * np.cos(phi), r * np.sin(phi), 2.0 + z])
    P += rng.normal(scale=SB, size=P.shape)
    deep = np.column_stack([rng.uniform(-0.6, 0.6, 400), rng.uniform(-0.6, 0.6, 400), np.full(400, 1.8)])
    return tower, np.concatenate([P, deep])


def test_wrap_closed_against_locked_tower():
    import manifold3d
    tower, P = _dome_on_tower(np.random.default_rng(5))
    tsol = B.analytic_solid(manifold3d, tower, SB)
    sol, info = B.wrap_part(P, SB, [tsol], [tower])
    V, F, _ = B._mesh(sol)
    rep = meshio.mesh_report(V, F)
    check(rep["ok"], f"cropped wrap must stay closed: {rep}")
    check(info["cropped_points"] >= 400, f"the 400 points inside the tower are cropped, got {info['cropped_points']}")
    overlap = (sol ^ tsol).volume()
    check(overlap <= 1e-9, f"the wrap must not overlap its locked neighbour: {overlap:.3g} m^3")
    # in a card: union join with the tower, one closed shell
    crd = card_of([("tower", tower, None), ("dome", Mesh.proxy(P, SB, 0.02), None)],
                  joins=[CD.make_join("tower", "dome", SB, locked=True)], order=["tower", "dome"])
    res = B.build_card(crd, points={"dome": P})
    s = res["solids"]
    check(len(s) == 1, f"one solid, got {len(s)}")
    solid_ok(s[0], "dome on tower")
    check(s[0]["report"]["components"] == 1 and s[0]["report"]["genus"] == [0.0],
          f"one shell of genus 0: {s[0]['report']['components']} / {s[0]['report']['genus']}")
    w = res["parts"]["dome"]["wrap"]
    print(f"   dome on tower: {w['cropped_points']} points cropped, {w['removed_m3']:.4f} m^3 of wrap inside the "
          f"tower removed, union {s[0]['report']['n_faces']} faces")


def test_remesher_kept_only_if_closed_and_close():
    tower, P = _dome_on_tower(np.random.default_rng(6))
    P = P[P[:, 2] > 2.0][::4]                             # a coarser wrap keeps the deviation check quick

    def identity(V, F, sb):
        return V, F

    def open_mesh(V, F, sb):
        return V, F[:-3]                                  # three triangles missing: not closed

    def shrunk(V, F, sb):
        c = V.mean(0)
        return c + 0.97 * (V - c), F                      # closed, but 3 cm inside: farther than sigma_bar

    _, a = B.wrap_part(P, SB, remesher=identity)
    _, b = B.wrap_part(P, SB, remesher=open_mesh)
    _, c = B.wrap_part(P, SB, remesher=shrunk)
    print(f"   remesh gate: identity {a['remesh']}, open {b['remesh']}, shrunk {c['remesh']}")
    check(a["remesh"]["kept"], "an identical remesh is kept")
    check(not b["remesh"]["kept"] and "closed" in b["remesh"]["reason"], "an open remesh is refused")
    check(not c["remesh"]["kept"] and "deviation" in c["remesh"]["reason"], "a remesh beyond sigma_bar is refused")


def test_w2_recess_and_opening_build():
    c = cases.make("W2", variant="recess")
    out = pipeline.run(c)
    res = B.build_card(out["card"])
    check(len(res["solids"]) == 1 and res["cutters"], f"recess: one solid with a cutter, got {res['cutters']}")
    s = res["solids"][0]
    solid_ok(s, "W2 recess")
    sx, sy, sz = c["gt"]["size"]
    full = sx * sy * sz
    check(s["report"]["genus"] == [0.0], f"a recess keeps genus 0, got {s['report']['genus']}")
    check(s["report"]["volume"] < full, "the niche is removed")
    v_recess = s["report"]["volume"]
    from test_udecomp_recess import _photographs
    o = cases.make("W2", variant="opening")
    out = pipeline.run(o, evidence=_photographs(o))
    res = B.build_card(out["card"])
    s = res["solids"][0]
    solid_ok(s, "W2 opening")
    check(len(res["solids"]) == 1 and s["report"]["genus"] == [1.0],
          f"an opening through the wall gives genus 1, got {s['report']['genus']}")
    print(f"   W2: recess volume {v_recess:.3f} of {full:.3f} m^3 (genus 0), opening genus {s['report']['genus']}")


def test_exports_round_trip_far_from_origin():
    shift = (512345.0, 5123456.0, 120.0)
    res = B.build_card(g8_card(1.5 * SB, shift=shift, colours=True))
    with tempfile.TemporaryDirectory() as td:
        files = B.export(res, td)
        for fmt in ("obj", "glb", "ply", "mtl", "build"):
            check(Path(files[fmt]).is_file(), f"export: {fmt} missing")
        ref = res["solids"][0]
        so, names = meshio.read_obj(files["obj"])
        sg, gnames, doc = meshio.read_glb(files["glb"])
        ply = meshio.read_ply(files["ply"])
        for tag, sols, nm in (("obj", so, names), ("glb", sg, gnames)):
            check(len(sols) == 1, f"{tag}: {len(sols)} solids")
            rep = meshio.mesh_report(sols[0]["V"], sols[0]["F"])
            check(rep["ok"] and rep["components"] == 1, f"{tag}: not watertight after reading back {rep}")
            check(set(nm[k] for k in np.unique(sols[0]["face_part"])) == set(ref["parts"]), f"{tag}: part groups")
            check(abs(rep["volume"] - ref["report"]["volume"]) <= 1e-3 * ref["report"]["volume"], f"{tag}: volume")
            lo = np.asarray(shift) - 10
            check(np.all(sols[0]["V"].min(0) > lo), f"{tag}: coordinates lost their offset")
        drift = np.abs(np.sort(sg[0]["V"], axis=0) - np.sort(ref["V"], axis=0)).max()
        check(drift <= SB / 10, f"glb: float32 drift {drift:.2e} m")
        mats = {m["name"]: m for m in doc["materials"]}
        lin = meshio.srgb_to_linear([0.18, 0.32, 0.22])
        check(np.allclose(mats["helm"]["pbrMetallicRoughness"]["baseColorFactor"][:3], lin, atol=1e-5)
              and mats["helm"]["pbrMetallicRoughness"]["metallicFactor"] == 0.2, "glb: helm material")
        f = ply["elements"]["face"]
        v = ply["elements"]["vertex"]
        Vp = np.column_stack([v["x"], v["y"], v["z"]])
        Fp = np.asarray(f["vertex_indices"], np.int64)
        check(meshio.mesh_report(Vp, Fp)["ok"], "ply: not watertight after reading back")
        helm_k = res["part_names"].index("helm")
        sel = np.asarray(f["part"]) == helm_k
        rgb = np.column_stack([np.asarray(f[k])[sel] for k in ("red", "green", "blue")])
        check(np.all(rgb == [46, 82, 56]), f"ply: helm colour {np.unique(rgb, axis=0)}")


def test_broken_cards_refused():
    good = g1_card()

    def refused(crd, tag, points=None, want=None):
        try:
            B.build_card(crd, points=points)
        except B.BuildError as e:
            check(want is None or want in str(e), f"{tag}: wrong reason: {e}")
            return
        raise AssertionError(f"{tag}: built")

    bad = CD.loads(CD.dumps(good))
    bad["schema"] = "other/1"
    refused(bad, "schema", want="invalid card")
    bad = CD.loads(CD.dumps(good))
    bad["parts"][0]["family"] = "blob"
    refused(bad, "unknown family", want="unknown family")
    bad = CD.loads(CD.dumps(good))
    bad["parts"][0]["family"] = "superquadric"
    refused(bad, "no model", want="cannot be built")
    bad = CD.loads(CD.dumps(good))
    bad["parts"][0]["params"]["size"] = [4.0, float("nan"), 2.5]
    refused(bad, "NaN", want="invalid card")
    bad = CD.loads(CD.dumps(good))
    bad["parts"][0]["params"]["center"] = [0.0, 1.0]
    refused(bad, "short vector", want="p0")
    crd, _, _ = g10_card()
    refused(crd, "mesh without points", want="no points")
    wall = Prism([0, 0, 1.5], [4, 0.4, 3], np.eye(3))
    hole = Prism([0, 0, 1.2], [1.0, 1.0, 1.4], np.eye(3))
    roof = Prism([0, 0, 3.1], [4, 1, 0.2], np.eye(3))
    crd = card_of([("wall", wall, None), ("hole", hole, None), ("roof", roof, None)],
                  joins=[CD.make_join("wall", "hole", SB, op="subtract"), CD.make_join("hole", "roof", SB)],
                  order=["wall", "hole", "roof"])
    refused(crd, "cutter in a union", want="cutter")
    flat = card_of([("p0", Prism([0, 0, 0], [0.0, 0.0, 0.0], np.eye(3)), None)])
    refused(flat, "degenerate", want="degenerate")


if __name__ == "__main__":
    run(dict(globals()), "udecomp builder (Spec 014)")
