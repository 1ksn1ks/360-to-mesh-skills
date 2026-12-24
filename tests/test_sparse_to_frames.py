#!/usr/bin/env python3
"""sparse_to_frames: the georeferenced COLMAP model -> raw/frames.json, raw/frames/, points.ply
(docs/research/pano-downstream.md).

    python tests/test_sparse_to_frames.py                    # text models, no COLMAP
    python tests/test_sparse_to_frames.py --colmap colmap    # also georef_sparse -> sparse_to_frames (COLMAP >= 4)

Synthetic data only: the panorama rig is laid out like COLMAP's panorama_sfm (12 zero-baseline SIMPLE_PINHOLE
views per frame, pano_camera<k>/<pano>), written by the georef test's own writer, with tiny PNG views.
Known-good: every view comes out under its own name and basename, projects known points to the pixels of its
true pose, the skills' loaders and split_frames.py see every view, and the cloud loads; single cut frames
(PINHOLE, SIMPLE_RADIAL within 1 px) too. Known-bad: an unaligned or failed georeference, EQUIRECTANGULAR,
distortion over 1 px, rig poses that contradict frames.txt, a missing view, a wrong image size, shared
basenames with --link none, an existing raw/frames.json, a mode mismatch, and a repeated frame name in the
shared loader all fail.
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
SCRIPT = SCRIPTS / "sparse_to_frames.py"
FAILS, BAD = [], []

sys.path.insert(0, str(SCRIPTS))
import pflib  # noqa: E402
import sparse_to_frames as stf  # noqa: E402

spec = importlib.util.spec_from_file_location("test_georef_sparse", ROOT / "tests" / "test_georef_sparse.py")
tg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tg)

SIZE, FOCAL = 32, 16.0          # 90 deg views, like panorama_sfm's hfov 90
N_PANOS = 5


def annotate(level, msg):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        enc = str(msg)[-3000:].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::{level} title=test_sparse_to_frames::{enc}", flush=True)


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'}  {msg}", flush=True)
    if not cond:
        FAILS.append(msg)
        annotate("error", msg)


def run(*args):
    p = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def bad(label, rc, log, needle):
    ok = rc == 1 and needle.lower() in log.lower()
    check(ok, f"known-bad {label}: exit 1 naming '{needle}' (rc={rc}) {log.strip()[-300:] if not ok else ''}")
    BAD.append(f"{label}: rc={rc}")


def colour(f, k):
    return (40 + 10 * k, 20 + 30 * f, 7)


def save_png(path, size, rgb, fmt="PNG"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, rgb).save(path, fmt)


# --- Synthetic cases ----------------------------------------------------------------------------------
def rig_case(tmp, name, n=N_PANOS):
    """<case>/run/images/pano_camera<k>/<pano> (PNG), <case>/georef/{georef_report.json, sparse/}."""
    case = tmp / name
    panos = tg.pano_names(n)
    enu = [tg.orbit(float(i)) for i in range(n)]
    model = case / "georef" / "sparse"
    tg.write_rig_model(model, panos, enu)
    (model / "cameras.txt").write_text("# Camera list\n" + "".join(
        f"{k + 1} SIMPLE_PINHOLE {SIZE} {SIZE} {FOCAL} {SIZE / 2} {SIZE / 2}\n" for k in range(tg.N_VIEWS)),
        encoding="utf-8")
    pts = [tg.S_TRUE * tg.R_TRUE @ (p + np.array([0.0, 0.0, -30.0])) + tg.T_TRUE for p in enu]
    (model / "points3D.txt").write_text("# 3D point list\n" + "".join(
        f"{i + 1} {float(p[0])!r} {float(p[1])!r} {float(p[2])!r} 100 110 120 0.5\n" for i, p in enumerate(pts)), encoding="utf-8")
    for f, pano in enumerate(panos):
        for k in range(tg.N_VIEWS):
            save_png(case / "run" / "images" / f"pano_camera{k}" / pano, (SIZE, SIZE), colour(f, k))
    write_report(case / "georef", "rig")
    return case, panos, enu


def write_report(georef, mode, ok=True):
    tg.gs.write_json(Path(georef) / "georef_report.json", {
        "pass": ok, "mode": mode, "scale_m_per_unit": 1 / tg.S_TRUE, "aligned_model": None,
        "checks": [] if ok else [{"check": "inlier ratio", "ok": False}]})


def single_case(tmp, name, cam_line="1 PINHOLE 40 30 30 30 20 15", n=6):
    case = tmp / name
    names = [f"seq/cut_{i:05d}.jpg" for i in range(n)]
    enu = [tg.orbit(2.0 * i) for i in range(n)]
    model = case / "georef" / "sparse"
    tg.write_model(model, names, enu)
    (model / "cameras.txt").write_text("# Camera list\n" + cam_line + "\n", encoding="utf-8")
    (model / "points3D.txt").write_text("# 3D point list\n1 0.5 0.25 -1.0 10 20 30 0.4\n2 1.5 0.5 -1.0 10 20 30 0.4\n",
                                        encoding="utf-8")
    w, h = int(cam_line.split()[2]), int(cam_line.split()[3])
    for i, nm in enumerate(names):
        save_png(case / "run" / "images" / nm, (w, h), (i * 30, 60, 90), fmt="JPEG")
    write_report(case / "georef", "single")
    return case, names


def true_cam_from_world(f, k, enu):
    """The pose write_rig_model gave view k of frame f (model units)."""
    c = tg.S_TRUE * tg.R_TRUE @ enu[f] + tg.T_TRUE
    r_rig = tg.rot([0.1, 1.0, 0.2], 7.0 * f) @ tg.view_rot(0)
    rel = tg.view_rot(k) @ tg.view_rot(0).T
    return rel @ r_rig, rel @ (-r_rig @ c)


# --- Tests --------------------------------------------------------------------------------------------
def test_rig_good(tmp):
    print("1. Rig known-good: unique names, poses, loaders, photo_index, cloud")
    case, panos, enu = rig_case(tmp, "rig_good")
    scene = case / "scene"
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", scene)
    check(rc == 0, f"exit 0: rc={rc} {log[-400:]}")
    if rc != 0:
        return
    doc = json.loads((scene / "raw" / "frames.json").read_text())
    recs = doc["frames"]
    n = N_PANOS * tg.N_VIEWS
    check(len(recs) == n, f"one record per view: {len(recs)} == {n}")
    check(len({r["name"] for r in recs}) == n, "names unique")
    check(len({os.path.basename(r["file"]) for r in recs}) == n, "file basenames unique")
    check(all({"pano", "view", "rig_frame"} <= set(r) for r in recs), "pano, view, rig_frame on every record")
    check(recs[0]["file"].startswith("frames/") and "_c" in recs[0]["name"], f"flat name: {recs[0]['file']}")
    FR = pflib.load_frames(str(scene / "raw" / "frames.json"))
    check(len(FR) == n, f"pflib.load_frames sees every view: {len(FR)}")
    worst_px, worst_c, wrong_img = 0.0, 0.0, []
    for f, pano in enumerate(panos):
        cents = []
        for k in range(tg.N_VIEWS):
            stem = os.path.splitext(pano)[0] + f"_c{k:02d}"
            fr = FR[stem]
            r, t = true_cam_from_world(f, k, enu)
            ahead = np.array([[0.1, -0.2, 1.0], [-0.3, 0.25, 2.0], [0.0, 0.0, 0.5]])   # camera frame, z > 0
            X = (ahead - t) @ r                                                         # world: r.T @ (x - t)
            pc = X @ r.T + t
            want = np.stack([FOCAL * pc[:, 0] / pc[:, 2] + SIZE / 2, FOCAL * pc[:, 1] / pc[:, 2] + SIZE / 2], 1)
            uv, _ = pflib.proj(fr, X)
            worst_px = max(worst_px, float(np.abs(uv - want).max()))
            cents.append(fr["c2w"][:3, 3])
            if Image.open(fr["file"]).getpixel((3, 3)) != colour(f, k):
                wrong_img.append(stem)
        cents = np.array(cents)
        worst_c = max(worst_c, float(np.linalg.norm(cents - cents[0], axis=1).max()))
    check(worst_px < 1e-6, f"every view projects known points to its true pixels: worst {worst_px:.2e} px")
    check(worst_c < 1e-9, f"views of one panorama share a centre: worst {worst_c:.2e}")
    check(not wrong_img, f"each flat name links its own view image: wrong {wrong_img[:3]}")
    rep = json.loads((scene / "raw" / "frames_report.json").read_text())
    check(rep["n_panoramas"] == N_PANOS and rep["n_views"] == n and rep["max_distortion_px"] == 0
          and rep["poses"]["composed_from_frames"] == n, f"report: {rep['n_panoramas']} panos, {rep['n_views']} views")
    cloud = pflib.load_points(str(scene / "raw" / "reconstruction" / "points.ply"))
    check(cloud.shape == (N_PANOS, 3), f"points.ply from points3D.txt loads: {cloud.shape}")
    # split_frames.py on the converted scene: one patch straight ahead of each view of panorama 2
    parts = {}
    for k in range(tg.N_VIEWS):
        r, t = true_cam_from_world(2, k, enu)
        g = np.array([[x, y, 1.0] for x in (-0.3, 0.0, 0.3) for y in (-0.3, 0.0, 0.3)])
        parts[f"p{k:02d}"] = ((g - t) @ r).tolist()      # camera -> world: r.T @ (g - t)
    (case / "parts.json").write_text(json.dumps(parts))
    p = subprocess.run([sys.executable, str(SCRIPTS / "split_frames.py"), "--frames", str(scene / "raw" / "frames.json"),
                        "--parts", str(case / "parts.json"), "--out", str(case / "photo_index.json"),
                        "--min-px", "4"], capture_output=True, text=True)
    idx = json.loads((case / "photo_index.json").read_text()) if p.returncode == 0 else {}
    own = [k for k in range(tg.N_VIEWS)
           if f"p{k:02d}" in idx.get(f"{os.path.splitext(panos[2])[0]}_c{k:02d}{os.path.splitext(panos[2])[1]}", {})]
    check(len(own) == tg.N_VIEWS, f"split_frames.py keys each view on its own: {len(own)}/12 views list their patch "
                                  f"({p.stdout.strip()[-200:]}{p.stderr.strip()[-300:]})")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", scene)
    bad("existing raw/frames.json", rc, log, "never overwritten")


def test_single_good(tmp):
    print("2. Single cut frames known-good: PINHOLE, SIMPLE_RADIAL within 1 px, --link none")
    case, names = single_case(tmp, "single_good")
    (case / "georef" / "sparse_points.ply").write_text(
        "ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\n"
        "end_header\n0 0 0\n1 2 3\n", encoding="ascii")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    check(rc == 0, f"PINHOLE: exit 0: rc={rc} {log[-300:]}")
    if rc == 0:
        FR = pflib.load_frames(str(case / "scene" / "raw" / "frames.json"))
        check(sorted(FR) == [f"seq__cut_{i:05d}" for i in range(6)], f"flat names: {sorted(FR)[:2]}")
        cloud = pflib.load_points(str(case / "scene" / "raw" / "reconstruction" / "points.ply"))
        check(cloud.shape == (2, 3), "sparse_points.ply copied")
        f0 = FR["seq__cut_00000"]
        r = tg.rot([1.0, 0.3, 0.1], 10.0)
        c = tg.S_TRUE * tg.R_TRUE @ tg.orbit(0.0) + tg.T_TRUE
        check(np.allclose(f0["c2w"][:3, 3], c, atol=1e-9) and np.allclose(f0["c2w"][:3, :3], r.T, atol=1e-9),
              "c2w = inverse of the COLMAP world-to-camera pose")
    for k, want_ok in (("0", True), ("0.05", True), ("0.1", False)):
        c2, _ = single_case(tmp, f"radial_{k}", cam_line=f"1 SIMPLE_RADIAL 40 30 30 20 15 {k}")
        rc, log = run("--georef", c2 / "georef", "--images", c2 / "run" / "images", "--scene", c2 / "scene")
        if want_ok:
            rep = json.loads((c2 / "scene" / "raw" / "frames_report.json").read_text()) if rc == 0 else {}
            check(rc == 0 and rep.get("max_distortion_px", 9) <= 1.0,
                  f"SIMPLE_RADIAL k={k}: exit 0, corner shift {rep.get('max_distortion_px')} px: {log[-200:]}")
        else:
            bad(f"SIMPLE_RADIAL k={k} (corner shift > 1 px)", rc, log, "distortion")
    c3, _ = single_case(tmp, "single_none")
    rc, log = run("--georef", c3 / "georef", "--images", c3 / "run" / "images", "--scene", c3 / "scene",
                  "--link", "none")
    ok = rc == 0
    if ok:
        FR = pflib.load_frames(str(c3 / "scene" / "raw" / "frames.json"))
        ok = all(os.path.isfile(f["file"]) for f in FR.values())
    check(ok, f"--link none with unique basenames keeps the original paths: rc={rc} {log[-200:]}")


def test_known_bad(tmp):
    print("3. Known-bad: unaligned, failed georef, equirectangular, rig contradictions, missing/wrong images")
    case, _, _ = rig_case(tmp, "no_report")
    (case / "georef" / "georef_report.json").unlink()
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("no georef report (unaligned model)", rc, log, "not georeferenced")
    check(not (case / "scene" / "raw").exists(), "nothing written on refusal")

    case, _, _ = rig_case(tmp, "georef_failed")
    write_report(case / "georef", "rig", ok=False)
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("georeference failed", rc, log, "georeference failed")

    case, _ = single_case(tmp, "equirect", cam_line="1 EQUIRECTANGULAR 40 30 40 30")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("EQUIRECTANGULAR camera", rc, log, "EQUIRECTANGULAR")

    case, _ = single_case(tmp, "fisheye", cam_line="1 OPENCV_FISHEYE 40 30 30 30 20 15 0 0 0 0")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("fisheye camera", rc, log, "not supported")

    case, _, _ = rig_case(tmp, "contradiction")
    imgs = case / "georef" / "sparse" / "images.txt"
    lines = imgs.read_text().splitlines()
    i = next(j for j, ln in enumerate(lines) if ln.endswith("pano_camera5/" + tg.pano_names(1)[0]))
    tok = lines[i].split()
    tok[5] = repr(float(tok[5]) + 0.01)
    lines[i] = " ".join(tok)
    imgs.write_text("\n".join(lines) + "\n")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("images.txt pose contradicts frames.txt/rigs.txt", rc, log, "disagree")

    case, panos, _ = rig_case(tmp, "missing_view")
    (case / "run" / "images" / "pano_camera7" / panos[3]).unlink()
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("a view file missing", rc, log, "missing")

    case, panos, _ = rig_case(tmp, "wrong_size")
    save_png(case / "run" / "images" / "pano_camera2" / panos[1], (SIZE + 1, SIZE), (0, 0, 0))
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("a view whose size differs from its camera", rc, log, "differ in size")

    case, _, _ = rig_case(tmp, "wrong_images_dir")
    rc, log = run("--georef", case / "georef", "--images", case / "run", "--scene", case / "scene")
    bad("--images one level too high", rc, log, "missing")

    case, _, _ = rig_case(tmp, "link_none")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene",
                  "--link", "none")
    bad("--link none with the 12 views' shared basenames", rc, log, "basename")

    case, _, _ = rig_case(tmp, "mode_mismatch")
    write_report(case / "georef", "single")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("report says single, model is a rig", rc, log, "looks like rig")

    case, _, _ = rig_case(tmp, "no_points")
    (case / "georef" / "sparse" / "points3D.txt").write_text("# 3D point list\n")
    rc, log = run("--georef", case / "georef", "--images", case / "run" / "images", "--scene", case / "scene")
    bad("no 3D points", rc, log, "no 3D points")

    # The real defect (research note rows 2-3): views named by basename used to collapse to one frame.
    fj = tmp / "dup_frames.json"
    fj.write_text(json.dumps({"frames": [
        {"file": f"images/pano_camera{k}/frame_00001.jpg", "width": 32, "height": 32, "fx": 16, "fy": 16,
         "cx": 16, "cy": 16, "c2w": np.eye(4).tolist()} for k in range(12)]}))
    try:
        pflib.load_frames(str(fj))
        raised = False
    except ValueError as e:
        raised = "more than once" in str(e)
    check(raised, "known-bad: 12 views keyed by one basename raise in frame.load_frames instead of collapsing to 1")
    BAD.append("repeated frame name in the loader: raises")


def test_pure():
    print("4. Pure parts: flat names, distortion, camera rule")
    check(stf.flat_name("pano_camera3/frame_00001.jpg") == ("frame_00001_c03.jpg", "frame_00001.jpg", 3),
          "rig view name")
    check(stf.flat_name("pano_camera11/sub/a.png")[0] == "sub__a_c11.png", "rig view in a subfolder")
    check(stf.flat_name("seq/cut_1.jpg") == ("seq__cut_1.jpg", None, None), "plain name")
    d = stf.distortion_px("SIMPLE_RADIAL", 30, 30, 20, 15, [0.1], 40, 30)
    want = 30 * np.hypot(20 / 30, 15 / 30) * 0.1 * ((20 / 30) ** 2 + (15 / 30) ** 2)
    check(abs(d - want) < 1e-9, f"radial corner shift {d:.4f} == {want:.4f} px")
    try:
        stf.pinhole({"model": "EQUIRECTANGULAR", "params": [64, 32], "width": 64, "height": 32})
        refused = False
    except stf.Refused:
        refused = True
    check(refused, "EQUIRECTANGULAR refused by the camera rule")


def test_colmap_chain(tmp, colmap):
    """georef_sparse.py on the synthetic rig (COLMAP 4.2.1 model_aligner), then this converter on its binary
    output: the panorama centres and the points come back at the true ENU positions."""
    import pymap3d
    print("5. COLMAP chain: georef_sparse -> sparse_to_frames (binary model through model_converter)")
    run_dir = tmp / "chain"
    n = 120
    panos, enu_true = tg.make_pano_run(run_dir, tg.orbit, n, seed=41)
    model = run_dir / "sparse" / "0"
    (model / "cameras.txt").write_text("# Camera list\n" + "".join(
        f"{k + 1} SIMPLE_PINHOLE {SIZE} {SIZE} {FOCAL} {SIZE / 2} {SIZE / 2}\n" for k in range(tg.N_VIEWS)),
        encoding="utf-8")
    # one observed ground point per panorama, 30 m below it, tracked by its reference view
    ground = [p + np.array([0.0, 0.0, -30.0]) for p in enu_true]
    lines = (model / "images.txt").read_text().splitlines()
    out, i, pid, img_of = [], 0, 0, {}
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        i += 1
        if ln.strip() and not ln.startswith("#"):
            nxt = lines[i] if i < len(lines) else ""
            if ln.split()[-1].startswith("pano_camera0/"):
                pid += 1
                out.append(f"{SIZE / 2} {SIZE / 2} {pid}")
                img_of[pid] = int(ln.split()[0])
            else:
                out.append(nxt)
            i += 1
    (model / "images.txt").write_text("\n".join(out) + "\n")
    pts = [tg.S_TRUE * tg.R_TRUE @ g + tg.T_TRUE for g in ground]
    (model / "points3D.txt").write_text("# 3D point list\n" + "".join(
        f"{j + 1} {float(p[0])!r} {float(p[1])!r} {float(p[2])!r} 100 110 120 0.5 {img_of[j + 1]} 0\n"
        for j, p in enumerate(pts)), encoding="utf-8")
    for k in range(tg.N_VIEWS):
        for f, pano in enumerate(panos):
            save_png(run_dir / "images" / f"pano_camera{k}" / pano, (SIZE, SIZE), colour(f % 8, k))
    rc, rep, log = tg.run_pano(run_dir, colmap, "--frames-from", str(run_dir / "images"), "--video-duration", str(n))
    check(rc == 0 and rep.get("pass"), f"georef_sparse passes: rc={rc} {tg.failed_checks(rep)}\n{log[-800:]}")
    if rc != 0:
        return
    scene = run_dir / "scene"
    rc, log = run("--georef", run_dir / "georef", "--images", run_dir / "images", "--scene", scene,
                  "--colmap", colmap)
    check(rc == 0, f"sparse_to_frames on the binary georef output: rc={rc} {log[-600:]}")
    if rc != 0:
        return
    FR = pflib.load_frames(str(scene / "raw" / "frames.json"))
    check(len(FR) == n * tg.N_VIEWS, f"every view converted: {len(FR)} == {n * tg.N_VIEWS}")
    o = json.loads((run_dir / "georef" / "enu_origin.json").read_text())

    def to_truth_frame(q):
        q = np.asarray(q, float)
        lat, lon, h = pymap3d.enu2geodetic(q[:, 0], q[:, 1], q[:, 2], o["lat0"], o["lon0"], o["h0"])
        return np.column_stack(pymap3d.geodetic2enu(lat, lon, h, tg.LAT0, tg.LON0, 0.0))

    conv = np.array([FR[os.path.splitext(p)[0] + "_c00"]["c2w"][:3, 3] for p in panos])
    refs, _ = tg.gs.references(tg.gs.read_model_txt(run_dir / "georef" / "aligned_txt"), "rig")
    geo = np.array([refs[f"pano_camera0/{p}"] for p in panos])
    same = float(np.abs(conv - geo).max())
    check(same < 1e-6, f"converted centres equal the georeference's aligned centres: worst {same:.2e} m")
    err = np.linalg.norm(to_truth_frame(conv) - np.array(enu_true), axis=1)
    bound = float(np.hypot(tg.gs.GPS_H_ACC_M, tg.gs.GPS_V_ACC_M))   # the georef gate's median bound (1.58 m)
    check(float(np.median(err)) <= bound,
          f"converted panorama centres at the truth: median {np.median(err):.3f} m (georef gate {bound:.2f} m)")
    spread = max(float(np.linalg.norm(FR[os.path.splitext(panos[40])[0] + f"_c{k:02d}"]["c2w"][:3, 3]
                                      - FR[os.path.splitext(panos[40])[0] + "_c00"]["c2w"][:3, 3]))
                 for k in range(tg.N_VIEWS))
    check(spread < 1e-6, f"the 12 views of a panorama share its centre after the transform: {spread:.2e} m")
    orth = max(float(np.abs(f["c2w"][:3, :3].T @ f["c2w"][:3, :3] - np.eye(3)).max()) for f in FR.values())
    check(orth < 1e-6, f"c2w rotations stay orthonormal after the similarity: worst {orth:.2e}")
    cloud = to_truth_frame(pflib.load_points(str(scene / "raw" / "reconstruction" / "points.ply")))
    perr = np.min(np.linalg.norm(cloud[:, None, :] - np.array(ground)[None], axis=2), axis=1)
    check(len(cloud) == n and float(np.median(perr)) <= bound,
          f"sparse_points.ply copied and at the true ground points: {len(cloud)} points, median {np.median(perr):.3f} m")
    rep2 = json.loads((scene / "raw" / "frames_report.json").read_text())
    annotate("notice", f"chain: georef scale {rep['scale_m_per_unit']:.5f} m/unit, {rep2['n_panoramas']} panoramas, "
                       f"{rep2['n_views']} views, centres vs truth median {np.median(err):.3f} m, "
                       f"rig pose check {rep2['poses']['max_centre_disagreement']:.2e}, "
                       f"points median {np.median(perr):.3f} m")


def main():
    test_photo_count_by_gsd()
    ap = argparse.ArgumentParser()
    ap.add_argument("--colmap", help="COLMAP >= 4 executable; runs the georef -> convert chain")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        test_pure()
        test_rig_good(tmp)
        test_single_good(tmp)
        test_known_bad(tmp)
        if a.colmap:
            exe = shutil.which(a.colmap)
            check(exe is not None, f"COLMAP found: {a.colmap}")
            if exe:
                major, ver = tg.colmap_major(exe)
                annotate("notice", "COLMAP: " + ver)
                check(major >= 4, f"COLMAP >= 4 for rigs: {ver}")
                if major >= 4:
                    test_colmap_chain(tmp, exe)
        else:
            print("(COLMAP chain skipped: no --colmap)")
    if BAD:
        annotate("notice", "known-bad (" + str(len(BAD)) + "): " + " | ".join(BAD))
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0




# --- photo count by GSD (was test_photo_index_gsd.py).
PHOTO_INDEX = SCRIPTS / 'split_frames.py'
pi_FAILS = []

def pi_check(cond, msg):
    print(f"  {('ok  ' if cond else 'FAIL')}  {msg}", flush=True)
    if not cond:
        pi_FAILS.append(msg)

def look_at(eye, target):
    """OpenCV camera->world: x right, y down, z forward."""
    eye, target = (np.asarray(eye, float), np.asarray(target, float))
    z = target - eye
    z /= np.linalg.norm(z)
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    c2w = np.eye(4)
    c2w[:3, 0], c2w[:3, 1], c2w[:3, 2], c2w[:3, 3] = (x, y, z, eye)
    return c2w.tolist()

def frame(name, eye, fx, target=(0.0, 0.0, 2.5)):
    return {'name': name, 'file': f'{name}.jpg', 'width': 2000, 'height': 2000, 'fx': fx, 'fy': fx, 'cx': 1000, 'cy': 1000, 'c2w': look_at(eye, target)}

def box_parts(cx=0.0, cy=0.0):
    pts = [[cx + x, cy + y, z] for x in np.linspace(-4, 4, 9) for y in (-3, 3) for z in np.linspace(0, 5, 6)]
    pts += [[cx + x, cy + y, z] for x in (-4, 4) for y in np.linspace(-3, 3, 7) for z in np.linspace(0, 5, 6)]
    return {'walls': pts}

def pi_run(tmp, frames, parts, *extra):
    fj, pj, out = (tmp / 'frames.json', tmp / 'parts.json', tmp / 'photo_index.json')
    fj.write_text(json.dumps({'frames': frames}), encoding='utf-8')
    pj.write_text(json.dumps(parts), encoding='utf-8')
    proc = subprocess.run([sys.executable, str(PHOTO_INDEX), '--frames', str(fj), '--parts', str(pj), '--out', str(out), *extra], capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout + proc.stderr)
    text = proc.stdout
    photos = int(text.split('photos=')[1].split()[0]) if 'photos=' in text else -1
    index = json.loads(out.read_text(encoding='utf-8')) if out.is_file() else {}
    return (photos, index, text)

def test_photo_count_by_gsd():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frames = [frame('tele40', (40.0, 0.0, 20.0), 1000.0), frame('wide40', (-40.0, 0.0, 20.0), 300.0), frame('near15', (0.0, -15.0, 8.0), 600.0)]
        photos, index, text = pi_run(tmp, frames, box_parts())
        print('1. GSD rule (default 0.10 m/px)')
        pi_check(photos == 2, f'two frames count (tele 45 m + near 16 m): photos={photos}')
        pi_check('tele40.jpg' in index and 'near15.jpg' in index and ('wide40.jpg' not in index), sorted(index))
        pi_check('best GSD' in text, 'summary reports the best GSD')
        photos, index, _ = pi_run(tmp, frames, box_parts(), '--max-dist', '25')
        print('2. --max-dist 25 is still an optional extra cap (the old rule)')
        pi_check(photos == 1 and sorted(index) == ['near15.jpg'], f'only the 16 m frame: {sorted(index)}')
        far = [frame('far80', (80.0, 0.0, 40.0), 500.0, target=(0.0, 0.0, 2.5))]
        photos, index, text = pi_run(tmp, far, box_parts())
        print('3. seen only from far away -> photos 0 and the fringe hint')
        pi_check(photos == 0 and (not index), f'photos={photos}')
        pi_check('mass only (fringe)' in text, 'fringe hint printed: ' + text.strip().replace('\n', ' | '))
        photos, _index, _ = pi_run(tmp, far, box_parts(), '--max-gsd', '0.2')
        pi_check(photos == 1, f'a larger --max-gsd counts it: photos={photos}')
    print(f"\n{('FAILED: ' + str(len(pi_FAILS)) if pi_FAILS else 'ALL PASSED')}")
    if pi_FAILS:
        raise AssertionError('photo count failed: %s' % (len(pi_FAILS),))


if __name__ == "__main__":
    sys.exit(main())
