#!/usr/bin/env python3
"""Spec 011 step 3b: faceted revolves (research note section 5).

    python tests/test_ngon_merge.py

Facet patches (generator labels) merge on their rulings, the harmonic spectrum gives (N, theta0), and the robust
IRLS with one-sided perspective ray tangency refines theta0, the axis and R(z). Known-good: full octagon, octagon
with 3 adjacent facets missing, hexagon, smooth onion dome (N = inf, also with half of it occluded). Known-bad:
a box with a roof does not merge into one N-gon; B5 wire clutter leaves theta0 and R(z) alone; clutter rays far
outside the silhouette pull a symmetric loss more than the one-sided one; B9 an oversized proposal violates free
space. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np

from udecomp_testlib import angle_between, check, deg, run
from udecomp import cases, ngon, synth as S

Z = np.array([0.0, 0.0, 1.0])
SIGMA = 0.01
CAM_AZ = np.radians(np.arange(0, 360, 30))


def facet_patches(c, labels):
    out = []
    for k in labels:
        sel = c["labels"] == k
        if sel.sum() >= 100:
            out.append({"points": c["points"][sel], "normals": c["normals"][sel], "sigma_n": c["sigma_n"][sel]})
    return out


def node_support(model, P):
    A, c, b, lam = ngon._point_terms(model["_g"], P, 0 if not np.isfinite(model["N"]) else int(model["N"]),
                                     model["_a0"], model["_d0"], *model["frame"], model["edges"])
    B = len(model["edges"])
    return np.bincount(b, minlength=B) + np.bincount(b + 1, minlength=B)


def r_rms(model, P, rfun=S.onion_profile):
    """RMS of R(z) against the truth over nodes with >= 30 supporting points, and the fraction of such nodes."""
    ok = np.isfinite(model["R"]) & (node_support(model, P) >= 30)
    zw = model["z"] + model["axis_point"] @ model["axis_dir"]
    err = model["R"][ok] - rfun(zw[ok])
    return float(np.sqrt(np.mean(err ** 2))), float(ok.mean())


def faceted(cid, theta_tol_deg):
    c = cases.make(cid)
    gt = c["gt"]
    Nt = gt["N"]
    pats = facet_patches(c, range(Nt))
    m = ngon.merge_facets(pats)
    check(m is not None and m["method"] == "ruling", f"{cid}: facets did not merge on their rulings")
    check(len(m["members"]) >= 3, f"{cid}: {len(m['members'])} members")
    d = m["axis_dir"]
    check(deg(angle_between(d, Z)) <= 0.5, f"{cid}: merged axis off by {deg(angle_between(d, Z)):.3f} deg")
    a = ngon.axis_point_from_facets(pats, m["members"], d)
    check(np.linalg.norm(a[:2]) <= 2 * SIGMA, f"{cid}: axis point {np.round(a, 4)}")
    P = np.concatenate([q["points"] for q in pats])
    N = np.concatenate([q["normals"] for q in pats])
    e = ngon.estimate_n_theta0(P, N, a, d)
    check(e["N"] == Nt, f"{cid}: spectrum gave N = {e['N']}, want {Nt}")
    te = deg(ngon.theta_error(e["theta0"], gt["theta0"], Nt))
    check(te <= theta_tol_deg, f"{cid}: spectrum theta0 off by {te:.3f} deg")
    rays = S.ngon_slice_rays(S.onion_profile, Nt, gt["theta0"], np.arange(0.3, 5.9, 0.25), CAM_AZ, 25.0, SIGMA,
                             np.random.default_rng(11))
    r = ngon.refine_ngon(P, np.full(len(P), SIGMA), a, d, e["N"], e["theta0"], normals=N, rays=rays)
    te2 = deg(ngon.theta_error(r["theta0"], gt["theta0"], Nt))
    rms, frac = r_rms(r, P)
    print(f"   {cid}: N {e['N']} (revision 2 rule: {ngon.section5_rule(e)}), theta0 spectrum {te:.3f} deg, "
          f"IRLS {te2:.4f} deg, R(z) RMS {rms:.4f} m over {100 * frac:.0f} % of nodes, "
          f"residual {r['rms_over_sigma']:.2f} sigma")
    print("      S(m), m = 3..16:", " ".join(f"{s:.3f}" for s in e["spectrum"]["S"]))
    check(te2 <= theta_tol_deg, f"{cid}: IRLS theta0 off by {te2:.3f} deg")
    check(rms <= 1.5 * SIGMA and frac >= 0.8, f"{cid}: R(z) RMS {rms:.4f} over {frac:.2f} of the nodes")
    check(r["rms_over_sigma"] <= 1.5, f"{cid}: point residual {r['rms_over_sigma']:.2f} sigma")
    check(deg(angle_between(r["axis_dir"], Z)) <= 0.5, f"{cid}: refined axis off")


def test_full_octagon():
    faceted("G5", 1.0)


def test_octagon_three_adjacent_facets_missing():
    faceted("G5b", 1.5)


def test_hexagon():
    faceted("G5h", 1.0)


def test_smooth_dome_is_not_faceted():
    for cap in (0.2, 0.5):
        rng = np.random.default_rng(104)
        p = S.Parts()
        S.sample_revolve(p, S.onion_profile, *S.ONION_Z, S.H, rng)
        c = S.finalize(p, rng, cap=cap)
        sel = c["labels"] >= 0
        P, N = c["points"][sel], c["normals"][sel]
        e = ngon.estimate_n_theta0(P, N, [0, 0, 0], Z)
        sp = e["spectrum"]
        plain = int((sp["S"] >= e["thr"]).sum())
        print(f"   smooth dome, cap {cap}: max S {sp['S'].max():.4f}, max window {sp['W'].max():.4f}, "
              f"thr {e['thr']:.4f}; orders above thr without the window test: {plain}")
        print(f"      revision 2 rule: N = {ngon.section5_rule(e)}")
        check(e["N"] == math.inf, f"cap {cap}: smooth dome read as N = {e['N']}")
        if cap == 0.2:
            rays = S.ngon_slice_rays(S.onion_profile, 0, 0.0, np.arange(0.3, 5.9, 0.25), CAM_AZ, 25.0, SIGMA,
                                     np.random.default_rng(12))
            r = ngon.refine_ngon(P, np.full(len(P), SIGMA), [0, 0, 0], Z, math.inf, normals=N, rays=rays)
            rms, frac = r_rms(r, P)
            check(rms <= 1.5 * SIGMA and frac >= 0.8, f"smooth R(z) RMS {rms:.4f} over {frac:.2f} of the nodes")


def test_box_with_roof_is_not_one_ngon():
    c = cases.make("G1")
    m = ngon.merge_facets(facet_patches(c, range(5)))
    check(m is None, f"a box with its roof merged as {m and m['method']}")


def test_b5_wire_leaves_theta_and_radius():
    c = cases.make("B5")
    gt = c["gt"]
    sel = c["labels"] >= 0
    P, N = c["points"][sel], c["normals"][sel]
    rays = S.ngon_slice_rays(S.onion_profile, 8, gt["theta0"], np.arange(2.0, 2.8, 0.02), np.radians(np.arange(0, 360, 10)),
                             25.0, SIGMA, np.random.default_rng(13), clutter=gt["wire"], slab=0.03)
    out = {}
    for name, one in (("one-sided", True), ("symmetric", False)):
        r = ngon.refine_ngon(P, np.full(len(P), SIGMA), [0, 0, 0], Z, 8, gt["theta0"] + math.radians(0.5),
                             normals=N, rays=rays, one_sided=one)
        band = (r["z"] >= 2.05) & (r["z"] <= 2.75) & np.isfinite(r["R"])
        out[name] = (deg(ngon.theta_error(r["theta0"], gt["theta0"], 8)),
                     float(np.mean(r["R"][band] - S.onion_profile(r["z"][band]))))
    te, grow = out["one-sided"]
    print(f"   B5: theta0 {te:.4f} deg, R growth in the wire band {grow:.4f} m (symmetric {out['symmetric'][1]:.4f})")
    check(te <= 1.0, f"wire moved theta0 by {te:.3f} deg")
    check(grow <= 1.5 * SIGMA, f"wire enlarged R(z) by {grow:.4f} m")


def test_one_sided_loss_resists_gross_clutter():
    c = cases.make("G5")
    gt = c["gt"]
    sel = (c["labels"] >= 0) & ((c["points"][:, 2] < 2.1) | (c["points"][:, 2] > 2.7))   # band seen only in silhouette
    P, N = c["points"][sel], c["normals"][sel]
    rays = S.ngon_slice_rays(S.onion_profile, 8, gt["theta0"], np.arange(2.12, 2.7, 0.02), np.radians(np.arange(0, 360, 5)),
                             25.0, SIGMA, np.random.default_rng(14))
    out_ = np.random.default_rng(15).uniform(size=len(rays["o"])) < 0.3
    rays["o"][out_] += 20 * SIGMA * rays["nu"][out_]                       # 30 % of rays graze clutter 20 sigma outside
    grow = {}
    for name, one in (("one-sided", True), ("symmetric", False)):
        r = ngon.refine_ngon(P, np.full(len(P), SIGMA), [0, 0, 0], Z, 8, gt["theta0"], normals=N, rays=rays,
                             one_sided=one)
        band = (r["z"] >= 2.15) & (r["z"] <= 2.65) & np.isfinite(r["R"])
        grow[name] = float(np.mean(r["R"][band] - S.onion_profile(r["z"][band])))
    print(f"   R growth under clutter rays: one-sided {grow['one-sided']:.4f} m, symmetric Huber {grow['symmetric']:.4f} m")
    check(grow["one-sided"] < grow["symmetric"], "the one-sided loss must resist clutter better than Huber")
    check(grow["one-sided"] <= 0.5 * SIGMA, f"one-sided loss still grew R by {grow['one-sided']:.4f} m")


def test_b9_oversized_proposal_violates_free_space():
    c = cases.make("B9")
    sel = c["labels"] >= 0
    P, N = c["points"][sel], c["normals"][sel]
    rays = S.ngon_slice_rays(S.onion_profile, 0, 0.0, np.arange(0.3, 5.9, 0.25), CAM_AZ, 25.0, SIGMA,
                             np.random.default_rng(16))
    r = ngon.refine_ngon(P, np.full(len(P), SIGMA), [0, 0, 0], Z, math.inf, normals=N, rays=rays)
    fit = ngon.free_space_violations(r, rays)
    prop = ngon.free_space_violations(r, rays, dR=c["gt"]["proposal_dR"])
    print(f"   free-space violations: fitted {fit:.3f}, proposal R + 30 cm {prop:.3f}")
    check(fit <= 0.05, f"the fitted dome violates free space on {fit:.3f} of the rays")
    check(prop > 0.05, "the oversized proposal must violate free space on > 5 % of the rays")


if __name__ == "__main__":
    run(dict(globals()), "udecomp N-gon merge")
