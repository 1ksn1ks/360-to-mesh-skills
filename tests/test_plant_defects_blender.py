#!/usr/bin/env python3
"""plant_defects.py in a real Blender (spec 020): inventory, and one planted defect per copy.

    python tests/test_plant_defects_blender.py --blender /path/to/blender

A generated object: a body, two sibling posts, a slat with a fixed-count Array (6) and a cap. The inventory must list
every mesh with its world box and the array; each planted copy must differ from the original in exactly its one
change (an object gone, a 1.2 scale, a move by one part width, the array count 6 -> 5), and the original file is
never written. Then render_cams.py renders the original and one copy from one camera (judge_evidence's call).
No --blender and no $BLENDER: prints SKIP and exits 0. Research note: docs/research/planted-defects-blind-naming.md
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
for sub in ("360-build-factory/scripts", "360-outline-fit/scripts"):
    sys.path.insert(0, str(SK / sub))
import parts_gate as pg  # noqa: E402
import review_common  # noqa: F401,E402
import planted_defects as pd  # noqa: E402
import review_common as rc  # noqa: E402

MAKE = r'''
import bpy, sys
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
def box(name, loc, size):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    ob = bpy.context.active_object
    ob.name = name
    ob.scale = size
    return ob
box("o01_body", (2, 1, 1), (4, 2, 2))
box("o01_post.001", (0.1, 0.1, 2.5), (0.2, 0.2, 1))
box("o01_post.002", (3.9, 0.1, 2.5), (0.2, 0.2, 1))
s = box("o01_slat", (0.05, 2.1, 0.5), (0.1, 0.1, 1))
m = s.modifiers.new("Array", "ARRAY")
m.fit_type = "FIXED_COUNT"; m.count = 6; m.relative_offset_displace = (3, 0, 0)
box("o01_cap", (2, 1, 2.25), (1, 1, 0.5))
bpy.ops.wm.save_as_mainfile(filepath=out)
'''
DUMP = r'''
import bpy, json, sys
out = sys.argv[sys.argv.index("--") + 1]
d = {}
for ob in bpy.data.objects:
    if ob.type != "MESH":
        continue
    arr = [m.count for m in ob.modifiers if m.type == "ARRAY"]
    d[ob.name] = {"loc": [round(v, 4) for v in ob.matrix_world.translation],
                  "scale": [round(v, 4) for v in ob.matrix_world.to_scale()], "arrays": arr}
json.dump(d, open(out, "w"))
'''
ROWS = ("| id | noun | parent | family | count | symmetry | held by | proof frames | size source | status |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| body | block | - | prism | 1 | none | ground | f01, f02 | ratio | PASS |\n"
        "| post | post | body | prism | 2 | mirror | body | f01, f02 | ratio | PASS |\n"
        "| slat | slat | body | array(prism) | 6 | none | body | f01, f02 | ratio | PASS |\n"
        "| cap | cap | body | prism | 1 | none | body | f01, f02 | ratio | PASS |\n")


def blender_py(exe, code, blend, arg, d):
    script = Path(d) / "s.py"
    script.write_text(code, encoding="utf-8")
    cmd = [exe, "-b", "--factory-startup"] + ([str(blend)] if blend else []) + ["--python", str(script), "--", str(arg)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, (p.stdout[-800:], p.stderr[-800:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender", default=os.environ.get("BLENDER", ""))
    exe = ap.parse_args().blender
    if not exe:
        print("SKIP: no --blender and no $BLENDER")
        return 0
    d = Path(tempfile.mkdtemp())
    b = d / "wiki" / "o01"
    b.mkdir(parents=True)
    blend = b / "o01_v1.blend"
    blender_py(exe, MAKE, None, blend, d)
    (b / "PARTS.md").write_text(ROWS, encoding="utf-8")
    sha0 = rc.sha1(blend)
    work = d / "work"
    work.mkdir()

    inv = pd.blender_inventory(exe)(blend, work)
    objs = inv["objects"]
    assert sorted(objs) == ["o01_body", "o01_cap", "o01_post.001", "o01_post.002", "o01_slat"], sorted(objs)
    assert objs["o01_slat"]["arrays"] == [{"count": 6, "modifier": "Array"}], objs["o01_slat"]
    assert abs(objs["o01_body"]["max"][0] - 4.0) < 1e-3 and abs(objs["o01_body"]["min"][0]) < 1e-3, objs["o01_body"]
    print("  ok    inventory lists every mesh, its world box and the fixed-count array")

    rows = pg.load(b)[0]
    plan = pd.plan(rows, inv, "o01", seed=11)
    assert [x["kind"] for x in plan["defects"]] == list(pd.KINDS), plan
    specs = [dict(x, out=str(work / f"c{i}.blend")) for i, x in enumerate(plan["defects"])]
    pd.blender_plant(exe)(blend, specs, work)
    assert rc.sha1(blend) == sha0, "the original .blend was written"

    blender_py(exe, DUMP, blend, work / "orig.json", d)
    orig = json.loads((work / "orig.json").read_text())
    for s in specs:
        blender_py(exe, DUMP, s["out"], work / "copy.json", d)
        cp = json.loads((work / "copy.json").read_text())
        changed = sorted(n for n in set(orig) | set(cp) if orig.get(n) != cp.get(n))
        if s["kind"] == "removed":
            assert changed == sorted(s["delete"]) and all(n not in cp for n in s["delete"]), (s, changed)
        elif s["kind"] == "scaled":
            assert changed == sorted(s["scale"]["objects"]), (s, changed)
            for n in changed:
                assert all(abs(c / o - 1.2) < 1e-3 for c, o in zip(cp[n]["scale"], orig[n]["scale"])), (n, cp[n], orig[n])
        elif s["kind"] == "moved":
            n = s["move"]["object"]
            assert changed == [n], (s, changed)
            dl = [c - o for c, o in zip(cp[n]["loc"], orig[n]["loc"])]
            assert all(abs(a - b) < 1e-3 for a, b in zip(dl, s["move"]["offset"])), (dl, s["move"])
        elif s["kind"] == "array_missing":
            assert changed == ["o01_slat"] and cp["o01_slat"]["arrays"] == [5], (changed, cp.get("o01_slat"))
        print(f"  ok    {s['kind']}: exactly its one change ({', '.join(changed)})")

    frames = d / "frames.json"
    frames.write_text(json.dumps({"frames": [{"name": "f01", "file": "f01.jpg", "width": 320, "height": 240,
                                              "fx": 300, "fy": 300, "cx": 160, "cy": 120,
                                              "c2w": [[1, 0, 0, 2], [0, 0, 1, -12], [0, -1, 0, 1.5], [0, 0, 0, 1]]}]}))
    render = pd.evidence_render(exe, frames)
    seen = next((s for s in specs if s["target"] in ("body", "post", "cap")), specs[0])   # the slat hides behind the body
    r0 = render(str(blend), ["f01"], work / "r0")
    r1 = render(seen["out"], ["f01"], work / "r1")
    assert r0["f01"].is_file() and r1["f01"].is_file() and rc.sha1(r0["f01"]) != rc.sha1(r1["f01"]), seen
    print("  ok    render_cams renders the original and a planted copy (the copy differs)")

    try:
        from PIL import Image
    except ImportError:
        print("  skip  end-to-end audit (no Pillow)")
        print("ALL PASSED")
        return 0
    raw = d / "raw"
    raw.mkdir()
    Image.new("RGB", (320, 240), (120, 130, 140)).save(raw / "f01.jpg")
    doc = json.loads(frames.read_text())
    doc["frames"].append(dict(doc["frames"][0], name="f02", file="f02.jpg",
                              c2w=[[0, 0, -1, 14], [1, 0, 0, 1], [0, -1, 0, 1.5], [0, 0, 0, 1]]))
    Image.new("RGB", (320, 240), (120, 130, 140)).save(raw / "f02.jpg")
    (raw / "frames.json").write_text(json.dumps(doc))
    seen = []

    def stamp(path, system, prompt):
        seen.append(Path(path))
        return '{"verdict": "PASS", "defect": "none", "note": "fine"}'
    run = pd.run_audit(b, ask_fn=stamp, seed=3, blender=exe)
    assert run["result"] == "FAILED" and any("was passed" in r for r in run["reasons"]), run
    assert len(seen) == 2 * len(run["candidates"]) and run["frames"] == ["f01", "f02"], (len(seen), run["frames"])
    assert run["blend_sha1"] == sha0 and rc.sha1(blend) == sha0
    print(f"  ok    end-to-end audit with the default Blender, render_cams and sheet path: {len(seen)} sheets judged, "
          "a rubber stamp is FAILED")
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
