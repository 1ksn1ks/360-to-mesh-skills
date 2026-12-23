#!/usr/bin/env python3
"""Thin-part width from photo profiles (spec 021), and the pin pf_fit holds.

    python tests/test_thin_width.py

Synthetic photos (curved_testlib.py) of a bar in front of a wall with a tone step: known width, blur, noise.
Known-bad: blank pictures, a wrong axis, a square bar called round, a pin without a measurement.
Research note: docs/research/thin-curved-tools.md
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
import pf_fit  # noqa: E402
import thin_width as tw  # noqa: E402
from pflib import load_model, ModelError  # noqa: E402

TOL = 0.05                                             # relative width error allowed


def cams(dist=10.0, angles=(-40, -25, -10, 5, 20, 35), target=(0, 0, 2.0), h=0.5):
    return {"c{}".format(i): lab.look_at([dist * math.sin(a), -dist * math.cos(a), target[2] + h], target)
            for i, a in enumerate(np.radians(angles))}


def wall(s):
    s.plane([0, 0.25, 0], [0, 1, 0], lambda X: (np.abs(X[..., 0]) < 4) & (X[..., 2] > -1) & (X[..., 2] < 5),
            lambda X: np.where(X[..., 0] < 0.18, 190.0, 120.0))


def bar(r, p0=(0, 0, 0), p1=(0, 0, 4), only=None):
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    L = np.linalg.norm(p1 - p0)

    def shoot(s):
        wall(s)
        s.cylinder(p0, (p1 - p0) / L, r, 0, L, lab.lambert(60, 15))
        if only:
            only(s)
    return shoot


def box(side, yaw):
    c, q = math.cos(yaw), math.sin(yaw)
    u, v = np.array([c, q, 0.0]), np.array([-q, c, 0.0])

    def shoot(s):
        wall(s)
        for n, t, g in ((u, v, 55.0), (-u, v, 70.0), (v, u, 62.0), (-v, u, 75.0)):
            s.plane(n * side / 2, n, lambda X, t=t: (np.abs(X @ t) <= side / 2) & (X[..., 2] > 0) & (X[..., 2] < 4), g)
    return shoot


def measure(shoot, p0=(0, 0, 0.3), p1=(0, 0, 3.7), views=None, extra=(), blur=0.7):
    d = Path(tempfile.mkdtemp(prefix="thin_"))
    lab.write_scene(d, views or cams(), shoot, blur=blur)
    out = d / "part.thin.json"
    argv = ["--frames", str(d / "frames.json"), "--p0=" + ",".join(map(str, p0)), "--p1=" + ",".join(map(str, p1)),
            "--part", "post", "--out", str(out)] + list(extra)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = tw.main(argv)
    return rc, json.loads(out.read_text(encoding="utf-8")), d


def near(doc, width):
    assert doc["status"] == "ok", (doc["status"], doc["reason"], {n: r.get("reason") for n, r in doc["frames"].items()})
    assert abs(doc["width_m"] / width - 1) <= TOL, "width {} (truth {})".format(doc["width_m"], width)


# ----------------------------------------------------------------------------- known-good
def test_thin_round_bar_is_measured_and_pinned():
    for r in (0.03, 0.04):                             # 1.7 and 2.2 px radius: a free fit gives 0.70 x at 0.04
        rc, doc, _ = measure(bar(r))
        near(doc, 2 * r)
        assert rc == 0 and doc["pin_width"] is True and doc["px_radius_median"] < 2.5, doc


def test_wide_bar_is_measured_and_not_pinned():
    rc, doc, _ = measure(bar(0.09))
    near(doc, 0.18)
    assert rc == 0 and doc["pin_width"] is False and doc["px_radius_median"] > 2.5, doc


def test_blur_does_not_widen_the_answer():
    for blur in (0.5, 1.2):
        near(measure(bar(0.05), blur=blur)[1], 0.10)


def test_a_slightly_wrong_axis_still_measures_and_reports_the_shift():
    _, doc, _ = measure(bar(0.04), p0=(0.06, 0.03, 0.3), p1=(0.06, 0.03, 3.7))
    near(doc, 0.08)
    assert np.abs(np.array(doc["axis_shift_m"]) - [-0.06, -0.03, 0]).max() < 0.03, doc["axis_shift_m"]


def test_leaning_and_horizontal_bars():
    for p0, p1 in (((-0.8, 0, 0.4), (0.8, 0, 3.6)), ((-2, 0, 2.2), (2, 0, 2.2))):
        d = (np.array(p1) - p0) * 0.05
        _, doc, _ = measure(bar(0.04, p0, p1), p0=tuple(p0 + d), p1=tuple(p1 - d))
        near(doc, 0.08)


def test_square_bar_with_its_section():
    yaw = math.radians(20)
    _, doc, _ = measure(box(0.10, yaw), extra=["--section", "box", "--side-dir={},{},0".format(math.cos(yaw), math.sin(yaw))])
    near(doc, 0.10)


def test_a_covered_frame_is_rejected_and_the_median_holds():
    def cover(s):                                      # a board right in front of one camera
        if s.C[0] < -6:
            s.plane(s.C * [0.7, 0.7, 1], [0, 1, 0], lambda X: np.abs(X[..., 0] - s.C[0] * 0.7) < 1.0, 140.0)
    _, doc, _ = measure(bar(0.04, only=cover))
    near(doc, 0.08)
    assert doc["frames"]["c0"]["status"] == "rejected" and doc["clean_frames"] == 5, doc["frames"]["c0"]


MODEL = '''
import numpy as np
from curves import revolve_faces, revolve_outline
PARAMS = [("r", 0.07, 0.005, 0.3), ("cx", 0.05, -0.2, 0.2), ("cy", -0.04, -0.2, 0.2)]
THIN_WIDTHS = {"r": ("part.thin.json", "radius")}
VIEW_PREFIXES = ("post_side",)
def pose(P):
    return np.eye(3), np.array([P["cx"], P["cy"], 0.0])
def build(P):
    return revolve_faces("post", [(P["r"], 0.0), (P["r"], 4.0)], sides=12), [("post_top", "cap", (-P["r"], 0, 4), (P["r"], 0, 4))]
def view_edges(P, C, f):
    return [("post_side" + t, "post", p) for t, p in revolve_outline([(P["r"], 0.3), (P["r"], 3.7)], C, n=4)]
'''


def fit(d, extra=()):
    (d / "model.py").write_text(MODEL, encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = pf_fit.main(["--model", str(d / "model.py"), "--frames", str(d / "frames.json"), "--out-dir", str(d / "fit"),
                          "--min-size", "20", "--min-sharp", "0", "--radii", "20,12,7,5,4"] + list(extra))
    p = d / "fit" / "params.json"
    return rc, json.loads(p.read_text(encoding="utf-8"))["P"], buf.getvalue()


def test_pf_fit_holds_the_pin_and_finds_the_axis():
    _, doc, d = measure(bar(0.04))
    _, P, log = fit(d, ["--no-eval"])
    assert abs(P["r"] - doc["radius_m"]) <= 0.005 * doc["radius_m"] + 5e-5, (P, doc["radius_m"])   # 4 decimals
    assert abs(P["cx"]) < 0.01 and abs(P["cy"]) < 0.03, P       # y is the viewing direction, seen over 75 deg
    assert "pinned to the measured width" in log


# ----------------------------------------------------------------------------- known-bad
def refused(doc, rc):
    assert rc == 1 and doc["status"] != "ok" and doc["width_m"] is None and doc["pin_width"] is True, doc


def test_known_bad_blank_picture():
    rc, doc, _ = measure(lambda s: None)
    refused(doc, rc)


def test_known_bad_axis_in_empty_space():
    rc, doc, _ = measure(bar(0.04), p0=(-2.0, 0, 0.3), p1=(-2.0, 0, 3.7))
    refused(doc, rc)


def test_known_bad_axis_crosses_the_bar():
    rc, doc, _ = measure(bar(0.04), p0=(-0.5, 0, 1.5), p1=(0.5, 0, 2.5))
    refused(doc, rc)


def test_known_bad_square_bar_called_round():
    rc, doc, _ = measure(box(0.14, 0.0), views=cams(8.0, (-45, -32, -19, -6, 7, 20, 33, 45)))
    assert doc["status"] == "inconsistent", (doc["status"], doc["spread_rel"], doc["width_m"])
    refused(doc, rc)


def test_known_bad_one_bar_in_two_frames_only():
    rc, doc, _ = measure(bar(0.04), extra=["--only-frames", "c1,c4"])
    refused(doc, rc)


def test_known_bad_pin_without_a_measurement():
    d = Path(tempfile.mkdtemp())
    (d / "model.py").write_text(MODEL, encoding="utf-8")
    for doc in (None, {"status": "no_measurement", "radius_m": None}, {"status": "ok", "radius_m": 0}):
        if doc is not None:
            (d / "part.thin.json").write_text(json.dumps(doc), encoding="utf-8")
        try:
            load_model(str(d / "model.py"))
        except ModelError:
            continue
        raise AssertionError("accepted {}".format(doc))


def test_known_bad_old_params_disagree_with_the_pin():
    _, _, d = measure(bar(0.04))
    fit(d, ["--no-eval"])
    p = d / "fit" / "params.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["P"]["r"] = 0.06
    p.write_text(json.dumps(doc), encoding="utf-8")
    rc, _, log = fit(d, ["--eval-only"])
    assert rc == 2 and "fit again" in log, (rc, log[-300:])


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
