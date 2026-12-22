#!/usr/bin/env python3
"""Spec 015: recess and opening repair (research note sections 8 and 17.4).

    python tests/test_udecomp_recess.py          # numpy + scipy only

W2: a 2.4 x 0.6 x 3 m pier with a 1.2 x 1.6 m mouth (x in [-0.6, 0.6], z in [0.5, 2.1]) on its front face.
Known-good: the 0.30 m niche is cut by one extrusion (outline and depth within the derived bounds), through repair
and through the whole pipeline, where the niche's floor and side parts are merged into the wall by MDL; the
opening, photographed against a sky, is cut through the wall from the free space seen through it.
Known-bad: the same niche in a 6 m wall is proposed but refused by the relative-gain stop (it saves < 2 % of the
wall's bits); a flat wall and a data hole with nothing behind it get no cutter.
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


def _repair(variant):
    cl = cases.make("W2", variant=variant)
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


def test_wide_wall_refused_by_relative_gain():
    out, _ = _repair("wide")
    check(not _cutters(out), "no cutter in the 6 m wall")
    kept = [r for r in out["recess"] if r.get("kept")]
    refused = [r for r in out["recess"] if r.get("refused")]
    check(kept and refused, f"proposed, then refused by rule 3: {out['recess']}")
    r = refused[0]
    print(f"      saves {r['saved_bits']:.0f} bits, needs {r['need_bits']:.0f} (2 % of the wall)")
    check(0 < r["saved_bits"] < r["need_bits"], "a real gain, below 2 % of the node")


def test_flat_wall_and_data_hole_get_nothing():
    for v in ("flat", "hole"):
        out, _ = _repair(v)
        check(not _cutters(out) and not out["recess"], f"{v}: no cutter and no proposal, got {out['recess']}")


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
    run(dict(globals()), "udecomp recess and opening repair (Spec 015)")
