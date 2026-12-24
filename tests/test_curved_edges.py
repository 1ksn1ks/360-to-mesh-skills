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
import subprocess
import sys
import tempfile
from pathlib import Path
from PIL import Image

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OF = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
sys.path[:0] = [str(ROOT / "tests"), str(OF)]
import curved_testlib as lab  # noqa: E402
MG = ROOT / ".claude" / "skills" / "360-metric-grid" / "scripts"
sys.path.insert(0, str(MG))
import grid as cg  # noqa: E402
from frame import load_frames, project  # noqa: E402
import curves  # noqa: E402
import pf_fit  # noqa: E402
from metrics_file import frames_of  # noqa: E402
from pflib import expand_edges, load_model, ModelError  # noqa: E402

EDGE_OK, MIN_SAMPLES = 4.0, 10
HEAD = "import numpy as np\nfrom curves import arch, circle, dome_profile, revolve_faces, revolve_outline\n"

SHAFT = HEAD + '''
PARAMS = {params}
VIEW_PREFIXES = ("shaft_side", "cap_outline")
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




# --- curved metric grid (was test_curved_grid.py).
ROOT = Path(__file__).resolve().parents[1]
MG = ROOT / '.claude' / 'skills' / '360-metric-grid' / 'scripts'
sys.path[:0] = [str(ROOT / 'tests'), str(MG)]
TOL = 0.03
R, HT = (2.0, 4.0)
CYL = {'type': 'cylinder', 'center': [1.0, -2.0, 0.5], 'axis': [0, 0, 1], 'radius': R, 'z_range': [0, HT]}
CYL_MARKS = {'door': (-60.0, 1.0, 0.8, 1.6), 'window': (-15.0, 2.6, 0.6, 0.9), 'vent': (-95.0, 3.2, 0.4, 0.4)}
DOME = {'type': 'dome', 'center': [0.0, 0.0, 1.0], 'axis': [0, 0, 1], 'radius': 3.0, 'height': 2.0}
DOME_MARKS = {'low': (-70.0, 20.0), 'mid': (-100.0, 40.0), 'high': (-60.0, 60.0)}

def cyl_grey(X, n):
    q = X - np.array(CYL['center'])
    deg, z = (np.degrees(np.arctan2(q[..., 1], q[..., 0])), q[..., 2])
    dark = np.zeros(z.shape, bool)
    for a, h, w, t in CYL_MARKS.values():
        dark |= (np.abs(np.radians(deg - a)) * R < w / 2) & (np.abs(z - h) < t / 2)
    return np.where(dark, 25.0, 180.0)

def dome_point(deg, t):
    a, t = (math.radians(deg), math.radians(t))
    return np.array(DOME['center']) + [3 * math.cos(t) * math.cos(a), 3 * math.cos(t) * math.sin(a), 2 * math.sin(t)]

def dome_grey(X, n):
    dark = np.zeros(X.shape[:-1], bool)
    for a, t in DOME_MARKS.values():
        dark |= np.linalg.norm(X - dome_point(a, t), axis=-1) < 0.2
    return np.where(dark, 25.0, 180.0)

def photos(shoot, target, dist, h, angles):
    d = Path(tempfile.mkdtemp(prefix='grid_'))
    cams = {'f{}'.format(i): lab.look_at([target[0] + dist * math.cos(a), target[1] + dist * math.sin(a), target[2] + h], target) for i, a in enumerate(np.radians(angles))}
    return (d, load_frames(str(lab.write_scene(d, cams, shoot))))

def cli(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cg.main([str(a) for a in argv])
    return (rc, buf.getvalue())

def blobs(pic, valid, ppm, x0, top):
    """dark spots of the unrolled picture: [(x, s, width, height)] in chart metres (what a person reads off)."""
    from scipy import ndimage
    lb, n = ndimage.label((pic[..., 0] < 100) & valid)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lb)):
        v, u = np.nonzero(lb == i + 1)
        if len(u) > 60:
            out.append((x0 + (u.mean() + 0.5) / ppm, top - (v.mean() + 0.5) / ppm, (sl[1].stop - sl[1].start) / ppm, (sl[0].stop - sl[0].start) / ppm))
    return out

def read_marks(srf, frames, truth):
    """readings of every marker in every frame, named by the nearest true position (closer than 0.3 m)."""
    rec = []
    for name, f in frames.items():
        a0 = cg.view_angle(srf, f)
        pic, valid, ppm, x0 = cg.unroll(Image.open(f['file']).convert('RGB'), f, srf, a0)
        for x, s, w, h in blobs(pic, valid, ppm, x0, srf.S[-1]):
            X = srf.from_chart(x, s, a0)[1]
            who = min(truth, key=lambda k: np.linalg.norm(truth[k] - X))
            assert np.linalg.norm(truth[who] - X) < 0.3, 'a dark spot at {} is no marker'.format(X)
            rec.append({'name': who, 'frame': name, 'a0': a0, 'x': x, 's': s, 'w': w, 'h': h})
    return rec

def test_cylinder_markers_come_back_in_3d():
    d, frames = photos(lambda s: s.cylinder(CYL['center'], [0, 0, 1], R, 0, HT, cyl_grey), [1, -2, 2.5], 9.0, 1.5, (-80, -55, -30))
    srf, c = (cg.Surface(CYL), np.array(CYL['center']))
    truth = {k: c + [R * math.cos(math.radians(a)), R * math.sin(math.radians(a)), h] for k, (a, h, _, _) in CYL_MARKS.items()}
    rec = read_marks(srf, frames, truth)
    (d / 's.json').write_text(json.dumps(CYL), encoding='utf-8')
    (d / 'r.json').write_text(json.dumps(rec), encoding='utf-8')
    rc, _ = cli('--surface', d / 's.json', '--readings', d / 'r.json', '--out', d / 'features.json')
    got = {r['name']: r for r in json.loads((d / 'features.json').read_text(encoding='utf-8'))}
    assert rc == 0 and set(got) == set(truth), set(got)
    for k, r in got.items():
        a, _, w, h = CYL_MARKS[k]
        assert np.linalg.norm(np.array(r['position']) - truth[k]) < TOL, (k, r, truth[k])
        assert abs(r['w'] - w) < 0.05 and abs(r['h'] - h) < 0.05, (k, r['w'], r['h'])
        n = [math.cos(math.radians(a)), math.sin(math.radians(a)), 0]
        assert np.dot(r['normal'], n) > 0.999, r

def test_dome_markers_come_back_in_3d():
    d, frames = photos(lambda s: s.ellipsoid(DOME['center'], 3.0, 2.0, dome_grey), [0, 0, 1.8], 10.0, 5.0, (-110, -80, -50))
    srf = cg.Surface(DOME)
    truth = {k: dome_point(*v) for k, v in DOME_MARKS.items()}
    got = {r['name']: r for r in cg.reduce_readings(srf, read_marks(srf, frames, truth))}
    assert set(got) == set(truth), set(got)
    for k, r in got.items():
        X = np.array(r['position'])
        assert np.linalg.norm(X - truth[k]) < TOL, (k, X, truth[k])
        q = (truth[k] - DOME['center']) / np.array([9.0, 9.0, 4.0])
        assert np.dot(r['normal'], q / np.linalg.norm(q)) > math.cos(math.radians(2)), (k, r['normal'])

def test_pixel_point_and_chart_agree_for_any_axis():
    rng = np.random.default_rng(1)
    vase = [[0.8, 0.0], [1.2, 0.8], [0.5, 1.8], [0.9, 2.4]]
    for axis in ((0, 0, 1), (0, 1, 0), (0.4, -0.3, 0.86)):
        for doc in (dict(CYL, axis=axis), dict(DOME, axis=axis), dict(type='revolve', center=[0, 0, 0], axis=axis, profile=vase)):
            srf = cg.Surface(doc)
            mid = srf.c + srf.a * srf.p[:, 1].mean()
            C = mid + 9 * srf.x + 3 * srf.a + 2 * srf.y
            f = {'width': lab.W, 'height': lab.H, 'fx': lab.F, 'fy': lab.F, 'cx': lab.W / 2, 'cy': lab.H / 2, 'c2w': lab.look_at(C, mid, up=srf.a)}
            deg, s = (rng.uniform(-60, 60, 200), rng.uniform(0.02, 0.98, 200) * srf.S[-1])
            X, n = srf.point(deg, s)
            uv, ok = srf.seen(f, X, n)
            assert ok.sum() > 40, (axis, doc['type'], ok.sum())
            D = X[ok] - C
            dist = np.linalg.norm(D, axis=1)
            t, s2, deg2 = srf.first_hit(C, D / dist[:, None])
            assert np.abs(t - dist).max() < 1e-05 and np.abs(s2 - s[ok]).max() < 0.0001
            assert np.abs((deg2 - deg[ok] + 180) % 360 - 180).max() < 0.001
            for k in np.flatnonzero(ok)[:20]:
                x, s3, _, off = srf.to_chart(X[k], 15.0)
                assert np.linalg.norm(srf.from_chart(x, s3, 15.0)[1] - X[k]) < 1e-06 and off < 1e-06

def test_chart_lengths_are_true_metres():
    srf = cg.Surface(DOME)
    for s in (0.4, 1.5, 2.6):
        A, B = (srf.from_chart(-0.05, s, 0.0)[1], srf.from_chart(0.05, s, 0.0)[1])
        assert abs(np.linalg.norm(A - B) - 0.1) < 0.0005, (s, np.linalg.norm(A - B))
        A, B = (srf.from_chart(0.0, s - 0.05, 0.0)[1], srf.from_chart(0.0, s + 0.05, 0.0)[1])
        assert abs(np.linalg.norm(A - B) - 0.1) < 0.0005

def test_hidden_parts_are_not_shown():
    """from above, the waist under a wide shoulder is hidden; from the side it is seen. The far side never is."""
    srf = cg.Surface({'type': 'revolve', 'center': [0, 0, 0], 'profile': [[0.4, 0.0], [0.4, 1.0], [1.5, 1.6], [0.2, 1.8]]})
    waist, n = srf.point(np.array([0.0, 180.0]), np.array([0.7, 0.7]))
    for C, want in (((4.0, 0, 8.0), False), ((8.0, 0, 0.5), True)):
        f = {'width': lab.W, 'height': lab.H, 'fx': lab.F, 'fy': lab.F, 'cx': lab.W / 2, 'cy': lab.H / 2, 'c2w': lab.look_at(C, (0, 0, 0.8))}
        ok = srf.seen(f, waist, n)[1]
        assert bool(ok[0]) is want and (not ok[1]), (C, ok)

def test_inside_view_reads_left_to_right():
    srf = cg.Surface(dict(CYL, center=[0, 0, 0], side='inside'))
    f = {'width': lab.W, 'height': lab.H, 'fx': lab.F, 'fy': lab.F, 'cx': lab.W / 2, 'cy': lab.H / 2, 'c2w': lab.look_at((-1.5, 0, 2.0), (2.0, 0, 2.0))}
    a0 = cg.view_angle(srf, f)
    assert a0 == 0.0, a0
    X = np.array([srf.from_chart(x, 2.0, a0)[1] for x in (-0.5, 0.5)])
    n = np.array([srf.from_chart(x, 2.0, a0)[2] for x in (-0.5, 0.5)])
    uv = project(f, X)[0]
    assert uv[0, 0] < uv[1, 0] and srf.seen(f, X, n)[1].all() and (n[0] @ (np.array([-1.5, 0, 2.0]) - X[0]) > 0)

def test_command_line_writes_the_pictures_without_opencv():
    d, frames = photos(lambda s: s.cylinder(CYL['center'], [0, 0, 1], R, 0, HT, cyl_grey), [1, -2, 2.5], 9.0, 1.5, (-60,))
    (d / 's.json').write_text(json.dumps(CYL), encoding='utf-8')
    code = "import sys; sys.modules['cv2'] = None; sys.modules['scipy'] = None; sys.path.insert(0, {!r}); import grid as curved_grid; sys.exit(curved_grid.main(sys.argv[1:]))".format(str(MG))
    r = subprocess.run([sys.executable, '-c', code, '--surface', str(d / 's.json'), '--frames', str(d / 'frames.json'), '--frame', 'f0', '--out', str(d / 'qa' / 'grid_f0.jpg'), '--unrolled', str(d / 'qa' / 'unroll_f0.jpg'), '--step', '1'], capture_output=True, text=True)
    assert r.returncode == 0 and 'a0 = -60 deg' in r.stdout, r.stdout + r.stderr
    assert Image.open(d / 'qa' / 'grid_f0.jpg').size == (lab.W, lab.H)
    assert min(Image.open(d / 'qa' / 'unroll_f0.jpg').size) > 100
    X = np.array(CYL['center']) + [R * math.cos(math.radians(-60)), R * math.sin(math.radians(-60)), 1.0]
    u, v = project(frames['f0'], X)[0][0]
    rc, out = cli('--surface', d / 's.json', '--frames', d / 'frames.json', '--frame', 'f0', '--pixel', '{},{}'.format(u, v))
    got = json.loads(out)
    assert rc == 0 and np.abs(np.array(got['position']) - X).max() < 0.001 and (abs(got['x']) < 0.001) and (abs(got['s'] - 1) < 0.001), got

def test_known_bad_surfaces_are_refused():
    base = {'center': [0, 0, 0]}
    for doc in (dict(CYL, radius=0), dict(CYL, radius=-1), dict(CYL, radius=float('nan')), dict(CYL, z_range=[2, 2]), dict(CYL, axis=[0, 0, 0]), dict(DOME, height=0), dict(DOME, radius=0), dict(CYL, zero_dir=[0, 0, 2]), dict(CYL, arc_deg=[30, 30]), dict(CYL, side='left'), dict(base, type='cone'), dict(base, type='revolve'), dict(base, type='revolve', profile=[[0, 0], [0, 1]]), dict(base, type='revolve', profile=[[1, 0], [-1, 1]]), dict(base, type='revolve', profile=[[1, 0], [1, 0]]), dict(CYL, center=[0, 0])):
        try:
            cg.Surface(doc)
        except cg.SurfaceError:
            continue
        raise AssertionError('accepted {}'.format(doc))

def test_known_bad_points_and_readings_are_refused():
    d = Path(tempfile.mkdtemp())
    p = d / 's.json'
    p.write_text(json.dumps(dict(CYL, center=[0, 0, 0], arc_deg=[-90, 90])), encoding='utf-8')
    ok = {'name': 'a', 'frame': 'f1', 'a0': 0, 'x': 0.1, 's': 1.0}
    (d / 'one.json').write_text(json.dumps([ok, dict(ok, x=0.2)]), encoding='utf-8')
    (d / 'off.json').write_text(json.dumps([ok, dict(ok, frame='f2', s=9.0)]), encoding='utf-8')
    (d / 'noa0.json').write_text(json.dumps([{'name': 'a', 'frame': 'f1', 'x': 0.1, 's': 1.0}]), encoding='utf-8')
    lab.write_scene(d, {'f0': lab.look_at([9, 0, 2], [0, 0, 2])}, lambda s: None)
    cam = ['--frames', d / 'frames.json', '--frame', 'f0']
    for argv in (['--point=2.5,0,1'], ['--point=0,0,1'], ['--point=-2,0,1'], ['--at=0,4.5'], ['--at=0,-0.5'], ['--at=9,1'], ['--at=5,1'], cam + ['--pixel=2,2'], ['--readings', d / 'one.json'], ['--readings', d / 'off.json'], ['--readings', d / 'noa0.json']):
        rc, out = cli('--surface', p, '--a0', 0, *argv)
        assert rc == 2 and out.startswith('curved_grid:'), (argv, rc, out)
    rc, out = cli('--surface', p, '--a0', 0, '--point=2,0,1')
    assert rc == 0, out

def test_known_bad_frame_that_does_not_see_the_surface():
    d = Path(tempfile.mkdtemp())
    (d / 's.json').write_text(json.dumps(dict(CYL, center=[0, 0, 0])), encoding='utf-8')
    lab.write_scene(d, {'away': lab.look_at([9, 0, 2], [20, 0, 2])}, lambda s: None)
    rc, out = cli('--surface', d / 's.json', '--frames', d / 'frames.json', '--frame', 'away', '--out', d / 'g.jpg')
    assert rc == 2 and 'does not see' in out and (not (d / 'g.jpg').exists()), (rc, out)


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
