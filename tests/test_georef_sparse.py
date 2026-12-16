#!/usr/bin/env python3
"""georef_sparse: georeference a sparse model from the drone's GPS telemetry (docs/research/georef-sparse.md).

    python tests/test_georef_sparse.py                    # pure parts (SRT, time map, ENU, gate)
    python tests/test_georef_sparse.py --colmap colmap    # also the model_aligner cases (exit 1 if COLMAP missing)

Synthetic data only: a made-up telemetry track at a made-up place, written as a DJI-style SRT with GPS noise
and the SRT's 1e-6 deg quantisation, and COLMAP text models whose camera centres are the true positions under
a known similarity: single cut frames (docs/research/georef-sparse.md) and a panorama rig laid out like COLMAP's
panorama_sfm, 12 zero-baseline views per frame (docs/research/georef-pano.md; needs COLMAP >= 4). Known-good:
the scale, rotation and translation come back. Known-bad: shuffled GPS, a wrong extraction rate, too few
images or panoramas, a straight-line track, a video longer than its telemetry and a model smaller than its
sibling must all exit 1. Time sync (docs/research/georef-sync.md): a fast level flight whose frames were spread
over the video (linspace) but read in count mode, or carry a constant offset, is recovered by --sync auto;
with --sync off the same input fails like the first real run; an offset beyond the window, shuffled GPS and a
straight line still fail.
"""
import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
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


def fig8(t):
    """Fast, nearly level figure-of-eight (about 8 m/s horizontal, like the real flight): a time error shows
    up horizontally, as on the first real run (docs/research/georef-sync.md, section 1)."""
    a = 2 * math.pi * t / 120.0
    return np.array([150 * math.sin(a), 90 * math.sin(2 * a), 20 + 3 * math.sin(2 * math.pi * t / 97.0)])


def straight(t):
    return np.array([8.0 * t - 600.0, 2.0 * t, 25.0])


def linspace_times(n, duration):
    """n frames spread from the first to the last video frame (one SRT cue per video frame)."""
    last = int(round(duration * CUE_HZ)) - 1
    return [round(k * last / (n - 1)) / CUE_HZ for k in range(n)]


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
    """Rotation matrix -> (w, x, y, z), robust for any angle (largest-component branch)."""
    m = np.asarray(r, float)
    tr = m[0, 0] + m[1, 1] + m[2, 2]
    if tr > 0:
        k = math.sqrt(tr + 1.0) * 2
        q = (0.25 * k, (m[2, 1] - m[1, 2]) / k, (m[0, 2] - m[2, 0]) / k, (m[1, 0] - m[0, 1]) / k)
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        k = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = ((m[2, 1] - m[1, 2]) / k, 0.25 * k, (m[0, 1] + m[1, 0]) / k, (m[0, 2] + m[2, 0]) / k)
    elif m[1, 1] > m[2, 2]:
        k = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = ((m[0, 2] - m[2, 0]) / k, (m[0, 1] + m[1, 0]) / k, 0.25 * k, (m[1, 2] + m[2, 1]) / k)
    else:
        k = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = ((m[1, 0] - m[0, 1]) / k, (m[0, 2] + m[2, 0]) / k, (m[1, 2] + m[2, 1]) / k, 0.25 * k)
    return q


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


BAD = []


def bad_notice(label, rc, rep):
    """Known-bad outcomes are printed now and annotated together at the end: GitHub keeps only 10 notices
    per step, and the numbers of the known-good cases must stay visible."""
    line = f"{label}: exit {rc}, failed: {failed_checks(rep)}"
    print(f"  known-bad {line}", flush=True)
    BAD.append(line)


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


# --- panorama rig (COLMAP panorama_sfm layout, COLMAP 4 text model) ------------------------------------
N_VIEWS = 12                     # panorama_sfm: 4 yaws x 3 pitches, camera 0 is the reference sensor
PANO_FPS = 1.0                   # frames cut at 1 per second, like the real workflow


def pano_names(n):
    return [f"frame_{i + 1:05d}.jpg" for i in range(n)]       # ffmpeg %05d numbering starts at 1


def view_rot(k):
    yaw, pitch = (k % 4) * 90.0 + (45.0 if k >= 8 else 0.0), (-35.0, 0.0, 35.0)[k // 4]
    return rot([1.0, 0.0, 0.0], -pitch) @ rot([0.0, 1.0, 0.0], -yaw)


def q_line(r):
    q = rot_to_q(r)
    return " ".join(f"{v:.12f}" for v in q)


def write_rig_model(folder, panos, enu_true):
    """COLMAP 4 text model: one rig of N_VIEWS zero-baseline cameras, one frame per panorama, images named
    pano_camera<k>/<pano> (python/pycolmap/panorama.py)."""
    folder.mkdir(parents=True, exist_ok=True)
    cams = "".join(f"{k + 1} SIMPLE_PINHOLE 640 640 320 320 320\n" for k in range(N_VIEWS))
    (folder / "cameras.txt").write_text("# Camera list\n" + cams, encoding="utf-8")
    sensors = " ".join(f"CAMERA {k + 1} 1 {q_line(view_rot(k) @ view_rot(0).T)} 0 0 0" for k in range(1, N_VIEWS))
    (folder / "rigs.txt").write_text(f"# Rig list\n1 {N_VIEWS} CAMERA 1 {sensors}\n", encoding="utf-8")
    frames, images = ["# Frame list\n"], ["# Image list\n"]
    for f, (pano, p) in enumerate(zip(panos, enu_true)):
        c = S_TRUE * R_TRUE @ p + T_TRUE
        r_rig = rot([0.1, 1.0, 0.2], 7.0 * f) @ view_rot(0)
        t_rig = -r_rig @ c
        ids = [f * N_VIEWS + k + 1 for k in range(N_VIEWS)]
        frames.append(f"{f + 1} 1 {q_line(r_rig)} {' '.join(f'{v:.12f}' for v in t_rig)} {N_VIEWS} "
                      + " ".join(f"CAMERA {k + 1} {ids[k]}" for k in range(N_VIEWS)) + "\n")
        for k in range(N_VIEWS):
            r_cam = (view_rot(k) @ view_rot(0).T) @ r_rig
            t_cam = (view_rot(k) @ view_rot(0).T) @ t_rig
            images.append(f"{ids[k]} {q_line(r_cam)} {' '.join(f'{v:.12f}' for v in t_cam)} {k + 1} "
                          f"pano_camera{k}/{pano}\n\n")
    (folder / "frames.txt").write_text("".join(frames), encoding="utf-8")
    (folder / "images.txt").write_text("".join(images), encoding="utf-8")
    (folder / "points3D.txt").write_text("# 3D point list\n", encoding="utf-8")


def make_pano_run(run_dir, path_fn, n_panos, seed, duration=None, stray=True, times=None):
    """<run>/sparse/0 (rig), <run>/sparse/1 (2-panorama stray), <run>/sparse_equirectangular/0,
    <run>/images/pano_camera<k>/<pano> (empty files), and the telemetry."""
    duration = n_panos / PANO_FPS if duration is None else duration
    rng = np.random.default_rng(seed)
    run_dir.mkdir(parents=True, exist_ok=True)
    write_srt(run_dir / "flight.SRT", path_fn, duration, rng)
    panos = pano_names(n_panos)
    times = [i / PANO_FPS for i in range(n_panos)] if times is None else times
    enu_true = [path_fn(t) for t in times]
    write_rig_model(run_dir / "sparse" / "0", panos, enu_true)
    if stray:
        write_rig_model(run_dir / "sparse" / "1", panos[:2], enu_true[:2])
    write_model(run_dir / "sparse_equirectangular" / "0", panos, enu_true)
    for k in range(N_VIEWS):
        d = run_dir / "images" / f"pano_camera{k}"
        d.mkdir(parents=True, exist_ok=True)
        for n in panos:
            (d / n).write_bytes(b"")
    return panos, enu_true


def run_pano(run_dir, colmap, *extra, model=None):
    out = run_dir / "georef"
    if out.exists():
        shutil.rmtree(out)
    cmd = [sys.executable, str(SCRIPT), "--model", str(model or run_dir / "sparse" / "0"),
           "--srt", str(run_dir / "flight.SRT"), "--out", str(out), "--colmap", colmap, *extra]
    p = subprocess.run(cmd, capture_output=True, text=True)
    rep_path = out / "georef_report.json"
    rep = json.loads(rep_path.read_text()) if rep_path.is_file() else {}
    text = p.stdout + p.stderr
    al = out / "model_aligner.log"
    if al.is_file():
        text += "\n--- model_aligner.log (tail) ---\n" + al.read_text(errors="replace")[-1200:]
    return p.returncode, rep, text


def test_rig_pure(tmp):
    print("8. Panorama rig: readers, mode, one reference per frame, frame list, telemetry choice, siblings")
    run_dir = tmp / "rigpure"
    panos, enu_true = make_pano_run(run_dir, orbit, 5, seed=21, duration=10.0)
    m = gs.read_model_txt(run_dir / "sparse" / "0")
    check(len(m["frames"]) == 5 and len(m["images"]) == 5 * N_VIEWS, f"5 frames, 60 views: {len(m['frames'])}, {len(m['images'])}")
    check(m["rigs"][1] == {"n_sensors": N_VIEWS, "ref_camera": 1}, f"rig: 12 sensors, reference camera 1: {m['rigs']}")
    check(gs.detect_mode(m) == "rig", "auto mode: rig")
    refs, info = gs.references(m, "rig")
    check(sorted(refs) == [f"pano_camera0/{p}" for p in panos], f"one reference per panorama: {sorted(refs)[:2]}")
    want = S_TRUE * R_TRUE @ enu_true[3] + T_TRUE
    check(np.allclose(refs[f"pano_camera0/{panos[3]}"], want, atol=1e-8), "reference centre = rig centre")
    check(info["n_views"] == 60 and info["max_view_offset_model_units"] < 1e-8, f"zero baseline: {info}")
    single = gs.read_model_txt(run_dir / "sparse_equirectangular" / "0")
    check(gs.detect_mode(single) == "single", "a model without rigs is single mode")
    names = gs.list_frame_names(run_dir / "images")
    check(len(names) == 60 and gs.frame_span(names) == (1, 5, 5, 5), f"views folder: span {gs.frame_span(names)}")
    db = run_dir / "database.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE images (image_id INTEGER PRIMARY KEY, name TEXT, camera_id INTEGER)")
    con.executemany("INSERT INTO images (name, camera_id) VALUES (?, 1)", [(n,) for n in names])
    con.commit()
    con.close()
    check(gs.frame_span(gs.list_frame_names(db)) == (1, 5, 5, 5), "database.db lists every frame")
    other = run_dir / "other.SRT"
    write_srt(other, orbit, 25.0, np.random.default_rng(5))
    tr, used, cands = gs.choose_track([other, run_dir / "flight.SRT"], "rel_alt", duration=10.0, tol=1.0)
    check(used.endswith("flight.SRT") and len(cands) == 2, f"telemetry chosen by span: {used}")
    check(refused(lambda: gs.choose_track([other], "rel_alt", duration=10.0, tol=1.0)),
          "a telemetry span that does not match the video is refused")
    check(refused(lambda: gs.choose_track([other, run_dir / "flight.SRT"], "rel_alt")),
          "two telemetry files and no video length are refused")
    chosen, model, others = gs.resolve_model(run_dir / "sparse", "colmap-not-needed", tmp / "rw")
    check(chosen.name == "0" and others == [{"path": str(run_dir / "sparse" / "1"), "frames": 2, "views": 24}],
          f"parent folder: the largest model, the stray reported: {chosen.name} {others}")
    out = tmp / "rigpure_out"
    rc = gs.main(["--model", str(run_dir / "sparse" / "0"), "--srt", str(run_dir / "flight.SRT"), "--out", str(out),
                  "--frames-from", str(run_dir / "images"), "--video-duration", "10", "--colmap", "colmap-not-needed"])
    rep = json.loads((out / "georef_report.json").read_text())
    check(rc == 1 and "fps count" in rep.get("refused", ""), f"rate from 5 frames is refused (< 100): {rep.get('refused')}")


def test_rig_known_good(tmp, colmap):
    import pymap3d
    print("9. Rig known-good: orbit, 150 panoramas x 12 views, rate from frame count and video length")
    run_dir = tmp / "run"
    panos, enu_true = make_pano_run(run_dir, orbit, 150, seed=31)
    length = ["--video-duration", "150"]
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg and shutil.which("ffprobe"):
        video = run_dir / "clip with spaces.mp4"      # a 150 s video, so the duration comes from ffprobe
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x32:r=1:d=150",
                        "-pix_fmt", "yuv420p", str(video)], check=True)
        length = ["--video", str(video)]
    rc, rep, log = run_pano(run_dir, colmap, "--frames-from", str(run_dir / "images"), *length)
    check(rc == 0 and rep.get("pass"), f"exit 0 and pass ({length[0]}): rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    if not rep.get("aligned_model"):
        return
    s = rep["scale_m_per_unit"]
    check(abs(s * S_TRUE - 1) <= 0.01, f"scale {s:.5f} m/unit within 1 % of {1 / S_TRUE:.5f}")
    out = run_dir / "georef"
    refs_lines = (out / "refs_enu.txt").read_text().strip().splitlines()
    check(len(refs_lines) == 150 and all(ln.startswith("pano_camera0/") for ln in refs_lines),
          f"one reference per panorama: {len(refs_lines)} lines")
    check(rep["mode"] == "rig" and rep["n_reference_images"] == 150 and rep["model_info"]["n_views"] == 1800,
          f"report counts panoramas: mode {rep['mode']}, refs {rep['n_reference_images']}, views {rep['model_info']['n_views']}")
    check(rep["time"]["time_source"].startswith("count") and abs(rep["time"]["rate_from_count"] - 1.0) < 1e-3,
          f"rate from count: {rep['time']}")
    check(rep["other_models"] and rep["other_models"][0]["frames"] == 2, f"stray model reported: {rep['other_models']}")
    al = gs.read_model_txt(out / "aligned_txt")
    refs, _ = gs.references(al, "rig")
    o = json.loads((out / "enu_origin.json").read_text())
    q = np.array([refs[f"pano_camera0/{p}"] for p in panos])
    lat, lon, h = pymap3d.enu2geodetic(q[:, 0], q[:, 1], q[:, 2], o["lat0"], o["lon0"], o["h0"])
    back = np.column_stack(pymap3d.geodetic2enu(lat, lon, h, LAT0, LON0, 0.0))
    err = np.linalg.norm(back - np.array(enu_true), axis=1)
    check(float(np.median(err)) < 0.5, f"panorama centres back at the truth: median {np.median(err):.3f} m")
    views = [v["centre"] for v in al["images"].values() if v["name"].endswith(panos[40])]
    check(len(views) == N_VIEWS and max(np.linalg.norm(v - views[0]) for v in views) < 1e-6,
          "all 12 views of a panorama moved with it")
    eq = rep.get("outputs", {}).get("sparse_equirectangular", {})
    check(eq.get("matched") == 150 and eq.get("median_offset_to_rig_m", 1) < 1e-3,
          f"equirectangular export transformed into the same frame: {eq}")
    check((out / "sparse_points.ply").is_file(), "sparse_points.ply written")
    annotate("notice", f"rig known-good: scale {s:.5f} m/unit (truth {1 / S_TRUE:.5f}, error {abs(s * S_TRUE - 1) * 100:.3f} %), "
                       f"inliers {rep['n_inliers']}/{rep['n_in_model']} panoramas, median 3D error "
                       f"{rep['error_3d_m']['inliers']['median']} m, max {rep['error_3d_m']['inliers']['max']} m, "
                       f"centres vs truth median {np.median(err):.3f} m, video length from {length[0]}")


def test_rig_known_bad(tmp, colmap):
    print("10. Rig known-bad: each must exit 1")
    run_dir = tmp / "run"
    panos, _ = make_pano_run(run_dir, orbit, 150, seed=41)
    common = ["--frames-from", str(run_dir / "images"), "--video-duration", "150"]
    perm = np.random.default_rng(4).permutation(len(panos))
    (run_dir / "shuffled.csv").write_text("".join(f"{p},{perm[i] / PANO_FPS}\n" for i, p in enumerate(panos)),
                                          encoding="utf-8")
    rc, rep, log = run_pano(run_dir, colmap, "--time-map", str(run_dir / "shuffled.csv"))
    check(rc == 1 and not rep.get("pass"), f"rig shuffled GPS: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("rig shuffled GPS", rc, rep)
    rc, rep, log = run_pano(run_dir, colmap, *common, "--fps", str(PANO_FPS * 1.25))
    check(rc == 1 and not rep.get("pass"), f"rig rate 25 % too high: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("rig rate 25 % too high", rc, rep)
    rc, rep, log = run_pano(run_dir, colmap, "--frames-from", str(run_dir / "images"), "--video-duration", "187.5")
    check(rc == 1 and "refused" in rep, f"rig video 25 % longer than the telemetry: rc={rc} {failed_checks(rep)}")
    bad_notice("rig video longer than telemetry", rc, rep)
    rc, rep, log = run_pano(run_dir, colmap, *common, model=run_dir / "sparse" / "1")
    check(rc == 1 and "model is the largest of its siblings" in failed_checks(rep)
          and "reference images in the model" in failed_checks(rep),
          f"rig 2 panoramas (24 views), smaller than its sibling: rc={rc} {failed_checks(rep)}\n{log[-800:]}")
    bad_notice("rig 2 panoramas / smaller sibling", rc, rep)
    lin = tmp / "line"
    make_pano_run(lin, line, 150, seed=43)
    rc, rep, log = run_pano(lin, colmap, "--frames-from", str(lin / "images"), "--video-duration", "150")
    check(rc == 1 and "track is not a line" in failed_checks(rep), f"rig straight track: rc={rc} {failed_checks(rep)}\n{log[-1500:]}")
    bad_notice("rig straight track", rc, rep)


def sync_case(tmp, path_fn, n, times_true, seed, shuffle=False, duration=None):
    """Model centres at the true times (known similarity, 5 cm SfM noise), nominal times in count mode."""
    duration = float(n) if duration is None else duration
    rng = np.random.default_rng(seed)
    srt_path = tmp / f"sync_{seed}.SRT"
    write_srt(srt_path, path_fn, duration, rng)
    tr = gs.read_srt(srt_path)
    pts = np.array([path_fn(t) for t in times_true]) + rng.normal(0, 0.05, (n, 3))
    if shuffle:
        pts = pts[rng.permutation(n)]
    x = (S_TRUE * (R_TRUE @ pts.T)).T + T_TRUE
    return gs.sync_search(x, [k * duration / n for k in range(n)], tr, n, math.hypot(1.5, 0.5))


def test_sync_pure(tmp):
    print("11. Time sync search (pure): fence-post and offset recovered; edge, shuffle, straight line fail")
    gps_dt = 1.0 / GPS_HZ   # the telemetry cannot resolve time finer than its position update
    n = 368
    s = sync_case(tmp, fig8, n, linspace_times(n, n), seed=51)
    fine_fp = 2 * s["steps"]["fine_offset_s"] * (n - 1) / (0.5 * (n - 1))
    check(s["ok"] and abs(s["rate_in_fenceposts"] - 1) <= fine_fp and abs(s["offset_first_frame_s"]) <= gps_dt,
          f"linspace frames read as count: rate {s.get('rate_in_fenceposts')}/(m-1) (truth 1), first-frame offset "
          f"{s.get('offset_first_frame_s')} s (truth 0)")
    check(not s["at_window_edge"] and s["determined"] and s["score_nominal_m"] > 1.58 >= s["score_m"],
          f"inside the window, determined, residual {s['score_nominal_m']} -> {s['score_m']} m: {s['uncertainty']}")
    annotate("notice", f"sync fence-post: rate {s['rate_in_fenceposts']}/(m-1) (truth 1), offset "
                       f"{s['offset_first_frame_s']} s (truth 0), median {s['score_nominal_m']} -> {s['score_m']} m")
    s = sync_case(tmp, fig8, n, [k + 0.6 for k in range(n)], seed=52)
    check(s["ok"] and abs(s["offset_first_frame_s"] - 0.6) <= gps_dt and not s["at_window_edge"] and s["determined"],
          f"injected offset 0.6 s recovered: {s.get('offset_first_frame_s')} s, rate {s.get('rate_in_fenceposts')}/(m-1)")
    annotate("notice", f"sync offset: {s['offset_first_frame_s']} s (truth 0.6), median {s['score_nominal_m']} -> "
                       f"{s['score_m']} m")
    s = sync_case(tmp, fig8, n, [float(k) for k in range(n)], seed=53)
    check(s["ok"] and abs(s["offset_first_frame_s"]) <= gps_dt and abs(s["rate_in_fenceposts"]) <= fine_fp
          and s["determined"], f"right model: no sync needed: {s.get('offset_first_frame_s')} s, "
                               f"{s.get('rate_in_fenceposts')}/(m-1)")
    s = sync_case(tmp, fig8, n, [k + 5.0 for k in range(n)], seed=54, duration=n + 6.0)
    check(s["ok"] and s["at_window_edge"], f"offset 5 s (window 2 s): minimum on the edge: {s.get('offset_mid_s')}")
    s = sync_case(tmp, fig8, n, linspace_times(n, n), seed=55, shuffle=True)
    check(s["ok"] and s["score_m"] > 1.58, f"shuffled GPS: residual stays {s.get('score_m')} m")
    s = sync_case(tmp, straight, 150, [float(k) for k in range(150)], seed=56)
    check(s["ok"] and not s["determined"], f"straight line at constant speed: not determined: {s.get('uncertainty')}")
    s = sync_case(tmp, orbit, 150, [float(k) for k in range(150)], seed=57)
    check(s["ok"] and s["determined"] and not s["at_window_edge"], f"slow orbit: determined: {s.get('uncertainty')}")
    s = sync_case(tmp, fig8, 5, [float(k) for k in range(5)], seed=58, duration=10.0)
    check(not s["ok"], f"5 frames: the search does not run: {s.get('reason')}")


def test_rig_sync(tmp, colmap):
    print("12. Rig time sync: fence-post and offset recovered; --sync off fails like the first real run")
    n, dur = 150, 150.0
    run_dir = tmp / "lin"
    make_pano_run(run_dir, fig8, n, seed=61, duration=dur, stray=False, times=linspace_times(n, dur))
    common = ["--frames-from", str(run_dir / "images"), "--video-duration", str(dur)]
    rc, rep, log = run_pano(run_dir, colmap, *common)
    sy = rep.get("time", {}).get("sync", {})
    check(rc == 0 and rep.get("pass"), f"linspace frames, count mode, sync on: pass: rc={rc} {failed_checks(rep)} "
                                       f"sync {sy}\n{log[-1500:]}")
    s = rep.get("scale_m_per_unit")
    if rep.get("aligned_model"):
        check(abs(s * S_TRUE - 1) <= 0.01, f"scale {s:.5f} m/unit within 1 % of {1 / S_TRUE:.5f}")
        check(str(sy.get("nearest_model", "")).startswith("span"), f"nearest model reported as span: {sy.get('nearest_model')}")
        annotate("notice", f"rig sync fence-post: scale {s:.5f} (truth {1 / S_TRUE:.5f}), inliers {rep['n_inliers']}/"
                           f"{rep['n_in_model']}, median {rep['error_3d_m']['inliers']['median']} m, rate "
                           f"{sy.get('rate_in_fenceposts')}/(m-1), offset {sy.get('offset_first_frame_s')} s")
    # Known-bad, recorded from the first real run (tests/known_bad/README.md): the same input without sync.
    rc, rep, log = run_pano(run_dir, colmap, *common, "--sync", "off")
    eh, ev = rep.get("error_horizontal_m", {}).get("all", {}), rep.get("error_vertical_m", {}).get("all", {})
    check(rc == 1 and not rep.get("pass") and (eh.get("median") or 0) > 3 * (ev.get("median") or 1e9),
          f"--sync off: fails with horizontal >> vertical error: rc={rc} {failed_checks(rep)} H {eh} V {ev}")
    bad_notice("rig linspace frames read as count, sync off (first real run)", rc, rep)
    off_dir = tmp / "off"
    make_pano_run(off_dir, fig8, n, seed=62, duration=dur, stray=False, times=[k + 0.6 for k in range(n)])
    rc, rep, log = run_pano(off_dir, colmap, "--frames-from", str(off_dir / "images"), "--video-duration", str(dur))
    sy = rep.get("time", {}).get("sync", {})
    check(rc == 0 and rep.get("pass") and abs(sy.get("offset_first_frame_s", 9) - 0.6) <= 1.0 / GPS_HZ,
          f"offset 0.6 s: recovered and pass: rc={rc} {failed_checks(rep)} offset {sy.get('offset_first_frame_s')}")
    far = tmp / "far"
    make_pano_run(far, fig8, n, seed=63, duration=dur + 6.0, stray=False, times=[k + 5.0 for k in range(n)])
    rc, rep, log = run_pano(far, colmap, "--fps", "1")
    check(rc == 1 and "time sync minimum inside the search window" in failed_checks(rep),
          f"offset 5 s: minimum on the window edge: rc={rc} {failed_checks(rep)}")
    bad_notice("rig offset beyond the sync window", rc, rep)


def colmap_major(exe):
    ver = subprocess.run([exe, "help"], capture_output=True, text=True)
    text = (ver.stdout + ver.stderr).strip()
    m = re.search(r"COLMAP\s+(\d+)\.", text)
    return (int(m.group(1)) if m else 0), " | ".join(text.splitlines()[:2])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--colmap", help="COLMAP executable; runs the model_aligner cases and fails if missing")
    ap.add_argument("--require-rig", action="store_true", help="fail when COLMAP is older than 4 (no rigs)")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        test_srt_parse(tmp)
        test_time_map(tmp)
        test_enu()
        test_line_and_gate()
        test_images_txt(tmp)
        test_rig_pure(tmp)
        test_sync_pure(tmp)
        if a.colmap:
            exe = shutil.which(a.colmap)
            check(exe is not None, f"COLMAP found: {a.colmap}")
            if exe:
                major, ver = colmap_major(exe)
                annotate("notice", "COLMAP: " + ver)
                cases = [("good", test_known_good), ("bad", test_known_bad)]
                if major >= 4:
                    cases += [("rig_good", test_rig_known_good), ("rig_bad", test_rig_known_bad),
                              ("rig_sync", test_rig_sync)]
                else:
                    print(f"(rig cases skipped: COLMAP {major} has no rigs/frames)")
                    check(not a.require_rig, f"--require-rig: COLMAP >= 4 needed, found {ver}")
                for sub, fn in cases:
                    d = tmp / sub
                    d.mkdir()
                    fn(d, exe)
        else:
            print("(model_aligner cases skipped: no --colmap)")
    if BAD:
        annotate("notice", "known-bad (" + str(len(BAD)) + "): " + " | ".join(BAD))
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
