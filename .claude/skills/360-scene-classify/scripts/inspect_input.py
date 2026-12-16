#!/usr/bin/env python3
"""inspect_input.py - inspect the input before alignment and derive the COLMAP camera setup.

    inspect_input.py inspect --frames <dir> [--cutter <dir>] [--known-cameras <file>]
                             [--declared <json|file>] [--out <file>]
    inspect_input.py check --model <dir> [--profile <file>]

Rule (AGENTS.md; docs/research/input-camera-setup.md): never run alignment on COLMAP defaults.
`inspect` reads image sizes and EXIF with Pillow, detects the view type, resolves the focal in
the order cutter metadata > EXIF > known-tool export (an existing cameras.txt) > declared,
detects rig vs single view per position and file-name ordering, derives the feature_extractor /
matcher / global_mapper flags and writes <scene>/raw/input_profile.json. When no source gives
the focal it exits 1 with a question and never fills a guess.

`check` reads the reconstruction's cameras (pycolmap when installed, else a stdlib reader for
COLMAP cameras.txt / cameras.bin) and fails when camera_sharing = single and the model holds
more than one distinct set of intrinsics, or when the focal was fixed
(ba_refine_focal_length 0) and moved from the profile focal beyond the written precision.
Registered-image count and reprojection error are reported as information only.

Cutter metadata schema (all keys optional):
  manifest.json   view_type, fov_deg, focal_px, width, height, camera_model, views_per_position
  rig_config.json views_per_position (> 1: several views share one position) or a non-empty rigs

Declared JSON keys: view_type, fov_deg, focal_px, ordering, camera_sharing, camera_model, rig.

Exit codes: 0 ok, 1 hard stop (the printed question must be answered), 2 usage.
Stdlib + Pillow only.
"""
import argparse
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp")

# Equirectangular frames are exactly 2:1 by definition (360 deg x 180 deg on a 2:1 grid); the
# tolerance only covers integer rescaling of an export.
EQUIRECT_ASPECT = 2.0
EQUIRECT_TOL = 0.005  # relative

# With ba_refine_focal_length 0 the focal cannot change except by text rounding. COLMAP's text
# writer prints doubles at the default 6 significant digits, which moves a value of this size by
# at most 0.001 px. Anything more means the focal actually moved (research note, "Thresholds").
FOCAL_FIXED_TOL_PX = 1e-3

# exhaustive_matcher is O(n^2) pairs: above 1000 frames that is over 500k pairs, so a large
# unordered set takes vocab_tree_matcher (COLMAP tutorial: vocab tree for large datasets).
EXHAUSTIVE_MAX_FRAMES = 1000

EXIF_TAGS = {"Make": 271, "Model": 272, "FocalLength": 0x920A, "FocalLengthIn35mmFilm": 0xA405}
EXIF_FOCAL_TAGS = (0x920A, 0xA20E, 0xA20F, 0xA210, 0xA214, 0xA405)

# COLMAP camera models whose first parameter is the focal (fx or f). SIMPLE_PLANE is not focal.
FOCAL_MODELS = ("PINHOLE", "SIMPLE_RADIAL", "RADIAL", "OPENCV", "OPENCV_FISHEYE", "FULL_OPENCV", "FOV")
PARAM_COUNT = {"PINHOLE": 4, "SIMPLE_RADIAL": 4, "RADIAL": 5, "OPENCV": 8, "OPENCV_FISHEYE": 8,
               "FULL_OPENCV": 12, "FOV": 4}
# Binary model ids, COLMAP src/colmap/scene/camera.h enum Model (CUSTOM == PINHOLE == 0).
BIN_MODEL_NAMES = {0: "PINHOLE", 1: "SIMPLE_RADIAL", 2: "RADIAL", 3: "OPENCV", 4: "OPENCV_FISHEYE",
                   5: "FULL_OPENCV", 6: "FOV"}


class ProfileStop(Exception):
    """Hard stop: the profile is written with the reason, and the message asks the user."""


def focal_from_fov(fov_deg, width):
    """f = (W/2) / tan(FOV/2), the COLMAP panorama example's formula."""
    return (width / 2.0) / math.tan(math.radians(fov_deg) / 2.0)


def fov_from_focal(focal_px, width):
    return math.degrees(2.0 * math.atan((width / 2.0) / focal_px))


def _rational(value):
    if isinstance(value, tuple):
        num, den = value
        return float(num) / float(den) if den else None
    return float(value)


def _exif_focal(exif, width):
    """(focal_px, basis) from EXIF, or None. True focal + sensor size first, 35mm tag last."""
    focal_mm = _rational(exif[0x920A]) if 0x920A in exif else None
    if focal_mm:
        plane_mm = exif.get(0xA214)  # FocalPlaneXSize, mm
        if plane_mm:
            return focal_mm * width / float(plane_mm), "focal_length+focal_plane_size"
        res, unit = exif.get(0xA20E), exif.get(0xA210)  # FocalPlaneXResolution, unit
        if res and unit in (2, 3, 4):  # inch, cm, mm
            sensor_mm = float(res) * {2: 25.4, 3: 10.0, 4: 1.0}[int(unit)]
            if sensor_mm > 0:
                return focal_mm * width / sensor_mm, "focal_length+focal_plane_resolution"
    f35 = exif.get(0xA405)  # FocalLengthIn35mmFilm
    if f35:
        return float(f35) * width / 36.0, "35mm_equivalent"
    return None


def parse_cameras_text(path):
    """COLMAP cameras.txt -> [{"camera_id", "model", "width", "height", "params"}]."""
    cams = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        cams.append({"camera_id": int(fields[0]), "model": fields[1], "width": int(fields[2]),
                     "height": int(fields[3]), "params": [float(x) for x in fields[4:]]})
    return cams


def _write_cameras_bin(cams):
    """Test helper writer: [u32 id][i32 model_id][u32 w][u32 h][f64 num_params][f64 params...]."""
    out = bytearray()
    for c in cams:
        model_id = {v: k for k, v in BIN_MODEL_NAMES.items()}[c["model"]]
        params = struct.pack("<" + "d" * len(c["params"]), *c["params"])
        out += struct.pack("<IiIId", c["camera_id"], model_id, c["width"], c["height"],
                           float(len(c["params"])))
        out += params
    return bytes(out)


def parse_cameras_bin(path):
    """COLMAP cameras.bin -> the same records. Per camera: [u32 id][i32 model_id][u32 w][u32 h],
    then the parameter count and the f64 params. The count is read as the first f64 (COLMAP 3.6+
    writes it that way) or as a u32 (older layout), whichever fits the remaining bytes."""
    data = Path(path).read_bytes()
    cams = []
    off = 0
    while off + 16 <= len(data):
        cam_id, model_id, w, h = struct.unpack_from("<IiII", data, off)
        name = BIN_MODEL_NAMES.get(model_id, "model-%d" % model_id)
        n = hdr = None
        cand = struct.unpack_from("<d", data, off + 16)[0]
        if cand == int(cand) and cand >= 0 and off + 24 + 8 * int(cand) <= len(data):
            n, hdr = int(cand), 8
        else:
            cand = struct.unpack_from("<I", data, off + 16)[0]
            if off + 20 + 8 * cand <= len(data):
                n, hdr = cand, 4
        if n is None:
            break
        params = list(struct.unpack_from("<" + "d" * n, data, off + 16 + hdr)) if n else []
        cams.append({"camera_id": cam_id, "model": name, "width": w, "height": h, "params": params})
        off += 16 + hdr + 8 * n
    return cams


def read_known_cameras(path):
    path = Path(path)
    if not path.is_file():
        raise ProfileStop("known cameras file not found: %s" % path)
    if path.suffix.lower() == ".bin":
        return parse_cameras_bin(path)
    return parse_cameras_text(path)


def _count_registered_images(model_dir):
    """Registered images: images.txt lines, else images.bin records. None when absent."""
    txt = model_dir / "images.txt"
    if txt.is_file():
        lines = [l for l in txt.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.strip().startswith("#")]
        return len(lines)
    binp = model_dir / "images.bin"
    if binp.is_file():
        data = binp.read_bytes()
        off, count = 0, 0
        while off + 68 <= len(data):
            num_points = struct.unpack_from("<i", data, off + 64)[0]
            if num_points < 0 or off + 64 + 24 * num_points > len(data):
                break
            # id i32 + qvec 4 f64 + tvec 3 f64 + camera_id i32 + num_points i32 + 24 B per point
            off += 64 + 24 * num_points
            count += 1
        return count
    return None


def read_model_cameras(model_dir):
    """(cameras, registered_count). pycolmap when installed and working, else the stdlib reader."""
    model_dir = Path(model_dir)
    try:
        import pycolmap
        rec = pycolmap.Reconstruction(str(model_dir))
        cams = [{"camera_id": int(cid), "model": c.model, "width": int(c.width), "height": int(c.height),
                 "params": [float(p) for p in c.params]} for cid, c in rec.cameras.items()]
        if cams:
            return cams, len(rec.images)
    except Exception:
        pass
    for name in ("cameras.bin", "cameras.txt"):
        p = model_dir / name
        if p.is_file():
            cams = parse_cameras_bin(p) if name.endswith(".bin") else parse_cameras_text(p)
            return cams, _count_registered_images(model_dir)
    return [], None


def _as_dict(declared):
    if declared is None:
        return {}
    if isinstance(declared, dict):
        return declared
    text = declared if not os.path.isfile(declared) else Path(declared).read_text(encoding="utf-8")
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _load_cutter(cutter_dir):
    out = {}
    if not cutter_dir:
        return out
    for name in ("manifest.json", "rig_config.json"):
        p = Path(cutter_dir) / name
        if p.is_file():
            try:
                out[name.split(".")[0]] = json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                out[name.split(".")[0]] = {}
    return out


def _camera_params(model, focal, cx, cy):
    """camera_params string values for the models whose layout is known; None otherwise."""
    if model in ("PINHOLE", "OPENCV", "OPENCV_FISHEYE", "FULL_OPENCV"):
        p = [0.0] * PARAM_COUNT[model]
        p[0] = p[1] = focal
        p[2], p[3] = cx, cy
        return p
    if model in ("SIMPLE_RADIAL", "RADIAL"):
        p = [0.0] * PARAM_COUNT[model]
        p[0], p[1], p[2] = focal, cx, cy
        return p
    return None


def _principal_point(model, params, w, h):
    if model in ("PINHOLE", "OPENCV", "OPENCV_FISHEYE", "FULL_OPENCV") and len(params) >= 4:
        return [params[2], params[3]]
    if model in ("SIMPLE_RADIAL", "RADIAL") and len(params) >= 3:
        return [params[1], params[2]]
    return [w / 2.0, h / 2.0]


def derive_colmap_flags(profile):
    """The feature_extractor, matcher and global_mapper flags from the research note, section 3.

    PINHOLE for rectilinear cuts (COLMAP FAQ: negligible lens distortion), camera_params from
    the known focal and principal point, one sharing flag, the matcher from the ordering, and
    ba_refine_focal_length 0 unless the focal comes only from EXIF (then refinement may stay on
    and the profile records it)."""
    model = profile.get("camera_model") or "PINHOLE"
    focal = profile.get("focal_px")
    cx, cy = profile.get("principal_point") or [0.0, 0.0]
    fe = ["feature_extractor", "--ImageReader.camera_model", model]
    if focal is not None:
        params = _camera_params(model, focal, cx, cy)
        if params:
            fe += ["--ImageReader.camera_params", ",".join("%g" % p for p in params)]
    sharing = profile.get("camera_sharing")
    if sharing == "single":
        fe += ["--ImageReader.single_camera", "1"]
    elif sharing == "per_folder":
        fe += ["--ImageReader.single_camera_per_folder", "1"]
    elif sharing == "per_image":
        fe += ["--ImageReader.single_camera_per_image", "1"]
    if profile.get("ordering") == "sequential":
        matcher = ["sequential_matcher", "--SequentialMatching.overlap", "10",
                   "--SequentialMatching.quadratic_overlap", "1",
                   "--SequentialMatching.loop_detection", "1"]
    else:
        matcher = (["exhaustive_matcher"] if (profile.get("n_frames") or 0) <= EXHAUSTIVE_MAX_FRAMES
                   else ["vocab_tree_matcher"])
    refine = "1" if profile.get("focal_source") == "exif" else "0"
    gm = ["global_mapper", "--GlobalMapper.ba_refine_focal_length", refine]
    rig = (["rig_configurator", "--rig_configurator.rig_config", "<rig_config.json>"]
           if profile.get("rig") == "rig" else None)
    return {"feature_extractor": fe, "matcher": matcher, "global_mapper": gm, "rig": rig}


def _inspect(frames_dir, cutter_dir, known_cameras, declared, profile):
    frames_dir = Path(frames_dir)
    if not frames_dir.is_dir():
        raise ProfileStop("frames directory not found: %s" % frames_dir)
    rel = sorted(p for p in frames_dir.rglob("*") if p.suffix.lower() in IMAGE_EXTS)
    if not rel:
        raise ProfileStop("no image frames found in %s" % frames_dir)
    profile["n_frames"] = len(rel)

    sizes, exif_tags, exif_focal = [], set(), None
    for p in rel:
        try:
            with Image.open(p) as im:
                size = im.size
                exif = im.getexif()
        except OSError:
            raise ProfileStop("unreadable image: %s" % p.name)
        sizes.append(size)
        for name, tag in EXIF_TAGS.items():
            if tag in exif:
                exif_tags.add(name)
        if exif_focal is None and exif:
            found = _exif_focal(exif, size[0])
            if found:
                exif_focal = (found[0], found[1], p.name)
    w, h = sizes[0]
    uniform = all(s == sizes[0] for s in sizes)
    profile.update({"image_width": w, "image_height": h, "sizes_uniform": uniform,
                    "exif_present": bool(exif_tags), "exif_tags": sorted(exif_tags)})

    cutter = _load_cutter(cutter_dir)
    manifest = cutter.get("manifest", {})
    known = read_known_cameras(known_cameras) if known_cameras else []

    # View type: cutter metadata > 2:1 aspect > declared > known-tool export > ask.
    view_type = manifest.get("view_type") or declared.get("view_type")
    view_source = "cutter_metadata" if manifest.get("view_type") else ("declared" if view_type else None)
    if not view_type and abs(w / h - EQUIRECT_ASPECT) <= EQUIRECT_TOL * EQUIRECT_ASPECT:
        view_type, view_source = "equirect_360", "aspect_2to1"
    if not view_type:
        if known:
            view_type, view_source = "cut_perspective", "known_tool_export"
        else:
            raise ProfileStop("view type unknown: declare view_type "
                              "(equirect_360 / cut_perspective / perspective_photo / fisheye)")
    profile["view_type"], profile["view_type_source"] = view_type, view_source
    if view_type == "equirect_360":
        profile["action"] = "cut_to_perspective"
        raise ProfileStop("input is equirectangular 360: cut perspective frames first, record the "
                          "cut FOV in the cutter manifest, then re-run inspect on the cuts")

    # Focal: cutter metadata > EXIF > known-tool export > declared. Never a silent guess.
    focal = focal_source = None
    focal_detail = {}
    if manifest.get("focal_px") is not None:
        focal, focal_source = float(manifest["focal_px"]), "cutter_metadata"
        focal_detail = {"from": "manifest.json focal_px"}
    elif manifest.get("fov_deg") is not None:
        focal, focal_source = focal_from_fov(float(manifest["fov_deg"]), w), "cutter_metadata"
        focal_detail = {"from": "manifest.json fov_deg"}
    elif exif_focal:
        focal, focal_source = exif_focal[0], "exif"
        focal_detail = {"basis": exif_focal[1], "frame": exif_focal[2]}
    elif known:
        cam = known[0]
        focal, focal_source = cam["params"][0], "known_tool_export"
        focal_detail = {"file": Path(known_cameras).name, "camera_id": cam["camera_id"],
                        "model": cam["model"]}
        profile["known_camera_count"] = len(known)
    elif declared.get("focal_px") is not None:
        focal, focal_source = float(declared["focal_px"]), "declared"
        focal_detail = {"from": "declared focal_px"}
    elif declared.get("fov_deg") is not None:
        focal, focal_source = focal_from_fov(float(declared["fov_deg"]), w), "declared"
        focal_detail = {"from": "declared fov_deg"}
    if focal is None:
        raise ProfileStop("no focal source: give cutter metadata (fov_deg/focal_px), EXIF focal, a "
                          "known-tool export (cameras.txt), or declare fov_deg/focal_px; the focal "
                          "is never guessed")
    profile["focal_px"], profile["focal_source"], profile["focal_detail"] = focal, focal_source, focal_detail

    known_model = None
    if known:
        known_model = known[0]["model"]
        profile["principal_point"] = _principal_point(known_model, known[0]["params"], w, h)
    else:
        profile["principal_point"] = [w / 2.0, h / 2.0]
    profile["fov_deg"] = (float(manifest.get("fov_deg") or declared.get("fov_deg"))
                          if (manifest.get("fov_deg") is not None or declared.get("fov_deg") is not None)
                          else fov_from_focal(focal, w))

    model = declared.get("camera_model") or manifest.get("camera_model") or known_model
    if not model:
        if view_type in ("cut_perspective", "perspective_photo"):
            model = "PINHOLE"
        else:
            raise ProfileStop("camera model unknown for view type %s: declare camera_model" % view_type)
    profile["camera_model"] = model

    # Sharing: declared > one camera per sub-folder > uniform sizes -> single > ask.
    if declared.get("camera_sharing"):
        sharing = declared["camera_sharing"]
    elif any(len(p.relative_to(frames_dir).parts) > 1 for p in rel):
        sharing = "per_folder"
    elif uniform:
        sharing = "single"
    else:
        raise ProfileStop("mixed image sizes: declare camera_sharing "
                          "(single / per_folder / per_image) or put one camera per sub-folder")
    profile["camera_sharing"] = sharing

    # Rig: declared > cutter rig config > single view per position.
    rig_cfg = cutter.get("rig_config", {})
    if declared.get("rig") in ("rig", "single_per_position"):
        rig = declared["rig"]
    elif int(rig_cfg.get("views_per_position", 1) or 1) > 1 or rig_cfg.get("rigs"):
        rig = "rig"
    else:
        rig = "single_per_position"
    profile["rig"] = rig

    # Ordering: declared > names carry increasing numbers -> sequential > ask.
    if declared.get("ordering") in ("sequential", "unordered"):
        ordering = declared["ordering"]
    else:
        nums = []
        for p in rel:
            m = re.search(r"(\d+)", p.name)
            nums.append(int(m.group(1)) if m else None)
        if all(n is not None for n in nums):
            if all(b > a for a, b in zip(nums, nums[1:])):  # rel is sorted by name
                ordering = "sequential"
            else:
                raise ProfileStop("file names carry numbers but not in increasing order: "
                                  "declare ordering (sequential / unordered)")
        else:
            raise ProfileStop("file names carry no numbers: declare ordering "
                              "(sequential / unordered)")
    profile["ordering"] = ordering

    profile["colmap_flags"] = derive_colmap_flags(profile)
    return profile


def inspect_input(frames_dir, cutter_dir=None, known_cameras=None, declared=None, out=None):
    """Inspect the input and write raw/input_profile.json (default: next to the frames dir).

    Raises ProfileStop (exit 1 in the CLI) with a question when the input cannot be set up
    without a guess. The profile is written before the stop so the answer is on disk.
    """
    if Image is None:  # pragma: no cover
        raise ProfileStop("Pillow is required to inspect the input (requirements.txt)")
    declared = _as_dict(declared)
    frames_dir = Path(frames_dir)
    profile = {"schema": "input-profile-1"}
    try:
        _inspect(frames_dir, cutter_dir, known_cameras, declared, profile)
    except ProfileStop as stop:
        profile["stop_reason"] = str(stop)
        if frames_dir.is_dir():
            _write_profile(frames_dir, profile, out)
        raise
    _write_profile(frames_dir, profile, out)
    return profile


def _write_profile(frames_dir, profile, out):
    path = Path(out) if out else frames_dir.parent / "input_profile.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")


def check_cameras(model_dir, profile):
    """Fail one shared camera with many intrinsics, or a fixed focal that moved.

    Registered count and reprojection error are information only (the reprojection error is not
    persisted in the model files; it comes from the mapper log or model_analyzer)."""
    cams, registered = read_model_cameras(model_dir)
    report = {"ok": True, "fails": [], "info": {
        "n_cameras": len(cams), "registered_images": registered,
        "reprojection_error_px": None,
        "note": "reprojection error is not persisted in the model; read it from the mapper log"}}
    if not cams:
        report["ok"] = False
        report["fails"].append("no cameras.bin / cameras.txt in %s" % model_dir)
        return report

    distinct = {}
    for c in cams:
        key = (c["model"], tuple(round(p, 6) for p in c["params"]))
        distinct.setdefault(key, []).append(c["camera_id"])
    report["info"]["distinct_intrinsics"] = len(distinct)
    if profile.get("camera_sharing") == "single" and len(distinct) > 1:
        ids = sorted(i for group in distinct.values() for i in group)
        report["ok"] = False
        report["fails"].append("camera_sharing is single but the model holds %d distinct sets of "
                               "intrinsics across %d cameras (ids %s..%s)"
                               % (len(distinct), len(cams), ids[0], ids[-1]))

    gm = (profile.get("colmap_flags") or {}).get("global_mapper", [])
    fixed = any(gm[i + 1] == "0" for i, v in enumerate(gm)
                if v.endswith("ba_refine_focal_length") and i + 1 < len(gm))
    if fixed and profile.get("focal_px") is not None:
        want = float(profile["focal_px"])
        moved = [(c["camera_id"], c["params"][0]) for c in cams
                 if c["model"] in FOCAL_MODELS and abs(c["params"][0] - want) > FOCAL_FIXED_TOL_PX]
        if moved:
            report["ok"] = False
            report["fails"].append("fixed focal moved: profile %.6g px, model %s (tolerance %.g px "
                                   "= text rounding)" % (want, ", ".join("%d: %.6g" % m for m in moved),
                                                        FOCAL_FIXED_TOL_PX))
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_in = sub.add_parser("inspect", help="inspect the input and write raw/input_profile.json")
    p_in.add_argument("--frames", required=True)
    p_in.add_argument("--cutter", default=None)
    p_in.add_argument("--known-cameras", default=None)
    p_in.add_argument("--declared", default=None, help="JSON string or path to a JSON file")
    p_in.add_argument("--out", default=None)
    p_chk = sub.add_parser("check", help="check the reconstruction's cameras against the profile")
    p_chk.add_argument("--model", required=True)
    p_chk.add_argument("--profile", default=None)
    args = ap.parse_args(argv)

    if args.cmd == "inspect":
        try:
            profile = inspect_input(args.frames, args.cutter, args.known_cameras, args.declared, args.out)
        except ProfileStop as stop:
            print("inspect: %s" % stop, file=sys.stderr)
            return 1
        print(json.dumps(profile, indent=2))
        return 0
    profile_path = args.profile or str(Path(args.model).parent / "input_profile.json")
    try:
        profile = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("check: cannot read profile %s: %s" % (profile_path, exc), file=sys.stderr)
        return 2
    report = check_cameras(args.model, profile)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())