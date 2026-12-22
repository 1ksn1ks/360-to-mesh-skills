#!/usr/bin/env python3
"""Spec 015: the per-part renderer and evidence from photographs (research note section 17.4).

    python tests/test_udecomp_render.py          # numpy + scipy only

Known-good: O1 (two boxes, the far one partly hidden): the near box owns the occluding contour, the far box's
hidden silhouette belongs to nobody, and attributed photograph evidence follows the true owners; G1 photographed
against a sky: free space only on true background, the observed contour within the noise bound of the true
contour, crease edges found; MDL with photograph evidence selects the prism; the view subset keeps 150-300 of 1000
frames with even coverage, and all of 40 with the shortfall reported; fx != fy frames project exactly.
Known-bad: a view without sky has no free space; a far-box sample inside the near box is never given to the far box.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np
from scipy import ndimage

from udecomp_testlib import check, run
from udecomp import cases, fit, mdl, render as RD, views as VW
from udecomp.models import unit

SB = 0.01


def ring(center, radius, n=12, W=640, H=480):
    return VW.ring_cameras(center, radius, n=n, W=W, H=H)


def contour_bound(cam, z):
    """Observed contour accuracy: 3 sigma of point noise at depth z plus half a pixel of quantisation."""
    return 3 * SB * cam["f"] / z + 0.5


def test_cams_from_frames_keep_fx_fy():
    R = VW.look_at([0, -10, 2], [0, 0, 1])
    fr = {"C": np.array([0, -10, 2.0]), "R": R.T, "fx": 1200.0, "fy": 1000.0, "cx": 800.0, "cy": 600.0,
          "w": 1600, "h": 1200}
    cam = RD.cams_from_frames([fr], scale=2)[0]
    X = np.array([[0.5, 0.0, 1.3], [-1.0, 1.0, 0.2]])
    Xc = (X - fr["C"]) @ R.T
    u, v, _ = VW.project(cam, X)
    check(np.allclose(u, (1200 * Xc[:, 0] / Xc[:, 2] + 800) / 2) and np.allclose(v, (1000 * Xc[:, 1] / Xc[:, 2] + 600) / 2),
          "fx / fy projection at scale 2 is wrong")
    check(cam["W"] == 800 and cam["H"] == 600, f"working size {cam['W']} x {cam['H']}")
    check(RD.working_scale(8000, 6000) == 8 and RD.working_scale(1024, 768) == 1, "working scale")


def _sphere_frames(n, center, dist):
    k = np.arange(n) + 0.5
    phi = np.arccos(1 - k / n)                         # upper hemisphere, Fibonacci spiral
    th = math.pi * (1 + 5 ** 0.5) * k
    D = np.column_stack([np.sin(phi) * np.cos(th), np.sin(phi) * np.sin(th), np.cos(phi)])
    out = []
    for d in D:
        C = center + dist * d
        up = (0, 0, 1.0) if abs(d[2]) < 0.99 else (0, 1.0, 0)
        R = VW.look_at(C, center, up)
        out.append({"C": C, "R": R.T, "fx": 500.0, "fy": 500.0, "cx": 320.0, "cy": 240.0, "w": 640, "h": 480})
    return out, D


def _cover(D, K):
    """Largest angle from any direction in D to its nearest kept direction (degrees)."""
    return math.degrees(math.acos(float(np.clip((D @ K.T).max(1).min(), -1, 1))))


def test_view_subset_150_to_300():
    c = np.array([0, 0, 1.0])
    fr, D = _sphere_frames(1000, c, 20.0)
    cams = RD.cams_from_frames(fr)
    keep, info = RD.select_subset(cams, c, 3.0)
    check(RD.SUBSET_MIN <= len(keep) <= RD.SUBSET_MAX, f"kept {len(keep)} of 1000")
    # farthest-point selection covers within 2 x the optimal k-centre radius; the optimum is at most the hexagonal
    # covering radius of k points on the hemisphere, r = sqrt(2 A / (3 sqrt(3) k)), A = 2 pi
    r_hex = math.degrees(math.sqrt(2 * 2 * math.pi / (3 * math.sqrt(3) * len(keep))))
    rnd = np.random.default_rng(0).choice(len(D), len(keep), replace=False)
    check(_cover(D, D[keep]) <= 2 * r_hex, f"covering radius {_cover(D, D[keep]):.2f} deg > 2 x {r_hex:.2f}")
    print(f"   subset: {len(keep)} of 1000, covering radius {_cover(D, D[keep]):.2f} deg (random {_cover(D, D[rnd]):.2f},"
          f" hexagonal bound {r_hex:.2f})")
    fr40, _ = _sphere_frames(40, c, 20.0)
    keep, info = RD.select_subset(RD.cams_from_frames(fr40), c, 3.0)
    check(len(keep) == 40 and info["below_min"], f"40 frames: kept {len(keep)}, info {info}")
    away = [dict(f, C=f["C"], R=VW.look_at(f["C"], 2 * f["C"] - c).T) for f in fr40]   # looking away
    keep, info = RD.select_subset(RD.cams_from_frames(away), c, 3.0)
    check(len(keep) == 0 and info["usable"] == 0, "frames looking away must not be kept")


def test_occlusion_attribution():
    cl = cases.make("O1")
    gt = cl["gt"]
    models = cases.box_models(gt)
    cams = ring([0.45, 1.5, 1.5], 3.3, n=12)
    cam = min(cams, key=lambda c: c["C"][1])             # the camera on the -y side: far box partly hidden
    h = RD.scene_spacing(models, [cam])
    vw = RD.render_view(models, cam, SB, h)
    near, far = 0, 1
    own_far, _, _ = RD.part_layer(models[far], cam, h, np.random.default_rng(1))
    full_far = own_far & ~ndimage.binary_erosion(own_far)
    hidden = full_far & (vw["id"] == near)
    check(hidden.sum() > 50, f"scene has too little occlusion ({hidden.sum()} px)")
    cf = vw["contours"][far]
    far_pix = np.zeros(hidden.shape, bool)
    for key in ("sil", "occ", "seam"):
        far_pix[cf[key]] = True
    check(not (far_pix & hidden).any(), f"{int((far_pix & hidden).sum())} hidden far-box contour px attributed to it")
    occ_near = np.zeros(hidden.shape, bool)
    occ_near[vw["contours"][near]["occ"]] = True
    adj = ndimage.binary_dilation(vw["id"] == far) & occ_near
    check(adj.sum() > 30, f"near box owns only {adj.sum()} occluding px next to the far box")
    check(len(cf["occ"][0]) == 0, "the far box cannot occlude the near box from this camera")

    # photograph evidence, attributed: no far-box sample deep inside the near box
    img, truth = RD.photograph(models, [b["colour"] for b in gt["boxes"]], cam, h)
    ev = RD.observe_images([img], [cam], cl["points"], SB, cases.S.H)
    per, unex = RD.attribute(ev, {"views": [vw]}, h=0.02, n_parts=2)
    near_core = ndimage.binary_erosion(truth["id"] == near, iterations=4)
    for k, name in ((near, "near"), (far, "far")):
        e = per[k][0]
        es = e["edge_sparse"]
        if len(es):
            iv, iu = np.floor(es[:, 1]).astype(int), np.floor(es[:, 0]).astype(int)
            if k == far:
                check(not near_core[iv, iu].any(), f"far box given {int(near_core[iv, iu].sum())} edges inside the near box")
        bv, bu = e["bnd_pix"]
        check(len(bv) > 20, f"{name} box got only {len(bv)} contour samples")
        tid = truth["id"]
        d_own = ndimage.distance_transform_edt(tid != k)[bv, bu]
        check(np.mean(d_own <= contour_bound(cam, 10.0)) >= 0.99,
              f"{name} box contour samples off their true owner: {np.mean(d_own > 3):.3f}")
    eocc = ndimage.binary_dilation(occ_near, iterations=2)
    es = ev[0]["edge_sparse"]
    iv, iu = np.floor(es[:, 1]).astype(int), np.floor(es[:, 0]).astype(int)
    on = eocc[iv, iu]
    n_near = sum(1 for p in per[near][0]["edge_sparse"] if eocc[int(p[1]), int(p[0])])
    check(on.sum() >= 10 and n_near >= 0.9 * on.sum(),
          f"occluding-contour edges: {n_near} of {int(on.sum())} given to the near box")


def _g1_scene(n=12):
    cl = cases.make("G1")
    box = cases.box_model([4.0, 3.0, 2.5], (0, 0, 0), math.radians(17.0))
    cams = ring([0, 0, 1.25], 3.2, n=n)
    h = RD.scene_spacing([box], cams)
    photos = [RD.photograph([box], [(0.70, 0.55, 0.40)], c, h, rng=np.random.default_rng(i)) for i, c in enumerate(cams)]
    ev = RD.observe_images([p[0] for p in photos], cams, cl["points"], SB, cases.S.H)
    return cl, box, cams, h, photos, ev


def test_g1_photograph_evidence():
    cl, box, cams, h, photos, ev = _g1_scene()
    X, N1, N2 = box.creases(2 * SB)
    found = tot = 0
    for (img, truth), e, cam in zip(photos, ev, cams):
        obj = truth["id"] >= 0
        check(e["sky"], "sky model rejected in a view with sky")
        check(not (e["free"] & obj).any(), f"{int((e['free'] & obj).sum())} free pixels on the object")
        check(e["free"][~obj].mean() > 0.95, f"only {e['free'][~obj].mean():.3f} of the background is free")
        tb = obj & ~ndimage.binary_erosion(obj)
        d = ndimage.distance_transform_edt(~tb)
        bv, bu = e["bnd_pix"]
        z = float(np.linalg.norm(cam["C"] - [0, 0, 1.25]))
        frac = np.mean(d[bv, bu] <= contour_bound(cam, z))
        check(frac >= 0.99, f"observed contour: {frac:.3f} within {contour_bound(cam, z):.2f} px of the truth")
        vis, u, v = VW.visible_creases(cam, X, N1, N2, np.where(np.isfinite(truth["depth"]), truth["depth"], np.inf),
                                       3 * SB)
        if vis.any() and e["edge_tree"] is not None:
            dd, _ = e["edge_tree"].query(np.column_stack([u[vis], v[vis]]))
            found += int((dd <= 3 * VW.SIGMA_PX).sum())
            tot += int(vis.sum())
    check(tot > 0 and found / tot >= 0.9, f"crease edges found for {found}/{tot} visible crease samples")
    print(f"   G1 photographs: crease edges {found / tot:.3f}, edge threshold {RD.EDGE_K:.2f} sigma_g")


def test_no_sky_no_free_space():
    img = np.full((120, 160, 3), 0.5)
    hit = np.ones((120, 160), bool)
    sky, g = RD.sky_mask(img, hit)
    check(sky is None and g is None, "a view whose top band is all data must have no sky model")
    hit[:, :] = False
    hit[:20] = True                                       # top band mostly object (more than half)
    sky, _ = RD.sky_mask(img, hit)
    check(sky is None, "a top band with less than half depth-less pixels must give no sky model")


def test_mdl_with_photograph_evidence_selects_prism():
    cl, box, cams, h, photos, ev = _g1_scene(n=8)
    V = VW.select_views([e["cam"] for e in ev], np.array([0, 0, 1.25]))
    ev = [e for e in ev if any(e["cam"] is c for c in V)]
    keep = cl["labels"] >= 0
    data = mdl.prepare(cl["points"][keep], cl["sigma"][keep])
    cand = fit.candidates(cl["points"][keep], cl["normals"][keep], cl["sigma"][keep], cl["sigma_n"][keep], SB)
    scores = mdl.candidate_scores(cand["models"], data, ev)
    sel = mdl.select(scores)
    best = sel["best"]
    check(best is not None and best["family"] == "prism", f"selected {best and best['family']}")
    for s in scores:
        check(all(math.isfinite(s[k]) for k in ("L_sil", "L_free", "L_crease")), f"{s['family']}: non-finite terms")
    fam = {s["family"]: round(s["total"]) for s in scores}
    print(f"   G1 with photograph evidence: {fam}; prism L_sil {best['L_sil']:.0f}, L_crease {best['L_crease']:.0f}")


if __name__ == "__main__":
    run(dict(globals()), "udecomp per-part renderer (Spec 015)")
