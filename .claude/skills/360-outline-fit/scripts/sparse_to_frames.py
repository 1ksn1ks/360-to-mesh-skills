#!/usr/bin/env python3
"""sparse_to_frames.py - turn a georeferenced COLMAP model into the scene's raw/frames.json, raw/frames/ and
raw/reconstruction/points.ply, the inputs every downstream skill reads.

Default path: the 360 panorama rig output of georef_sparse.py --mode rig (COLMAP panorama_sfm: one frame per
panorama, 12 SIMPLE_PINHOLE views named pano_camera<k>/<pano>). Second path: single cut frames (--mode single).

    sparse_to_frames.py --georef <georef_sparse --out dir> --images <folder COLMAP read the images from>
                        --scene <scene root> [--mode auto|rig|single] [--link hard|symlink|copy|none]
                        [--colmap colmap]

Method and every bound: docs/research/pano-downstream.md.
1. The georeference must have passed: <georef>/georef_report.json "pass": true. Its mode picks the path
   (--mode overrides; a model that disagrees with the mode is refused).
2. Model: <georef>/sparse (text read directly; binary through `colmap model_converter`). Rig images take
   their pose from the frame: cam_from_world = sensor_from_rig * rig_from_world (rigs.txt, frames.txt), the
   pose COLMAP 4 itself uses; it must agree with images.txt (centre within 1e-6 of the scene extent,
   rotation within 1e-6 rad) or the model contradicts itself and is refused.
3. Cameras: SIMPLE_PINHOLE and PINHOLE; SIMPLE_RADIAL, RADIAL and OPENCV only when the distortion moves no
   image corner by more than 1 px (a quarter of the 4 px outline-fit edge gate); everything else, including
   EQUIRECTANGULAR (sparse_equirectangular/, the spherical pipeline), is refused.
4. Names: pano_camera<k>/<rel> -> <rel stem, "/" -> "__">_c<kk><ext>; other names "/" -> "__". The skills key
   photos by file basename, and the 12 views of a panorama share one, so each view gets its own name.
   Every record keeps pano, view and rig_frame for grouping.
5. Images: linked (hard link by default) into <scene>/raw/frames/<flat name>; each must exist and its size
   must equal its camera's size. --link none keeps the original paths and needs unique basenames.
6. Outputs: raw/frames.json (OpenCV c2w, metres, z up), raw/reconstruction/points.ply (<georef>/
   sparse_points.ply, else written from points3D.txt), raw/frames_report.json. Nothing is overwritten.

Exit codes: 0 written, 1 refused (the message says why), 2 usage.
Dependencies: numpy, Pillow; the repo's georef_sparse readers; COLMAP (BSD-3-Clause) as a program for
binary models only.
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import georef_sparse as gs  # noqa: E402

Refused = gs.Refused

# --- Bounds (docs/research/pano-downstream.md, section 3) ---------------------------------------------
# A quarter of the 4 px outline-fit edge gate (AGENTS.md): an ignored lens term cannot use up the gate.
MAX_DISTORTION_PX = 1.0
# Text rounding at >= 9 significant digits stays far below these; a larger gap is a contradiction.
POSE_CENTRE_REL_TOL = 1e-6
POSE_ROT_TOL_RAD = 1e-6

PINHOLE_MODELS = ("SIMPLE_PINHOLE", "PINHOLE")
RADIAL_MODELS = ("SIMPLE_RADIAL", "RADIAL", "OPENCV")
VIEW_RE = re.compile(r"^pano_camera(\d+)/(.+)$")


# --- Readers ------------------------------------------------------------------------------------------
def read_cameras_txt(path):
    """cameras.txt: CAMERA_ID MODEL WIDTH HEIGHT PARAMS[] -> {id: {model, width, height, params}}."""
    cams = {}
    for tok in gs._data_lines(path):
        cams[int(tok[0])] = {"model": tok[1].upper(), "width": int(tok[2]), "height": int(tok[3]),
                             "params": [float(v) for v in tok[4:]]}
    return cams


def pose_from(qw, qx, qy, qz, tx, ty, tz):
    m = np.eye(4)
    m[:3, :3] = gs.qvec_to_rot(qw, qx, qy, qz)
    m[:3, 3] = (tx, ty, tz)
    return m


def read_image_poses(path):
    """images.txt -> {image_id: (name, camera_id, cam_from_world 4x4)} (two lines per image)."""
    out = {}
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        i += 1
        if not ln or ln.startswith("#"):
            continue
        tok = ln.split()
        if len(tok) < 10:
            continue
        out[int(tok[0])] = (" ".join(tok[9:]), int(tok[8]), pose_from(*map(float, tok[1:8])))
        i += 1  # POINTS2D line
    return out


def read_rig_sensors(path):
    """COLMAP 4 rigs.txt: RIG_ID NUM_SENSORS [REF_TYPE REF_ID [TYPE ID HAS_POSE [QW QX QY QZ TX TY TZ]]...]
    -> {rig_id: {camera_id: sensor_from_rig 4x4 or None}}; the reference sensor is the identity."""
    rigs = {}
    for tok in gs._data_lines(path):
        rig, n, k = int(tok[0]), int(tok[1]), 2
        sensors = {}
        if n > 0:
            if tok[k].upper() == "CAMERA":
                sensors[int(tok[k + 1])] = np.eye(4)
            k += 2
            for _ in range(n - 1):
                typ, sid, has = tok[k].upper(), int(tok[k + 1]), int(tok[k + 2])
                k += 3
                pose = None
                if has:
                    pose = pose_from(*map(float, tok[k:k + 7]))
                    k += 7
                if typ == "CAMERA":
                    sensors[sid] = pose
        rigs[rig] = sensors
    return rigs


def read_frame_poses(path):
    """COLMAP 4 frames.txt -> {frame_id: (rig_id, rig_from_world 4x4, [(camera_id, image_id)])}."""
    frames = {}
    for tok in gs._data_lines(path):
        num = int(tok[9])
        data = tok[10:10 + 3 * num]
        members = [(int(data[j + 1]), int(data[j + 2])) for j in range(0, len(data), 3)
                   if data[j].upper() == "CAMERA"]
        frames[int(tok[0])] = (int(tok[1]), pose_from(*map(float, tok[2:9])), members)
    return frames


def text_model(model_dir, colmap, work):
    """Folder holding the model as text: the model itself, or a model_converter copy under work."""
    model_dir = Path(model_dir)
    if (model_dir / "images.txt").is_file():
        return model_dir
    if not gs.is_model_dir(model_dir):
        raise Refused(f"{model_dir} is not a COLMAP model (no images.bin or images.txt)")
    gs.load_model(colmap, model_dir, work)     # raises Refused when model_converter fails
    return Path(work)


# --- Poses --------------------------------------------------------------------------------------------
def rot_angle(a, b):
    """Angle of a^T b. atan2(|skew part|, (trace - 1) / 2) stays accurate near zero, where acos of the trace
    turns 1e-12 rounding into 1e-6 rad (CI run 50619812671)."""
    r = a[:3, :3].T @ b[:3, :3]
    s = 0.5 * math.sqrt((r[2, 1] - r[1, 2]) ** 2 + (r[0, 2] - r[2, 0]) ** 2 + (r[1, 0] - r[0, 1]) ** 2)
    return float(math.atan2(s, (np.trace(r) - 1.0) / 2.0))


def centre(cam_from_world):
    return -cam_from_world[:3, :3].T @ cam_from_world[:3, 3]


def compose_poses(images, rigs, frames):
    """-> ({image_id: cam_from_world}, {image_id: frame_id}, check info). Rig images: sensor_from_rig *
    rig_from_world, checked against images.txt; images outside any frame (or with an unknown sensor pose):
    images.txt."""
    poses = {i: p for i, (_, _, p) in images.items()}
    frame_of, composed = {}, {}
    for fid, (rig_id, rig_from_world, members) in frames.items():
        sensors = rigs.get(rig_id, {})
        for cam_id, img_id in members:
            if img_id not in images:
                continue
            frame_of[img_id] = fid
            s = sensors.get(cam_id)
            if s is not None:
                composed[img_id] = s @ rig_from_world
    cs = np.array([centre(p) for p in poses.values()]) if poses else np.zeros((1, 3))
    extent = float(np.linalg.norm(cs.max(0) - cs.min(0))) if len(cs) else 0.0
    tol = POSE_CENTRE_REL_TOL * max(extent, 1.0)
    worst_c, worst_r, bad = 0.0, 0.0, []
    for img_id, p in composed.items():
        dc = float(np.linalg.norm(centre(p) - centre(poses[img_id])))
        dr = rot_angle(p, poses[img_id])
        worst_c, worst_r = max(worst_c, dc), max(worst_r, dr)
        if dc > tol or dr > POSE_ROT_TOL_RAD:
            bad.append(images[img_id][0])
        poses[img_id] = p
    info = {"composed_from_frames": len(composed), "from_images_txt": len(poses) - len(composed),
            "max_centre_disagreement": worst_c, "max_rotation_disagreement_rad": worst_r,
            "centre_tolerance": tol, "rotation_tolerance_rad": POSE_ROT_TOL_RAD}
    if bad:
        raise Refused(f"{len(bad)} image pose(s) in images.txt disagree with frames.txt/rigs.txt (worst centre "
                      f"{worst_c:.3g} model units, rotation {worst_r:.3g} rad; bounds {tol:.3g}, "
                      f"{POSE_ROT_TOL_RAD:g}), e.g. {bad[:3]}. COLMAP 4 uses the frame pose; the model files "
                      "contradict each other. Write the model again with colmap model_converter.")
    return poses, frame_of, info


# --- Cameras ------------------------------------------------------------------------------------------
def distortion_px(model, fx, fy, cx, cy, k, w, h):
    """Largest pixel shift the lens terms give at an image corner (COLMAP's radial / OpenCV forms)."""
    k1, k2, p1, p2 = (list(k) + [0.0] * 4)[:4]
    worst = 0.0
    for u, v in ((0, 0), (w, 0), (0, h), (w, h)):
        x, y = (u - cx) / fx, (v - cy) / fy
        r2 = x * x + y * y
        rad = k1 * r2 + k2 * r2 * r2
        dx = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
        dy = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
        worst = max(worst, math.hypot(fx * dx, fy * dy))
    return worst


def pinhole(cam):
    """camera -> (fx, fy, cx, cy, distortion px at the worst corner). Refused for any other model."""
    m, p, w, h = cam["model"], cam["params"], cam["width"], cam["height"]
    if m == "SIMPLE_PINHOLE":
        return p[0], p[0], p[1], p[2], 0.0
    if m == "PINHOLE":
        return p[0], p[1], p[2], p[3], 0.0
    if m in RADIAL_MODELS:
        if m == "OPENCV":
            fx, fy, cx, cy, k = p[0], p[1], p[2], p[3], p[4:8]
        else:
            fx = fy = p[0]
            cx, cy, k = p[1], p[2], p[3:]
        d = distortion_px(m, fx, fy, cx, cy, k, w, h)
        if d > MAX_DISTORTION_PX:
            raise Refused(f"camera model {m}: the distortion moves an image corner by {d:.2f} px (bound "
                          f"{MAX_DISTORTION_PX} px); the skills project without distortion. Undistort first "
                          "(colmap image_undistorter) and georeference the undistorted model.")
        return fx, fy, cx, cy, d
    if m == "EQUIRECTANGULAR":
        raise Refused("camera model EQUIRECTANGULAR (sparse_equirectangular/ or the spherical pipeline) has no "
                      "focal length; the skills are pinhole. Convert the rig model <georef>/sparse, whose 12 "
                      "views per panorama are pinhole.")
    raise Refused(f"camera model {m} is not supported (pinhole only; radial terms up to {MAX_DISTORTION_PX} px). "
                  "Undistort first with colmap image_undistorter.")


# --- Names --------------------------------------------------------------------------------------------
def flat_name(name):
    """COLMAP image name -> (flat file name, pano or None, view or None)."""
    m = VIEW_RE.match(name)
    if m:
        k, rel = int(m.group(1)), m.group(2)
        stem, ext = os.path.splitext(rel)
        return f"{stem.replace('/', '__')}_c{k:02d}{ext}", rel, k
    return name.replace("/", "__"), None, None


def image_size(path):
    from PIL import Image
    try:
        with Image.open(path) as im:
            return im.size
    except Exception as e:  # unreadable file: say which
        raise Refused(f"{path}: not a readable image ({type(e).__name__}: {e})")


def place(src, dst, link):
    if link == "hard":
        try:
            os.link(src, dst)
        except OSError as e:
            raise Refused(f"hard link {src} -> {dst} failed ({e}); the images and the scene must share a volume. "
                          "Use --link symlink or --link copy.")
    elif link == "symlink":
        os.symlink(os.path.abspath(src), dst)
    else:
        shutil.copy2(src, dst)


# --- Points -------------------------------------------------------------------------------------------
def points_from_txt(path):
    """points3D.txt -> (N x 3 xyz, N x 3 uint8 rgb)."""
    xyz, rgb = [], []
    if Path(path).is_file():
        for tok in gs._data_lines(path):
            xyz.append([float(v) for v in tok[1:4]])
            rgb.append([int(v) for v in tok[4:7]])
    return np.array(xyz, float).reshape(-1, 3), np.array(rgb, np.uint8).reshape(-1, 3)


def write_ply(path, xyz, rgb):
    head = ("ply\nformat ascii 1.0\n" f"element vertex {len(xyz)}\n"
            "property double x\nproperty double y\nproperty double z\n"
            "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(head)
        for p, c in zip(xyz, rgb):
            fh.write(f"{float(p[0])!r} {float(p[1])!r} {float(p[2])!r} {int(c[0])} {int(c[1])} {int(c[2])}\n")


def ply_vertex_count(path):
    with open(path, "rb") as fh:
        for _ in range(64):
            ln = fh.readline().decode("ascii", "replace").strip()
            if ln.startswith("element vertex"):
                return int(ln.split()[2])
            if ln == "end_header" or not ln:
                break
    return 0


# --- Convert ------------------------------------------------------------------------------------------
def convert(georef, images_dir, scene, link="hard", mode="auto", colmap="colmap"):
    georef, images_dir, scene = Path(georef), Path(images_dir), Path(scene)
    rep_path = georef / "georef_report.json"
    if not rep_path.is_file():
        raise Refused(f"{rep_path} not found: the model is not georeferenced. Run georef_sparse.py first; the "
                      "skills need metres from the drone's GPS (AGENTS.md).")
    grep = json.loads(rep_path.read_text(encoding="utf-8"))
    if grep.get("pass") is not True:
        failed = [c.get("check") for c in grep.get("checks") or [] if not c.get("ok")]
        raise Refused(f"the georeference failed ({grep.get('refused') or failed}); fix it before converting.")
    model_dir = Path(grep.get("aligned_model") or georef / "sparse")
    if not gs.is_model_dir(model_dir):
        model_dir = georef / "sparse"
    raw = scene / "raw"
    out_frames, out_dir = raw / "frames.json", raw / "frames"
    out_ply, out_rep = raw / "reconstruction" / "points.ply", raw / "frames_report.json"
    for p in (out_frames, out_ply, out_rep):
        if p.exists():
            raise Refused(f"{p} exists; raw/ is never overwritten (SCHEMA.md). Use a new scene folder.")

    with tempfile.TemporaryDirectory() as td:
        txt = text_model(model_dir, colmap, td)
        cams = read_cameras_txt(txt / "cameras.txt")
        images = read_image_poses(txt / "images.txt")
        rigs = read_rig_sensors(txt / "rigs.txt") if (txt / "rigs.txt").is_file() else {}
        frames = read_frame_poses(txt / "frames.txt") if (txt / "frames.txt").is_file() else {}
        detected = gs.detect_mode(gs.read_model_txt(txt))
        xyz, rgb = points_from_txt(txt / "points3D.txt")
    want = grep.get("mode") if mode == "auto" else mode
    want = want or detected
    if want != detected:
        raise Refused(f"mode {want} (from {'the georef report' if mode == 'auto' else '--mode'}) but the model "
                      f"looks like {detected} (rigs.txt/frames.txt).")
    if not images:
        raise Refused(f"{model_dir} holds no registered images")
    poses, frame_of, pose_info = compose_poses(images, rigs, frames)

    intr, max_dist = {}, 0.0
    for cid in sorted({c for _, c, _ in images.values()}):
        if cid not in cams:
            raise Refused(f"camera {cid} is used by an image but missing from cameras.txt")
        intr[cid] = pinhole(cams[cid])
        max_dist = max(max_dist, intr[cid][4])

    records, seen, stems, missing, wrong_size = [], {}, {}, [], []
    for img_id in sorted(images, key=lambda i: images[i][0]):
        name, cid, _ = images[img_id]
        flat, pano, view = flat_name(name)
        if flat in seen or os.path.splitext(flat)[0] in stems:
            other = seen.get(flat) or stems.get(os.path.splitext(flat)[0])
            raise Refused(f"images {other!r} and {name!r} map to one flat name {flat!r}; rename one.")
        seen[flat], stems[os.path.splitext(flat)[0]] = name, name
        src = images_dir / name
        if not src.is_file():
            missing.append(name)
            continue
        cam = cams[cid]
        if image_size(src) != (cam["width"], cam["height"]):
            wrong_size.append(f"{name} {image_size(src)} vs camera {cam['width']}x{cam['height']}")
        fx, fy, cx, cy, _ = intr[cid]
        c2w = np.linalg.inv(poses[img_id])
        rec = {"name": os.path.splitext(flat)[0], "file": None, "_src": src, "_flat": flat,
               "width": cam["width"], "height": cam["height"], "fx": fx, "fy": fy, "cx": cx, "cy": cy,
               "c2w": [[float(v) for v in row] for row in c2w], "colmap_name": name, "camera_model": cam["model"]}
        if img_id in frame_of:
            rec["rig_frame"] = frame_of[img_id]
        if pano is not None:
            rec["pano"], rec["view"] = pano, view
        records.append(rec)
    if missing:
        raise Refused(f"{len(missing)} of {len(images)} image file(s) missing under {images_dir}, e.g. "
                      f"{missing[:3]}. --images must be the folder COLMAP read them from (rig: <run>/images, which "
                      "holds pano_camera<k>/).")
    if wrong_size:
        raise Refused(f"{len(wrong_size)} image(s) differ in size from their camera, e.g. {wrong_size[:3]}; "
                      "these are not the images the model was solved on.")
    if link == "none":
        bases = {}
        for r in records:
            bases.setdefault(os.path.basename(str(r["_src"])), []).append(r["colmap_name"])
        clash = {b: n for b, n in bases.items() if len(n) > 1}
        if clash:
            b = next(iter(clash))
            raise Refused(f"--link none: {len(clash)} file basename(s) are shared, e.g. {b!r} by {clash[b][:3]}; "
                          "the skills key photos by basename (photo_index.json). Use --link hard|symlink|copy.")
    n_points = len(xyz)
    ply_src = georef / "sparse_points.ply"
    if ply_src.is_file():
        n_points = ply_vertex_count(ply_src)
    if n_points == 0:
        raise Refused("the model holds no 3D points; the skills need the sparse cloud.")

    # Everything checked: write.
    out_ply.parent.mkdir(parents=True, exist_ok=True)
    if link != "none":
        out_dir.mkdir(parents=True, exist_ok=True)
    for r in records:
        src = r.pop("_src")
        flat = r.pop("_flat")
        if link == "none":
            try:
                r["file"] = Path(os.path.relpath(src, raw)).as_posix()
            except ValueError:                      # another drive
                r["file"] = str(Path(src).resolve())
            continue
        dst = out_dir / flat
        if dst.exists():
            if not (dst.stat().st_size == src.stat().st_size and dst.read_bytes() == src.read_bytes()):
                raise Refused(f"{dst} exists with other content; raw/ is never overwritten.")
        else:
            place(src, dst, link)
        r["file"] = f"frames/{flat}"
    if ply_src.is_file():
        shutil.copyfile(ply_src, out_ply)
        ply_from = str(ply_src)
    else:
        write_ply(out_ply, xyz, rgb)
        ply_from = "points3D.txt"
    by_model = {}
    for c in intr:
        by_model[cams[c]["model"]] = by_model.get(cams[c]["model"], 0) + 1
    panos = {r.get("rig_frame") for r in records if "rig_frame" in r}
    source = {"tool": "sparse_to_frames.py", "georef": str(georef), "model": str(model_dir), "mode": want,
              "world": "local ENU metres (x east, y north, z up); c2w camera->world, OpenCV axes",
              "enu_origin": grep.get("enu_origin"), "scale_m_per_unit": grep.get("scale_m_per_unit")}
    gs.write_json(out_frames, {"source": source, "frames": records})
    report = {"pass": True, "mode": want, "n_views": len(records),
              "n_panoramas": len(panos) if want == "rig" else None, "n_points": n_points,
              "camera_models": by_model, "max_distortion_px": round(max_dist, 4), "poses": pose_info,
              "link": link, "points_from": ply_from, "frames_json": str(out_frames), "points": str(out_ply)}
    gs.write_json(out_rep, report)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--georef", required=True, help="georef_sparse.py --out folder (georef_report.json, sparse/)")
    ap.add_argument("--images", required=True, help="folder COLMAP read the images from (rig: <run>/images)")
    ap.add_argument("--scene", required=True, help="scene root; writes raw/frames.json, raw/frames/, "
                                                   "raw/reconstruction/points.ply, raw/frames_report.json")
    ap.add_argument("--mode", default="auto", choices=("auto", "rig", "single"))
    ap.add_argument("--link", default="hard", choices=("hard", "symlink", "copy", "none"))
    ap.add_argument("--colmap", default="colmap", help="COLMAP executable (binary models only)")
    a = ap.parse_args(argv)
    try:
        rep = convert(a.georef, a.images, a.scene, a.link, a.mode, a.colmap)
    except Refused as e:
        print(f"sparse_to_frames: REFUSED: {e}", file=sys.stderr)
        return 1
    unit = f"{rep['n_panoramas']} panoramas, " if rep["n_panoramas"] is not None else ""
    print(f"sparse_to_frames: {rep['mode']}: {unit}{rep['n_views']} views, {rep['n_points']} points, cameras "
          f"{rep['camera_models']}, max distortion {rep['max_distortion_px']} px")
    print(f"  frames: {rep['frames_json']}\n  points: {rep['points']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
