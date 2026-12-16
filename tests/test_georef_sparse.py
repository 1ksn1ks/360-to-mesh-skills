#!/usr/bin/env python3
"""georef_sparse: georeference a sparse model from the drone's GPS telemetry (docs/research/georef-sparse.md).

    python tests/test_georef_sparse.py                    # pure parts (SRT, time map, ENU, gate)
    python tests/test_georef_sparse.py --colmap colmap    # also the model_aligner cases (exit 1 if COLMAP missing)

Synthetic data only: a made-up telemetry track at a made-up place, written as a DJI-style SRT with GPS noise
and the SRT's 1e-6 deg quantisation, and a COLMAP text model whose camera centres are the true positions under
a known similarity. Known-good: the scale, rotation and translation come back. Known-bad: shuffled GPS, a wrong
extraction rate, 2 images and a straight-line track must all exit 1.
"""
import argparse
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts" / "georef_sparse.py"
FAILS = []

spec = importlib.util.spec_from_file_location("georef_sparse", SCRIPT)
gs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gs)

LAT0, LON0 = 10.0, 20.0          # made-up place
CUE_HZ, GPS_HZ = 30.0, 10.0      # one SRT cue per video frame; the receiver updates slower
CUT_FPS = 2.0                    # frames cut from the video at 2 per second


def annotate(level, msg):
    """GitHub Actions annotation (readable from the public check-runs API) when running in CI."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        enc = str(msg)[-3000:].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::{level} title=test_georef_sparse::{enc}", flush=True)


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'}  {msg}", flush=True)
    if not cond:
        FAILS.append(msg)
        annotate("error", msg)


def refused(fn):
    try:
        fn()
    except gs.Refused:
        return True
    return False


# --- synthetic data -----------------------------------------------------------------------------------
def orbit(t):
    a = 2 * math.pi * t / 120.0
    return np.array([40 * math.cos(a), 40 * math.sin(a), 20 + 10 * math.sin(2 * math.pi * t / 60.0)])


def line(t):
    return np.array([1.5 * t - 90.0, 0.4 * t, 25.0])


def cue_text(i, t, lat, lon, alt, lon_key="longitude"):
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    pos = (f"[latitude: {lat:.6f}] [{lon_key}: {lon:.6f}] [rel_alt: {alt:.3f} abs_alt: {alt - 70:.3f}] "
           if lat is not None else "")
    return (f"{i}\n{ts(t)} --> {ts(t + 1 / CUE_HZ)}\n<font size=\"28\">FrameCnt: {i}, DiffTime: 33ms\n"
            f"[iso: 100] [shutter: 1/1000.0] [fnum: 1.9] [focal_len: 28.00], {pos}"
            f"[gb_yaw: 0.0 gb_pitch: 0.0 gb_roll: 0.0]</font>\n\n")


def write_srt(path, path_fn, duration, rng, sigma_h=0.3, sigma_v=0.2):
    import pymap3d
    n = int(round(duration * CUE_HZ))
    hold = int(round(CUE_HZ / GPS_HZ))
    parts, fix = [], None
    for i in range(n):
        t = i / CUE_HZ
        if i % hold == 0:
            p = path_fn(t) + rng.normal(0, [sigma_h, sigma_h, sigma_v])
            fix = pymap3d.enu2geodetic(p[0], p[1], p[2], LAT0, LON0, 0.0)
        parts.append(cue_text(i + 1, t, fix[0], fix[1], fix[2]))
    Path(path).write_text("".join(parts), encoding="utf-8")


def rot(ax, deg):
    a, (x, y, z) = math.radians(deg), np.asarray(ax, float) / np.linalg.norm(ax)
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + math.sin(a) * k + (1 - math.cos(a)) * k @ k


def rot_to_q(r):
    w = math.sqrt(max(1e-12, 1 + r[0, 0] + r[1, 1] + r[2, 2])) / 2
    return w, (r[2, 1] - r[1, 2]) / (4 * w), (r[0, 2] - r[2, 0]) / (4 * w), (r[1, 0] - r[0, 1]) / (4 * w)


# Known similarity from ENU metres to model units: c_model = S * R @ p + T.
S_TRUE = 0.137
R_TRUE = rot([0.2, -0.3, 1.0], 117.0)
T_TRUE = np.array([3.1, -1.7, 0.6])


def write_model(folder, names, enu_true):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cameras.txt").write_text("# Camera list\n1 PINHOLE 1000 1000 577.245 577.245 499.5 499.5\n",
                                        encoding="utf-8")
    (folder / "points3D.txt").write_text("# 3D point list\n", encoding="utf-8")
    lines = ["# Image list with two lines of data per image:\n"]
    for k, (n, p) in enumerate(zip(names, enu_true)):
        c = S_TRUE * R_TRUE @ p + T_TRUE
        rc = rot([1.0, 0.3, 0.1], 10.0 + 3 * k)        # any camera orientation
        t = -rc @ c
        q = rot_to_q(rc)
        lines.append(f"{k + 1} {q[0]:.12f} {q[1]:.12f} {q[2]:.12f} {q[3]:.12f} "
                     f"{t[0]:.12f} {t[1]:.12f} {t[2]:.12f} 1 {n}\n\n")
    (folder / "images.txt").write_text("".join(lines), encoding="utf-8")


def make_case(tmp, path_fn, n_frames, seed, duration=120.0):
    rng = np.random.default_rng(seed)
    write_srt(tmp / "flight.SRT", path_fn, duration, rng)
    names = [f"cut_{i:05d}.jpg" for i in range(n_frames)]
    enu_true = [path_fn(i / CUT_FPS) for i in range(n_frames)]
    write_model(tmp / "model", names, enu_true)
    img = tmp / "images"
    img.mkdir(exist_ok=True)
    for n in names:
        (img / n).write_bytes(b"")
    return names, enu_true


def run_script(tmp, colmap, *extra):
    out = tmp / "out"
    if out.exists():
        shutil.rmtree(out)
    cmd = [sys.executable, str(SCRIPT), "--model", str(tmp / "model"), "--srt", str(tmp / "flight.SRT"),
           "--out", str(out), "--colmap", colmap, *extra]
    p = subprocess.run(cmd, capture_output=True, text=True)
    rep_path = out / "georef_report.json"
    rep = json.loads(rep_path.read_text()) if rep_path.is_file() else {}
    text = p.stdout + p.stderr
    al = out / "model_aligner.log"
    if al.is_file():
        text += "\n--- model_aligner.log (tail) ---\n" + al.read_text(errors="replace")[-1200:]
    return p.returncode, rep, text


def bad_notice(label, rc, rep):
    annotate("notice", f"known-bad {label}: exit {rc}, failed: {failed_checks(rep)}")


def failed_checks(rep):
    return [c["check"] for c in rep.get("checks", []) if not c["ok"]] or ([rep["refused"]] if "refused" in rep else [])


# --- pure tests ---------------------------------------------------------------------------------------
def test_srt_parse(tmp):
    print("1. SRT telemetry: DJI fields, 'longtitude' spelling, cues without a fix skipped")
    text = (cue_text(1, 0.0, 10.000001, 20.000002, 12.5) + cue_text(2, 1 / 30, None, None, None)
            + cue_text(3, 2 / 30, 10.000003, 20.000004, 12.6, lon_key="longtitude")
            + cue_text(4, 3 / 30, 0.0, 0.0, 0.0) + cue_text(5, 4 / 30, 10.000005, 20.000006, 12.7))
    p = tmp / "t.SRT"
    p.write_text(text, encoding="utf-8")
    tr = gs.read_srt(p)
    check(tr["n_fixes"] == 3, f"3 fixes kept of 5 cues: {tr['n_fixes']}")
    check(np.allclose(tr["t_start"], [0, 2 / 30, 4 / 30], atol=1e-3), f"cue start times {tr['t_start']}")
    check(abs(tr["lon"][1] - 20.000004) < 1e-9, "longtitude cue read")
    check(abs(tr["alt"][2] - 12.7) < 1e-9, "rel_alt read")
    tra = gs.read_srt(p, "abs_alt")
    check(abs(tra["alt"][0] - (12.5 - 70)) < 1e-9, "abs_alt selectable")
    check(refused(lambda: gs.read_srt(p, "no_such_alt")), "a missing altitude field is refused")
    p.write_text(cue_text(1, 0.0, 10.0, 20.0, 1.0), encoding="utf-8")
    check(refused(lambda: gs.read_srt(p)), "a track with one fix is refused")


def test_time_map(tmp):
    print("2. Frame name -> video time")
    tr = {"t_start": np.array([0.0, 100.0]), "t_end": np.array([0.0, 100.0 + 1 / 30])}
    check(gs.frame_index("cut_00012_v3.jpg") == 12, "longest digit run is the frame index")
    check(gs.frame_index("v3_x_7.jpg", r"x_(\d+)") == 7, "--name-regex group")
    names = ["cut_00010.jpg", "cut_00020.jpg"]
    t, info = gs.frame_times(names, tr, fps=2.0, first_index=0)
    check(abs(t["cut_00020.jpg"] - 10.0) < 1e-9 and info["time_source"] == "fps", f"fps: {t}")
    t, info = gs.frame_times(names, tr, fps="span", first_index=0, last_index=200)
    check(abs(t["cut_00020.jpg"] - 20 * 100.0333 / 200) < 1e-2 and info["time_source"].startswith("span"),
          f"span: {t}")
    tmap = tmp / "times.csv"
    tmap.write_text("name,seconds\ncut_00010.jpg,3.5\ncut_00020.jpg,7.25\n", encoding="utf-8")
    t, info = gs.frame_times(names, tr, time_map=gs.read_time_map(tmap))
    check(t == {"cut_00010.jpg": 3.5, "cut_00020.jpg": 7.25} and info["time_source"] == "time_map", f"map: {t}")
    check(refused(lambda: gs.frame_times(names, tr, fps=0.1, first_index=0)), "a frame past the track is refused")
    check(refused(lambda: gs.frame_times(["cut_00010.jpg", "x.jpg"], tr, fps=2.0)), "a name with no number is refused")


def test_enu():
    print("3. ENU from pymap3d")
    e, o = gs.to_enu(np.array([LAT0, LAT0 + 0.001]), np.array([LON0, LON0]), np.array([0.0, 0.0]),
                     origin=(LAT0, LON0, 0.0))
    check(np.allclose(e[0], 0, atol=1e-6), "origin maps to (0, 0, 0)")
    check(110.0 < e[1][1] < 112.0 and abs(e[1][0]) < 0.01, f"0.001 deg north is ~111 m north: {e[1]}")


def test_line_and_gate():
    print("4. Collinearity and the gate on hand-made residuals")
    rng = np.random.default_rng(1)
    acc = math.hypot(gs.GPS_H_ACC_M, gs.GPS_V_ACC_M)
    straight = np.array([line(t) for t in np.arange(0, 120, 0.5)]) + rng.normal(0, 0.3, (240, 3))
    ring = np.array([orbit(t) for t in np.arange(0, 120, 0.5)])
    check(not gs.line_check(straight, acc)["ok"], f"noisy straight pass is a line: {gs.line_check(straight, acc)}")
    check(gs.line_check(ring, acc)["ok"], "an orbit is not a line")
    names = [f"f{i}" for i in range(len(ring))]
    ref = dict(zip(names, ring))
    good = {n: p + rng.normal(0, 0.3, 3) for n, p in ref.items()}
    rep = gs.evaluate(ref, good, 1.0)
    check(rep["pass"], f"aligned within GPS noise passes: {failed_checks(rep)}")
    perm = rng.permutation(len(names))
    shuffled = {n: ring[perm[i]] for i, n in enumerate(names)}
    rep = gs.evaluate(ref, shuffled, 1.0)
    check(not rep["pass"] and "inlier ratio" in failed_checks(rep), f"shuffled fails: {failed_checks(rep)}")
    two = dict(list(ref.items())[:2])
    rep = gs.evaluate(two, {n: p for n, p in two.items()}, 1.0)
    check(not rep["pass"] and "reference images in the model" in failed_checks(rep), f"2 images fail: {failed_checks(rep)}")
    rep = gs.evaluate(ref, {}, float("nan"), aligner_ok=False)
    check(not rep["pass"] and "model_aligner succeeded" in failed_checks(rep), "a failed model_aligner fails")
    # Known-bad (real, CI 2026-12-16, COLMAP 3.9.1): model_aligner reported "Alignment succeeded" and wrote the
    # input model unchanged (scale 1, centres in model units). docs/research/georef-sparse.md, section 4.
    model_units = {n: S_TRUE * R_TRUE @ p + T_TRUE for n, p in ref.items()}
    rep = gs.evaluate(ref, model_units, 1.0)
    check(not rep["pass"] and "median 3D error of the inliers (m)" in failed_checks(rep),
          f"an unaligned model reported as aligned fails: {failed_checks(rep)}")


def test_images_txt(tmp):
    print("5. COLMAP images.txt reader")
    p = [np.array([1.0, 2.0, 3.0]), np.array([-4.0, 5.0, 0.5])]
    write_model(tmp / "m", ["a.jpg", "b.jpg"], p)
    c = gs.read_centres_txt(tmp / "m" / "images.txt")
    want = S_TRUE * R_TRUE @ p[1] + T_TRUE
    check(set(c) == {"a.jpg", "b.jpg"} and np.allclose(c["b.jpg"], want, atol=1e-9), f"centre C = -R^T t: {c}")
    check(abs(gs.similarity_scale(p, [S_TRUE * R_TRUE @ x + T_TRUE for x in p]) - S_TRUE) < 1e-12,
          "similarity scale is exact")


# --- model_aligner tests ------------------------------------------------------------------------------
def test_known_good(tmp, colmap):
    import pymap3d
    print("6. Known-good: orbit, noisy GPS, model under a known similarity")
    names, enu_true = make_case(tmp, orbit, 240, seed=7)
    rc, rep, log = run_script(tmp, colmap, "--fps", str(CUT_FPS), "--images", str(tmp / "images"))
    check(rc == 0 and rep.get("pass"), f"exit 0 and pass: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    if not rep.get("aligned_model"):
        return
    s = rep["scale_m_per_unit"]
    check(abs(s * S_TRUE - 1) <= 0.01, f"scale {s:.5f} m/unit within 1 % of {1 / S_TRUE:.5f}")
    out = tmp / "out"
    al = gs.read_centres_txt(out / "aligned_txt" / "images.txt")
    o = json.loads((out / "enu_origin.json").read_text())
    q = np.array([al[n] for n in names])
    lat, lon, h = pymap3d.enu2geodetic(q[:, 0], q[:, 1], q[:, 2], o["lat0"], o["lon0"], o["h0"])
    back = np.column_stack(pymap3d.geodetic2enu(lat, lon, h, LAT0, LON0, 0.0))
    err = np.linalg.norm(back - np.array(enu_true), axis=1)
    check(float(np.median(err)) < 0.5, f"centres back at the true positions: median {np.median(err):.3f} m")
    shape = np.linalg.norm((q - q.mean(0)) - (np.array(enu_true) - np.mean(enu_true, 0)), axis=1)
    check(float(np.median(shape)) < 0.5, f"rotation recovered (centred shapes agree): median {np.median(shape):.3f} m")
    annotate("notice", f"known-good: scale {s:.5f} m/unit (truth {1 / S_TRUE:.5f}, error {abs(s * S_TRUE - 1) * 100:.3f} %), "
                       f"inliers {rep['n_inliers']}/{rep['n_in_model']}, median 3D error {rep['error_3d_m']['inliers']['median']} m, "
                       f"max {rep['error_3d_m']['inliers']['max']} m, position vs truth median {np.median(err):.3f} m")


def test_known_bad(tmp, colmap):
    print("7. Known-bad: each must exit 1")
    names, _ = make_case(tmp, orbit, 240, seed=11)
    rng = np.random.default_rng(3)
    times = [i / CUT_FPS for i in range(len(names))]
    perm = rng.permutation(len(names))
    (tmp / "shuffled.csv").write_text("".join(f"{n},{times[perm[i]]}\n" for i, n in enumerate(names)),
                                      encoding="utf-8")
    rc, rep, log = run_script(tmp, colmap, "--time-map", str(tmp / "shuffled.csv"))
    check(rc == 1 and not rep.get("pass"), f"shuffled GPS: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("shuffled GPS", rc, rep)
    rc, rep, log = run_script(tmp, colmap, "--fps", str(CUT_FPS * 1.25), "--images", str(tmp / "images"))
    check(rc == 1 and not rep.get("pass"), f"rate 25 % too high: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("rate 25 % too high", rc, rep)
    rc, rep, _ = run_script(tmp, colmap, "--fps", str(CUT_FPS / 1.25), "--images", str(tmp / "images"))
    check(rc == 1 and "refused" in rep, f"rate 25 % too low runs past the track: rc={rc} {failed_checks(rep)}")
    bad_notice("rate 25 % too low", rc, rep)

    few = tmp / "few"
    few.mkdir()
    make_case(few, orbit, 240, seed=12)
    write_model(few / "model", ["cut_00000.jpg", "cut_00060.jpg"], [orbit(0.0), orbit(30.0)])
    rc, rep, log = run_script(few, colmap, "--fps", str(CUT_FPS), "--first-index", "0")
    check(rc == 1 and "reference images in the model" in failed_checks(rep), f"2 images: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("2 images", rc, rep)

    lin = tmp / "line"
    lin.mkdir()
    make_case(lin, line, 240, seed=13)
    rc, rep, log = run_script(lin, colmap, "--fps", str(CUT_FPS), "--images", str(lin / "images"))
    check(rc == 1 and "track is not a line" in failed_checks(rep), f"straight track: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("straight track", rc, rep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--colmap", help="COLMAP executable; runs the model_aligner cases and fails if missing")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        test_srt_parse(tmp)
        test_time_map(tmp)
        test_enu()
        test_line_and_gate()
        test_images_txt(tmp)
        if a.colmap:
            exe = shutil.which(a.colmap)
            check(exe is not None, f"COLMAP found: {a.colmap}")
            if exe:
                ver = subprocess.run([exe, "help"], capture_output=True, text=True)
                annotate("notice", "COLMAP: " + " | ".join((ver.stdout + ver.stderr).strip().splitlines()[:2]))
                for sub, fn in (("good", test_known_good), ("bad", test_known_bad)):
                    d = tmp / sub
                    d.mkdir()
                    fn(d, exe)
        else:
            print("(model_aligner cases skipped: no --colmap)")
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
