#!/usr/bin/env python3
"""Spec 013 step 2: repeated children lock their parent plane or axis (research note sections 14.4 and 15.3).

    python tests/test_parent_lock.py

A wall seen only as a thin noisy band, with a row of 8 frames on it, snaps to the frames' contact plane within
0.5 deg and 1 cm, closer than its own free fit, and MDL keeps the lock. The same frames 0.5 m in front of the wall
(a fence) or turned 10 deg off it leave the wall where it was. A rotational array locks a revolve's axis, and an
array on another axis does not. Parts come from segmentation; labels are read only to score. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import math

import numpy as np

from udecomp_testlib import angle_between, check, deg, run
from udecomp import cases, coplanar, fit, group, kinematic, mdl, models as M, segment as SG

ANGLE_DEG = 0.5        # section 15.4
OFFSET_M = 0.01


def wall_scene(variant):
    c = cases.make("W1", variant=variant)
    s = SG.segment(c["points"], c["normals"], c["sigma"], c["sigma_n"])
    parts, _ = group.assemble(c, s)
    sb = float(np.median(c["sigma"]))
    tau = kinematic.TAU_FACTOR * float(np.median(c["sigma_n"]))
    ext = np.maximum(np.ptp(c["points"], 0), 2 * sb)
    R, Lo = float(np.linalg.norm(ext)), float(np.sum(np.log2(ext / sb)))
    arrays = group.find_arrays(parts, sb, tau, R=R, L_out=Lo)
    T = c["labels"]
    wi = int(np.argmax([np.mean(T[p["index"]] == 0) for p in parts]))
    wall = parts[wi]
    check(np.mean(T[wall["index"]] == 0) >= 0.95, f"{variant}: no clean wall part")
    sb_part = float(np.median(wall["sigma"]))          # fit at the part's own noise, price in the scene's units
    cand = fit.candidates(wall["points"], wall["normals"], wall["sigma"], wall["sigma_n"], sb_part)
    data = mdl.prepare(wall["points"], wall["sigma"], sigma_bar=sb, R=R, L_out=Lo)
    best = mdl.select(mdl.candidate_scores(cand["models"], data))["best"]
    return c, wall, data, best["model"], arrays, tau


def model_face(model, tau, sb):
    """The model's own face facing -y: plane through its surface samples there (n . x = d, n toward -y)."""
    X, Nn = model.sample(sb, np.random.default_rng(0))
    sel = Nn @ np.array([0.0, -1.0, 0.0]) >= math.cos(tau)
    q = X[sel].mean(0)
    n = np.linalg.svd(X[sel] - q, full_matrices=False)[2][2]
    n = n if n[1] < 0 else -n
    return n, float(n @ q)


def plane_error(n, d, gt):
    t = np.asarray(gt["wall_normal"], float)
    return deg(angle_between(n, t)), abs(d - gt["wall_offset"])


def test_wall_locks_to_frame_row():
    c, wall, data, model, arrays, tau = wall_scene("good")
    rows = [a for a in arrays if a["kind"] == "translate" and len(a["members"]) >= 6]
    check(len(rows) == 1, f"expected one row of frames, got {[(a['kind'], len(a['members'])) for a in arrays]}")
    r = coplanar.lock_parent(model, wall, data, rows[0], tau)
    check(r["locked"], f"lock refused: {r['why']}")
    check(r["dl_locked"] < r["dl_free"], "lock kept without a DL gain")
    free = plane_error(*model_face(model, tau, data["sigma_bar"]), c["gt"])
    lock = plane_error(*model_face(r["model"], tau, data["sigma_bar"]), c["gt"])
    check(lock[0] <= ANGLE_DEG and lock[1] <= OFFSET_M, f"locked wall {lock[0]:.3f} deg, {100 * lock[1]:.2f} cm off")
    check(lock[0] < free[0], f"lock no better than the free fit: {lock[0]:.3f} vs {free[0]:.3f} deg")
    sup = r["support"]
    check(abs(float(sup["normal"] @ rows[0]["array"].g)) < 1e-9, "support plane does not hold the row")


def test_fence_does_not_move_wall():
    c, wall, data, model, arrays, tau = wall_scene("fence")
    check(arrays, "fence: the frame row was not found")
    for a in arrays:
        r = coplanar.lock_parent(model, wall, data, a, tau)
        check(not r["locked"] and r["model"] is model, f"fence moved the wall: {r['why']}")


def test_tilted_row_does_not_tilt_wall():
    c, wall, data, model, arrays, tau = wall_scene("tilt")
    check(arrays, "tilt: the frame row was not found")
    for a in arrays:
        r = coplanar.lock_parent(model, wall, data, a, tau)
        check(not r["locked"] and r["model"] is model, f"tilted row moved the wall: {r['why']}")


def _ring(axis_point):
    pillar = M.Prism(np.array(axis_point, float) + [2.0, 0.0, 1.5], [0.3, 0.3, 3.0], np.eye(3))
    return {"array": M.Array(pillar, 12, axis_point=axis_point, axis_dir=[0, 0, 1.0], angle=2 * math.pi / 12),
            "kind": "rotate", "members": list(range(12))}


def test_rotational_array_locks_axis():
    c = cases.make("G3")
    sb = float(np.median(c["sigma"]))
    tau = kinematic.TAU_FACTOR * float(np.median(c["sigma_n"]))
    tilt = M.rotation([1.0, 0.0, 0.0], math.radians(2.0))
    parent = fit.fit_revolve(c["points"], c["normals"], [0.05, 0.0, 0.0], tilt @ [0.0, 0.0, 1.0], sb)
    data = mdl.prepare(c["points"], c["sigma"], sigma_bar=sb)
    part = {"points": c["points"], "normals": c["normals"]}
    r = coplanar.lock_parent(parent, part, data, _ring([0.0, 0.0, 0.0]), tau)
    check(r["locked"], f"axis lock refused: {r['why']}")
    check(deg(angle_between(r["model"].d, [0, 0, 1.0])) < 1e-6, "locked axis is not the array axis")
    bad = coplanar.lock_parent(parent, part, data, _ring([0.4, 0.0, 0.0]), tau)
    check(not bad["locked"], f"an array on another axis moved the parent: {bad['why']}")


if __name__ == "__main__":
    run(dict(globals()), "test_parent_lock")
