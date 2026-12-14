#!/usr/bin/env python3
"""Stage 7 tests: sample_materials.py (known colours back from flat-lit photos) and merge_scene.py (village merge).

    python tests/test_stage7.py --blender /path/to/blender      # exit 0 = pass (needs numpy + opencv)

sample_materials: the example building is rendered from its 3 solved cameras with flat, unshaded material colours
  (workbench FLAT, Standard view transform), so every pixel shows exactly the material colour. The sampler must
  return each colour within 0.02 (linear), warn that only 3 frames exist, and write its overlay images.
pick_blend (no Blender): highest <id>_vN.blend beats a lagging HANDOFF.md field 1 (with a warning), --prefer-handoff
  keeps field 1, a missing field-1 file warns, an unversioned field-1 file is compared by file time.
merge_scene: a copy of the example scene gets B02 (the same house moved 25 m east, with a hidden boolean-style
  cutter, a camera, a slightly different plaster colour, a stale viewport colour on the roof, temporary QA meshes
  (_qa_ground slab and wall_qa_probe crossing B01, with a helper-only variant of door_wood), and one found, one
  missing and one packed image; saved again as b02_v4 while HANDOFF.md still names v3), B03 (NEEDS_REVIEW, must not
  be merged), then
  * merge -> 2 buildings, B02 taken from v4 with a HANDOFF warning, helpers (incl. QA meshes) hidden and not
    exported, cameras dropped, identical materials merged (the stale roof viewport colour synced first), every
    viewport colour equal to its Principled Base Color, only the plaster difference reported as drift (not the
    helper-only door_wood), the missing image reported (not the found or packed one; the found one still resolves
    from the village file), triangles = 2 x B01, .glb written, no intersections;
  * a second merge with --prefer-handoff writes _v2 (never overwrites) from b02_v3;
  * B04 = unmoved copy of B01 marked DONE -> intersection -> exit 1; --allow-intersections -> exit 0;
  * B05 DONE with an empty folder -> left out by the gate -> exit 1; --partial-ok -> exit 0.
  * a flat scene (QUEUE.md and B01/ directly under the scene root) merges with --queue / --buildings-dir and fails
    with exit 2 without them.
"""
import argparse
import importlib.util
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
for o in bpy.data.objects:                                                  # a copy names its parts after itself
    if o.name.startswith("B01_"):
        o.name = "B02_" + o.name[4:]
for o in bpy.context.scene.objects:
    if o.parent is None and o.type != "LIGHT" and "Site" not in [c.name for c in o.users_collection]:
        o.location.x += dx
if recolour:
    import os
    geo = [o for o in bpy.context.scene.objects if o.type == "MESH" and "Site" not in [c.name for c in o.users_collection]]
    zmin = min((o.matrix_world @ v.co).z for o in geo for v in o.data.vertices)
    m = bpy.data.materials["plaster_beige"]
    m.diffuse_color = (0.78, 0.70, 0.56, 1)
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (0.78, 0.70, 0.56, 1)
    bpy.data.materials["roof_tile_red"].diffuse_color = (1, 0, 1, 1)      # stale viewport colour only
    here = os.path.dirname(bpy.data.filepath)
    os.makedirs(os.path.join(here, "tex"), exist_ok=True)
    ok = bpy.data.images.new("tex_ok", 8, 8)
    ok.filepath_raw = os.path.join(here, "tex", "ok.png")
    ok.file_format = "PNG"
    ok.save()
    ok.source = "FILE"
    ok.filepath = "//tex/ok.png"
    miss = bpy.data.images.new("tex_missing", 8, 8)
    miss.source = "FILE"
    miss.filepath = "//tex/missing.png"
    packed = bpy.data.images.new("tex_packed", 8, 8)                      # packed, then deleted from disk
    packed.filepath_raw = os.path.join(here, "tex", "packed.png")
    packed.file_format = "PNG"
    packed.save()
    packed.source = "FILE"
    packed.filepath = "//tex/packed.png"
    packed.reload()
    packed.pack()
    assert packed.packed_file is not None
    os.remove(os.path.join(here, "tex", "packed.png"))
    for i, img in enumerate((ok, miss, packed)):                          # unconnected: Base Color stays unlinked
        n = m.node_tree.nodes.new("ShaderNodeTexImage")
        n.image, n.location = img, (-600, 300 * i)
    helper_mat = bpy.data.materials.new("door_wood")                      # -> door_wood.001, used only by QA meshes
    helper_mat.diffuse_color = (0.0, 0.9, 0.0, 1)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10 + dx / 2, 5, zmin + 0.3))
    slab = bpy.context.active_object
    slab.name = "_qa_ground"
    slab.scale = (abs(dx) + 40, 30, 0.2)                                  # crosses the walls of B02 and of B01
    slab.data.materials.append(helper_mat)
    bpy.ops.mesh.primitive_cube_add(size=3.0, location=(10, 5, zmin + 1.5))
    probe = bpy.context.active_object
    probe.name = "wall_qa_probe"
    probe.data.materials.append(helper_mat)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10 + dx, 5, 1))
    cut = bpy.context.active_object
    cut.name = "cutter_door"
    cut.hide_render = True
    bpy.ops.object.camera_add(location=(30 + dx, -10, 5))
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath, compress=True)
print("B02_OK")
'''

RENAME = r'''
import sys, bpy
src, dst, dx, how = sys.argv[sys.argv.index("--") + 1:]
for o in bpy.data.objects:
    if o.name.startswith(src + "_"):
        o.name = dst + "_" + o.name[len(src) + 1:]
    if o.parent is None and o.type != "LIGHT" and "Site" not in [c.name for c in o.users_collection]:
        o.location.x += float(dx)

def junk(scene, name):
    me = bpy.data.meshes.new(name)
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], [], [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)])
    o = bpy.data.objects.new(name, me)
    o.location = (10 + float(dx), 5, 1)
    scene.collection.objects.link(o)

if how == "named":                       # its own scene named after it + a stale scene of another building first
    bpy.context.scene.name = dst
    junk(bpy.data.scenes.new("A_stale"), "B02_leftover")
elif how == "bleed":                     # another building's mesh in its own (only) scene
    junk(bpy.context.scene, "B02_leftover")
elif how == "scored":                    # two scenes, neither named after it: the one holding its meshes
    junk(bpy.data.scenes.new("A_scratch"), "Cube")
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath, compress=True)
print("RENAME_OK")
'''

VERIFY = r'''
import sys, json, os, bpy
args = sys.argv[sys.argv.index("--") + 1:]
r = {}
r["collections"] = sorted(c.name for c in bpy.data.collections)
r["cameras"] = sum(1 for o in bpy.data.objects if o.type == "CAMERA")
r["lights"] = sorted(o.name for o in bpy.data.objects if o.type == "LIGHT")
cut = [o for o in bpy.data.objects if "cutter_door" in o.name]
r["cutter"] = [(o.name, o.hide_render, [c.name for c in o.users_collection]) for o in cut]
r["materials"] = sorted(m.name for m in bpy.data.materials)
r["unprefixed"] = sorted(o.name for c in ("B01", "B02") for o in bpy.data.collections[c].objects if not o.name.startswith(c))
r["qa_meshes"] = sorted((o.name, [c.name for c in o.users_collection]) for o in bpy.data.objects if "_qa_" in o.name)
unsynced = []
for m in bpy.data.materials:
    b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
    if b and not b.inputs["Base Color"].is_linked:
        if max(abs(x - y) for x, y in zip(m.diffuse_color[:3], b.inputs["Base Color"].default_value[:3])) > 1e-4:
            unsynced.append(m.name)
r["unsynced"] = unsynced
r["images"] = {i.name: (i.filepath, os.path.isfile(bpy.path.abspath(i.filepath)) if i.filepath else None,
                        i.packed_file is not None) for i in bpy.data.images if i.name.startswith("tex_")}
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
    r = subprocess.run([sys.executable, str(MS), "--scene", str(scene), "--blender", bl, *map(str, extra)],
                       capture_output=True, text=True)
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


def load_merge_module():
    spec = importlib.util.spec_from_file_location("merge_scene", MS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pick_blend(tmp):
    print("2. pick_blend: highest version vs HANDOFF.md field 1")
    ms = load_merge_module()
    d = tmp / "b07"
    d.mkdir(parents=True)

    def handoff(name):
        (d / "HANDOFF.md").write_text(f"# b07\n\n## 1. Current version .blend\n\nwiki/b07/{name}\n", encoding="utf-8")

    for n in ("b07_v1.blend", "b07_v3.blend", "b07_v2.blend"):
        (d / n).write_bytes(b"BLENDER")
    handoff("b07_v1.blend")
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_v3.blend" and how == "highest version" and w and "b07_v1.blend" in w and "newer" in w,
          f"field 1 lags (v1) -> highest v3 + warning ({p.name}, {how}, {w})")
    p, how, w = ms.pick_blend(d, "b07", prefer_handoff=True)
    check(p.name == "b07_v1.blend" and how == "HANDOFF.md field 1" and w is None, f"--prefer-handoff -> v1 ({p.name})")
    handoff("b07_v3.blend")
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_v3.blend" and how == "HANDOFF.md field 1" and w is None, f"field 1 up to date -> no warning ({w})")
    handoff("b07_v9.blend")
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_v3.blend" and w and "not on disk" in w, f"field 1 names a missing file -> v3 + warning ({w})")
    (d / "b07_final.blend").write_bytes(b"BLENDER")
    t = (d / "b07_v3.blend").stat().st_mtime
    os.utime(d / "b07_final.blend", (t + 60, t + 60))
    handoff("b07_final.blend")
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_final.blend" and w is None, f"unversioned field 1 newer than v3 -> kept ({p.name})")
    os.utime(d / "b07_final.blend", (t - 60, t - 60))
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_v3.blend" and w, f"unversioned field 1 older than v3 -> v3 + warning ({p.name})")
    (d / "HANDOFF.md").unlink()
    p, how, w = ms.pick_blend(d, "b07")
    check(p.name == "b07_v3.blend" and w is None, f"no HANDOFF.md -> highest, no warning ({p.name}, {w})")
    up = tmp / "B08"
    up.mkdir()
    check(ms.building_dir(tmp, "b08") == up and ms.building_dir(tmp, "b07") == d, "building folder found in any case")


def test_merge(bl, tmp):
    print("3. merge_scene: village from DONE buildings")
    scene = tmp / "scene"
    shutil.copytree(EX, scene, ignore=shutil.ignore_patterns("work"))
    rows = []
    b02 = copy_building(scene, "b01", "b02", "DONE", rows)
    blender(bl, b02 / "b02_v3.blend", MAKE_B02, 25, 1)
    shutil.copy2(b02 / "b02_v3.blend", b02 / "b02_v4.blend")              # saved again, HANDOFF.md still says v3
    t = (b02 / "b02_v3.blend").stat().st_mtime + 5
    os.utime(b02 / "b02_v4.blend", (t, t))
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
    check(rep.get("intersections") == [], f"no intersections, QA meshes ignored ({rep.get('intersections')})")
    drift = [d["material"] for d in rep.get("material_drift", [])]
    check(drift == ["plaster_beige"], f"plaster colour difference reported as drift, helper-only door_wood not ({drift})")
    src = {b["id"]: (Path(b["blend"]).name, b["picked_by"]) for b in rep.get("buildings", [])}
    check(src.get("B02") == ("b02_v4.blend", "highest version"), f"B02 taken from v4, not the stale field 1 ({src.get('B02')})")
    check(any("HANDOFF.md field 1 names b02_v3.blend" in w for w in rep.get("warnings", [])) and "WARNING B02" in out,
          f"lagging HANDOFF.md warned ({rep.get('warnings')})")
    miss = [(m["building"], m["image"]) for m in rep.get("missing_images", [])]
    check(miss == [("B02", "tex_missing")], f"missing image reported, found + packed ones not ({miss})")
    check("1 missing image(s)" in out, "missing image count printed")
    check((exp / "village_v1.blend").is_file() and (exp / "village_v1.glb").is_file(), "village_v1.blend + .glb written")
    v = blender(bl, exp / "village_v1.blend", VERIFY, exp / "village_v1.glb")
    info = json.loads(v.split("VERIFY ", 1)[1].splitlines()[0])
    check({"village", "B01", "B02", "B01_helpers", "B02_helpers"} <= set(info["collections"]), f"collections {info['collections']}")
    check(info["cameras"] == 0 and info["lights"] == ["village_sun"], f"cameras dropped, one QA sun ({info['cameras']}, {info['lights']})")
    check(len(info["cutter"]) == 1 and info["cutter"][0][2] == ["B02_helpers"],
          f"hidden cutter kept in B02_helpers ({info['cutter']})")
    check(info["unprefixed"] == [], f"every object named after its building ({info['unprefixed']})")
    check(sorted(c for _n, cs in info["qa_meshes"] for c in cs) == ["B02_helpers", "B02_helpers"],
          f"_qa_ground + wall_qa_probe kept as B02 helpers ({info['qa_meshes']})")
    check(info["unsynced"] == [], f"viewport diffuse_color = Principled Base Color everywhere ({info['unsynced']})")
    imgs = info["images"]
    check(imgs.get("tex_ok", [None, False])[1] is True and imgs.get("tex_packed", [None, None, False])[2] is True,
          f"found image still resolves from the village file, packed one still packed ({imgs})")
    mats = info["materials"]
    check("roof_tile_red" in mats and not any(m.startswith("roof_tile_red.") for m in mats)
          and any(m.startswith("plaster_beige.") for m in mats), f"identical materials merged, the drifted one kept ({mats})")
    glb = info["glb_objects"]
    check(glb and not any("cutter" in n or "Site" in n or "qa" in n.lower() for n in glb),
          f"glb holds only building geometry ({len(glb)} meshes)")

    rc, _ = merge(bl, scene, "--prefer-handoff")
    check(rc == 0 and (exp / "village_v2.blend").is_file() and (exp / "village_v1.blend").is_file(),
          "second merge writes village_v2 and leaves v1 alone")
    rep2 = json.loads((exp / "village_v2.json").read_text()) if (exp / "village_v2.json").exists() else {}
    src2 = {b["id"]: Path(b["blend"]).name for b in rep2.get("buildings", [])}
    check(src2.get("B02") == "b02_v3.blend" and rep2.get("warnings") == [],
          f"--prefer-handoff -> B02 from field 1 (v3), no warning ({src2.get('B02')}, {rep2.get('warnings')})")

    b04 = copy_building(scene, "b01", "b04", "DONE", rows)
    blender(bl, b04 / "b04_v3.blend", RENAME, "B01", "B04", 0, "-")
    touch_qa(b04)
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

    for bid, dx, how in (("b06", 50, "named"), ("b07", 75, "bleed"), ("b08", 100, "scored")):
        bd = copy_building(scene, "b01", bid, "DONE", rows)
        blender(bl, bd / f"{bid}_v3.blend", RENAME, "B01", bid.upper(), dx, how)
        touch_qa(bd)
    write_queue(scene, rows)
    rc, out = merge(bl, scene, "--allow-intersections", "--partial-ok")
    reps = sorted((scene / "export").glob("village_v*.json"), key=lambda p: int(p.stem.split("_v")[1]))
    rep4 = json.loads(reps[-1].read_text()) if reps else {}
    objs = {b["id"]: b["objects"] for b in rep4.get("buildings", [])}
    lo = {x["id"]: x["why"] for x in rep4.get("left_out", [])}
    check(objs.get("B06") == objs.get("B01"), f"B06: its scene named B06 is merged, not the stale scene listed first "
          f"({objs.get('B06')} vs {objs.get('B01')} objects)")
    check("B07" not in objs and "B02" in lo.get("B07", "") and "LEFT OUT B07" in out,
          f"B07: its scene holds B02_leftover -> left out, named in the report ({lo.get('B07')})")
    check(objs.get("B08") == objs.get("B01"), f"B08: two unnamed scenes -> the one holding B08_ meshes ({objs.get('B08')})")
    rc, out = merge(bl, scene, "--allow-intersections")
    check(rc == 1, f"a building left out inside Blender still fails the merge without --partial-ok ({rc})")

    flat = tmp / "flat"                                     # QUEUE.md and B01/ straight under the scene root
    flat.mkdir()
    shutil.copy2(EX / "wiki" / "index.md", flat / "QUEUE.md")
    shutil.copytree(EX / "wiki" / "b01", flat / "B01")
    rc, out = merge(bl, flat)
    check(rc == 2 and "no queue" in out, f"flat scene without --queue -> exit 2 ({rc})")
    rc, out = merge(bl, flat, "--queue", flat / "QUEUE.md", "--buildings-dir", flat)
    rep3 = json.loads((flat / "export" / "village_v1.json").read_text()) if (flat / "export" / "village_v1.json").exists() else {}
    check(rc == 0 and [b["id"] for b in rep3.get("buildings", [])] == ["B01"],
          f"flat scene with --queue / --buildings-dir -> B01 merged ({rc}) {out[-300:] if rc else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"))
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="stage7_"))
    try:
        test_sampler(a.blender, tmp / "sampler")
        test_pick_blend(tmp / "pick")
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
