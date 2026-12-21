#!/usr/bin/env python3
"""Spec 011 step 3a: kinematic normal classifier and revolve profile (research note section 4).

    python tests/test_kinematic.py

Patches come from the generator's labels (stage 2 segmentation is a later spec). Known-good: G1 box faces,
G2 gable extrusion, G3 cylinder (extrusion and revolve both offered), G4 onion dome profile, G6 bars, G7 helix,
G8 composite parts, G9 freeform. Known-bad: B1 noise, B2 unobserved face, B3 ellipse is not a revolve, B4 the
same at 8 cm is low confidence, B12 2DGS normals near creases. The classifier never commits: 2-3 candidates.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np

from udecomp_testlib import angle_between, check, deg, run
from udecomp import cases, ngon, noise, profile
from udecomp.kinematic import classify, meridian

Z = np.array([0.0, 0.0, 1.0])


def patch(c, sel):
    return c["points"][sel], c["normals"][sel], c["sigma_n"][sel], c["sigma"][sel]


def cls_of(c, label, **kw):
    P, N, sn, sg = patch(c, c["labels"] == label)
    return classify(P, N, sn, sigma=sg, **kw)


def families(res):
    return [q["family"] for q in res["candidates"]]


def test_g1_box_faces_are_planes():
    for sigma in (0.005, 0.01, 0.02):
        c = cases.make("G1", sigma=sigma)
        offs = {}
        for lab in range(5):
            if (c["labels"] == lab).sum() < 200:
                continue
            r = cls_of(c, lab)
            check(r["k"] >= 3 and r["cls"] == "plane", f"sigma {sigma} face {lab}: k {r['k']} {r['cls']}")
            check(families(r)[0] == "prism", f"face {lab}: first family {families(r)[0]}")
            check(2 <= len(r["candidates"]) <= 3, "stage 3 must pass 2-3 candidates")
            n = r["candidates"][0]["params"]["normal"]
            offs[lab] = (n, r["candidates"][0]["params"]["offset"])
        yaw = c["gt"]["yaw"]
        for lab in (0, 1):
            if lab in offs:
                n = offs[lab][0]
                check(deg(angle_between(n, [math.cos(yaw), math.sin(yaw), 0])) <= 0.5, f"yaw off on face {lab}")
        for a, b, size in ((0, 1, 4.0), (2, 3, 3.0)):
            if a in offs and b in offs:
                width = abs(offs[a][1] - offs[b][1] * np.sign(offs[a][0] @ offs[b][0]))
                check(abs(width - size) <= 2 * sigma, f"sigma {sigma}: size {width:.4f}, want {size}")
        if 4 in offs:
            check(abs(abs(offs[4][1]) - 2.5) <= 2 * sigma, "box height off")


def _intersect(p1, p2):
    """Two planes with normals perpendicular to X: their line's (y, z)."""
    A = np.array([[p1[0][1], p1[0][2]], [p2[0][1], p2[0][2]]])
    return np.linalg.solve(A, [p1[1], p2[1]])


def test_g2_gable_is_one_extrusion():
    c = cases.make("G2")
    planes, dirs = {}, []
    for lab in range(7):
        if (c["labels"] == lab).sum() < 200:
            continue
        r = cls_of(c, lab)
        check(r["cls"] == "plane", f"face {lab}: {r['cls']}")
        p = r["candidates"][0]["params"]
        planes[lab] = (p["normal"], p["offset"])
        if lab < 5:
            dirs.append(p["normal"])
    E = np.array(dirs)
    _, V = np.linalg.eigh(E.T @ E)
    t = V[:, 0]
    check(deg(angle_between(t, [1, 0, 0])) <= 0.5, f"side faces do not share the extrusion direction {t}")
    want = {(1, 2): (4.0, 3.5), (2, 3): (0.0, 6.0), (3, 4): (-4.0, 3.5)}
    for (a, b), yz in want.items():
        if a in planes and b in planes:
            got = _intersect(planes[a], planes[b])
            check(np.linalg.norm(got - yz) <= 0.02, f"outline vertex {yz}: got {np.round(got, 4)}")


def test_g3_cylinder_offers_extrusion_and_revolve():
    for sigma in (0.005, 0.01, 0.02):
        c = cases.make("G3", sigma=sigma)
        r = cls_of(c, 0)
        check(r["k"] == 2 and r["cls"] == "cylinder", f"sigma {sigma}: k {r['k']} {r['cls']}")
        f = families(r)
        check("extrusion" in f and "ngon_revolve" in f, f"top-k {f} must hold extrusion and ngon_revolve")
        rv = [q for q in r["candidates"] if q["family"] == "ngon_revolve"][0]["params"]
        check(deg(angle_between(rv["axis_dir"], Z)) <= 0.5, "axis off")
        P = c["points"][c["labels"] == 0]
        _, rho, _ = meridian(P, rv["axis_point"], rv["axis_dir"])
        check(abs(np.median(rho) - 1.0) <= 2 * sigma, f"radius {np.median(rho):.4f}")


def test_g4_onion_profile():
    c = cases.make("G4")
    sel = c["labels"] >= 0
    P, N, sn, sg = patch(c, sel)
    r = classify(P, N, sn, sigma=sg)
    check(r["k"] == 1 and r["cls"] == "revolve", f"k {r['k']} {r['cls']}")
    check(families(r)[0] == "ngon_revolve", f"first family {families(r)[0]}")
    rv = r["candidates"][0]["params"]
    check(deg(angle_between(rv["axis_dir"], Z)) <= 0.5, "axis off")
    prof = profile.revolve_profile(P, rv["axis_point"], rv["axis_dir"], 0.01)
    segs = prof["segments"]
    print("   profile:", ", ".join(f"{s['type']} {s['z0']:.2f}-{s['z1']:.2f}" for s in segs))
    check(len(segs) >= 3, f"{len(segs)} profile segments, want >= 3 (neck, bulb, spire)")
    ps = profile.profile_point_sigma(P, prof)
    check(ps <= 1.5 * 0.01, f"profile point residual {ps:.4f} > 1.5 sigma")
    from udecomp.synth import onion_profile
    zb = prof["bins"]["z"]                                  # only heights with data: the underside is unseen
    zr = zb[(zb > zb.min() + 0.1) & (zb < zb.max() - 0.1)]
    z = zr + rv["axis_point"] @ (rv["axis_dir"] / np.linalg.norm(rv["axis_dir"]))
    err = profile.eval_profile(segs, zr) - onion_profile(z)
    rms = float(np.sqrt(np.mean(err ** 2)))
    check(rms <= 1.5 * 0.01, f"profile r(z) RMS vs truth {rms:.4f} over the observed heights")


def test_g6_gate_bars():
    c = cases.make("G6")
    xs = []
    for j in range(cases.GATE_BARS):
        lab = 100 + j
        if (c["labels"] == lab).sum() < 100:
            continue
        r = cls_of(c, lab)
        check(r["cls"] in ("cylinder", "extrusion"), f"bar {j}: {r['cls']}")
        t = [q for q in r["candidates"] if q["family"] == "extrusion"][0]["params"]["direction"]
        check(deg(angle_between(t, Z)) <= 1.0, f"bar {j} direction off by {deg(angle_between(t, Z)):.2f} deg")
        rv = [q for q in r["candidates"] if q["family"] == "ngon_revolve"]
        if rv:
            xs.append((j, rv[0]["params"]["axis_point"][0]))
    check(len(xs) >= 8, f"only {len(xs)} bars found")
    xs.sort()
    for (j0, x0), (j1, x1) in zip(xs, xs[1:]):
        sp = (x1 - x0) / (j1 - j0)
        check(abs(sp - cases.GATE_SPACING) <= 0.005, f"bar spacing {sp:.4f} between {j0} and {j1}")


def test_g7_helix_beats_revolve():
    c = cases.make("G7")
    r = cls_of(c, 0)
    check(r["k"] == 1 and r["cls"] == "helix", f"k {r['k']} {r['cls']}")
    check(families(r)[0] == "sweep", f"first family {families(r)[0]}")
    check(r["helix_rms"] < r["rot_rms"], "helix must explain the normals better than a pure revolve")
    p = r["candidates"][0]["params"]
    pitch = 2 * math.pi * abs(p["pitch"])
    check(abs(pitch / 3.0 - 1) <= 0.02, f"pitch {pitch:.4f} per turn, want 3.0 within 2 %")
    P = c["points"][c["labels"] == 0]
    _, rho, _ = meridian(P, p["axis_point"], p["axis_dir"])
    mid = 0.5 * (np.percentile(rho, 2) + np.percentile(rho, 98))
    check(abs(mid - 1.2) <= 0.02, f"helix radius {mid:.4f}, want 1.2")


def test_g8_composite_parts():
    c = cases.make("G8")
    for lab in range(4):
        if (c["labels"] == lab).sum() >= 200:
            check(cls_of(c, lab)["cls"] == "plane", f"tower wall {lab} is not a plane")
    pats = []
    for lab in range(10, 18):
        sel = c["labels"] == lab
        if sel.sum() >= 200:
            pats.append({"points": c["points"][sel], "normals": c["normals"][sel], "sigma_n": c["sigma_n"][sel]})
    m = ngon.merge_facets(pats)
    check(m is not None and m["method"] == "normal_cone", "the planar helm facets must merge on a normal cone")
    d = m["axis_dir"]
    check(deg(angle_between(d, Z)) <= 1.0, f"helm axis off by {deg(angle_between(d, Z)):.2f} deg")
    a = ngon.axis_point_from_facets(pats, m["members"], d)
    P = np.concatenate([q["points"] for q in pats])
    N = np.concatenate([q["normals"] for q in pats])
    e = ngon.estimate_n_theta0(P, N, a, d)
    check(e["N"] == 8, f"helm N {e['N']}, want 8")
    check(deg(ngon.theta_error(e["theta0"], c["gt"]["helm_theta0"], 8)) <= 1.0, "helm theta0 off")
    for d_ in range(4):
        for lab in range(30 + 10 * d_, 30 + 10 * d_ + 7):
            if (c["labels"] == lab).sum() >= 200:
                check(cls_of(c, lab)["cls"] == "plane", f"dormer face {lab} is not a plane")


def test_g9_and_b1_are_freeform():
    for cid in ("G9", "B1"):
        c = cases.make(cid)
        sel = c["labels"] >= 0 if cid == "G9" else np.ones(len(c["points"]), bool)
        r = classify(*patch(c, sel)[:3], sigma=patch(c, sel)[3])
        check("freeform" in families(r), f"{cid}: freeform missing from {families(r)}")
        analytic = [q for q in r["candidates"] if q["family"] != "freeform" and q["consistent"]]
        check(not analytic, f"{cid}: analytic candidates pass the point check: {[q['family'] for q in analytic]}")


def test_b2_unobserved_face():
    c = cases.make("B2")
    check((c["labels"] == 0).sum() == 0, "face +x must be unobserved")
    for lab in (1, 2, 3, 4):
        if (c["labels"] == lab).sum() >= 200:
            check(cls_of(c, lab)["cls"] == "plane", f"face {lab} not a plane")


def test_b3_ellipse_is_not_a_revolve():
    c = cases.make("B3")
    r = cls_of(c, 0)
    check(families(r)[0] == "extrusion", f"first family {families(r)[0]}, want extrusion")
    rv = [q for q in r["candidates"] if q["family"] == "ngon_revolve"]
    check(rv and not rv[0]["consistent"], "the revolve hypothesis must fail the point check (10 % ellipse)")
    check(not r["low_confidence"], "B3 must not be low confidence at 1 cm")


def test_b4_noisy_ellipse_is_low_confidence():
    c = cases.make("B4")
    r = cls_of(c, 0)
    check(r["cls"] != "freeform" and r["k"] >= 1, "B4 must not fall apart (over-segment) into freeform")
    f = families(r)
    check(f[0] in ("extrusion", "ngon_revolve"), f"first family {f[0]}")
    check(r["low_confidence"], "B4 must be flagged low confidence")


def test_b12_2dgs_creases_keep_planes():
    c = cases.make("B12")
    h = c["gt"]["smooth_w"] / 1.5
    for lab in range(5):
        sel = c["labels"] == lab
        if sel.sum() < 200:
            continue
        P, N, sn, sg = patch(c, sel)
        w = noise.normal_weights(c["src"][sel], c["crease_dist"][sel], h)
        rw = classify(P, N, sn, w=w, sigma=sg)
        ru = classify(P, N, sn, sigma=sg)
        check(rw["k"] >= 3 and rw["cls"] == "plane", f"face {lab}: {rw['cls']} with crease weights")
        check(rw["plane_rms"] < ru["plane_rms"], f"face {lab}: crease weights must lower the plane residual")


if __name__ == "__main__":
    run(dict(globals()), "udecomp kinematic classifier")
