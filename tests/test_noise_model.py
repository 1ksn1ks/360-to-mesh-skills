#!/usr/bin/env python3
"""Spec 011 step 2: noise model (research note section 2).

    python tests/test_noise_model.py

kappa from RANSAC planes within 10 % on a box with range- and angle-dependent noise; sigma_n from plane normals;
Poisson-disk thinning at h >= 2 sigma_xy; 2DGS crease weights; per-source inverse-depth bias removes the bowing of
a learned depth source (B10); per-source confidence with the 50-anchor rule and the 20 m MapAnything cap;
weighted-median fusion. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np
from scipy.spatial import cKDTree

from udecomp_testlib import check, run
from udecomp import cases, kinematic, noise, synth as S

# Cameras on an uneven ring: depth 10-25 m, triangulation angles from narrow to wide.
CAMS = np.array([[18 * math.cos(a), 18 * math.sin(a), h] for a, h in
                 ((0.0, 6.0), (0.35, 9.0), (1.6, 12.0), (2.9, 5.0), (4.1, 14.0), (5.2, 8.0))])
CAMS[:, :2] *= np.array([1.0, 1.0])
CAMS[2, :2] *= 0.6
CAMS[4, :2] *= 1.4
F_PX = 1000.0
KAPPA = 0.6


def _depth_and_angle(P):
    d = np.linalg.norm(P[:, None, :] - CAMS[None, :, :], axis=2)
    order = np.argsort(d, axis=1)
    z = d[np.arange(len(P)), order[:, 0]]
    beta = np.zeros(len(P))
    for j in (1, 2):
        u0 = S.unit(CAMS[order[:, 0]] - P)
        u1 = S.unit(CAMS[order[:, j]] - P)
        beta = np.maximum(beta, np.arccos(np.clip((u0 * u1).sum(1), -1, 1)))
    return z, beta


def _sigma_fn(P):
    z, beta = _depth_and_angle(P)
    return noise.point_sigma(z, F_PX, beta, KAPPA)


def test_kappa_calibration_within_10_percent():
    c = cases.g1(sigma=_sigma_fn, seed=301)
    P = c["points"]
    z, beta = _depth_and_angle(P)
    g = noise.range_factor(z, F_PX, beta)
    check(np.ptp(g) / np.median(g) > 0.5, "the test cloud must be heteroscedastic")
    res = noise.calibrate_kappa(P, z, F_PX, beta, rng=np.random.default_rng(3), normals=c["normals"])
    check(res["n_planes"] >= 4, f"only {res['n_planes']} planes found")
    err = abs(res["kappa"] / KAPPA - 1)
    print(f"   kappa {res['kappa']:.4f} (true {KAPPA}), section 2 median rule {res['kappa_median_rule']:.4f}")
    check(err <= 0.10, f"kappa {res['kappa']:.4f} is {100 * err:.1f} % off {KAPPA}")


def test_sigma_n_from_plane_normals():
    c = cases.g1(seed=302)
    top = c["labels"] == 4
    planes = noise.extract_planes(c["points"][top], np.random.default_rng(1), min_inliers=500, max_planes=1)
    n = planes[0][0]
    sn = noise.calibrate_sigma_n(c["normals"][top], n)
    check(abs(sn / S.SIGMA_N - 1) <= 0.10, f"sigma_n {math.degrees(sn):.2f} deg, want 3")


def test_point_sigma_floors():
    s = noise.point_sigma(np.array([10.0, 10.0]), 1000.0, np.array([0.0, math.pi / 2]), 1.0, sigma_src=0.005)
    check(abs(s[0] - 0.1) < 1e-12, "sin beta must be floored at 0.1")
    check(abs(s[1] - 0.01) < 1e-12, "kappa term at sin beta = 1")
    s = noise.point_sigma(np.array([1.0]), 1000.0, np.array([math.pi / 2]), 1.0, sigma_src=0.005)
    check(abs(s[0] - 0.005) < 1e-12, "the source floor sigma_src must win when larger")


def test_poisson_thinning():
    c = cases.g1(seed=303)
    P = c["points"][c["labels"] >= 0]
    sigma_xy = 0.01
    h = noise.thinning_spacing(sigma_xy, h=0.005)
    check(h == 0.02, f"a spacing below 2 sigma_xy must be raised to 0.02, got {h}")
    keep = noise.poisson_thin(P, h, np.random.default_rng(0))
    K = P[keep]
    d, _ = cKDTree(K).query(K, k=2)
    check(d[:, 1].min() >= h, f"kept points closer than h: {d[:, 1].min():.4f}")
    dd, _ = cKDTree(K).query(P)
    check(dd.max() <= h + 1e-12, f"a dropped point is {dd.max():.4f} from every kept point (> h)")
    check(len(keep) < 0.8 * len(P), "thinning kept almost everything")


def test_crease_weights():
    h = 0.02
    w = noise.crease_weight(np.array([0.0, h / 4, h, 2 * h, 10 * h]), h)
    check(abs(w[0] - 1 / 65) < 1e-12 and abs(w[1] - 1 / 65) < 1e-12, "weight at the crease must be 1/65")
    check(abs(w[2] - 0.2) < 1e-12, "weight at d = h must be 1/5 (about 5x down)")
    check(w[4] > 0.96 and np.all(np.diff(w[1:]) > 0), "weight must rise to ~1 away from the crease")
    ww = noise.normal_weights(np.array(["mvs", "2dgs"]), np.array([0.0, 0.0]), h)
    check(ww[0] == 1.0 and abs(ww[1] - 1 / 65) < 1e-12, "only 2dgs points are down-weighted")


def _plane_sigma(X):
    n, d = noise.fit_plane(X)
    return noise.robust_sigma(X @ n - d)


def test_b10_bias_removed_and_one_plane():
    c = cases.make("B10")
    pix = c["anchors"]["pix"]
    x, y = c["xhat"].ravel()[pix], c["yhat"].ravel()[pix]
    z_true = c["z_true"]
    on = c["wall"]
    out = {}
    for src in ("mvs", "learned"):
        raw = c["depth"][src]
        model = noise.fit_inverse_depth_bias(raw.ravel()[pix], x, y, c["anchors"]["z"])
        corr = noise.apply_inverse_depth_bias(raw, c["xhat"], c["yhat"], model)
        out[src] = (raw, corr, model)
    raw, corr, model = out["learned"]
    check("e" in model["terms"], f"the r^2 term must be kept for the bowed source, kept {model['terms']}")
    rng = np.random.default_rng(4)
    idx = rng.choice(np.flatnonzero(on.ravel()), 20000, replace=False)
    Xraw = noise.backproject(raw, c["f"], c["cx"], c["cy"]).reshape(-1, 3)[idx]
    Xcor = noise.backproject(corr, c["f"], c["cx"], c["cy"]).reshape(-1, 3)[idx]
    s_raw, s_cor = _plane_sigma(Xraw), _plane_sigma(Xcor)
    print(f"   learned depth: plane residual {s_raw:.4f} m raw, {s_cor:.4f} m after the bias model")
    check(s_raw > 2 * 0.02, f"fixture: the raw learned wall must be visibly bowed (sigma {s_raw:.4f})")
    check(s_cor <= 1.5 * 0.02, f"bias model left a bowed wall (sigma {s_cor:.4f}, noise 0.02)")
    zerr = np.nanmedian(np.abs(corr - z_true))
    check(zerr <= 2 * 0.02, f"corrected depth off by {zerr:.4f} m (scale error not removed)")
    # per-source confidence and fusion
    edges = np.array([0.0, 20.0, 40.0])
    conf = {s: noise.source_confidence(out[s][1].ravel()[pix], c["anchors"]["z"], edges, source=s) for s in out}
    check(conf["mvs"]["weight"][1] > conf["learned"]["weight"][1], "MVS must get more weight than learned depth")
    check(conf["mvs"]["weight"][0] == 0, "an empty depth bin must get weight 0")
    depths = {s: out[s][1] for s in out}
    weights = {s: noise.weight_at(conf[s], out[s][1]) for s in out}
    fused, dom = noise.fuse_depths(depths, weights)
    X = noise.backproject(fused, c["f"], c["cx"], c["cy"]).reshape(-1, 3)[idx]
    check(_plane_sigma(X) <= 0.015, f"fused wall not flat: {_plane_sigma(X):.4f}")
    sub = X[:6000]
    Nn = noise.estimate_normals(sub, k=16)
    sn = noise.calibrate_sigma_n(Nn, noise.fit_plane(sub)[0])
    res = kinematic.classify(sub, Nn, sn, sigma=0.01)
    check(res["cls"] == "plane" and res["candidates"][0]["family"] == "prism",
          f"fused wall classified {res['cls']} / {res['candidates'][0]['family']}, want plane / prism")
    Nr = noise.estimate_normals(Xraw[:6000], k=16)
    rr = kinematic.classify(Xraw[:6000], Nr, sn, sigma=0.02)
    plane_c = [q for q in rr["candidates"] if q["family"] == "prism"]
    check(not plane_c or not plane_c[0]["consistent"], "the bowed raw wall must not pass as a plane")


def test_mapany_cap_and_anchor_count():
    rng = np.random.default_rng(5)
    za = rng.uniform(8, 35, 400)
    z = za + rng.normal(size=400) * 0.05
    edges = np.array([0.0, 10.0, 20.0, 30.0, 40.0])
    conf = noise.source_confidence(z, za, edges, source="mapany")
    check(conf["weight"][0] == 0 and conf["count"][0] < 50, "a bin with < 50 anchors must get weight 0")
    check(conf["weight"][1] > 0, "MapAnything inside 20 m keeps its weight")
    check(np.all(conf["weight"][2:] == 0), "MapAnything beyond 20 m must get weight 0")
    other = noise.source_confidence(z, za, edges, source="mvs")
    check(np.all(other["weight"][1:] > 0), "the 20 m cap applies to MapAnything only")


def test_weighted_median_fusion():
    d = {"a": np.array([[1.0, 1.0, np.nan]]), "b": np.array([[2.0, 2.0, 5.0]]), "c": np.array([[3.0, 9.0, 7.0]])}
    w = {"a": np.array([[1.0, 5.0, 1.0]]), "b": np.array([[1.0, 1.0, 1.0]]), "c": np.array([[1.0, 1.0, 0.0]])}
    fused, dom = noise.fuse_depths(d, w)
    check(np.allclose(fused, [[2.0, 1.0, 5.0]]), f"weighted median wrong: {fused}")
    check(dom[0, 1] == 0 and dom[0, 2] == 1, f"dominant source wrong: {dom}")


if __name__ == "__main__":
    run(dict(globals()), "udecomp noise model")
