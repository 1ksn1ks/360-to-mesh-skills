#!/usr/bin/env python3
"""Spec 014: the real-cloud command line (research note section 16.4).

    python tests/test_udecomp_cli.py            # full: numpy, scipy and manifold3d
    python tests/test_udecomp_cli.py --core     # numpy + scipy only (the udecomp matrix rows)

Known-good: G1 written as binary and as ASCII PLY gives the same card (one box within 5 cm); the binary run with
--build writes watertight OBJ / GLB / PLY and a summary; G1 without normals gets PCA + MST normals, sigma within
20 % of the true 1 cm, and still one box. Known-bad: empty, header-only, truncated, z-less, NaN, garbage and
too-small files exit 2 with a reason and no card; --build without manifold3d exits 4 with an install hint.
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


CORE = {"test_binary_and_ascii_same_card", "test_missing_normals_estimated", "test_bad_inputs_refused",
        "test_build_without_manifold3d_refused"}

if __name__ == "__main__":
    ns = dict(globals())
    if "--core" in sys.argv:
        ns = {k: v for k, v in ns.items() if not k.startswith("test_") or k in CORE}
    run(ns, "udecomp CLI (Spec 014)" + (" core" if "--core" in sys.argv else ""))
