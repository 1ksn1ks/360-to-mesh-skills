#!/usr/bin/env python3
"""Spec 015: missing volumes proposed from views (research note sections 8 and 17.4).

    python tests/test_udecomp_volumes.py          # numpy + scipy only

V1: a prism with points (G1) and a second box with no points at all, photographed against a sky.
Known-good: from 12 ring views the unexplained outline is seen in >= 3 views >= 30 deg apart; the triangulated box
is fitted to the outlines and accepted by the relative-gain stop and the free-space check, every face within the
outline accuracy of the truth.
Known-bad: the same box in only 2 views is refused; in 3 views spread over 20 deg it is refused; a scene whose
outlines are all explained proposes nothing.
Research note: docs/research/universal-decomposition.md
"""
import numpy as np

from udecomp_testlib import check, run
from udecomp import cases, mdl, render as RD, views as VW, volumes as VL

SB = 0.01
CENTER, RADIUS = [2.0, 0.3, 1.2], 4.2


def _setup(cams, boxes=None):
    cl = cases.make("V1")
    gt = cl["gt"]
    models = cases.box_models(gt)
    colours = [b["colour"] for b in gt["boxes"]]
    h = RD.scene_spacing(models, cams)
    photos = [RD.photograph(models, colours, c, h, rng=np.random.default_rng(i))[0] for i, c in enumerate(cams)]
    scene_models = [models[0]] if boxes is None else boxes
    ev = RD.observe_images(photos, cams, cl["points"], SB, 0.02)
    scene = RD.render_scene(scene_models, cams, SB)
    keep = cl["labels"] >= 0
    data = mdl.prepare(cl["points"][keep], cl["sigma"][keep])
    out = VL.propose(scene_models, ev, cl["points"], cl["sigma"], SB, data["R"], data["L_out"], 0.02, scene=scene)
    return out, models


def _face_bound(cams, c):
    """Face accuracy of a box fitted to outlines: 3 sigma-bar of point noise behind the hit mask, half a pixel of
    contour quantisation and one refinement step (one pixel) at the volume's median depth."""
    z = float(np.median([np.linalg.norm(cm["C"] - c) for cm in cams]))
    px = z / cams[0]["f"]
    return 3 * SB + 1.5 * px


def test_box_accepted_from_12_views():
    cams = VW.ring_cameras(CENTER, RADIUS, n=12)
    out, models = _setup(cams)
    check(len(out["accepted"]) == 1, f"one volume accepted, got {len(out['accepted'])}; refused "
                                     f"{[r['reason'] for r in out['refused']]}")
    a = out["accepted"][0]
    b, t = a["model"], models[1]
    check(a["views"] >= 3, f"seen in >= 3 views, got {a['views']}")
    check(a["gain_bits"] > a["need_bits"], "passes the relative-gain stop")
    tol = _face_bound(cams, t.c)
    # the axes may be permuted or flipped: compare world-space extents
    def extent(m):
        s = np.array([[i, j, k] for i in (-.5, .5) for j in (-.5, .5) for k in (-.5, .5)])
        C = m.c + (s * m.size) @ m.A.T
        return C.min(0), C.max(0)
    (blo, bhi), (tlo, thi) = extent(b), extent(t)
    err = np.max(np.abs(np.concatenate([blo - tlo, bhi - thi])))
    print(f"      box c {np.round(b.c, 3)} size {np.round(b.size, 3)}; truth c {t.c} size {t.size}; "
          f"worst face {err:.3f} m (bound {tol:.3f}); gain {a['gain_bits']:.0f} > need {a['need_bits']:.0f} bits")
    check(err <= tol, f"every face within {tol:.3f} m of the truth, worst {err:.3f}")


def _ring72(idx):
    cams = VW.ring_cameras(CENTER, RADIUS, n=72, elevations=(25.0,))
    return [cams[i] for i in idx]


def test_two_views_refused():
    cams = _ring72([0, 18])                      # 90 deg apart, both see the box
    out, _ = _setup(cams)
    print(f"      refused: {[r['reason'] for r in out['refused']]}")
    check(not out["accepted"], "a volume seen in 2 views is never accepted")


def test_close_views_refused():
    cams = _ring72([0, 2, 4])                    # 3 views over 20 deg (5 deg ring steps)
    out, _ = _setup(cams)
    reasons = [r["reason"] for r in out["refused"]]
    print(f"      refused: {reasons}")
    check(not out["accepted"], "3 views within 20 deg never triangulate a volume")
    check(any("apart" in s or "views (<" in s or "no voxel" in s for s in reasons),
          f"refused for view count or spread, got {reasons}")


def test_explained_scene_proposes_nothing():
    cams = VW.ring_cameras(CENTER, RADIUS, n=12)
    cl = cases.make("V1")
    out, _ = _setup(cams, boxes=cases.box_models(cl["gt"]))
    check(not out["accepted"], f"both boxes in the scene: nothing to add, got {len(out['accepted'])}")


if __name__ == "__main__":
    run(dict(globals()), "udecomp missing volumes from views (Spec 015)")
