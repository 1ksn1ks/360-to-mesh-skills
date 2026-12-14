#!/usr/bin/env python3
"""Colour check in code: shader Base Color vs the sample_materials median (CIEDE2000).

    python tests/test_colour_check.py [--blender /path/to/blender]

Known-good (shader = measured, or within the measurement repeatability) passes; a grey roof against red tiles
fails with the material named; low-confidence measurements (few frames, high MAD) are unconfirmed, never a
FAIL; the CIEDE2000 code reproduces the Sharma 2005 reference pairs; the gate fails a missing materials JSON when
the check is on. With --blender the shader colour is re-read from a real .blend (a stale JSON cannot hide it).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-visual-qa" / "scripts"))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import artifact_gate  # noqa: E402
import colour_check as cc  # noqa: E402
import sample_materials as sm  # noqa: E402

BLENDER = None


def meas(srgb, n=5, mad=4.0, model=None):
    return {"hex": "#" + "".join(f"{v:02x}" for v in srgb), "srgb": list(srgb), "n": n, "mad_srgb": mad,
            "model_linear": model}


def lin(srgb):
    return [float(v) for v in sm.srgb_to_lin(srgb)]


def test_sharma_reference_pairs():
    pairs = [((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425), ((50, 2.5, 0), (73, 25, -18), 27.1492),
             ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
             ((90.9257, -0.5406, -0.9208), (88.6381, -0.8985, -0.7239), 1.5381)]
    for a, b, e in pairs:
        assert abs(sm.delta_e2000_lab(a, b) - e) < 1e-3, (a, b, e)


def test_good_passes_grey_roof_on_red_tiles_fails():
    measured = {"roof_tile": meas((150, 70, 50), model=lin((152, 72, 52))),
                "plaster": meas((200, 195, 185), model=lin((205, 198, 186)))}
    res = cc.check(measured)
    assert res["ok"], res
    measured["roof_tile"]["model_linear"] = lin((150, 150, 150))
    res = cc.check(measured)
    assert not res["ok"] and res["fails"][0].startswith("roof_tile:") and res["materials"]["plaster"]["status"] == "pass"
    assert res["materials"]["roof_tile"]["de"] > 13


def test_low_confidence_is_unconfirmed_not_failed():
    measured = {"shadowed": meas((40, 40, 45), mad=25.0, model=lin((200, 200, 200))),
                "few": meas((40, 40, 45), n=2, model=lin((200, 200, 200))),
                "textured": meas((90, 90, 90), model=None),
                "unseen": {"error": "no frame shows it"}}
    res = cc.check(measured)
    st = {m: r["status"] for m, r in res["materials"].items()}
    assert res["ok"] and st == {"shadowed": "unconfirmed", "few": "unconfirmed", "textured": "no-colour",
                                "unseen": "unconfirmed"}, st


def test_threshold_is_configurable():
    measured = {"wall": meas((200, 180, 160), model=lin((190, 165, 150)))}
    de = cc.check(measured)["materials"]["wall"]["de"]
    assert cc.check(measured, max_de=de + 0.5)["ok"] and not cc.check(measured, max_de=de - 0.5)["ok"]


def test_gate_fails_without_measured_colours():
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "qa").mkdir()
        ok, line, _ = artifact_gate.run_colour_check(tmp, None)
        assert ok is False and "no measured colours" in line
        (Path(tmp) / "qa" / "materials_b01.json").write_text(json.dumps(
            {"roof": meas((150, 70, 50), model=lin((150, 150, 150)))}), encoding="utf-8")
        ok, line, res = artifact_gate.run_colour_check(tmp, None)
        assert ok is False and "roof:" in line, line


MAKE = r"""
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
m = bpy.data.materials.new("roof_tile")
try:
    m.use_nodes = True
except Exception:
    pass
m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (float(sys.argv[-4]), float(sys.argv[-3]),
                                                                          float(sys.argv[-2]), 1)
bpy.context.object.data.materials.append(m)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""


def test_blend_colour_is_read_again():
    if not BLENDER:
        print("    (skipped: no --blender)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        script, blend = Path(tmp) / "make.py", Path(tmp) / "b01_v1.blend"
        script.write_text(MAKE, encoding="utf-8")
        grey = lin((150, 150, 150))
        subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--", *map(str, grey), str(blend)],
                       check=True, capture_output=True)
        shaders = cc.shader_colours(blend, BLENDER)
        assert abs(shaders["roof_tile"][0] - grey[0]) < 1e-3, shaders
        # the JSON claims the right colour, the .blend holds grey: the .blend wins
        measured = {"roof_tile": meas((150, 70, 50), model=lin((150, 70, 50)))}
        assert cc.check(measured)["ok"] and not cc.check(measured, shaders)["ok"]


def main():
    global BLENDER
    if "--blender" in sys.argv:
        BLENDER = sys.argv[sys.argv.index("--blender") + 1]
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, exc)
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
