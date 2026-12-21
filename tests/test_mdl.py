#!/usr/bin/env python3
"""Spec 012 step 4: MDL family selector with the free-space backstop (research note sections 6 and 14).

    python tests/test_mdl.py

Every family (prism, extrusion, sweep, ngon_revolve, loft, array, mesh fallback at lambda V 17 bits) is priced on
the same thinned points (h >= 2 sigma_xy), quantised at sigma_bar, with the silhouette, free-space and crease
terms inside the description length. Checks: G3 tie rule (fewer parameters within 30 bits), G9 organic -> mesh,
B1 noise -> no primitive, B2 unseen face -> prism with the face flagged, B9 oversized proposal -> hard reject,
B13 prism beats a mesh of the same box and the lambda crossover, creases charged where the photos show no edge,
lambda calibration over 0.25 ... 4. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np

from udecomp_testlib import check, run
from udecomp import cases, fit, mdl, models as M, synth as S, views as VW

SB = 0.01
CACHE = {}


def table(scores, k=6):
    for s in sorted(scores, key=lambda s: s["total"])[:k]:
        print(f"      {s['family']:12s} params {s['n_params']:5d}  DL {s['total']:10.0f}  3D {s['L_3D']:9.0f}  "
              f"sil {s['L_sil']:7.0f}  free {s['L_free']:9.0f}  crease {s['L_crease']:8.0f}  reject {s['reject']}")


def scored(cid, evidence=None):
    """Candidates of one case scored with all terms; cached for the lambda calibration."""
    key = (cid, evidence is not None)
    if key not in CACHE:
        c = cases.make(cid)
        data = mdl.prepare(c["points"], c["sigma"])
        cand = fit.candidates(c["points"], c["normals"], c["sigma"], c["sigma_n"], data["sigma_bar"])
        ev = evidence(c, data) if evidence else None
        CACHE[key] = (c, data, mdl.candidate_scores(cand["models"], data, ev), ev)
    return CACHE[key]


def ev_model(gt_model):
    def make(c, data):
        cams = VW.ring_cameras(*VW.scene_sphere(c["points"]), n=12)
        return VW.observe_model(gt_model, cams, data["sigma_bar"])
    return make


def blob_truth():
    """Dense samples of the G9 surface (the same bumps: sample_blob draws them first from the case seed)."""
    def sample(h, rng):
        p = S.Parts()
        S.sample_blob(p, h, np.random.default_rng(109))
        P, N, _, _ = p.arrays()
        return P, N
    return M.Mesh(0, None, sample, 0.0)


ONION_Z = np.linspace(*S.ONION_Z, 241)
ONION = M.Revolve([0, 0, 0], [0, 0, 1.0], ONION_Z, S.onion_profile(ONION_Z), frame=([1.0, 0, 0], None))
CYLINDER = M.Extrusion([0, 0, 0], [0, 0, 1.0], [1.0, 0, 0], 3.0, "circle", 1.0)


# ----------------------------------------------------------------------------- tests

def test_thinning_and_terms():
    c = cases.make("G1")
    data = mdl.prepare(c["points"], c["sigma"])
    check(data["h"] >= 2 * data["sigma_bar"] - 1e-12, f"thinning spacing {data['h']} < 2 sigma")
    d, _ = data["tree"].query(data["points"], k=2)
    check(d[:, 1].min() >= data["h"] - 1e-9, "thinned points closer than h")
    m = fit.fit_prism(c["points"], c["normals"], SB)
    s1 = mdl.score(m, data)
    data2 = dict(data, sigma=data["sigma"] * 2)
    s2 = mdl.score(m, data2)
    check(s2["L_3D"] != s1["L_3D"], "per-point sigma_i must enter L_3D")
    lr = math.log2(data["R"] / SB)
    la = math.log2(2 * math.pi * data["R"] / SB)
    check(abs(s1["L_params"] - (6 * lr + 3 * la)) < 1e-6, f"prism L_params {s1['L_params']:.2f}")
    check(abs(s1["L_family"] - 3.0) < 1e-12, "L_family must be log2 8 = 3 bits")
    print(f"   G1: {len(c['points'])} points thinned to {data['n']} at h = {data['h']:.3f} m; prism params "
          f"{s1['L_params']:.1f} bits (log2 R / sigma = {lr:.2f})")


def test_g3_tie_rule():
    c, data, scores, ev = scored("G3", ev_model(CYLINDER))
    table(scores)
    sel = mdl.select(scores)
    fam = {s["family"] for s in sel["ranked"][:3]}
    check({"extrusion", "ngon_revolve"} <= fam, f"G3 finalists {fam}: extrusion and revolve must both be offered")
    check(sel["best"]["family"] in ("extrusion", "ngon_revolve"), f"G3 selected {sel['best']['family']}")
    ex = [s for s in scores if s["family"] == "extrusion" and s["model"].kind == "circle"][0]
    rv = [s for s in scores if s["family"] == "ngon_revolve"][0]
    rel = abs(ex["total"] - rv["total"]) / ex["total"]
    check(rel < 0.01 and not ex["reject"] and not rv["reject"], f"G3: extrusion vs revolve differ by {rel:.3%}")
    # the same cylinder written as both families: only the parameter count differs
    m = ex["model"]
    same = M.Revolve(m.o, m.t, [0.0, m.L], [m.outline, m.outline], frame=(m.u, None), profile_params=4)
    s_ex = mdl.score(m, data, ev)
    s_rv = mdl.score(same, data, ev)
    pick = mdl.select([s_rv, s_ex])
    gap = s_rv["total"] - s_ex["total"]
    print(f"   G3: fitted extrusion {ex['total']:.0f}, revolve {rv['total']:.0f} bits ({rel:.2%}); same cylinder: "
          f"extrusion {s_ex['n_params']} params, revolve {s_rv['n_params']}, DL gap {gap:+.1f} bits")
    check(abs(gap) <= mdl.TIE_BITS, f"same cylinder, DL gap {gap:.1f} bits > {mdl.TIE_BITS}")
    check(pick["best"] is s_ex, "within 30 bits the extrusion (fewer parameters) must win")
    # the rule itself
    a = {"family": "a", "n_params": 7, "total": 1000.0, "reject": False}
    b = {"family": "b", "n_params": 9, "total": 975.0, "reject": False}
    d = {"family": "d", "n_params": 9, "total": 960.0, "reject": False}
    check(mdl.select([a, b])["best"] is a and mdl.select([a, b])["tie_applied"], "tie: 25 bits, fewer params win")
    check(mdl.select([a, d])["best"] is d, "40 bits apart: the lower DL wins")


def test_g9_organic_mesh_fallback():
    c, data, scores, _ = scored("G9", lambda c, d: VW.observe_model(
        blob_truth(), VW.ring_cameras(*VW.scene_sphere(c["points"]), n=12), d["sigma_bar"],
        center=VW.scene_sphere(c["points"])[0], radius=VW.scene_sphere(c["points"])[1]))
    table(scores)
    sel = mdl.select(scores)
    check(sel["best"]["family"] == "mesh", f"G9 selected {sel['best']['family']}, want mesh")
    prim = min((s for s in scores if mdl.label_of(s["family"]) == "primitive"), key=lambda s: s["total"])
    margin = prim["total"] - sel["best"]["total"]
    print(f"   G9: mesh V = {sel['best']['model'].V}, best primitive {prim['family']} worse by {margin:.0f} bits")
    check(margin > 1000, f"mesh margin over the best primitive only {margin:.0f} bits")


def test_b1_noise_has_no_primitive():
    c, data, scores, _ = scored("B1")
    table(scores)
    best = mdl.select(scores)["best"]
    none = [s for s in scores if s["family"] == "none"][0]
    check(mdl.label_of(best["family"]) != "primitive", f"B1 selected the primitive {best['family']}")
    if best["family"] == "mesh":
        check(best["total"] >= none["total"] - 0.01 * none["total"], "B1 mesh must be low confidence")
    print(f"   B1: selected {best['family']} ({best['total']:.0f} bits; raw {none['total']:.0f})")


def test_b2_unseen_face_keeps_the_prism():
    c, data, scores, _ = scored("B2")
    best = mdl.select(scores)["best"]
    check(best["family"] == "prism", f"B2 selected {best['family']}")
    m = best["model"]
    check("+x" in m.unobserved or "-x" in m.unobserved or len(m.unobserved) >= 2, f"unobserved {m.unobserved}")
    size = np.sort(m.size)
    check(np.allclose(size, [2.5, 3.0, 4.0], atol=2 * SB), f"B2 box {np.round(m.size, 3)} (must not shrink)")
    print(f"   B2: prism {np.round(m.size, 3)}, unobserved faces {m.unobserved}")


def test_b9_oversized_proposal_rejected():
    c = cases.make("B9")
    data = mdl.prepare(c["points"], c["sigma"])
    cams = VW.ring_cameras(*VW.scene_sphere(c["points"]), n=12)
    ev = VW.observe_model(ONION, cams, data["sigma_bar"])
    good = fit.fit_revolve(c["points"], c["normals"], [0, 0, 0], [0, 0, 1.0], data["sigma_bar"])
    dR = c["gt"]["proposal_dR"]
    big = M.Revolve(good.a, good.d, good.z, good.R + dR, frame=(good.e1, None), profile_params=good.profile_params)
    sg, sb_ = mdl.score(good, data, ev), mdl.score(big, data, ev)
    print(f"   B9: fit free {sg['L_free']:.0f} bits, max {max(sg['free_frac']):.1%} per view; proposal free "
          f"{sb_['L_free']:.0f} bits, {sb_['bad_views']} views over 5 %, max {max(sb_['free_frac']):.1%}")
    check(sb_["reject"] and sb_["bad_views"] >= mdl.REJECT_VIEWS, "B9 proposal must be hard-rejected")
    check(sb_["L_free"] > 100 * max(sg["L_free"], 1.0), "B9 proposal must pay L_free")
    check(not sg["reject"] and max(sg["free_frac"]) <= mdl.REJECT_FRAC, "the fitted dome must pass free space")
    sel = mdl.select([sb_, sg])
    check(sel["best"] is sg and sb_ in sel["rejected"], "the rejected proposal must never be selected")
    lone = mdl.select([sb_])
    check(lone["best"] is None, "a hard-rejected candidate is not selectable even alone")


def test_b13_mesh_crossover():
    c = cases.make("B13")
    data = mdl.prepare(c["points"], c["sigma"])
    box = fit.fit_prism(c["points"], c["normals"], SB)
    sp = mdl.score(box, data)
    rows = []
    for V in (c["gt"]["mesh_vertices"], 8):
        sm = mdl.score(M.Mesh.of_model(box, V), data)
        lam_x = (sp["L_params"]) / (V * mdl.BITS_PER_VERTEX)
        rows.append((V, sm["total"] - sp["total"], lam_x, sm))
        print(f"   B13: mesh V = {V}: prism wins by {sm['total'] - sp['total']:.1f} bits at lambda 1; "
              f"crossover lambda {lam_x:.3f}")
    V36, gap36, lam36, _ = rows[0]
    check(gap36 >= 30, f"prism must beat the 36-vertex mesh by >= 30 bits (got {gap36:.1f})")
    check(lam36 < mdl.LAMBDA_GRID[0], "no lambda in the grid may flip the 36-vertex case")
    V8, gap8, lam8, sm8 = rows[1]
    check(gap8 >= 30, f"8-vertex mesh: prism must win by >= 30 bits at lambda 1 (got {gap8:.1f})")
    check(mdl.LAMBDA_GRID[0] < lam8 < 1.0, f"8-vertex crossover lambda {lam8:.3f} must fall inside the grid")
    low = mdl.select([sp, mdl.with_lambda(sm8, mdl.LAMBDA_GRID[0])])["best"]
    check(low["family"] == "mesh", "below the crossover the 8-vertex mesh must win")
    CACHE["B13_8"] = [sp, sm8]


def test_crease_term_charges_unseen_creases():
    rows = {}
    for cid, truth_N in (("G4", 0), ("G5", 8)):
        c = cases.make(cid)
        data = mdl.prepare(c["points"], c["sigma"])
        zz = ONION_Z
        th = c["gt"].get("theta0", 0.0) or 0.0
        gt = M.Revolve([0, 0, 0], [0, 0, 1.0], zz, S.onion_profile(zz), truth_N, th, frame=([1.0, 0, 0], None))
        ev = VW.observe_model(gt, VW.ring_cameras(*VW.scene_sphere(c["points"]), n=12), data["sigma_bar"])
        for N in (0, 8, 12):
            m = fit.fit_revolve(c["points"], c["normals"], [0, 0, 0], [0, 0, 1.0], data["sigma_bar"], N,
                                th if N == 8 else 0.0, frame=([1.0, 0, 0], None))
            s = mdl.score(m, data, ev)
            rows[(cid, N)] = s
            print(f"   {cid} as N = {N if N else 'inf':>3}: crease {s['L_crease']:9.0f} bits, unseen model creases "
                  f"{s['unseen_creases']}, unexplained edges {s['unexplained_edges']}, DL {s['total']:.0f}")
    smooth, fake = rows[("G4", 0)], rows[("G4", 12)]
    # the smooth fit also claims rings where it bridges the unseen bulb underside with a line (charged too)
    check(fake["unseen_creases"] > 3 * max(smooth["unseen_creases"], 1), "N = 12 corners on a smooth dome")
    check(fake["L_crease"] > 3 * smooth["L_crease"], "unseen creases must be charged")
    check(smooth["total"] < fake["total"] and smooth["total"] < rows[("G4", 8)]["total"], "G4: N = inf must win")
    oct8, oct0 = rows[("G5", 8)], rows[("G5", 0)]
    check(oct0["unexplained_edges"] > 10 * max(oct8["unexplained_edges"], 1), "a smooth fit leaves G5 edges unexplained")
    check(oct8["total"] < oct0["total"] and oct8["total"] < rows[("G5", 12)]["total"], "G5: N = 8 must win the DL")


def test_lambda_calibration():
    items = [(scored("G1")[2], "primitive"), (scored("G9")[2], "organic"), (scored("B2")[2], "primitive"),
             (CACHE.get("B13_8") or [], "primitive")]
    items = [it for it in items if it[0]]
    cal = mdl.calibrate_lambda(items)
    print("   lambda grid:", ", ".join(f"{lam:.2f}: {a}/{len(items)}" for lam, a in cal["table"]))
    check(cal["agreement"] == 1.0, f"agreement {cal['agreement']:.2f} at lambda {cal['lambda']}")
    check(cal["lambda"] in mdl.LAMBDA_GRID, "lambda must come from the grid 0.25 ... 4")
    check(abs(cal["lambda"] - 1.0) < 1e-12, f"ties go to lambda 1; got {cal['lambda']}")
    check(cal["table"][0][1] < len(items), "lambda 0.25 must lose the 8-vertex box (the crossover)")


if __name__ == "__main__":
    run(dict(globals()), "udecomp MDL selector")
