#!/usr/bin/env python3
"""Specs 015-016: recess and opening repair (research note sections 8, 17.4 and 18.4).

    python tests/test_udecomp_recess.py          # numpy + scipy only

W2: a 2.4 x 0.6 x 3 m pier with a 1.2 x 1.6 m mouth (x in [-0.6, 0.6], z in [0.5, 2.1]) on its front face.
Known-good: the 0.30 m niche is cut by one extrusion (outline and depth within the derived bounds), through repair
and through the whole pipeline, where the niche's floor and side parts are merged into the wall by MDL; the
opening, photographed against a sky, is cut through the wall from the free space seen through it.
Spec 016 (section 18): the same niche in a 6 m wall is cut, because rule 3 takes its 2 % margin on the data the cut
recodes, not on the whole wall (Spec 015 refused it); W3, a niche in a cylinder of radius 1.2 m, is cut over its whole
mouth (no skin of wall left over the middle) with its floor within 3 sigma-bar.
Known-bad: a flat wall, a data hole with nothing behind it, and a data hole with floaters behind it (half the surface
density, spread through the wall's depth: no floor) get no cutter; the same for the plain cylinder and a data hole in it.
Research note: docs/research/universal-decomposition.md
"""
import numpy as np

from udecomp_testlib import check, run
from udecomp import cases, mdl, pipeline, render as RD, repair as RP, synth as S, views as VW
from udecomp.models import Difference, Extrusion, Prism

SB = S.SIGMA
H = S.H
EDGE_TOL = 2 * H + 3 * SB      # outline: raster stairs and simplification (<= 2 h at the chosen tolerance) plus the
                               # 3 sigma-bar offset the cutter is grown by
DEPTH_TOL = 3 * SB             # depth: the median of the negated residuals, noise sigma along the normal


def _repair(variant, case="W2"):
    cl = cases.make(case, variant=variant)
    if case == "W3":
        wall = cases.curved_model(cl["gt"])
    else:
        size = cl["gt"]["size"]
        wall = Prism([0, 0, size[2] / 2], size, np.eye(3))
    data = mdl.prepare(cl["points"], cl["sigma"])
    part = {"points": cl["points"], "normals": cl["normals"], "sigma": cl["sigma"], "sigma_n": cl["sigma_n"]}
    return RP.repair(wall, part, SB, data["R"], data["L_out"]), cl


def _cutters(out):
    return [c for nd in out["nodes"] if isinstance(nd["model"], Difference) for c in nd["model"].cutters]


def _world_box(ct):
    """World-space extents of an extrusion cutter (its outline swept over its length)."""
    V = ct.outline
    base = ct.o + V[:, :1] * ct.u + V[:, 1:2] * ct.v
    C = np.concatenate([base, base + ct.L * ct.t])
    return C.min(0), C.max(0)


def _check_mouth(ct, gt, label):
    lo, hi = _world_box(ct)
    (x0, x1), (z0, z1) = gt["mouth_x"], gt["mouth_z"]
    err = max(abs(lo[0] - x0), abs(hi[0] - x1), abs(lo[2] - z0), abs(hi[2] - z1))
    print(f"      {label}: x {lo[0]:.3f}..{hi[0]:.3f}, z {lo[2]:.3f}..{hi[2]:.3f}, y {lo[1]:.3f}..{hi[1]:.3f}; "
          f"worst edge {err:.3f} m (bound {EDGE_TOL:.3f}), {len(ct.outline)} vertices")
    check(err <= EDGE_TOL, f"{label}: every mouth edge within {EDGE_TOL:.3f} m, worst {err:.3f}")
    return lo, hi


def test_recess_cut():
    out, cl = _repair("recess")
    acts = [lg["action"] for lg in out["log"]]
    check("recess" in acts, f"a recess action, got {acts}")
    cuts = _cutters(out)
    check(len(cuts) == 1, f"one cutter, got {len(cuts)}")
    ct = cuts[0]
    check(isinstance(ct, Extrusion) and abs(ct.t @ np.array([0, 1.0, 0])) > 0.999, "cut along the face normal")
    _check_mouth(ct, cl["gt"], "recess")
    depth = ct.L - RP.CUT_MARGIN * SB                     # the cutter starts 3 sigma-bar outside the face
    print(f"      depth {depth:.3f} m (truth {cl['gt']['depth']}, bound {DEPTH_TOL:.3f})")
    check(abs(depth - cl["gt"]["depth"]) <= DEPTH_TOL, f"depth {depth:.3f} within {DEPTH_TOL:.3f} of 0.30")


def test_wide_wall_cut_by_gain_on_recoded_data():
    """Section 18.1 item 1: Spec 015 refused this niche (it saves 1.1 % of the wall); the margin is now 2 % of the
    data the cut recodes."""
    out, cl = _repair("wide")
    cuts = _cutters(out)
    rec = [r for r in out["recess"] if "need_bits" in r]
    check(rec, f"a rule-3 record, got {out['recess']}")
    r = rec[0]
    print(f"      saves {r['saved_bits']:.0f} bits, needs {r['need_bits']:.0f} (2 % of the recoded data; 2 % of the "
          f"whole wall would be {r['need_node_bits']:.0f})")
    check(r["need_bits"] < r["saved_bits"] < r["need_node_bits"], "passes on the recoded data, below 2 % of the wall")
    check(len(cuts) == 1, f"one cutter in the 6 m wall, got {len(cuts)}")
    _check_mouth(cuts[0], cl["gt"], "wide wall")
    depth = cuts[0].L - RP.CUT_MARGIN * SB
    check(abs(depth - cl["gt"]["depth"]) <= DEPTH_TOL, f"depth {depth:.3f} within {DEPTH_TOL:.3f} of 0.30")


def test_flat_wall_and_data_holes_get_nothing():
    for v in ("flat", "hole", "floaters"):
        out, _ = _repair(v)
        check(not _cutters(out) and not [r for r in out["recess"] if r.get("kept")],
              f"{v}: no cutter and no proposal, got {out['recess']}")


def test_floaters_are_no_floor():
    """Section 18.3: scattered floaters behind a data hole are not a surface (< 3 neighbours within 2 h), so they
    are no data behind. Without the surface rule they would flag a majority of the mouth."""
    cl = cases.make("W2", variant="floaters")
    size = cl["gt"]["size"]
    wall = Prism([0, 0, size[2] / 2], size, np.eye(3))
    data = mdl.prepare(cl["points"], cl["sigma"])
    props = RP.recess_proposals(wall, data["h"], SB, cl["points"], cl["sigma"])
    keep = RP.SURF_MIN
    try:
        RP.SURF_MIN = 0                                   # the rule off: every point behind counts
        loose = RP.recess_proposals(wall, data["h"], SB, cl["points"], cl["sigma"])
    finally:
        RP.SURF_MIN = keep
    print(f"      floaters: {int((cl['labels'] == -2).sum())} points; proposals with the surface rule {len(props)}, "
          f"without it {[(r['kind'], round(r['area'], 2)) for r in loose]}")
    check(not props, "no proposal from floaters")
    check(loose, "the case is meaningful: without the surface rule the floaters make a proposal")


def test_curved_niche_opens_the_whole_mouth():
    """Section 18.1 item 7: the cutter starts at the outermost mouth sample, so no skin of wall is left over the
    middle of a niche in a convex face, and the floor is measured along the cutter's own axis."""
    out, cl = _repair("recess", case="W3")
    gt = cl["gt"]
    cuts = _cutters(out)
    check(len(cuts) == 1, f"one cutter, got {len(cuts)}; log {out['log']}, recess {out['recess']}")
    ct = cuts[0]
    m = [nd["model"] for nd in out["nodes"] if isinstance(nd["model"], Difference)][0]
    r = gt["radius"]
    xs = np.linspace(gt["mouth_x"][0] + 0.05, gt["mouth_x"][1] - 0.05, 9)
    zs = np.linspace(gt["mouth_z"][0] + 0.05, gt["mouth_z"][1] - 0.05, 9)
    X, Z = np.meshgrid(xs, zs)
    Y = -np.sqrt(r * r - X ** 2) + 0.002                  # 2 mm inside the true face, across the mouth
    sd = m.sdf(np.column_stack([X.ravel(), Y.ravel(), Z.ravel()]))
    print(f"      mouth: {int((sd > 0).sum())}/{len(sd)} points just inside the face are open (min sd {sd.min():.4f})")
    check((sd > 0).all(), f"a skin of wall is left over the mouth: {int((sd <= 0).sum())} closed points")
    lo, hi = _world_box(ct)
    (x0, x1), (z0, z1) = gt["mouth_x"], gt["mouth_z"]
    err = max(abs(lo[0] - x0), abs(hi[0] - x1), abs(lo[2] - z0), abs(hi[2] - z1))
    floor = float((ct.o + ct.L * ct.t)[1])
    print(f"      curved: x {lo[0]:.3f}..{hi[0]:.3f}, z {lo[2]:.3f}..{hi[2]:.3f}; worst edge {err:.3f} (bound "
          f"{EDGE_TOL:.3f}); floor y {floor:.3f} (truth {gt['floor_y']:.3f}, bound {DEPTH_TOL:.3f})")
    check(err <= EDGE_TOL, f"every mouth edge within {EDGE_TOL:.3f} m, worst {err:.3f}")
    check(abs(floor - gt["floor_y"]) <= DEPTH_TOL, f"floor {floor:.3f} within {DEPTH_TOL:.3f} of {gt['floor_y']:.3f}")


def test_curved_flat_and_hole_get_nothing():
    for v in ("flat", "hole"):
        out, _ = _repair(v, case="W3")
        check(not _cutters(out) and not [r for r in out["recess"] if r.get("kept")],
              f"W3 {v}: no cutter and no proposal, got {out['recess']}")


def test_pipeline_merges_floor_and_cuts():
    cl = cases.make("W2", variant="recess")
    out = pipeline.run(cl)
    check(not out["errors"], f"card errors {out['errors']}")
    cut = [p for p in out["parts"] if p["kind"] == "cutter"]
    base = [p for p in out["parts"] if p["kind"] != "cutter"]
    joins = [(j["a"], j["b"], j["op"]) for j in out["card"]["joins"]]
    print(f"      parts {[(p['id'], p['model'].family) for p in out['parts']]}, joins {joins}")
    check(len(cut) == 1 and len(base) == 1, f"one wall and one cutter, got {len(base)} + {len(cut)}")
    check(joins == [(base[0]["id"], cut[0]["id"], "subtract")], f"one subtract join, got {joins}")
    absorbed = [r for r in out["recess"] if r.get("absorbed") and r["kept"]]
    check(absorbed, "the niche's floor and side parts are merged into the wall by MDL")
    _check_mouth(cut[0]["model"], cl["gt"], "pipeline recess")


def _photographs(cl, W=320, H_=240):
    truth = cases.recess_wall_model(cl["gt"])
    cams = VW.ring_cameras([0, 0, 1.5], 2.2, n=12, elevations=(5.0, 12.0), W=W, H=H_)
    h = RD.scene_spacing([truth], cams)
    photos = [RD.photograph([truth], [(0.7, 0.6, 0.5)], c, h, rng=np.random.default_rng(i))[0]
              for i, c in enumerate(cams)]
    return RD.observe_images(photos, cams, cl["points"], SB, 2 * SB)


def test_opening_cut_from_photographs():
    cl = cases.make("W2", variant="opening")
    out = pipeline.run(cl, evidence=_photographs(cl))
    check(not out["errors"], f"card errors {out['errors']}")
    cut = [p for p in out["parts"] if p["kind"] == "cutter"]
    check(len(cut) == 1, f"one cutter, got {[(p['id'], p['kind']) for p in out['parts']]}")
    lo, hi = _check_mouth(cut[0]["model"], cl["gt"], "opening")
    sy = cl["gt"]["size"][1]
    check(lo[1] <= -sy / 2 and hi[1] >= sy / 2, f"the cutter goes through the wall: y {lo[1]:.3f}..{hi[1]:.3f}")
    check(not out["volumes"]["accepted"], "no volume added: every outline is explained")


if __name__ == "__main__":
    run(dict(globals()), "udecomp recess and opening repair (Specs 015-016)")
