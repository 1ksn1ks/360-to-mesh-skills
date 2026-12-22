#!/usr/bin/env python3
"""Specs 014-015: udecomp build -> Blender 4.2 LTS .blend round trip (section 16.4); QuadriFlow wrap remesh (17).

    python tests/test_udecomp_blender.py --blender ~/blender/blender     # needs numpy, scipy, manifold3d

For the G8 weld card (with colours), the B8 gate array and the G10 wrap: build, export, run
scripts/udecomp_to_blend.py in Blender (its own checks: closed, positive volume, no inward face), then the existing
.claude/skills/360-staged-modelling/scripts/mesh_check.py --no-logic on the saved file (closed solids, 0
non-manifold edges, no inside_out), then read the materials back from the .blend and compare them with build.json.
Research note: docs/research/universal-decomposition.md
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from udecomp_testlib import ROOT, check, run
from udecomp import build as B

import test_udecomp_build as TB

BRIDGE = ROOT / "scripts" / "udecomp_to_blend.py"
MESH_CHECK = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts" / "mesh_check.py"
BLENDER = None
READ_BACK = """
import bpy, json, sys
out = {"objects": {}, "materials": {}}
for ob in bpy.data.objects:
    if ob.type == "MESH":
        out["objects"][ob.name] = {"parts": ob.get("udecomp_parts"), "faces": len(ob.data.polygons),
                                   "slots": [m.name for m in ob.data.materials]}
for m in bpy.data.materials:
    b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    out["materials"][m.name] = {"base": list(b.inputs["Base Color"].default_value)[:3],
                                "roughness": b.inputs["Roughness"].default_value,
                                "metallic": b.inputs["Metallic"].default_value}
print("READBACK " + json.dumps(out))
"""


def blender(args, timeout=900):
    r = subprocess.run([BLENDER, "--background", "--factory-startup", *map(str, args)], capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, r.stdout + r.stderr


def round_trip(tag, card, points=None):
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        res = B.build_card(card, points=points)
        files = B.export(res, td)
        blend = td / "model.blend"
        rc, log = blender(["--python", BRIDGE, "--", "--obj", files["obj"], "--build", files["build"], "--out", blend])
        lines = [ln for ln in log.splitlines() if ln.startswith("udecomp_to_blend")]
        check(rc == 0 and blend.is_file(), f"{tag}: bridge exit {rc}: {lines[-4:] or log[-800:]}")
        check(all(" ok:" in ln for ln in lines if "] " in ln), f"{tag}: bridge checks {lines}")
        rc, log = blender([blend, "--python", MESH_CHECK, "--", "--no-logic", "--max-tris", "2000000",
                           "--json", td / "mesh_check.json"])
        mc = json.loads((td / "mesh_check.json").read_text()) if (td / "mesh_check.json").is_file() else {}
        check(rc == 0 and "mesh_check: PASS" in log, f"{tag}: mesh_check exit {rc}: {mc.get('failures') or log[-800:]}")
        rc, log = blender([blend, "--python-expr", READ_BACK])
        rb = json.loads(next(ln for ln in log.splitlines() if ln.startswith("READBACK "))[9:])
        rep = json.loads(Path(files["build"]).read_text())
        check(len(rb["objects"]) == len(rep["solids"]), f"{tag}: {len(rb['objects'])} objects for "
                                                         f"{len(rep['solids'])} solids")
        for pid, m in rep["materials"].items():
            got = rb["materials"].get(pid)
            check(got is not None, f"{tag}: material {pid} missing")
            check(np.allclose(got["base"], m["base_color_linear"], atol=1e-4)
                  and abs(got["roughness"] - m["roughness"]) < 1e-5 and abs(got["metallic"] - m["metallic"]) < 1e-5,
                  f"{tag}: material {pid} {got} vs {m}")
        faces = sum(o["faces"] for o in rb["objects"].values())
        check(faces == sum(s["report"]["n_faces"] for s in rep["solids"]), f"{tag}: face count changed in Blender")
        print(f"   {tag}: {len(rb['objects'])} object(s), {faces} faces, mesh_check PASS, materials read back")


def test_g8_weld_with_colours():
    round_trip("G8", TB.g8_card(1.5 * TB.SB, shift=(512345.0, 5123456.0, 120.0), colours=True))


def test_b8_gate_array():
    round_trip("B8", TB.gate_card())


def test_g10_wrap():
    crd, pts, _ = TB.g10_card()
    round_trip("G10", crd, pts)


def test_quadriflow_round_trip_stays_watertight():
    """Section 8 step 4: QuadriFlow (Blender) on the dome-on-tower wrap; kept only if closed and within sigma_bar,
    else the wrap stays. Either way the part and the card build watertight."""
    import manifold3d
    from udecomp import card as CD, meshio
    from udecomp.models import Mesh
    tower, P = TB._dome_on_tower(np.random.default_rng(7))
    rm = B.blender_quadriflow(BLENDER)
    tsol = B.analytic_solid(manifold3d, tower, TB.SB)
    sol, info = B.wrap_part(P, TB.SB, [tsol], [tower], remesher=rm)
    r = info["remesh"]
    print(f"   QuadriFlow: {r}")
    check("kept" in r and (r["kept"] or r.get("reason")), f"a kept remesh or a reason: {r}")
    V, F, _ = B._mesh(sol)
    check(meshio.mesh_report(V, F)["ok"], "the fallback part is watertight")
    crd = TB.card_of([("tower", tower, None), ("dome", Mesh.proxy(P, TB.SB, 0.02), None)],
                     joins=[CD.make_join("tower", "dome", TB.SB, locked=True)], order=["tower", "dome"])
    res = B.build_card(crd, points={"dome": P}, remesher=rm)
    check(len(res["solids"]) == 1 and res["solids"][0]["report"]["ok"], "the card builds one watertight solid")


if __name__ == "__main__":
    if "--blender" not in sys.argv:
        print("usage: test_udecomp_blender.py --blender BLENDER")
        sys.exit(2)
    BLENDER = sys.argv[sys.argv.index("--blender") + 1]
    run(dict(globals()), "udecomp build -> Blender .blend (Specs 014-015)")
