#!/usr/bin/env python3
"""Curved edges in pf_fit (spec 021): polyline edges and outlines of turned shapes, fitted and scored.

    python tests/test_curved_edges.py

Three generic solids photographed by an analytic ray caster (curved_testlib.py): a round shaft with an elliptic cap, a
wall with an arched opening, a disc on a horizontal axis. Each model starts off the truth, is fitted on the proof
frames and scored on frames the fit never saw, with the commands of 360-outline-fit section 4b. Known-bad: a wrong
radius and a wrong shape stay over 4 px. Research note: docs/research/thin-curved-tools.md
"""
import contextlib
import io
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OF = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
sys.path[:0] = [str(ROOT / "tests"), str(OF)]
import curved_testlib as lab  # noqa: E402
import curves  # noqa: E402
import pf_fit  # noqa: E402
from metrics_file import frames_of  # noqa: E402
from pflib import expand_edges, load_model, ModelError  # noqa: E402

EDGE_OK, MIN_SAMPLES = 4.0, 10
HEAD = "import numpy as np\nfrom curves import arch, circle, dome_profile, revolve_faces, revolve_outline\n"

SHAFT = HEAD + '''
PARAMS = {params}
VIEW_PREFIXES = ("shaft_side", "cap_outline")
SIL_Z0 = 0.0
def pose(P):
    return np.eye(3), np.array([P["cx"], P["cy"], 0.0])
def build(P):
    F = revolve_faces("shaft", [(P["r"], 0.0), (P["r"], 3.0)], sides=24) + revolve_faces("cap", dome_profile(P["r"], P["h"], 3.0, 12), sides=24)
    return F, [("shaft_rim", "eave", circle((0, 0, 3.0), P["r"]))]
def view_edges(P, C, f):
    side = revolve_outline([(P["r"], 0.3), (P["r"], 2.95)], C, n=4)
    cap = revolve_outline(dome_profile(P["r"], P["h"], 3.0), C)
    return [("shaft_side" + t, "wall_corner", p) for t, p in side] + [("cap_outline" + t, "ridge", p) for t, p in cap]
'''
SHAFT_TRUE = {"r": 2.0, "h": 1.4, "cx": 0.0, "cy": 0.0}

ARCH = HEAD + '''
PARAMS = {params}
SIL_Z0 = 0.0
def pose(P):
    return np.eye(3), np.zeros(3)
def build(P):
    c, w, z = P["cu"], P["hw"], P["zs"]
    F = [("wall_front", np.array([(-4, 0, 0), (4, 0, 0), (4, 0, 5), (-4, 0, 5)], float))]
    E = [("wall_top", "wall_top", (-4, 0, 5), (4, 0, 5)), ("jamb_l", "window", (c - w, 0, 0.3), (c - w, 0, z)),
         ("jamb_r", "window", (c + w, 0, 0.3), (c + w, 0, z)),
         ("arch_curve", "window", arch((c, 0, z), w, P["rise"]))]
    return F, E
'''
ARCH_TRUE = {"cu": 0.3, "hw": 1.2, "zs": 1.8, "rise": 1.2}

DISC = HEAD + '''
PARAMS = {params}
SIL_Z0 = -9.0
def pose(P):
    return np.eye(3), np.array([P["cx"], 0.0, P["cz"]])
def build(P):
    F = revolve_faces("disc", [(P["r"], 0.0), (P["r"], 0.3)], axis=(0, 1, 0))
    F.append(("disc_front", circle((0, 0, 0), P["r"], (0, -1, 0))[:-1]))
    return F, [("disc_edge", "window", circle((0, 0, 0), P["r"], (0, -1, 0))),
               ("hub_edge", "window", circle((0, 0, 0), P["ri"], (0, -1, 0)))]
'''
DISC_TRUE = {"cx": 0.0, "cz": 2.0, "r": 1.2, "ri": 0.6}


def shoot_shaft(s):
    s.plane([0, 0, 0], [0, 0, 1], lambda X: np.abs(X[..., :2]).max(-1) < 60, 120.0, obj=False)
    s.cylinder([0, 0, 0], [0, 0, 1], 2.0, 0.0, 3.0, lab.lambert(160))
    s.ellipsoid([0, 0, 3.0], 2.0, 1.4, lab.lambert(65))


def in_opening(X, t=ARCH_TRUE):
    u, z = X[..., 0] - t["cu"], X[..., 2]
    top = t["zs"] + t["rise"] * np.sqrt(np.clip(1 - (u / t["hw"]) ** 2, 0, 1))
    return (np.abs(u) < t["hw"]) & (z < top)


def shoot_arch(s):
    s.plane([0, 0, 0], [0, 1, 0], lambda X: (np.abs(X[..., 0]) < 4) & (X[..., 2] > 0) & (X[..., 2] < 5) & ~in_opening(X), 170.0)
    s.plane([0, 0.4, 0], [0, 1, 0], lambda X: (np.abs(X[..., 0]) < 3.9) & (X[..., 2] > 0) & (X[..., 2] < 4.9), 60.0)
    s.plane([0, 0, 0], [0, 0, 1], lambda X: np.abs(X[..., :2]).max(-1) < 60, 110.0, obj=False)


def shoot_disc(s):
    s.plane([0, 0, 0], [0, 0, 1], lambda X: np.abs(X[..., :2]).max(-1) < 60, 120.0, obj=False)
    c = [0, 0, 2.0]
    s.cylinder(c, [0, 1, 0], 1.2, 0.0, 0.3, 100.0)
    s.plane(c, [0, 1, 0], lambda X: np.hypot(X[..., 0], X[..., 2] - 2.0) < 1.2,
            lambda X: np.where(np.hypot(X[..., 0], X[..., 2] - 2.0) < 0.6, 190.0, 50.0))


FRONT = dict(start=-140.0, arc=100.0)              # cameras on the side the feature is seen from (-y)


def quiet(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = pf_fit.main(argv)
    return rc, buf.getvalue()


def parts_of(path):
    return {n: r["parts"] for n, r in frames_of(json.loads(Path(path).read_text(encoding="utf-8"))).items()}


def run(d, src, params, tag, radii="20,12,7,5,4", extra=()):
    """init, fit on the proof frames, held-out score. -> params, proof parts, held-out parts, exit codes, log."""
    sub = d / tag
    sub.mkdir()
    (sub / "model.py").write_text(src.replace("{params}", repr(params)), encoding="utf-8")
    base = ["--model", str(sub / "model.py"), "--frames", str(d / "frames.json"), "--out-dir", str(sub / "fit"),
            "--sil-dir", str(d / "masks"), "--min-size", "100", "--min-sharp", "0"] + list(extra)
    quiet(base + ["--init"])
    names = sorted(o["frame"] for o in json.loads((sub / "fit" / "frames_used.json").read_text(encoding="utf-8")))
    assert len(names) == 8, names
    proof, held = names[::2], names[1::2]
    rc1, log = quiet(base + ["--only-frames", ",".join(proof), "--radii", radii])
    rc2, _ = quiet(base + ["--only-frames", ",".join(held), "--eval-only", "--tag", "heldout"])
    P = json.loads((sub / "fit" / "params.json").read_text(encoding="utf-8"))["P"]
    a, b = parts_of(sub / "fit" / "metrics.json"), parts_of(sub / "fit" / "metrics_heldout.json")
    assert sorted(a) == proof and sorted(b) == held, (sorted(a), sorted(b))
    return P, a, b, (rc1, rc2), log


def good(P, true, tol, proof, held, rcs, names):
    for k, v in true.items():
        assert abs(P[k] - v) <= tol, "{} = {} (truth {})".format(k, P[k], v)
    for fr, parts in list(proof.items()) + list(held.items()):
        for n in names:
            assert n in parts, "{}: no score for part {} ({})".format(fr, n, parts)
            assert parts[n][0] <= EDGE_OK and parts[n][1] >= MIN_SAMPLES, (fr, n, parts[n])
    assert rcs == (0, 0), "a frame failed the edge or IoU limit: exit codes {}".format(rcs)


def bad(proof, held, name):
    for fr, parts in list(proof.items()) + list(held.items()):
        assert name in parts and parts[name][0] > EDGE_OK, "{}: {} scored {} (must be > 4 px)".format(fr, name, parts.get(name))


def around(true, off, half):
    return [(k, v + off.get(k, 0.0), v + off.get(k, 0.0) - half, v + off.get(k, 0.0) + half) for k, v in true.items()]


_SCENES = {}


def scene(kind):
    if kind not in _SCENES:
        d = Path(tempfile.mkdtemp(prefix="curved_" + kind))
        cams, shoot = {"shaft": (lab.ring(8, 14, 4, [0, 0, 2.2]), shoot_shaft),
                       "arch": (lab.ring(8, 11, 1.5, [0, 0, 2.3], **FRONT), shoot_arch),
                       "disc": (lab.ring(8, 7, 1.0, [0, 0, 2.0], **FRONT), shoot_disc)}[kind]
        lab.write_scene(d, cams, shoot)
        _SCENES[kind] = d
    return _SCENES[kind]


# ----------------------------------------------------------------------------- known-good
def test_shaft_with_cap_recovers():
    start = around(SHAFT_TRUE, {"r": -0.2, "h": 0.25, "cx": 0.15, "cy": -0.12}, 0.6)
    P, a, b, rcs, _ = run(scene("shaft"), SHAFT, start, "good")
    print("   ", P)
    good(P, SHAFT_TRUE, 0.03, a, b, rcs, ("shaft", "cap"))


def test_arch_recovers():
    start = around(ARCH_TRUE, {"cu": 0.12, "hw": -0.15, "zs": 0.1, "rise": 0.15}, 0.5)
    P, a, b, rcs, _ = run(scene("arch"), ARCH, start, "good")
    print("   ", P)
    good(P, ARCH_TRUE, 0.03, a, b, rcs, ("arch", "jamb", "wall"))


def test_disc_on_a_horizontal_axis_recovers():
    start = around(DISC_TRUE, {"cx": 0.1, "cz": -0.1, "r": 0.12, "ri": -0.08}, 0.4)
    P, a, b, rcs, _ = run(scene("disc"), DISC, start, "good")
    print("   ", P)
    good(P, DISC_TRUE, 0.03, a, b, rcs, ("disc", "hub"))


def test_outline_of_a_sphere_is_the_grazing_circle():
    """n . (C - X) = 0 on a unit sphere: every outline point has |X| = 1 and X . C = 1, for any axis."""
    t = np.linspace(-math.pi / 2, math.pi / 2, 201)
    prof = np.stack([np.cos(t), np.sin(t)], 1)
    for axis in ((0, 0, 1), (0.3, -0.5, 0.8), (1, 0, 0)):
        C = np.array([4.0, -3.0, 2.5])
        out = curves.revolve_outline(prof, C, axis=axis)
        assert [n for n, _ in out] == ["O"], [n for n, _ in out]
        X = out[0][1]
        assert X.shape == (49, 3)
        assert np.abs(np.linalg.norm(X, axis=1) - 1).max() < 0.005, np.abs(np.linalg.norm(X, axis=1) - 1).max()
        assert np.abs(X @ C - 1).max() < 0.02, np.abs(X @ C - 1).max()


def test_outline_of_a_waisted_profile_grazes_everywhere():
    """a vase-like profile (wide, narrow, wide): each point lies on the surface and its normal is square to the ray."""
    z = np.linspace(0, 2, 401)
    prof = np.stack([0.6 + 0.25 * np.cos(3 * z), z], 1)
    C = np.array([5.0, 2.0, 3.0])
    out = curves.revolve_outline(prof, C, n=60)
    assert len(out) >= 2
    for _, X in out:
        rho = np.hypot(X[:, 0], X[:, 1])
        assert np.abs(rho - (0.6 + 0.25 * np.cos(3 * X[:, 2]))).max() < 0.005
        n = np.stack([X[:, 0] / rho, X[:, 1] / rho, 0.75 * np.sin(3 * X[:, 2])], 1)
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        v = C - X
        assert np.abs((n * v).sum(1) / np.linalg.norm(v, axis=1)).max() < 0.03


def test_turned_facets_close_without_a_seam():
    """every side edge is shared by exactly two facets (same coordinates), or the critic draws a false crease there."""
    F = curves.revolve_faces("a", curves.dome_profile(2.0, 1.4, 3.0, 6), (0.3, -0.2, 0), (0.1, 0.2, 1), sides=24)
    count = {}
    for _, q in F:
        for i in range(len(q)):
            e = tuple(sorted((tuple(q[i]), tuple(q[(i + 1) % len(q)]))))
            count[e] = count.get(e, 0) + 1
    assert sorted(count.values())[:24] == [1] * 24 and set(sorted(count.values())[24:]) == {2}, "open seam"


def test_straight_edges_pass_through_untouched():
    E = [("a_1", "eave", (0, 0, 0), (1, 0, 0)), ("a_2", "ridge", (0, 0, 1), (1, 0, 1))]
    assert expand_edges(E) is E


def test_curve_agreement_keeps_an_affine_motion_and_drops_clutter():
    t = np.linspace(0, 2 * math.pi, 60, endpoint=False)
    uv = np.stack([300 + 90 * np.cos(t), 200 + 40 * np.sin(t)], 1)
    nr = np.stack([np.cos(t) / 90, np.sin(t) / 40], 1)
    nr /= np.linalg.norm(nr, axis=1, keepdims=True)
    mv = (uv - uv.mean(0)) @ np.array([[0.05, 0.01], [-0.02, 0.08]]) + [4.0, -3.0]
    off = (mv * nr).sum(1)
    rng = np.random.default_rng(3)
    wrong = rng.choice(60, 18, replace=False)
    off[wrong] += rng.choice([-1, 1], 18) * rng.uniform(4, 9, 18)
    keep = pf_fit.Fit.curve_agree(uv, nr, off)
    assert keep is not None and not keep[wrong].any() and keep.sum() == 42, keep
    assert pf_fit.Fit.curve_agree(uv, nr, rng.uniform(-20, 20, 60)) is None, "pure clutter was accepted"


# ----------------------------------------------------------------------------- known-bad
def test_known_bad_wrong_radius_stays_over_4_px():
    """radius 20 % too large on the right axis: over 4 px in every frame."""
    pinned = [("r", 2.4, 2.39, 2.41), ("h", 1.4, 1.39, 1.41), ("cx", 0.0, -0.003, 0.003), ("cy", 0.0, -0.003, 0.003)]
    _, a, b, rcs, _ = run(scene("shaft"), SHAFT, pinned, "wrong_r")
    bad(a, b, "shaft")
    bad(a, b, "cap")
    assert rcs == (1, 1), rcs


def test_known_bad_wrong_radius_cannot_hide_by_sliding():
    """the same radius with a free centre: the fit slides until the circles touch on one side, where a frame can look
    right. The per-part rule asks for every frame, and both the proof and the held-out set hold frames over 4 px."""
    pinned = [("r", 2.4, 2.39, 2.41), ("h", 1.4, 1.39, 1.41), ("cx", 0.0, -0.6, 0.6), ("cy", 0.0, -0.6, 0.6)]
    _, a, b, rcs, _ = run(scene("shaft"), SHAFT, pinned, "slid_r")
    for frames in (a, b):
        assert max(p["shaft"][0] for p in frames.values()) > EDGE_OK, frames
    assert rcs == (1, 1), rcs


def test_known_bad_wrong_cap_shape_stays_over_4_px():
    pinned = [("r", 2.0, 1.4, 2.6), ("h", 0.7, 0.695, 0.705), ("cx", 0.0, -0.6, 0.6), ("cy", 0.0, -0.6, 0.6)]
    _, a, b, rcs, _ = run(scene("shaft"), SHAFT, pinned, "flat_cap")
    bad(a, b, "cap")


def test_known_bad_wrong_arch_shape_stays_over_4_px():
    pinned = [("cu", 0.3, -0.2, 0.8), ("hw", 1.2, 0.7, 1.7), ("zs", 1.8, 1.3, 2.3), ("rise", 0.4, 0.398, 0.402)]
    _, a, b, rcs, _ = run(scene("arch"), ARCH, pinned, "flat_arch")
    bad(a, b, "arch")


def test_known_bad_malformed_curve_is_refused():
    d = Path(tempfile.mkdtemp())
    for i, edge in enumerate(('("c", "eave", [(0, 0, 0)])', '("c", "eave", [(0, 0), (1, 1)])', '("c", "eave")',
                              '("c", "eave", [(0, 0, 0), (1, float("nan"), 0)])')):
        p = d / "m{}.py".format(i)
        p.write_text("import numpy as np\nPARAMS = [('a', 1, 0, 2)]\ndef pose(P):\n    return np.eye(3), np.zeros(3)\n"
                     "def build(P):\n    return [], [{}]\n".format(edge), encoding="utf-8")
        try:
            load_model(str(p)).build({"a": 1})
        except ModelError:
            continue
        raise AssertionError("accepted: " + edge)


if __name__ == "__main__":
    fails = 0
    only = [a for a in sys.argv[1:] if a.startswith("test_")]
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn) and (not only or name in only):
            try:
                fn()
                print("ok  ", name, flush=True)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print("FAIL", name, "-", type(exc).__name__, exc, flush=True)
    print("ALL PASSED" if not fails else "FAILED {}".format(fails))
    sys.exit(1 if fails else 0)
