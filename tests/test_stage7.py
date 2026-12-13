#!/usr/bin/env python3
"""Stage 7 tests: sample_materials.py (known colours back from flat-lit photos) and merge_scene.py (village merge).

    python tests/test_stage7.py --blender /path/to/blender      # exit 0 = pass (needs numpy + opencv)

sample_materials: the example building is rendered from its 3 solved cameras with flat, unshaded material colours
  (workbench FLAT, Standard view transform), so every pixel shows exactly the material colour. The sampler must
  return each colour within 0.02 (linear), warn that only 3 frames exist, and write its overlay images.
merge_scene: a copy of the example scene gets B02 (the same house moved 25 m east, with a hidden boolean-style
  cutter, a camera and a slightly different plaster colour), B03 (NEEDS_REVIEW, must not be merged), then
  * merge -> 2 buildings, helpers hidden and not exported, cameras dropped, identical materials merged, the
    plaster difference reported as drift, triangles = 2 x B01, .glb written, no intersections;
  * a second merge writes _v2 (never overwrites);
  * B04 = unmoved copy of B01 marked DONE -> intersection -> exit 1; --allow-intersections -> exit 0;
  * B05 DONE with an empty folder -> left out by the gate -> exit 1; --partial-ok -> exit 0.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "synthetic_scene" / "scene"
SM = ROOT / ".claude" / "skills" / "360-visual-qa" / "scripts" / "sample_materials.py"
MS = ROOT / ".claude" / "skills" / "360-scene-merge" / "scripts" / "merge_scene.py"
RC = ROOT / ".claude" / "skills" / "360-visual-qa" / "scripts"
FAILS = []


def check(cond, msg):
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


def blender(bl, blend, code, *args):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
    cmd = [bl, "-b"] + ([str(blend)] if blend else []) + ["--factory-startup", "--python-exit-code", "1",
                                                           "--python", fh.name, "--"] + [str(x) for x in args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(fh.name)
    if r.returncode != 0:
        print((r.stdout + r.stderr)[-3000:])
        raise SystemExit(f"blender helper failed ({r.returncode})")
    return r.stdout


FLAT_RENDER = r'''
import sys, json, os, bpy
args = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, args[0])
import render_cams
frames = render_cams.load_frames(args[1])
out_dir = args[2]
sc = bpy.context.scene
sc.render.engine = render_cams.engine_id("workbench")
sh = sc.display.shading
sh.light, sh.color_type, sh.show_shadows, sh.show_cavity = "FLAT", "MATERIAL", False, False
sc.view_settings.view_transform = "Standard"
sc.view_settings.look = "None"
sc.render.image_settings.file_format = "PNG"
sc.render.film_transparent = False
cam = bpy.data.objects.new("flatcam", bpy.data.cameras.new("flatcam"))
sc.collection.objects.link(cam)
sc.camera = cam
data = json.load(open(args[1]))
for fr in data["frames"]:
    f = frames[fr["name"]]
    render_cams.setup_photo_camera(cam, f, 1.0)
    sc.render.filepath = os.path.join(out_dir, fr["name"] + ".png")
    bpy.ops.render.render(write_still=True)
    fr["file"] = os.path.join(out_dir, fr["name"] + ".png")
json.dump(data, open(os.path.join(out_dir, "frames_flat.json"), "w"), indent=1)
print("FLAT_OK")
'''

MAKE_B02 = r'''
import sys, bpy
args = sys.argv[sys.argv.index("--") + 1:]
dx, recolour = float(args[0]), args[1] == "1"
for o in bpy.context.scene.objects:
    if o.parent is None and o.type != "LIGHT" and "Site" not in [c.name for c in o.users_collection]:
        o.location.x += dx
if recolour:
    m = bpy.data.materials["plaster_beige"]
    m.diffuse_color = (0.78, 0.70, 0.56, 1)
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (0.78, 0.70, 0.56, 1)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10 + dx, 5, 1))
    cut = bpy.context.active_object
    cut.name = "cutter_door"
    cut.hide_render = True
    bpy.ops.object.camera_add(location=(30 + dx, -10, 5))
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath, compress=True)
print("B02_OK")
'''

VERIFY = r'''
import sys, json, bpy
args = sys.argv[sys.argv.index("--") + 1:]
r = {}
r["collections"] = sorted(c.name for c in bpy.data.collections)
r["cameras"] = sum(1 for o in bpy.data.objects if o.type == "CAMERA")
r["lights"] = sorted(o.name for o in bpy.data.objects if o.type == "LIGHT")
cut = [o for o in bpy.data.objects if "cutter_door" in o.name]
r["cutter"] = [(o.name, o.hide_render, [c.name for c in o.users_collection]) for o in cut]
r["materials"] = sorted(m.name for m in bpy.data.materials)
r["unprefixed"] = sorted(o.name for c in ("B01", "B02") for o in bpy.data.collections[c].objects if not o.name.startswith(c))
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=args[0])
r["glb_objects"] = sorted(o.name for o in bpy.context.scene.objects if o.type == "MESH")
print("VERIFY " + json.dumps(r))
'''


def copy_building(scene, src, dst, status, rows):
    sd, dd = scene / "wiki" / src, scene / "wiki" / dst
    shutil.copytree(sd, dd)
    for p in dd.glob(f"{src}_v*.blend"):
        p.rename(dd / p.name.replace(src, dst))
    h = dd / "HANDOFF.md"
    h.write_text(h.read_text(encoding="utf-8").replace(src, dst).replace(src.upper(), dst.upper()), encoding="utf-8")
    rows.append(f"| {len(rows) + 2} | {dst} | copy of {src} | house | synthetic | 3 | {status} |")
    return dd


def touch_qa(bdir):
    """QA images must be newer than the newest .blend (the gate's freshness rule)."""
    t = max(p.stat().st_mtime for p in bdir.glob("*.blend")) + 10
    for p in (bdir / "qa").glob("*"):
        os.utime(p, (t, t))


def write_queue(scene, rows):
    q = scene / "wiki" / "index.md"
    head = q.read_text(encoding="utf-8").splitlines()
    base = [ln for ln in head if not re.match(r"\|\s*\d+\s*\|\s*b0[2-9]", ln)]
    q.write_text("\n".join(base + rows) + "\n", encoding="utf-8")


def merge(bl, scene, *extra):
    r = subprocess.run([sys.executable, str(MS), "--scene", str(scene), "--blender", bl, *extra], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def test_sampler(bl, tmp):
    print("1. sample_materials: flat-lit photos of the example building")
    out = tmp / "flat"
    out.mkdir(parents=True)
    blender(bl, EX / "wiki" / "b01" / "b01_v3.blend", FLAT_RENDER, RC, EX / "raw" / "frames.json", out)
    truth = {"plaster_beige": (0.80, 0.72, 0.58), "roof_tile_red": (0.55, 0.17, 0.10), "door_wood": (0.30, 0.17, 0.09)}
    js = tmp / "materials.json"
    r = subprocess.run([sys.executable, str(SM), "--frames", str(out / "frames_flat.json"), "--blend",
                        str(EX / "wiki" / "b01" / "b01_v3.blend"), "--blender", bl, "--collection", "B01",
                        "--materials", ",".join(truth), "--min-px", "80", "--json", str(js), "--md",
                        "--overlay-dir", str(tmp / "qa")], capture_output=True, text=True)
    print("\n".join("    " + ln for ln in r.stdout.splitlines()[:12]))
    check(r.returncode == 0, f"sampler exits 0 ({r.returncode}) {r.stderr[-500:] if r.returncode else ''}")
    res = json.loads(js.read_text()) if js.exists() else {}
    for m, want in truth.items():
        got = res.get(m, {}).get("linear")
        err = max(abs(g - w) for g, w in zip(got, want)) if got else 9
        check(err <= 0.02, f"{m}: linear {got} vs truth {list(want)} (max error {err:.3f} <= 0.02)")
    check(all(any("only" in w for w in res.get(m, {}).get("warnings", [])) for m in truth),
          "warns that fewer than 5 frames exist")
    check(all((tmp / "qa" / f"matsample_{m}.jpg").is_file() for m in truth), "overlay image per material")
    check("| plaster_beige |" in r.stdout, "prints materials.md rows (--md)")


def test_merge(bl, tmp):
    print("2. merge_scene: village from DONE buildings")
    scene = tmp / "scene"
    shutil.copytree(EX, scene, ignore=shutil.ignore_patterns("work"))
    rows = []
    b02 = copy_building(scene, "b01", "b02", "DONE", rows)
    blender(bl, b02 / "b02_v3.blend", MAKE_B02, 25, 1)
    touch_qa(b02)
    copy_building(scene, "b01", "b03", "NEEDS_REVIEW gate-miss=2", rows)
    write_queue(scene, rows)
    rc, out = merge(bl, scene, "--glb")
    print("\n".join("    " + ln for ln in out.splitlines()[-8:]))
    check(rc == 0, f"merge exits 0 ({rc})")
    exp = scene / "export"
    rep = json.loads((exp / "village_v1.json").read_text()) if (exp / "village_v1.json").exists() else {}
    ids = [b["id"] for b in rep.get("buildings", [])]
    check(ids == ["B01", "B02"], f"merged B01 + B02 only, not the NEEDS_REVIEW B03 ({ids})")
    tr = {b["id"]: b["tris"] for b in rep.get("buildings", [])}
    check(tr and tr.get("B01") == tr.get("B02") and rep["tris_total"] == 2 * tr["B01"],
          f"triangles per building {tr}, total {rep.get('tris_total')}")
    check(rep.get("intersections") == [], f"no intersections ({rep.get('intersections')})")
    drift = [d["material"] for d in rep.get("material_drift", [])]
    check(drift == ["plaster_beige"], f"plaster colour difference reported as drift ({drift})")
    check((exp / "village_v1.blend").is_file() and (exp / "village_v1.glb").is_file(), "village_v1.blend + .glb written")
    v = blender(bl, exp / "village_v1.blend", VERIFY, exp / "village_v1.glb")
    info = json.loads(v.split("VERIFY ", 1)[1].splitlines()[0])
    check({"village", "B01", "B02", "B01_helpers", "B02_helpers"} <= set(info["collections"]), f"collections {info['collections']}")
    check(info["cameras"] == 0 and info["lights"] == ["village_sun"], f"cameras dropped, one QA sun ({info['cameras']}, {info['lights']})")
    check(len(info["cutter"]) == 1 and info["cutter"][0][2] == ["B02_helpers"],
          f"hidden cutter kept in B02_helpers ({info['cutter']})")
    check(info["unprefixed"] == [], f"every object named after its building ({info['unprefixed']})")
    mats = info["materials"]
    check("roof_tile_red" in mats and not any(m.startswith("roof_tile_red.") for m in mats)
          and any(m.startswith("plaster_beige.") for m in mats), f"identical materials merged, the drifted one kept ({mats})")
    glb = info["glb_objects"]
    check(glb and not any("cutter" in n or "Site" in n for n in glb), f"glb holds only building geometry ({len(glb)} meshes)")

    rc, _ = merge(bl, scene)
    check(rc == 0 and (exp / "village_v2.blend").is_file() and (exp / "village_v1.blend").is_file(),
          "second merge writes village_v2 and leaves v1 alone")

    copy_building(scene, "b01", "b04", "DONE", rows)
    write_queue(scene, rows)
    rc, out = merge(bl, scene)
    check(rc == 1 and "intersect" in out, f"unmoved copy B04 -> intersection -> exit 1 ({rc})")
    rc, _ = merge(bl, scene, "--allow-intersections")
    check(rc == 0, f"--allow-intersections -> exit 0 ({rc})")

    (scene / "wiki" / "b05").mkdir()
    rows.append("| 9 | b05 | empty | house | synthetic | 3 | DONE |")
    write_queue(scene, rows)
    rc, out = merge(bl, scene, "--allow-intersections")
    check(rc == 1 and "LEFT OUT B05" in out.upper(), f"B05 fails the gate -> left out -> exit 1 ({rc})")
    rc, _ = merge(bl, scene, "--allow-intersections", "--partial-ok")
    check(rc == 0, f"--partial-ok -> exit 0 ({rc})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"))
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="stage7_"))
    try:
        test_sampler(a.blender, tmp / "sampler")
        test_merge(a.blender, tmp / "merge")
    finally:
        if not FAILS:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"(kept {tmp} for inspection)")
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
