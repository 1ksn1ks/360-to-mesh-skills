#!/usr/bin/env python3
"""Unrolled metric grid for curved parents (spec 021).

    python tests/test_curved_grid.py

Dark markers at known places on a cylinder and a dome are photographed by an analytic ray caster (curved_testlib.py),
found again in the unrolled picture, read in chart metres and mapped back to 3D. Known-bad: surfaces and points that
do not exist. Needs numpy, Pillow, scipy (the test lab); the tool itself needs numpy and Pillow.
Research note: docs/research/thin-curved-tools.md
"""
import contextlib
import io
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MG = ROOT / ".claude" / "skills" / "360-metric-grid" / "scripts"
sys.path[:0] = [str(ROOT / "tests"), str(MG)]
import curved_grid as cg  # noqa: E402
import curved_testlib as lab  # noqa: E402
from frame import load_frames, project  # noqa: E402

TOL = 0.03                                             # metres
R, HT = 2.0, 4.0
CYL = {"type": "cylinder", "center": [1.0, -2.0, 0.5], "axis": [0, 0, 1], "radius": R, "z_range": [0, HT]}
CYL_MARKS = {"door": (-60.0, 1.0, 0.8, 1.6), "window": (-15.0, 2.6, 0.6, 0.9), "vent": (-95.0, 3.2, 0.4, 0.4)}
DOME = {"type": "dome", "center": [0.0, 0.0, 1.0], "axis": [0, 0, 1], "radius": 3.0, "height": 2.0}
DOME_MARKS = {"low": (-70.0, 20.0), "mid": (-100.0, 40.0), "high": (-60.0, 60.0)}       # angle, ellipse parameter


def cyl_grey(X, n):
    q = X - np.array(CYL["center"])
    deg, z = np.degrees(np.arctan2(q[..., 1], q[..., 0])), q[..., 2]
    dark = np.zeros(z.shape, bool)
    for a, h, w, t in CYL_MARKS.values():
        dark |= (np.abs(np.radians(deg - a)) * R < w / 2) & (np.abs(z - h) < t / 2)
    return np.where(dark, 25.0, 180.0)


def dome_point(deg, t):
    a, t = math.radians(deg), math.radians(t)
    return np.array(DOME["center"]) + [3 * math.cos(t) * math.cos(a), 3 * math.cos(t) * math.sin(a), 2 * math.sin(t)]


def dome_grey(X, n):
    dark = np.zeros(X.shape[:-1], bool)
    for a, t in DOME_MARKS.values():
        dark |= np.linalg.norm(X - dome_point(a, t), axis=-1) < 0.2
    return np.where(dark, 25.0, 180.0)


def photos(shoot, target, dist, h, angles):
    d = Path(tempfile.mkdtemp(prefix="grid_"))
    cams = {"f{}".format(i): lab.look_at([target[0] + dist * math.cos(a), target[1] + dist * math.sin(a), target[2] + h], target)
            for i, a in enumerate(np.radians(angles))}
    return d, load_frames(str(lab.write_scene(d, cams, shoot)))


def cli(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cg.main([str(a) for a in argv])
    return rc, buf.getvalue()


def blobs(pic, valid, ppm, x0, top):
    """dark spots of the unrolled picture: [(x, s, width, height)] in chart metres (what a person reads off)."""
    from scipy import ndimage
    lb, n = ndimage.label((pic[..., 0] < 100) & valid)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lb)):
        v, u = np.nonzero(lb == i + 1)
        if len(u) > 60:
            out.append((x0 + (u.mean() + 0.5) / ppm, top - (v.mean() + 0.5) / ppm,
                        (sl[1].stop - sl[1].start) / ppm, (sl[0].stop - sl[0].start) / ppm))
    return out


def read_marks(srf, frames, truth):
    """readings of every marker in every frame, named by the nearest true position (closer than 0.3 m)."""
    rec = []
    for name, f in frames.items():
        a0 = cg.view_angle(srf, f)
        pic, valid, ppm, x0 = cg.unroll(Image.open(f["file"]).convert("RGB"), f, srf, a0)
        for x, s, w, h in blobs(pic, valid, ppm, x0, srf.S[-1]):
            X = srf.from_chart(x, s, a0)[1]
            who = min(truth, key=lambda k: np.linalg.norm(truth[k] - X))
            assert np.linalg.norm(truth[who] - X) < 0.3, "a dark spot at {} is no marker".format(X)
            rec.append({"name": who, "frame": name, "a0": a0, "x": x, "s": s, "w": w, "h": h})
    return rec


# ----------------------------------------------------------------------------- known-good
def test_cylinder_markers_come_back_in_3d():
    d, frames = photos(lambda s: s.cylinder(CYL["center"], [0, 0, 1], R, 0, HT, cyl_grey), [1, -2, 2.5], 9.0, 1.5, (-80, -55, -30))
    srf, c = cg.Surface(CYL), np.array(CYL["center"])
    truth = {k: c + [R * math.cos(math.radians(a)), R * math.sin(math.radians(a)), h] for k, (a, h, _, _) in CYL_MARKS.items()}
    rec = read_marks(srf, frames, truth)
    (d / "s.json").write_text(json.dumps(CYL), encoding="utf-8")
    (d / "r.json").write_text(json.dumps(rec), encoding="utf-8")
    rc, _ = cli("--surface", d / "s.json", "--readings", d / "r.json", "--out", d / "features.json")
    got = {r["name"]: r for r in json.loads((d / "features.json").read_text(encoding="utf-8"))}
    assert rc == 0 and set(got) == set(truth), set(got)
    for k, r in got.items():
        a, _, w, h = CYL_MARKS[k]
        assert np.linalg.norm(np.array(r["position"]) - truth[k]) < TOL, (k, r, truth[k])
        assert abs(r["w"] - w) < 0.05 and abs(r["h"] - h) < 0.05, (k, r["w"], r["h"])
        n = [math.cos(math.radians(a)), math.sin(math.radians(a)), 0]
        assert np.dot(r["normal"], n) > 0.999, r


def test_dome_markers_come_back_in_3d():
    d, frames = photos(lambda s: s.ellipsoid(DOME["center"], 3.0, 2.0, dome_grey), [0, 0, 1.8], 10.0, 5.0, (-110, -80, -50))
    srf = cg.Surface(DOME)
    truth = {k: dome_point(*v) for k, v in DOME_MARKS.items()}
    got = {r["name"]: r for r in cg.reduce_readings(srf, read_marks(srf, frames, truth))}
    assert set(got) == set(truth), set(got)
    for k, r in got.items():
        X = np.array(r["position"])
        assert np.linalg.norm(X - truth[k]) < TOL, (k, X, truth[k])
        q = (truth[k] - DOME["center"]) / np.array([9.0, 9.0, 4.0])
        assert np.dot(r["normal"], q / np.linalg.norm(q)) > math.cos(math.radians(2)), (k, r["normal"])


def test_pixel_point_and_chart_agree_for_any_axis():
    rng = np.random.default_rng(1)
    vase = [[0.8, 0.0], [1.2, 0.8], [0.5, 1.8], [0.9, 2.4]]
    for axis in ((0, 0, 1), (0, 1, 0), (0.4, -0.3, 0.86)):
        for doc in (dict(CYL, axis=axis), dict(DOME, axis=axis), dict(type="revolve", center=[0, 0, 0], axis=axis, profile=vase)):
            srf = cg.Surface(doc)
            mid = srf.c + srf.a * srf.p[:, 1].mean()
            C = mid + 9 * srf.x + 3 * srf.a + 2 * srf.y
            f = {"width": lab.W, "height": lab.H, "fx": lab.F, "fy": lab.F, "cx": lab.W / 2, "cy": lab.H / 2,
                 "c2w": lab.look_at(C, mid, up=srf.a)}
            deg, s = rng.uniform(-60, 60, 200), rng.uniform(0.02, 0.98, 200) * srf.S[-1]
            X, n = srf.point(deg, s)
            uv, ok = srf.seen(f, X, n)
            assert ok.sum() > 40, (axis, doc["type"], ok.sum())
            D = X[ok] - C
            dist = np.linalg.norm(D, axis=1)
            t, s2, deg2 = srf.first_hit(C, D / dist[:, None])
            assert np.abs(t - dist).max() < 1e-5 and np.abs(s2 - s[ok]).max() < 1e-4
            assert np.abs((deg2 - deg[ok] + 180) % 360 - 180).max() < 1e-3
            for k in np.flatnonzero(ok)[:20]:
                x, s3, _, off = srf.to_chart(X[k], 15.0)
                assert np.linalg.norm(srf.from_chart(x, s3, 15.0)[1] - X[k]) < 1e-6 and off < 1e-6


def test_chart_lengths_are_true_metres():
    srf = cg.Surface(DOME)
    for s in (0.4, 1.5, 2.6):
        A, B = srf.from_chart(-0.05, s, 0.0)[1], srf.from_chart(0.05, s, 0.0)[1]
        assert abs(np.linalg.norm(A - B) - 0.10) < 0.0005, (s, np.linalg.norm(A - B))
        A, B = srf.from_chart(0.0, s - 0.05, 0.0)[1], srf.from_chart(0.0, s + 0.05, 0.0)[1]
        assert abs(np.linalg.norm(A - B) - 0.10) < 0.0005


def test_hidden_parts_are_not_shown():
    """from above, the waist under a wide shoulder is hidden; from the side it is seen. The far side never is."""
    srf = cg.Surface({"type": "revolve", "center": [0, 0, 0], "profile": [[0.4, 0.0], [0.4, 1.0], [1.5, 1.6], [0.2, 1.8]]})
    waist, n = srf.point(np.array([0.0, 180.0]), np.array([0.7, 0.7]))
    for C, want in (((4.0, 0, 8.0), False), ((8.0, 0, 0.5), True)):
        f = {"width": lab.W, "height": lab.H, "fx": lab.F, "fy": lab.F, "cx": lab.W / 2, "cy": lab.H / 2, "c2w": lab.look_at(C, (0, 0, 0.8))}
        ok = srf.seen(f, waist, n)[1]
        assert bool(ok[0]) is want and not ok[1], (C, ok)


def test_inside_view_reads_left_to_right():
    srf = cg.Surface(dict(CYL, center=[0, 0, 0], side="inside"))
    f = {"width": lab.W, "height": lab.H, "fx": lab.F, "fy": lab.F, "cx": lab.W / 2, "cy": lab.H / 2,
         "c2w": lab.look_at((-1.5, 0, 2.0), (2.0, 0, 2.0))}
    a0 = cg.view_angle(srf, f)
    assert a0 == 0.0, a0
    X = np.array([srf.from_chart(x, 2.0, a0)[1] for x in (-0.5, 0.5)])
    n = np.array([srf.from_chart(x, 2.0, a0)[2] for x in (-0.5, 0.5)])
    uv = project(f, X)[0]
    assert uv[0, 0] < uv[1, 0] and srf.seen(f, X, n)[1].all() and n[0] @ (np.array([-1.5, 0, 2.0]) - X[0]) > 0


def test_command_line_writes_the_pictures_without_opencv():
    d, frames = photos(lambda s: s.cylinder(CYL["center"], [0, 0, 1], R, 0, HT, cyl_grey), [1, -2, 2.5], 9.0, 1.5, (-60,))
    (d / "s.json").write_text(json.dumps(CYL), encoding="utf-8")
    code = ("import sys; sys.modules['cv2'] = None; sys.modules['scipy'] = None; sys.path.insert(0, {!r}); import curved_grid; "
            "sys.exit(curved_grid.main(sys.argv[1:]))").format(str(MG))
    r = subprocess.run([sys.executable, "-c", code, "--surface", str(d / "s.json"), "--frames", str(d / "frames.json"), "--frame", "f0",
                        "--out", str(d / "qa" / "grid_f0.jpg"), "--unrolled", str(d / "qa" / "unroll_f0.jpg"), "--step", "1"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "a0 = -60 deg" in r.stdout, r.stdout + r.stderr
    assert Image.open(d / "qa" / "grid_f0.jpg").size == (lab.W, lab.H)
    assert min(Image.open(d / "qa" / "unroll_f0.jpg").size) > 100
    X = np.array(CYL["center"]) + [R * math.cos(math.radians(-60)), R * math.sin(math.radians(-60)), 1.0]
    u, v = project(frames["f0"], X)[0][0]
    rc, out = cli("--surface", d / "s.json", "--frames", d / "frames.json", "--frame", "f0", "--pixel", "{},{}".format(u, v))
    got = json.loads(out)
    assert rc == 0 and np.abs(np.array(got["position"]) - X).max() < 0.001 and abs(got["x"]) < 0.001 and abs(got["s"] - 1) < 0.001, got


# ----------------------------------------------------------------------------- known-bad
def test_known_bad_surfaces_are_refused():
    base = {"center": [0, 0, 0]}
    for doc in (dict(CYL, radius=0), dict(CYL, radius=-1), dict(CYL, radius=float("nan")), dict(CYL, z_range=[2, 2]),
                dict(CYL, axis=[0, 0, 0]), dict(DOME, height=0), dict(DOME, radius=0), dict(CYL, zero_dir=[0, 0, 2]),
                dict(CYL, arc_deg=[30, 30]), dict(CYL, side="left"), dict(base, type="cone"), dict(base, type="revolve"),
                dict(base, type="revolve", profile=[[0, 0], [0, 1]]), dict(base, type="revolve", profile=[[1, 0], [-1, 1]]),
                dict(base, type="revolve", profile=[[1, 0], [1, 0]]), dict(CYL, center=[0, 0])):
        try:
            cg.Surface(doc)
        except cg.SurfaceError:
            continue
        raise AssertionError("accepted {}".format(doc))


def test_known_bad_points_and_readings_are_refused():
    d = Path(tempfile.mkdtemp())
    p = d / "s.json"
    p.write_text(json.dumps(dict(CYL, center=[0, 0, 0], arc_deg=[-90, 90])), encoding="utf-8")
    ok = {"name": "a", "frame": "f1", "a0": 0, "x": 0.1, "s": 1.0}
    (d / "one.json").write_text(json.dumps([ok, dict(ok, x=0.2)]), encoding="utf-8")       # twice in one frame
    (d / "off.json").write_text(json.dumps([ok, dict(ok, frame="f2", s=9.0)]), encoding="utf-8")
    (d / "noa0.json").write_text(json.dumps([{"name": "a", "frame": "f1", "x": 0.1, "s": 1.0}]), encoding="utf-8")
    lab.write_scene(d, {"f0": lab.look_at([9, 0, 2], [0, 0, 2])}, lambda s: None)
    cam = ["--frames", d / "frames.json", "--frame", "f0"]
    for argv in (["--point=2.5,0,1"], ["--point=0,0,1"], ["--point=-2,0,1"], ["--at=0,4.5"], ["--at=0,-0.5"], ["--at=9,1"],
                 ["--at=5,1"], cam + ["--pixel=2,2"], ["--readings", d / "one.json"], ["--readings", d / "off.json"],
                 ["--readings", d / "noa0.json"]):
        rc, out = cli("--surface", p, "--a0", 0, *argv)
        assert rc == 2 and out.startswith("curved_grid:"), (argv, rc, out)
    rc, out = cli("--surface", p, "--a0", 0, "--point=2,0,1")
    assert rc == 0, out


def test_known_bad_frame_that_does_not_see_the_surface():
    d = Path(tempfile.mkdtemp())
    (d / "s.json").write_text(json.dumps(dict(CYL, center=[0, 0, 0])), encoding="utf-8")
    lab.write_scene(d, {"away": lab.look_at([9, 0, 2], [20, 0, 2])}, lambda s: None)
    rc, out = cli("--surface", d / "s.json", "--frames", d / "frames.json", "--frame", "away", "--out", d / "g.jpg")
    assert rc == 2 and "does not see" in out and not (d / "g.jpg").exists(), (rc, out)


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
