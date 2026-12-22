#!/usr/bin/env python3
"""Spec 011 step 1: the synthetic generator and the case scaffold (research note section 10).

    python tests/test_udecomp_synth.py

Every G / B case builds, is identical for the same seed, and carries the degradation of section 10: noise along
the normal with the requested sigma, 2 % outliers, no underside, one occlusion cap (B11 and W1 have none: they
model their own occlusion). Cases owned by stage 7 (gate) are listed as pending with their stage.
numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np

from udecomp_testlib import ROOT, check, run
from udecomp import cases, synth as S
from udecomp.noise import robust_sigma

SURFACE_CASES = [k for k in cases.CASES if k not in ("B1", "B10")]
ASSERTED_STAGES = {2, 3, 4, 5, 6, 8}   # 3 (Spec 011), 4-5 (Spec 012), 2 and 8 (Spec 013), 6 (Spec 014, build)
NO_CAP = ("B11", "W1", "O1", "V1", "W2")   # their occlusion is part of the case (wall sliver, views, recess)


def _same(a, b):
    for k in ("points", "normals", "labels", "sigma"):
        if not np.array_equal(a[k], b[k]):
            return False
    return True


def test_every_case_builds_and_is_deterministic():
    for cid in SURFACE_CASES:
        a = cases.make(cid)
        b = cases.make(cid)
        check(_same(a, b), f"{cid}: two builds with the same seed differ")
        P, N, L = a["points"], a["normals"], a["labels"]
        check(np.isfinite(P).all() and np.isfinite(N).all(), f"{cid}: non-finite points or normals")
        check(np.allclose(np.linalg.norm(N, axis=1), 1.0, atol=1e-9), f"{cid}: normals are not unit")
        check(isinstance(a["gt"], dict) and a["gt"], f"{cid}: no ground truth")
        surf = L >= 0
        out = (L == -1).mean()
        check(abs(out - S.OUTLIERS) <= 0.003, f"{cid}: outlier fraction {out:.4f}, want 0.02")
        nt = a["normals_true"][surf & (L != S.CLUTTER)]
        check((nt[:, 2] >= S.UNDERSIDE_NZ - 1e-12).all(), f"{cid}: underside points kept")
        cd = a["cap_dir"]
        if cid in NO_CAP:
            check(cd is None, f"{cid}: must not carry a random occlusion cap")
            continue
        check(cd is not None and abs(cd[2]) < 1e-12 and abs(np.linalg.norm(cd) - 1) < 1e-12,
              f"{cid}: occlusion cap direction must be horizontal")


def test_noise_level_matches_the_request():
    for cid in ("G1", "G3", "G5"):
        for sigma in (0.005, 0.01, 0.02):
            c = cases.make(cid, sigma=sigma)
            off = c["noise_offset"][c["labels"] >= 0]
            s = robust_sigma(off)
            check(abs(s / sigma - 1) <= 0.05, f"{cid} sigma {sigma}: measured {s:.4f}")
            ang = np.arccos(np.clip((c["normals"] * c["normals_true"]).sum(1)[c["labels"] >= 0], -1, 1))
            sn = np.median(ang) / math.sqrt(2 * math.log(2))
            check(abs(sn / S.SIGMA_N - 1) <= 0.05, f"{cid}: normal noise {math.degrees(sn):.2f} deg, want 3")


def test_cap_removes_one_side():
    c = cases.make("G3")
    surf = c["labels"] == 0
    P = c["points"][surf]
    proj = P[:, :2] @ c["cap_dir"][:2]
    # a full cylinder side projects to [-1, 1]; the cap removes the top 20 % of the points along cap_dir
    check(proj.max() < 0.9, f"cap not applied: max projection {proj.max():.3f}")
    check(proj.min() < -0.98, "cap removed the wrong side")


def test_ngon_polar_equation_is_exact():
    rng = np.random.default_rng(0)
    for N, th in ((8, math.radians(10)), (6, math.radians(25)), (5, 0.3)):
        p = S.Parts()
        S.sample_revolve(p, S.onion_profile, *S.ONION_Z, 0.05, rng, N=N, theta0=th)
        P, _, _, _ = p.arrays()
        rho = np.hypot(P[:, 0], P[:, 1])
        model = S.ngon_rho(np.arctan2(P[:, 1], P[:, 0]), S.onion_profile(P[:, 2]), N, th)
        check(np.max(np.abs(rho - model)) < 1e-9, f"N={N}: polar equation error {np.max(np.abs(rho - model)):.2e}")


def test_missing_facets_are_missing():
    c = cases.make("G5b")
    labs = set(np.unique(c["labels"]).tolist())
    check(not ({3, 4, 5} & labs), f"G5b still has facets {sorted({3, 4, 5} & labs)}")
    c = cases.make("B8")
    check(not ({105, 106, 107} & set(np.unique(c["labels"]).tolist())), "B8 still has the missing bars")


def test_silhouette_rays_graze_the_outline():
    rng = np.random.default_rng(1)
    for N, th in ((8, math.radians(10)), (0, 0.0)):
        rays = S.ngon_slice_rays(S.onion_profile, N, th, [0.5, 2.0, 3.5], np.radians(np.arange(0, 360, 45)), 25.0, 0.0, rng)
        for o, nu, z in zip(rays["o"], rays["nu"], rays["z"]):
            R = S.onion_profile(np.array([z]))[0]
            ang = th + 2 * math.pi * np.arange(N) / N if N else np.linspace(0, 2 * math.pi, 720, endpoint=False)
            V = np.column_stack([R * np.cos(ang), R * np.sin(ang)])
            s = (V - o[:2]) @ nu[:2]
            check(abs(s.max()) < 1e-6, f"N={N}: ray does not touch the outline ({s.max():.2e})")


def test_b10_depth_maps():
    c = cases.make("B10")
    z = c["z_true"]
    on = np.isfinite(z)
    check(on.mean() > 0.2, "wall covers too little of the image")
    check(abs(np.nanmedian(c["depth"]["mvs"] - z)) < 0.002, "MVS depth must be unbiased")
    bow = np.nanmax(np.abs(c["depth"]["learned"] - z * 1.0)) / np.nanmedian(z)
    check(bow > 0.01, f"learned depth must carry the scale error and bowing (max rel error {bow:.4f})")


def test_registry_is_complete():
    want = ["G1", "G2", "G3", "G4", "G5", "G5b", "G6", "G7", "G8", "G9", "G10",
            "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B9"]
    for cid in want:
        check(cid in cases.CASES, f"{cid} missing from the registry")
    pending = []
    for cid, (title, fn, owner, stage) in cases.CASES.items():
        check(callable(fn) and owner and stage in range(1, 10), f"{cid}: bad registry row")
        first = owner.split()[0]
        if first.startswith("tests/"):
            check((ROOT / first).exists(), f"{cid}: owner {first} does not exist")
        if stage not in ASSERTED_STAGES:
            pending.append(f"{cid} (stage {stage}: {owner})")
    print("   pending, generated and checked here only:", "; ".join(pending))


if __name__ == "__main__":
    run(dict(globals()), "udecomp synthetic generator")
