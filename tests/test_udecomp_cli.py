#!/usr/bin/env python3
"""Specs 014-015: the real-cloud command line (research note sections 16.4 and 17).

    python tests/test_udecomp_cli.py            # full: numpy, scipy and manifold3d
    python tests/test_udecomp_cli.py --core     # numpy + scipy only (the udecomp matrix rows)

Known-good: G1 written as binary and as ASCII PLY gives the same card (one box within 5 cm); the binary run with
--build writes watertight OBJ / GLB / PLY and a summary; G1 without normals gets PCA + MST normals, sigma within
20 % of the true 1 cm, and still one box. Known-bad: empty, header-only, truncated, z-less, NaN, garbage and
too-small files exit 2 with a reason and no card; --build without manifold3d exits 4 with an install hint.
Spec 015: V1 as a PLY plus 12 PNG photographs and frames.json: all frames kept (shortfall reported), sky in every
view, the box with no points added from the views; a missing, wrongly sized or unreadable image, and --images
without --frames, exit 2 with no card.
The CLI runs as a subprocess (python -m udecomp.cli), exactly as a user runs it.
Research note: docs/research/universal-decomposition.md
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from udecomp_testlib import ROOT, check, run
from udecomp import cases, meshio

TMP = Path(tempfile.mkdtemp(prefix="udecomp_cli_"))
_runs = {}


def write_cloud(path, P, N=None, rgb=None, ascii=False):
    props = ["x", "y", "z"] + (["nx", "ny", "nz"] if N is not None else [])
    head = ["ply", "format " + ("ascii 1.0" if ascii else "binary_little_endian 1.0"), f"element vertex {len(P)}"]
    head += [f"property double {k}" for k in props]
    if rgb is not None:
        head += [f"property uchar {k}" for k in ("red", "green", "blue")]
    head.append("end_header")
    cols = [P] + ([N] if N is not None else [])
    F = np.column_stack(cols)
    with open(path, "wb") as fh:
        fh.write(("\n".join(head) + "\n").encode("ascii"))
        if ascii:
            for i in range(len(F)):
                row = " ".join(repr(float(x)) for x in F[i])
                if rgb is not None:
                    row += " " + " ".join(str(int(x)) for x in rgb[i])
                fh.write((row + "\n").encode("ascii"))
        else:
            dt = [(k, "<f8") for k in props] + ([(k, "u1") for k in ("red", "green", "blue")] if rgb is not None else [])
            a = np.zeros(len(F), dt)
            for i, k in enumerate(props):
                a[k] = F[:, i]
            if rgb is not None:
                for i, k in enumerate(("red", "green", "blue")):
                    a[k] = rgb[:, i]
            fh.write(a.tobytes())


def cli(args, env=None):
    e = dict(os.environ)
    first = [env] if env else []                      # env: a folder whose modules shadow installed ones
    e["PYTHONPATH"] = os.pathsep.join(first + [str(ROOT)] + ([e["PYTHONPATH"]] if e.get("PYTHONPATH") else []))
    r = subprocess.run([sys.executable, "-m", "udecomp.cli", *map(str, args)], capture_output=True, text=True,
                       env=e, cwd=str(ROOT), timeout=1800)
    return r.returncode, r.stdout, r.stderr


def g1_inputs():
    if "g1" not in _runs:
        c = cases.make("G1")
        rgb = np.tile(np.array([[170, 120, 80]], np.uint8), (len(c["points"]), 1))
        write_cloud(TMP / "g1_bin.ply", c["points"], c["normals"], rgb)
        write_cloud(TMP / "g1_ascii.ply", c["points"], c["normals"], rgb, ascii=True)
        write_cloud(TMP / "g1_nonormals.ply", c["points"])
        _runs["g1"] = c
    return _runs["g1"]


def box_dims(card):
    check(len(card["parts"]) == 1, f"{len(card['parts'])} parts")
    p = card["parts"][0]
    if p["family"] == "prism":
        return np.sort(np.asarray(p["params"]["size"], float))
    raise AssertionError(f"G1 is a {p['family']}, not a box")


def has_manifold3d():
    try:
        import manifold3d  # noqa: F401
        return True
    except ImportError:
        return False


def test_binary_and_ascii_same_card():
    g1_inputs()
    build = ["--build"] if has_manifold3d() else []
    rc, out, err = cli([TMP / "g1_bin.ply", "--out", TMP / "bin"] + build)
    check(rc == 0, f"binary: exit {rc}: {err}")
    rc2, out2, err2 = cli([TMP / "g1_ascii.ply", "--out", TMP / "ascii"])
    check(rc2 == 0, f"ascii: exit {rc2}: {err2}")
    cb = json.loads((TMP / "bin" / "card.json").read_text())
    ca = json.loads((TMP / "ascii" / "card.json").read_text())
    check(cb == ca, "binary and ASCII PLY give different cards")
    d = box_dims(cb)
    check(np.all(np.abs(d - [2.5, 3.0, 4.0]) <= 0.05), f"G1 box {np.round(d, 3)}")
    m = cb["parts"][0].get("material") or {}
    check(np.allclose(m.get("base_color_srgb", []), np.array([170, 120, 80]) / 255, atol=1e-3)
          and m.get("pbr_source") == "default, not measured", f"G1 material {m}")
    s = json.loads((TMP / "bin" / "summary.json").read_text())
    check(s["n_parts"] == 1 and s["families"] == {"prism": 1} and s["bits_saved"] > 0, f"summary {s}")
    print(f"   G1: box {np.round(d, 4)}, {s['cloud']['sigma']}, {s['cloud']['sigma_n']}, {s['bits_saved']:.0f} bits saved")


def test_binary_build_watertight():
    if not has_manifold3d():
        print("   manifold3d not installed: build part skipped (the build job runs it)")
        return
    if not (TMP / "bin" / "summary.json").is_file():
        test_binary_and_ascii_same_card()
    s = json.loads((TMP / "bin" / "summary.json").read_text())
    b = s.get("build") or {}
    check(b.get("ok") and b.get("joins_ok"), f"build {b}")
    for f in ("model.obj", "model.mtl", "model.glb", "model.ply", "build.json"):
        check((TMP / "bin" / f).is_file(), f"{f} missing")
    sols, _ = meshio.read_obj(TMP / "bin" / "model.obj")
    rep = meshio.mesh_report(sols[0]["V"], sols[0]["F"])
    check(rep["ok"] and abs(rep["volume"] - 30.0) <= 0.03 * 30.0, f"G1 solid {rep}")


def test_missing_normals_estimated():
    c = g1_inputs()
    rc, out, err = cli([TMP / "g1_nonormals.ply", "--out", TMP / "nonormals"])
    check(rc == 0, f"exit {rc}: {err}")
    s = json.loads((TMP / "nonormals" / "summary.json").read_text())
    check(s["cloud"]["normals"].startswith("estimated"), f"normals {s['cloud']['normals']}")
    sig = float(s["cloud"]["sigma"].split()[-2])
    check(abs(sig - 0.01) <= 0.2 * 0.01, f"sigma estimate {sig} vs 0.01")
    d = box_dims(json.loads((TMP / "nonormals" / "card.json").read_text()))
    check(np.all(np.abs(d - [2.5, 3.0, 4.0]) <= 0.05), f"G1 box without normals {np.round(d, 3)}")
    check(len(c["points"]) > 0, "no points")


def test_bad_inputs_refused():
    P = cases.make("G1")["points"][:500]
    bad = TMP / "bad"
    bad.mkdir(exist_ok=True)
    (bad / "empty.ply").write_bytes(b"")
    (bad / "garbage.ply").write_bytes(b"\x00\x01 this is not a point cloud \xff" * 10)
    (bad / "header_only.ply").write_bytes(b"ply\nformat binary_little_endian 1.0\nelement vertex 0\n"
                                          b"property float x\nproperty float y\nproperty float z\nend_header\n")
    write_cloud(bad / "full.ply", P)
    raw = (bad / "full.ply").read_bytes()
    (bad / "truncated.ply").write_bytes(raw[:len(raw) - 1000])
    no_z = (b"ply\nformat ascii 1.0\nelement vertex 100\nproperty float x\nproperty float y\nend_header\n"
            + b"".join(b"%f %f\n" % (i, i * 2) for i in range(100)))
    (bad / "no_z.ply").write_bytes(no_z)
    Pn = P.copy()
    Pn[7, 1] = np.nan
    write_cloud(bad / "nan.ply", Pn)
    write_cloud(bad / "tiny.ply", P[:10])
    (bad / "big_endian_short.ply").write_bytes(b"ply\nformat binary_big_endian 1.0\nelement vertex 100\n"
                                               b"property float x\nproperty float y\nproperty float z\nend_header\n"
                                               + b"\x00" * 40)
    for name in ("empty", "garbage", "header_only", "truncated", "no_z", "nan", "tiny", "big_endian_short",
                 "does_not_exist"):
        out = TMP / f"bad_{name}"
        rc, so, se = cli([bad / f"{name}.ply", "--out", out])
        check(rc == 2, f"{name}: exit {rc} (want 2): {se.strip()[-300:]}")
        check("refused:" in se and "Traceback" not in se, f"{name}: no clear reason: {se.strip()[-300:]}")
        check(not (out / "card.json").exists(), f"{name}: a card was written")
    rc, so, se = cli([bad / "full.ply", "--out", TMP / "bad_frames", "--frames", bad / "garbage.ply"])
    check(rc == 2 and "frames" in se, f"bad frames: exit {rc}: {se.strip()[-200:]}")


def test_build_without_manifold3d_refused():
    g1_inputs()
    block = TMP / "block_manifold3d"
    block.mkdir(exist_ok=True)
    (block / "manifold3d.py").write_text("raise ImportError('manifold3d blocked for this test')\n")
    rc, so, se = cli([TMP / "g1_bin.ply", "--out", TMP / "nobuild", "--build"], env=str(block))
    check(rc == 4 and "pip install manifold3d" in se and "Traceback" not in se, f"exit {rc}: {se.strip()[-300:]}")
    check((TMP / "nobuild" / "card.json").is_file(), "the card must still be written before the build")


def v1_photos():
    """V1 (a prism with points, a box with none) photographed from 12 ring views: cloud, PNGs, frames.json."""
    if "v1" in _runs:
        return _runs["v1"]
    from udecomp import imgio, render as RD, views as VW
    c = cases.make("V1")
    models = cases.box_models(c["gt"])
    cams = VW.ring_cameras([2.0, 0.3, 1.2], 4.2, n=12)
    h = RD.scene_spacing(models, cams)
    d = TMP / "v1"
    (d / "images").mkdir(parents=True, exist_ok=True)
    write_cloud(d / "cloud.ply", c["points"], c["normals"])
    frames = []
    for i, cam in enumerate(cams):
        img, _ = RD.photograph(models, [b["colour"] for b in c["gt"]["boxes"]], cam, h, rng=np.random.default_rng(i))
        imgio.write_png(d / "images" / f"view_{i:02d}.png", img)
        M = np.eye(4)
        M[:3, :3], M[:3, 3] = cam["R"].T, cam["C"]            # camera to world, OpenCV axes
        frames.append({"name": f"view_{i:02d}", "file": f"frames/view_{i:02d}.png", "c2w": M.tolist(),
                       "fx": cam["f"], "fy": cam["f"], "cx": cam["cx"], "cy": cam["cy"],
                       "width": cam["W"], "height": cam["H"]})
    (d / "frames.json").write_text(json.dumps({"frames": frames}), encoding="utf-8")
    _runs["v1"] = (c, d)
    return _runs["v1"]


def test_frames_and_images_add_the_unseen_box():
    c, d = v1_photos()
    rc, out, err = cli([d / "cloud.ply", "--out", TMP / "v1_out", "--frames", d / "frames.json", "--images",
                        d / "images", "--sigma", "0.01"])
    check(rc == 0, f"exit {rc}: {err[-400:]}")
    s = json.loads((TMP / "v1_out" / "summary.json").read_text())
    v = s["views"]
    check(v["subset"]["kept"] == 12 and v["subset"]["below_min"], f"all 12 frames kept, shortfall reported: "
                                                                   f"{v['subset']}")
    check(v["views"]["with_sky"] == 12, f"sky found in every view: {v['views']}")
    acc = v["volumes"]["accepted"]
    check(len(acc) == 1, f"one volume from the views, got {len(acc)}; refused {v['volumes']['refused']}")
    crd = json.loads((TMP / "v1_out" / "card.json").read_text())
    vols = [p for p in crd["parts"] if p.get("evidence") == ["views"]]
    check(len(vols) == 1 and vols[0]["family"] == "prism", f"the card holds the box from views: {vols}")
    size = np.sort(np.asarray(vols[0]["params"]["size"], float))
    print(f"   V1 via CLI: {s['n_parts']} parts, volume {np.round(size, 3)} (truth [1.2 1.2 1.8]), "
          f"{v['volumes']['accepted'][0].get('views')} views, {s['seconds']} s")
    # two faces, each within 3 sigma-bar + 1.5 px at the box's depth (test_udecomp_volumes._face_bound)
    cams = json.loads((d / "frames.json").read_text())["frames"]
    z = float(np.median([np.linalg.norm(np.asarray(f["c2w"])[:3, 3] - [4.0, 0.6, 0.9]) for f in cams]))
    tol = 2 * (3 * 0.01 + 1.5 * z / cams[0]["fx"])
    check(np.all(np.abs(size - [1.2, 1.2, 1.8]) <= tol), f"box size {size}, bound {tol:.3f} m")


def test_bad_images_refused():
    import shutil
    c, d = v1_photos()
    from udecomp import imgio
    cases_ = {}
    for tag in ("missing", "size", "garbage"):
        q = TMP / f"img_{tag}"
        if q.exists():
            shutil.rmtree(q)
        shutil.copytree(d / "images", q)
        cases_[tag] = q
    (cases_["missing"] / "view_03.png").unlink()
    imgio.write_png(cases_["size"] / "view_05.png", np.zeros((10, 12, 3)))
    (cases_["garbage"] / "view_07.png").write_bytes(b"not a png at all")
    want = {"missing": "no image", "size": "frame says", "garbage": "cannot read"}
    for tag, q in cases_.items():
        rc, out, err = cli([d / "cloud.ply", "--out", TMP / f"bad_{tag}", "--frames", d / "frames.json",
                            "--images", q, "--sigma", "0.01"])
        check(rc == 2 and want[tag] in err, f"{tag}: exit {rc}: {err.strip()[-200:]}")
        check(not (TMP / f"bad_{tag}" / "card.json").exists(), f"{tag}: no card written")
    rc, out, err = cli([d / "cloud.ply", "--out", TMP / "bad_noframes", "--images", d / "images"])
    check(rc == 2 and "--frames" in err, f"--images without --frames: exit {rc}: {err.strip()[-200:]}")


CORE = {"test_frames_and_images_add_the_unseen_box", "test_bad_images_refused", "test_binary_and_ascii_same_card", "test_missing_normals_estimated", "test_bad_inputs_refused",
        "test_build_without_manifold3d_refused"}

if __name__ == "__main__":
    ns = dict(globals())
    if "--core" in sys.argv:
        ns = {k: v for k, v in ns.items() if not k.startswith("test_") or k in CORE}
    run(ns, "udecomp CLI (Specs 014-015)" + (" core" if "--core" in sys.argv else ""))
