#!/usr/bin/env python3
"""Inspect the input before alignment: focal source order, derived flags, camera check. No Blender, no network.

    python tests/test_inspect_input.py

Generated frames only (blank JPEGs, Pillow). Known-good cases from docs/research/input-camera-setup.md
section 4 pass; the known-bad rows of that section fail: the default per-image run with focals
913..2055 for one physical camera, a moved focal with ba_refine_focal_length 0, and a profile
whose focal has no source.
"""
import json
import struct
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-scene-classify" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import inspect_input as ii  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    FAILS.append(name) if not ok else None
    print(("  ok   " if ok else "  FAIL ") + name + ((" — " + detail) if detail and not ok else ""))


def _frames(directory, n, size=(64, 64), exif=None, names=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        name = names[i] if names else "frame_%04d.jpg" % (i + 1)
        img = Image.new("RGB", size, (120, 120, 120))
        if exif:
            ex = img.getexif()
            for tag, value in exif.items():
                ex[tag] = value
            img.save(directory / name, "JPEG", exif=ex.tobytes())
        else:
            img.save(directory / name, "JPEG")


def _write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _profile(**kw):
    base = {"camera_sharing": "single", "focal_px": 32.0,
            "colmap_flags": {"global_mapper": ["global_mapper",
                                               "--GlobalMapper.ba_refine_focal_length", "0"]}}
    base.update(kw)
    return base


def test_known_good_cut_frames_with_cameras_export():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        frames = root / "raw" / "frames"
        _frames(frames, 12)
        cams = root / "known" / "cameras.txt"
        _write(cams, "# Camera list with one line of data per camera:\n"
                     "#   CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]\n"
                     "1 PINHOLE 64 64 32 32 32 32\n")
        profile = ii.inspect_input(frames, known_cameras=cams)
        check("cut frames: view_type cut_perspective", profile["view_type"] == "cut_perspective")
        check("cut frames: focal_source known_tool_export",
              profile["focal_source"] == "known_tool_export", str(profile["focal_source"]))
        check("cut frames: focal and principal point from the export",
              profile["focal_px"] == 32.0 and profile["principal_point"] == [32.0, 32.0])
        check("cut frames: sharing single, rig single_per_position, ordering sequential",
              profile["camera_sharing"] == "single" and profile["rig"] == "single_per_position"
              and profile["ordering"] == "sequential")
        check("cut frames: exif absent", profile["exif_present"] is False and profile["exif_tags"] == [])
        flags = profile["colmap_flags"]
        fe = flags["feature_extractor"]
        check("cut frames: single_camera 1 + PINHOLE + params",
              "--ImageReader.single_camera" in fe and fe[fe.index("--ImageReader.single_camera") + 1] == "1"
              and "--ImageReader.camera_model" in fe
              and fe[fe.index("--ImageReader.camera_model") + 1] == "PINHOLE"
              and fe[fe.index("--ImageReader.camera_params") + 1] == "32,32,32,32", str(fe))
        m = flags["matcher"]
        check("cut frames: sequential matcher with loop detection",
              m[0] == "sequential_matcher" and "--SequentialMatching.loop_detection" in m
              and m[m.index("--SequentialMatching.loop_detection") + 1] == "1"
              and "--SequentialMatching.overlap" in m
              and m[m.index("--SequentialMatching.overlap") + 1] == "10", str(m))
        gm = flags["global_mapper"]
        check("cut frames: focal fixed",
              gm[gm.index("--GlobalMapper.ba_refine_focal_length") + 1] == "0", str(gm))
        check("cut frames: no rig flags", flags["rig"] is None)
        written = root / "raw" / "input_profile.json"
        check("cut frames: profile written to raw/input_profile.json",
              written.is_file() and json.loads(written.read_text())["focal_source"] == "known_tool_export")


def test_known_good_exif_focal():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        declared = {"view_type": "cut_perspective"}
        frames_a = root / "a"
        _frames(frames_a, 4, exif={0x920A: (6, 1), 0xA214: 36.0})  # 6 mm focal, 36 mm sensor
        profile = ii.inspect_input(frames_a, declared=declared)
        want = 6.0 * 64 / 36.0
        check("exif: focal from focal length + sensor size",
              profile["focal_source"] == "exif" and abs(profile["focal_px"] - want) < 1e-9
              and profile["focal_detail"]["basis"] == "focal_length+focal_plane_size",
              str(profile.get("focal_detail")))
        gm = profile["colmap_flags"]["global_mapper"]
        check("exif: focal refinement may stay on and is recorded",
              gm[gm.index("--GlobalMapper.ba_refine_focal_length") + 1] == "1", str(gm))
        frames_b = root / "b"
        _frames(frames_b, 4, exif={0xA405: 28})  # 35mm-equivalent only
        profile_b = ii.inspect_input(frames_b, declared=declared)
        check("exif: 35mm-equivalent basis recorded",
              profile_b["focal_source"] == "exif"
              and abs(profile_b["focal_px"] - 28.0 * 64 / 36.0) < 1e-9
              and profile_b["focal_detail"]["basis"] == "35mm_equivalent", str(profile_b.get("focal_detail")))


def test_known_good_equirect_asks_for_cutting():
    with tempfile.TemporaryDirectory() as td:
        frames = Path(td) / "raw" / "frames"
        _frames(frames, 3, size=(64, 32))  # 2:1 -> equirectangular
        try:
            ii.inspect_input(frames)
            check("equirect: asks for cutting", False, "no ProfileStop raised")
        except ii.ProfileStop as stop:
            check("equirect: asks for cutting", "cut" in str(stop), str(stop))
        profile = json.loads((Path(td) / "raw" / "input_profile.json").read_text())
        check("equirect: profile says equirect_360 with the stop reason",
              profile["view_type"] == "equirect_360" and "cut" in profile.get("stop_reason", ""),
              str(profile.get("stop_reason")))


def test_known_good_rig_and_cutter_focal():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        frames = root / "raw" / "frames"
        _frames(frames, 8)
        cutter = root / "cutter"
        _write(cutter / "manifest.json", json.dumps({"view_type": "cut_perspective", "focal_px": 20.0}))
        _write(cutter / "rig_config.json", json.dumps({"views_per_position": 8}))
        profile = ii.inspect_input(frames, cutter_dir=cutter)
        check("cutter: focal_source cutter_metadata", profile["focal_source"] == "cutter_metadata")
        check("cutter: rig from views_per_position > 1", profile["rig"] == "rig", profile["rig"])
        flags = profile["colmap_flags"]
        check("cutter: rig flags present", flags["rig"] is not None
              and flags["rig"][0] == "rig_configurator", str(flags["rig"]))
        check("cutter: focal fixed", flags["global_mapper"][-1] == "0")


def test_declared_fov_and_focal():
    with tempfile.TemporaryDirectory() as td:
        frames = Path(td) / "frames"
        _frames(frames, 4)
        profile = ii.inspect_input(frames, declared={"view_type": "cut_perspective", "fov_deg": 120})
        check("declared: focal from fov_deg", profile["focal_source"] == "declared"
              and abs(profile["focal_px"] - ii.focal_from_fov(120, 64)) < 1e-9
              and abs(profile["fov_deg"] - 120) < 1e-9, str(profile["focal_px"]))
        frames2 = Path(td) / "frames2"
        _frames(frames2, 4)
        profile2 = ii.inspect_input(frames2, declared={"view_type": "cut_perspective", "focal_px": 18.5})
        check("declared: focal_px used directly", profile2["focal_source"] == "declared"
              and profile2["focal_px"] == 18.5)


def test_sharing_detection_and_mixed_sizes():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        declared = {"view_type": "cut_perspective", "fov_deg": 90}
        sub = root / "frames" / "cam1"
        _frames(sub, 4)
        _frames(root / "frames" / "cam2", 4, names=["frame_%04d.jpg" % (i + 5) for i in range(4)])
        profile = ii.inspect_input(root / "frames", declared=declared)
        check("sub-folders: sharing per_folder", profile["camera_sharing"] == "per_folder")
        fe = profile["colmap_flags"]["feature_extractor"]
        check("sub-folders: single_camera_per_folder 1",
              fe[fe.index("--ImageReader.single_camera_per_folder") + 1] == "1", str(fe))
        mixed = root / "mixed"
        _frames(mixed, 3, size=(64, 64), names=["frame_0001.jpg", "frame_0002.jpg", "frame_0003.jpg"])
        _frames(mixed, 1, size=(64, 32), names=["frame_0004.jpg"])
        try:
            ii.inspect_input(mixed, declared=declared)
            check("mixed sizes: asks for a declaration", False, "no ProfileStop raised")
        except ii.ProfileStop as stop:
            check("mixed sizes: asks for a declaration", "mixed image sizes" in str(stop), str(stop))
        check("mixed sizes: profile written with the stop reason",
              "mixed image sizes" in json.loads((root / "input_profile.json").read_text())["stop_reason"])


def test_ordering_asks_when_names_carry_no_order():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        declared = {"view_type": "cut_perspective", "fov_deg": 90}
        plain = root / "plain"
        _frames(plain, 3, names=["a.jpg", "b.jpg", "c.jpg"])
        try:
            ii.inspect_input(plain, declared=declared)
            check("ordering: no numbers asks", False, "no ProfileStop raised")
        except ii.ProfileStop as stop:
            check("ordering: no numbers asks", "ordering" in str(stop), str(stop))
        unpadded = root / "unpadded"
        _frames(unpadded, 2, names=["frame_2.jpg", "frame_10.jpg"])
        try:
            ii.inspect_input(unpadded, declared=declared)
            check("ordering: numbers not in increasing name order ask", False, "no ProfileStop raised")
        except ii.ProfileStop as stop:
            check("ordering: numbers not in increasing name order ask", "ordering" in str(stop), str(stop))


def test_known_bad_missing_focal_asks():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        frames = root / "raw" / "frames"
        _frames(frames, 6)
        declared = {"view_type": "cut_perspective"}
        try:
            ii.inspect_input(frames, declared=declared)
            check("known-bad: missing focal source stops", False, "no ProfileStop raised")
        except ii.ProfileStop as stop:
            check("known-bad: missing focal source stops", "no focal source" in str(stop), str(stop))
        profile = json.loads((root / "raw" / "input_profile.json").read_text())
        check("known-bad: profile keeps the stop reason",
              "no focal source" in profile.get("stop_reason", "") and "focal_px" not in profile,
              str(profile.get("stop_reason")))
        rc = ii.main(["inspect", "--frames", str(frames), "--declared", json.dumps(declared)])
        check("known-bad: CLI exits non-zero and asks", rc == 1, "rc=%s" % rc)


def test_known_bad_default_run_fails_camera_check():
    with tempfile.TemporaryDirectory() as td:
        model = Path(td) / "model"
        model.mkdir()
        lines = ["# CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]"]
        for i in range(8):  # the default run: one camera per image, focals 913..2055 px
            focal = 913 + i * (2055 - 913) / 7.0
            lines.append("%d SIMPLE_RADIAL 64 64 %.3f 32 32 0.01" % (i + 1, focal))
        _write(model / "cameras.txt", "\n".join(lines) + "\n")
        _write(model / "images.txt", "# Image list with two lines of data per image:\n"
                                     + "".join("%d 0 0 0 0 0 0 0 %d 0 0\n" % (i + 1, i + 1) for i in range(8)))
        report = ii.check_cameras(model, _profile())
        check("known-bad: per-image cameras fail the single-sharing check",
              report["ok"] is False and any("distinct" in f for f in report["fails"]), str(report["fails"]))
        check("known-bad: camera count reported as information",
              report["info"]["n_cameras"] == 8 and report["info"]["distinct_intrinsics"] == 8
              and report["info"]["registered_images"] == 8, str(report["info"]))


def test_known_bad_moved_focal_fails():
    with tempfile.TemporaryDirectory() as td:
        model = Path(td) / "model"
        model.mkdir()
        _write(model / "cameras.txt", "1 PINHOLE 64 64 600 600 32 32\n")
        report = ii.check_cameras(model, _profile(focal_px=577.245))
        check("known-bad: fixed focal that moved fails",
              report["ok"] is False and any("fixed focal moved" in f for f in report["fails"]),
              str(report["fails"]))
        _write(model / "cameras.txt", "1 PINHOLE 64 64 577.245 577.245 32 32\n")
        report = ii.check_cameras(model, _profile(focal_px=577.245))
        check("fixed focal within text rounding passes", report["ok"] is True, str(report["fails"]))


def test_cameras_bin_and_images_bin_readers():
    with tempfile.TemporaryDirectory() as td:
        model = Path(td) / "model"
        model.mkdir()
        cams = [{"camera_id": 1, "model": "PINHOLE", "width": 64, "height": 64,
                 "params": [32.0, 32.0, 32.0, 32.0]},
                {"camera_id": 2, "model": "SIMPLE_RADIAL", "width": 64, "height": 64,
                 "params": [913.0, 32.0, 32.0, 0.01]}]
        (model / "cameras.bin").write_bytes(ii._write_cameras_bin(cams))
        parsed = ii.parse_cameras_bin(model / "cameras.bin")
        check("cameras.bin round trip", parsed == cams, str(parsed))
        images = bytearray()
        for i in range(3):
            images += struct.pack("<i", i + 1)
            images += struct.pack("<" + "d" * 7, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            images += struct.pack("<i", 1)
            images += struct.pack("<i", 2)
            images += struct.pack("<ddq", 1.0, 2.0, i + 1)
            images += struct.pack("<ddq", 3.0, 4.0, i + 1)
        (model / "images.bin").write_bytes(bytes(images))
        check("images.bin registered count", ii._count_registered_images(model) == 3)
        report = ii.check_cameras(model, _profile())
        check("cameras.bin: per-image cameras fail the check", report["ok"] is False
              and report["info"]["registered_images"] == 3, str(report["info"]))


def test_derive_flags_matcher_and_refine():
    small = {"n_frames": 20, "ordering": "unordered", "focal_source": "declared",
             "camera_sharing": "single", "camera_model": "PINHOLE", "focal_px": 32.0,
             "principal_point": [32.0, 32.0]}
    flags = ii.derive_colmap_flags(small)
    check("unordered small set: exhaustive matcher", flags["matcher"] == ["exhaustive_matcher"],
          str(flags["matcher"]))
    large = dict(small, n_frames=1500)
    check("unordered large set: vocab tree matcher",
          ii.derive_colmap_flags(large)["matcher"] == ["vocab_tree_matcher"])
    exif = dict(small, focal_source="exif")
    check("exif focal: refinement recorded on",
          ii.derive_colmap_flags(exif)["global_mapper"][-1] == "1")


def test_cli_check_exit_codes():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        model = root / "model"
        model.mkdir()
        _write(model / "cameras.txt", "1 PINHOLE 64 64 577.245 577.245 32 32\n")
        profile = root / "input_profile.json"
        _write(profile, json.dumps(_profile(focal_px=577.245)))
        check("CLI check passes on the known-good model",
              ii.main(["check", "--model", str(model), "--profile", str(profile)]) == 0)
        _write(model / "cameras.txt", "1 PINHOLE 64 64 600 600 32 32\n")
        check("CLI check fails on the moved focal",
              ii.main(["check", "--model", str(model), "--profile", str(profile)]) == 1)


def main():
    test_known_good_cut_frames_with_cameras_export()
    test_known_good_exif_focal()
    test_known_good_equirect_asks_for_cutting()
    test_known_good_rig_and_cutter_focal()
    test_declared_fov_and_focal()
    test_sharing_detection_and_mixed_sizes()
    test_ordering_asks_when_names_carry_no_order()
    test_known_bad_missing_focal_asks()
    test_known_bad_default_run_fails_camera_check()
    test_known_bad_moved_focal_fails()
    test_cameras_bin_and_images_bin_readers()
    test_derive_flags_matcher_and_refine()
    test_cli_check_exit_codes()
    print("ALL PASSED" if not FAILS else "FAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())