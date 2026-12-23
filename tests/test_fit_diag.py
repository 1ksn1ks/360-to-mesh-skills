#!/usr/bin/env python3
"""Outline-fit diagnostics: a failed fit says which limit failed, by how much and which way, and a model.py that cannot
be fitted is refused with a message.

    python tests/test_fit_diag.py

No Blender, no images: synthetic masks and metrics records.
Research notes: docs/research/023-universal-sil-coverage.md (section 3 D), docs/research/detail-levels-systemexit.md
Known-bad index: tests/known_bad/README.md
"""
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUTLINE = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
sys.path.insert(0, str(OUTLINE))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import fit_diag  # noqa: E402
import metrics_file  # noqa: E402
import pflib  # noqa: E402
import stage_sessions as ss  # noqa: E402

FAILS = []
H = W = 200


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def rect(y0, y1, x0, x1):
    m = np.zeros((H, W), bool)
    m[y0:y1, x0:x1] = True
    return m


def iou(a, b):
    return round(float((a & b).sum() / max((a | b).sum(), 1)), 3)


def record(model, ref, edge, parts=None):
    r = {"edge_med": edge, "iou": iou(model, ref), "sil": fit_diag.sil_diag(model, ref),
         "limits": [4.0, 0.9], "parts": parts or {}}
    r["why"] = fit_diag.frame_why(r)
    r["pass"] = not r["why"]
    return r


def has(lines, *bits):
    return any(all(b in ln for b in bits) for ln in lines)


def test_sil_diag_signs():
    ref = rect(50, 100, 40, 80)
    d = fit_diag.sil_diag(rect(10, 100, 40, 80), ref)
    check(d["top"] == 40 and d["bottom"] == 0 and d["left"] == 0 and d["right"] == 0,
          "a model 40 px taller: top +40, other sides 0 ({})".format(d))
    d = fit_diag.sil_diag(rect(50, 100, 30, 90), ref)
    check(d["left"] == 10 and d["right"] == 10 and d["area_ratio"] == 1.5, "a wider model: left/right +10 ({})".format(d))
    d = fit_diag.sil_diag(rect(50, 100, 40, 80), np.zeros((H, W), bool))
    check(d["ref_empty"] and "top" not in d, "an empty mask is flagged ({})".format(d))


def test_known_bad_too_tall():
    """Known-bad: the model is 40 px too tall in every frame; the line names the direction, count and median."""
    frames = {"f%02d" % i: record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.5) for i in range(7)}
    lines = fit_diag.summary(frames)
    check(has(lines, "TOO TALL", "7/7", "+40"), "too tall named with 7/7 and +40 ({})".format(lines))
    check(has(lines, "edge > 4 px in 7", "IoU < 0.9 in 7"), "counts by limit ({})".format(lines[:1]))
    check(has(lines, "f00: edge 6.5 > 4 px", "IoU"), "worst frame carries its numbers")
    check(not has(lines, "EMPTY") and not has(lines, "silhouette suspect"), "not blamed on the mask")


def test_known_bad_empty_mask():
    """Known-bad: an empty mask in every frame is named, and not the model."""
    frames = {"f%d" % i: record(rect(50, 100, 40, 80), np.zeros((H, W), bool), 2.0) for i in range(5)}
    lines = fit_diag.summary(frames)
    check(has(lines, "EMPTY", "5/5", "fix the masks"), "empty mask named ({})".format(lines))
    check(not has(lines, "TOO TALL") and not has(lines, "TOO WIDE"), "no model direction from an empty mask")
    check(all(fit_diag.frame_cause(r) == "mask" for r in frames.values()), "cause class mask")


def test_known_bad_edges_pass_iou_fails():
    """Known-bad: edges on the photo lines, IoU low in most frames: check the mask first."""
    frames = {"f%d" % i: record(rect(50, 100, 40, 80), rect(40, 120, 20, 120), 2.1) for i in range(4)}
    frames["ok"] = record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 1.0)
    lines = fit_diag.summary(frames)
    check(has(lines, "silhouette suspect", "4/4", "magenta"), "mask suspect named ({})".format(lines))
    check(not has(lines, "ok:"), "a passing frame is not listed")


def test_without_masks_the_edges_decide():
    """No mask, no IoU: nothing is said about one, and what the photos show in 3D comes before the pixel numbers."""
    bare = {"edge_med": 2.0, "iou": None, "sil": {}, "limits": [4.0, 0.9], "parts": {}, "pass": False,
            "cloud": ["size: the model is 0.51 m too short at its end at 2.9, 0.8", "coverage: 18% of the points"]}
    check(fit_diag.frame_why(bare) == [], "edges within 4 px are enough")
    lines = fit_diag.summary({"f%d" % i: dict(bare, edge_med=7.0) for i in range(3)})
    check(lines[0] == "limits: edge > 4 px in 3 of 3 failing frame(s)" and not has(lines, "IoU") and not has(lines, "mask"),
          "only the edges are named ({})".format(lines))
    check([ln[:8] for ln in lines[1:4]] == ["3D: size", "3D: cove", "f0: edge"], "3D lines, then the frames ({})".format(lines))


def test_shift_width_and_parts():
    up = {"f%d" % i: record(rect(30, 80, 40, 80), rect(50, 100, 40, 80), 9.0) for i in range(3)}
    check(has(fit_diag.summary(up), "shifted UP"), "top + and bottom - read as shifted up")
    wide = {"f%d" % i: record(rect(50, 100, 20, 100), rect(50, 100, 40, 80), 7.0) for i in range(3)}
    check(has(fit_diag.summary(wide), "TOO WIDE", "3/3"), "left + right read as too wide")
    narrow = {"f%d" % i: record(rect(50, 100, 50, 70), rect(50, 100, 40, 80), 7.0) for i in range(3)}
    check(has(fit_diag.summary(narrow), "TOO NARROW"), "too narrow")
    parts = {"f%d" % i: record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 6.0,
                               {"roof_N": [9.5, 120, 0.2], "walls": [1.0, 300, 0.99]}) for i in range(4)}
    lines = fit_diag.summary(parts)
    check(has(lines, "parts off", "roof_N", "4/4") and not has(lines, "walls >"), "the part over the limit is named")
    check(has(lines, "edges only"), "IoU passes, edges fail: edges only")
    mixed = {"a": record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.0),
             "b": record(rect(50, 100, 40, 80), rect(10, 100, 40, 80), 6.0),
             "c": record(rect(50, 100, 40, 80), rect(50, 110, 40, 80), 6.0)}
    check(not has(fit_diag.summary(mixed), "direction:"), "no majority, no direction claimed")


def test_legacy_and_limits_and_pass():
    lines = fit_diag.summary({"f1": {"pass": False, "edge_med": 6.0, "iou": 0.95}, "f2": {"pass": True}})
    check(has(lines, "f1: edge 6 > 4 px") and not has(lines, "direction"), "old record: numbers, no direction")
    check(fit_diag.summary({"f1": {"pass": False}}) != [], "a bare record still gets a line")
    r = {"pass": False, "edge_med": 3.0, "iou": 0.96, "limits": [2.0, 0.95]}
    check(fit_diag.frame_why(r) == ["edge 3 > 2 px"], "the record's own limits are used ({})".format(fit_diag.frame_why(r)))
    good = {"f%d" % i: record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 1.0) for i in range(3)}
    check(fit_diag.summary(good) == [], "all PASS: no summary")


def _scene(d):
    b = Path(d) / "wiki" / "b01"
    b.mkdir(parents=True)
    return b


def test_stage_line_and_lookup():
    with tempfile.TemporaryDirectory() as d:
        b = _scene(d)
        w = Path(d) / "work" / "planefit" / "B01"            # upper-case work folder, lower-case building folder
        w.mkdir(parents=True)
        frames = {"f%02d" % i: record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.5) for i in range(7)}
        now = time.time()
        metrics_file.write_metrics(w / "metrics.json", frames)
        ok, line = ss.fit_result(b, since=now - 1)
        check(not ok and "7/7 frames FAIL" in line, "work/planefit/B01 is read for wiki/b01 ({})".format(line[:80]))
        check("TOO TALL" in line and "not the Blender shell" in line, "stage line carries direction and scope note")
        (w / "metrics.json").unlink()
        metrics_file.write_metrics(w / "metrics_eval.json", frames)
        ok, line = ss.fit_result(b, since=now - 1)
        check(not ok and "looked in" in line and "work" in line, "no verdict: the line names where it looked ({})".format(line))
        hint = ss.check_lines({"checks": ["fit"]}, "wiki/b01", "B01")[0]
        check("work/planefit/b01" in hint and "--eval-only" in hint, "the fit hint names the out-dir and eval-only")


def test_model_lint_refuses_tilt_and_split_sides():
    """pf_fit refuses a model with a free tilt or a side pair fitted apart; pinned or declared ones pass."""
    def lint(extra, **attrs):
        params = [("yaw", 0, -8, 8), ("hu", 4, 3, 5), ("hv", 2.5, 2, 3), ("ze", 3, 2.5, 3.5), ("zr", 4.6, 4, 5.5)] + extra
        return pflib.model_lint(types.SimpleNamespace(NAMES=[p[0] for p in params], LO=np.array([p[2] for p in params], float),
                                                      HI=np.array([p[3] for p in params], float), **attrs))
    free = [("tilt", 0, -3, 3), ("ov_S", 0.3, 0.1, 0.5), ("ov_N", 0.3, 0.1, 0.5)]
    check(lint([("ov", 0.3, 0.1, 0.5)]) == [], "one overhang for both sides passes")
    bad = lint(free)
    check(len(bad) == 2 and "tilt" in bad[0] and "ov_N" in bad[1] and "ov_S" in bad[1], "tilt and split sides ({})".format(bad))
    check(lint([("hv_front", 2, 1, 3), ("hv_back", 2, 1, 3)]) != [], "front and back fitted apart")
    check(lint([("roll_deg", 0.0, -0.001, 0.001)]) == [], "a pinned tilt is measured, not free")
    why = {"tilt": "leaning barn, frames 12 and 40", "ov": "lower over the open bay"}
    check(lint(free, ASYMMETRIC=why) == [], "a declared asymmetry with its reason passes")


def test_known_bad_malformed_model():
    """A model.py without NAMES/X0/LO/HI/build/pose raised SystemExit, which flew past `except Exception` guards and ended
    a thread. The library raises a ValueError; a script still exits 1 with the message, not a traceback."""
    with tempfile.TemporaryDirectory() as d:
        model = Path(d) / "model.py"
        model.write_text("# model\n", encoding="utf-8")
        (Path(d) / "frames.json").write_text("{}", encoding="utf-8")
        try:
            pflib.load_model(str(model))
            got = None
        except Exception as exc:  # noqa: BLE001  - a SystemExit would fly past this clause too
            got = exc
        check(isinstance(got, ValueError) and "must define NAMES" in str(got), "load_model raises a ValueError ({!r})".format(got))
        r = subprocess.run([sys.executable, str(OUTLINE / "pf_critic.py"), "--model", str(model), "--frames",
                            str(Path(d) / "frames.json"), "--out", str(Path(d) / "critic.jpg")],
                           capture_output=True, text=True, timeout=120)
        check(r.returncode == 1 and "must define NAMES" in r.stderr and "Traceback" not in r.stderr,
              "the script exits 1 with the message ({}, {})".format(r.returncode, r.stderr[-300:]))


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(name)
            fn()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
