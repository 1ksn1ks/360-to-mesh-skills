#!/usr/bin/env python3
"""Build-hygiene tests: no scene bleed between buildings, and the builder-logic checks of mesh_check.py.

    python tests/test_build_hygiene.py --blender /path/to/blender      # exit 0 = pass

1. helpers (no Blender): named_after() id matching (b1 is not b10), known_building_ids() from queue + folders
2. factory reset: one worker, one Blender bridge, two buildings in a row; a fake agent records what Blender holds
   when it starts, then builds <ID>_wall and saves it. With "reset_blender": false the second building sees the
   first one's mesh and file (the bleed this guards against); with the default it starts from an empty, unsaved
   scene. If Blender dies after a building (the fake agent stops the bridge), the next building is NOT started
   (NEEDS_REVIEW blender-reset-failed) instead of running without a clean scene.
   blender_client.py --reset is checked on its own too.
3. mesh_check.py on a generated house: a clean file passes; a broken copy fails for exactly the planted problems:
   another building's mesh (scene bleed), a part 60 m away (outlier), a floating sign and a floating two-piece lamp,
   a gutter on the TOP edge of the roof, a missing texture; while the eave gutter, an attached vent, a hide_render
   cutter, _qa_ground / *_qa_* meshes, objects in a render-hidden collection and a packed image are left alone.
3b. roof_logic.py (through mesh_check.py) on a generated gable house: the clean one passes; one variant per planted
   builder error (stepped ridge, split pitch, leaning wall, tilted cap, apex beside the ridge, gap or poke at the
   rakes, stretched roof, annex through the wall, no eave overhang, short downpipe, unequal _L/_R pair, a second
   scene, an <own>_<other> name) fails for its own rule only; a logic_exempt variant passes and is reported. One roof
   slab is always inside out: the rules must not depend on face winding.
3c. roof_kit.py: a gable, a hip with gutters, a lean-to, a gable with an outshot and gutters, a partial outshot and a
   flat roof with parapet, all rotated, and a shell from pf_fit params (from_planefit) pass mesh_check with no
   failure; ridges meet with one pitch, and the fitted numbers arrive unchanged.
4. artifact_gate.py --mesh-check on a copy of the example building with an S04_ mesh saved into it -> FAIL (bleed).
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
RUNNER = SK / "360-build-factory" / "scripts" / "factory_runner.py"
GATE = SK / "360-build-factory" / "scripts" / "artifact_gate.py"
MC = SK / "360-staged-modelling" / "scripts" / "mesh_check.py"
BRIDGE = SK / "360-staged-modelling" / "scripts" / "blender_bridge_startup.py"
CLIENT = SK / "360-staged-modelling" / "scripts" / "blender_client.py"
EX = ROOT / "examples" / "synthetic_scene" / "scene"
sys.path.insert(0, str(SK / "360-build-factory" / "scripts"))
sys.path.insert(0, str(SK / "360-staged-modelling" / "scripts"))
import artifact_gate  # noqa: E402
import blender_client  # noqa: E402
import mesh_check as mc_mod  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def blender_run(bl, blend, code, *args):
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


# ----------------------------------------------------------------------------- 1. helpers
def test_helpers(tmp):
    print("1. id matching and the scene's building ids")
    na = mc_mod.named_after
    check(na("b02_wall", "b02") and na("B02.roof", "b02") and na("b02", "B02") and na("s04-porch", "S04"),
          "b02_wall / B02.roof / b02 / s04-porch are named after their building")
    check(not na("b10_wall", "b1") and not na("b02x_wall", "b02") and not na("wall_b02", "b02"),
          "b10_wall is not b1's, b02x_wall is not b02's, wall_b02 is not b02's")
    wiki = tmp / "wiki"
    for d in ("b01", "b02", "assets"):
        (wiki / d).mkdir(parents=True)
    (wiki / "b02" / "HANDOFF.md").write_text("# b02\n", encoding="utf-8")
    (wiki / "index.md").write_text("# Queue\n\n| # | id | name | status |\n|---|----|------|--------|\n"
                                   "| 1 | b01 | house | DONE |\n| 2 | S04 | shed | todo |\n", encoding="utf-8")
    ids = artifact_gate.known_building_ids(wiki / "b01")
    check(ids == ["S04", "b02"], f"other ids = queue rows + building folders, not itself or 'assets' ({ids})")


# ----------------------------------------------------------------------------- 2. factory reset
FAKE_AGENT_CODE = r'''
import bpy, json, os, sys
args = sys.argv[sys.argv.index("--") + 1:]
bdir, bid = args[0], args[1]
seen = {"objects": sorted(o.name for o in bpy.data.objects), "file": bpy.data.filepath}
print("SEEN " + json.dumps(seen))
bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 1))
bpy.context.active_object.name = bid.upper() + "_wall"
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(bdir, bid.lower() + "_v1.blend"))
'''


def fake_agent(bdir, port, quit_after="0"):
    """the agent CLI stand-in: asks Blender what it holds, builds one wall, saves; records the FIRST look only.
    quit_after=1: then stops the bridge (Blender gone before the next building)."""
    bdir = Path(bdir)
    code = bdir.parent.parent / "fake_agent_blender.py"
    r = subprocess.run([sys.executable, str(CLIENT), str(code), "--port", str(port), "--", str(bdir), bdir.name],
                       capture_output=True, text=True)
    print(r.stdout + r.stderr, flush=True)                  # lands in the runner's per-building log
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("SEEN ")), None)
    out = bdir / "seen.json"
    if line and not out.exists():
        out.write_text(line[5:], encoding="utf-8")
    if quit_after == "1":
        try:
            blender_client.send({"type": "quit"}, int(port), 10)
        except OSError:
            pass
    return 0


def make_factory_scene(tmp, port, reset, quit_after=False):
    (tmp / "wiki").mkdir(parents=True)
    (tmp / "wiki" / "index.md").write_text("# queue\n\n| id | name | photos | status |\n|---|---|---|---|\n"
                                           "| B01 | house 1 | 5 | todo |\n| B02 | house 2 | 5 | todo |\n", encoding="utf-8")
    (tmp / "fake_agent_blender.py").write_text(FAKE_AGENT_CODE, encoding="utf-8")
    cfg = {"scene_root": ".", "timeout_sec": 120, "repair_timeout_sec": 60, "claim_ttl_sec": 60, "reset_blender": reset,
           "command": [sys.executable, str(Path(__file__).resolve()), "--fake-agent", "{building_dir}", "{blender_port}",
                       "1" if quit_after else "0"],
           "workers": [{"id": 0, "tmp_dir": str(tmp / "tmp_w0"), "blender_port": port}]}
    (tmp / "factory.config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")


def run_factory(scene):
    r = subprocess.run([sys.executable, str(RUNNER), "--config", str(scene / "factory.config.json"), "--no-health-check"],
                       capture_output=True, text=True, cwd=str(scene), timeout=600)
    return r.returncode, r.stdout + r.stderr


def seen(scene, bid):
    p = scene / "wiki" / bid / "seen.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def test_factory_reset(bl, tmp):
    print("2. factory: Blender is wiped between buildings")
    port = free_port()
    log = open(tmp.parent / "bridge.log", "w")
    proc = subprocess.Popen([bl, "-b", "--factory-startup", "--python", str(BRIDGE), "--", "--port", str(port)],
                            stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(90):
            try:
                if blender_client.send({"type": "ping"}, port, 5).get("status") == "success":
                    break
            except OSError:
                time.sleep(1)
        ok, msg = blender_client.reset(port)
        check(ok and "RESET_OK" in msg, f"blender_client.reset on a fresh bridge ({msg})")

        off = tmp / "no_reset"
        make_factory_scene(off, port, reset=False)
        rc, out = run_factory(off)
        s1, s2 = seen(off, "b01"), seen(off, "b02")
        check(s1 is not None and s2 is not None, f"fake agents ran for B01 and B02 ({rc}) {'' if s2 else out[-800:]}")
        check(s2 and "B01_wall" in s2["objects"] and s2["file"].endswith("b01_v1.blend"),
              f"reset_blender off: B02 starts inside B01's scene and file (the bleed) ({s2})")

        on = tmp / "reset"
        make_factory_scene(on, port, reset=True)
        rc, out = run_factory(on)
        s1, s2 = seen(on, "b01"), seen(on, "b02")
        check(s1 == {"objects": [], "file": ""} and s2 == {"objects": [], "file": ""},
              f"default: every building starts from an empty, unsaved scene ({s1}, {s2})")
        check(out.count("reset to an empty scene") >= 2, "runner logs the reset before each building")

        r = subprocess.run([sys.executable, str(CLIENT), "--port", str(port), "--code",
                            "import bpy; bpy.ops.mesh.primitive_cube_add(); print(len(bpy.data.objects))"],
                           capture_output=True, text=True)
        r = subprocess.run([sys.executable, str(CLIENT), "--reset", "--port", str(port)], capture_output=True, text=True)
        check(r.returncode == 0 and "RESET_OK" in r.stdout, f"blender_client.py --reset exits 0 ({r.returncode})")

        dead = tmp / "blender_dies"
        make_factory_scene(dead, port, reset=True, quit_after=True)
        rc, out = run_factory(dead)
        q = (dead / "wiki" / "index.md").read_text(encoding="utf-8")
        check(seen(dead, "b01") is not None and seen(dead, "b02") is None and "NOT started" in out
              and "| B02 | house 2 | 5 | NEEDS_REVIEW blender-reset-failed" in q,
              f"Blender gone after B01 -> B02 not started, NEEDS_REVIEW blender-reset-failed ({rc})")
    finally:
        try:
            blender_client.send({"type": "quit"}, port, 10)
        except OSError:
            pass
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


# ----------------------------------------------------------------------------- 3. mesh_check logic
HOUSE = r'''
import bpy, math, os, sys
args = sys.argv[sys.argv.index("--") + 1:]
out, broken = args[0], args[1] == "1"
bpy.ops.wm.read_factory_settings(use_empty=True)
here = os.path.dirname(out)

def box(name, loc, size, rot=(0, 0, 0), coll=None):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    if coll is not None:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)
    return o

a = math.atan2(2.0, 7.0)                                     # lean-to roof: low eave at y = -3.6, high edge at +3.6
box("B01_walls", (0, 0, 1.55), (8, 6, 3.1))
box("B01_roof", (0, 0, 4.0), (9, 7.4, 0.2), rot=(a, 0, 0))
box("B01_gutter_eave", (0, -3.55, 2.95), (9, 0.2, 0.2))
box("B01_vent", (4.05, 0, 2.0), (0.3, 0.3, 0.3))
cut = box("B01_cutter_door", (0, -3, 1), (1, 1, 2))
cut.hide_render = True
box("_qa_ground", (0, 0, 9), (40, 40, 0.1))                 # temporary QA slab, floating: a helper, never a part
box("B01_wall_qa_probe", (0, -10, 6), (0.5, 0.5, 0.5))
hid = bpy.data.collections.new("Guides")
bpy.context.scene.collection.children.link(hid)
hid.hide_render = True
box("B01_guide_marker", (0, 10, 7), (0.2, 0.2, 0.2), coll=hid)
mat = bpy.data.materials.new("plaster")
if mat.node_tree is None:
    mat.use_nodes = True
os.makedirs(os.path.join(here, "tex"), exist_ok=True)
img = bpy.data.images.new("tex_packed", 8, 8)
img.filepath_raw = os.path.join(here, "tex", "packed.png")
img.file_format = "PNG"
img.save()
img.source = "FILE"
img.reload()
img.pack()
n = mat.node_tree.nodes.new("ShaderNodeTexImage")
n.image = img
bpy.data.objects["B01_walls"].data.materials.append(mat)
if broken:
    box("S04_shed", (0, -6, 0.5), (2, 2, 1))                 # another building's mesh left in the session
    box("B01_lost_beam", (60, 0, 0.15), (2, 0.3, 0.3))      # on the ground, but 60 m away
    box("B01_sign", (0, -9, 3.0), (0.6, 0.1, 0.4))          # floats in the air
    box("B01_lamp", (6, -9, 3.0), (0.3, 0.3, 0.3))          # floating two-piece lamp: touch each other only
    box("B01_lamp_arm", (6.4, -9, 3.0), (0.6, 0.05, 0.05))
    box("B01_gutter_top", (0, 3.55, 5.0), (9, 0.2, 0.2))    # gutter on the TOP edge of the lean-to roof
    miss = bpy.data.images.new("tex_missing", 8, 8)
    miss.source = "FILE"
    miss.filepath = "//tex/missing.png"
    n2 = mat.node_tree.nodes.new("ShaderNodeTexImage")
    n2.image = miss
bpy.ops.wm.save_as_mainfile(filepath=out)
print("HOUSE_OK")
'''


def mesh_check(bl, blend, *extra):
    js = blend.with_suffix(".json")
    r = subprocess.run([bl, "-b", str(blend), "--factory-startup", "--python", str(MC), "--", "--json", str(js), *extra],
                       capture_output=True, text=True)
    rep = json.loads(js.read_text(encoding="utf-8")) if js.exists() else {}
    return r.returncode, rep, r.stdout


def test_mesh_check(bl, tmp):
    print("3. mesh_check.py: scene bleed, outliers and builder logic")
    tmp.mkdir(parents=True)
    good, bad = tmp / "b01_good.blend", tmp / "b01_bad.blend"
    blender_run(bl, None, HOUSE, good, 0)
    blender_run(bl, None, HOUSE, bad, 1)
    common = ["--building-id", "b01", "--other-ids", "b02,S04,b0", "--outlier-m", "15"]
    rc, rep, out = mesh_check(bl, good, *common)
    check(rc == 0 and rep.get("failures") == [], f"clean house passes ({rc}) {rep.get('failures')} {out[-400:] if rc else ''}")
    hs = set(rep.get("helpers", []))
    check({"B01_cutter_door", "_qa_ground", "B01_wall_qa_probe", "B01_guide_marker"} <= hs,
          f"cutter, QA meshes and render-hidden collection are helpers ({sorted(hs)})")

    rc, rep, out = mesh_check(bl, bad, *common)
    lg = rep.get("logic", {})
    check(rc == 1, f"broken house fails ({rc})")
    check(rep.get("scene_bleed") == ["S04_shed"], f"scene bleed: S04_shed only ({rep.get('scene_bleed')})")
    check(rep.get("outliers") == ["B01_lost_beam"], f"outlier: the beam 60 m away only ({rep.get('outliers')})")
    check(sorted(lg.get("floating", [])) == ["B01_lamp", "B01_lamp_arm", "B01_sign"],
          f"floating: sign + both lamp pieces, not the vent / eave gutter / roof ({lg.get('floating')})")
    check(lg.get("gutters") == ["B01_gutter_top"], f"gutter at the top edge flagged, eave gutter not ({lg.get('gutters')})")
    check([m["image"] for m in lg.get("missing_images", [])] == ["tex_missing"],
          f"missing texture flagged, packed one not ({lg.get('missing_images')})")
    check(len(rep.get("failures", [])) == 7, f"exactly the 7 planted problems ({len(rep.get('failures', []))})")

    rc, rep, _ = mesh_check(bl, bad, "--building-id", "b01", "--outlier-m", "0", "--no-logic")
    check(rep.get("scene_bleed") == [] and rep.get("outliers") == [] and len(rep.get("failures", [])) == 1,
          f"no --other-ids, --outlier-m 0, --no-logic -> only the missing texture remains ({rep.get('failures')})")


# ----------------------------------------------------------------------------- 3b. roof / volume logic
GABLE = r'''
import bpy, math, os, sys
args = sys.argv[sys.argv.index("--") + 1:]
here, variants = args[0], args[1].split(",")
P = math.radians(35.0)
T = math.tan(P)
H, W, L = 3.0, 3.0, 4.0                                         # wall height, half width (y), half length (x)

def mesh(name, verts, faces, **props):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    if name.startswith("B01_roof"):
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        if name.endswith("_S"):                                 # one slab inside out: the rules must not care
            bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        bm.to_mesh(me)
        bm.free()
    me.update()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    for k, v in props.items():
        o[k] = v
    if name == "B01_roof_S":                                    # inside out on purpose (above): a documented exemption
        why = "inside_out: fixture keeps this slab inside out to prove the roof rules ignore winding"
        o["logic_exempt"] = (str(o["logic_exempt"]) + "; " + why) if "logic_exempt" in o.keys() else why
    return o

def box(name, lo, hi, **props):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    return mesh(name, v, [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)], **props)

def walls(name, apex_y=0.0, apex_z=None, lean=0.0):
    apex_z = H + W * T if apex_z is None else apex_z
    prof = [(-W, 0.0), (W, 0.0), (W, H), (apex_y, apex_z), (-W, H)]       # gable pentagon in (y, z)
    v = [(x + lean * z, y, z) for x in (-L, L) for y, z in prof]
    f = [(0, 4, 3, 2, 1), (5, 6, 7, 8, 9)] + [(i, (i + 1) % 5, (i + 1) % 5 + 5, i + 5) for i in range(5)]
    return mesh(name, v, f)

def slab(name, side, over=0.4, pitch=P, lift=0.0, x0=-L - 0.3, x1=L + 0.3, **props):
    """one roof plane: bottom 1 cm above the wall rake, 15 cm thick, eave `over` beyond the wall, top edge at y=0."""
    t = math.tan(pitch)
    ridge = H + W * T + 0.01 + lift
    th = 0.15 / math.cos(pitch)
    ye = side * (W + over)
    zb = lambda y: ridge - abs(y) * t
    pts = [(ye, zb(ye)), (0.0, ridge), (0.0, ridge + th), (ye, zb(ye) + th)]
    v = [(x, y, z) for x in (x0, x1) for y, z in pts]
    f = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    return mesh(name, v, f, **props)                        # winding left as it falls: the rules must not care

for var in variants:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    S = dict(over=0.0 if var in ("eave0", "exempt") else 0.4)
    if var == "exempt":
        S["logic_exempt"] = "eave: test case, the photos show this side flush"
    walls("B01_walls", apex_y=0.3 if var == "apex" else 0.0,
          apex_z={"gap": H + W * T - 0.4, "poke": H + W * T + 0.5}.get(var))
    # flush: the roof ends in the east gable's face plane (no verge, as at the back of a part-cone apse); short: it
    # stops 0.3 m before that gable, so the gable's rakes have no roof over them
    xe = {"flush": L, "short": L - 0.3}.get(var, L + 0.3)
    slab("B01_roof_S", -1, x1=xe, **S)
    slab("B01_roof_N", 1, lift=0.10 if var == "step" else 0.0, pitch=math.radians(40) if var == "pitch" else P,
         x1=L + 4.0 if var == "stretch" else xe)
    if var == "lean":
        walls("B01_wall_yard", lean=math.tan(math.radians(3.0))).location = (0, -9, 0)
    if var == "cap":
        box("B01_wall_garden", (-L, -6.3, 0), (L, -6.0, 1.2))
        c = box("B01_cap_garden", (-L - 0.05, -6.35, 1.2), (L + 0.05, -5.95, 1.3))
        c.rotation_euler = (0, math.radians(2.0), 0)
        c.location = (0, 0, 0)
    if var == "overlap":
        box("B01_annex_walls", (L - 0.5, -2.0, 0), (L + 3.0, 2.0, 2.5))
    if var == "pipe":
        ze = H + 0.01 - 0.4 * T
        box("B01_gutter_S", (-L - 0.3, -W - 0.55, ze - 0.15), (L + 0.3, -W - 0.4, ze))
        box("B01_downpipe_SE", (L - 0.1, -W - 0.5, 1.0), (L, -W - 0.4, ze))
    if var == "mirror":
        box("B01_window_L", (-2.5, -W - 0.05, 1.0), (-1.5, -W + 0.05, 2.2))
        box("B01_window_R", (1.2, -W - 0.05, 1.0), (2.5, -W + 0.05, 2.2))
    if var == "scene":
        sc = bpy.data.scenes.new("B02")
        o = bpy.data.objects.new("B02_wall", bpy.data.meshes.new("B02_wall"))
        sc.collection.objects.link(o)
    if var == "name":
        box("B01_S04_beam", (-1, -1, 0), (1, 1, 0.3))
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(here, f"g_{var}.blend"))
print("GABLE_OK")
'''

# variant -> the rule that must fail (None = must pass); every case must fail ONLY for its planted problem
GABLE_CASES = {"good": None, "step": "ridge", "pitch": "pitch", "lean": "level", "cap": "level", "apex": "gable",
               "gap": "gable", "poke": "gable", "stretch": "stretch", "overlap": "overlap", "eave0": "eave",
               "pipe": "downpipe", "mirror": "mirror", "scene": "scene bleed", "name": "scene bleed", "exempt": None,
               "flush": None, "short": "gable"}
GABLE_ALSO = {"step": {"gable"}, "pitch": {"gable"}}             # knock-on fails a lifted / steeper plane really causes


def test_roof_logic(bl, tmp):
    print("3b. roof_logic: a clean gable passes; each planted builder error fails for its own rule")
    tmp.mkdir(parents=True)
    blender_run(bl, None, GABLE, tmp, ",".join(GABLE_CASES))
    for var, rule in GABLE_CASES.items():
        rc, rep, out = mesh_check(bl, tmp / f"g_{var}.blend", "--building-id", "b01", "--other-ids", "b02,S04")
        fails = rep.get("failures", [])
        rules = {f.split(":", 1)[0] for f in fails}
        if rule is None:
            check(rc == 0 and not fails, f"{var}: passes ({rc}) {fails}")
        else:
            check(rc == 1 and rule in rules and rules <= {rule} | GABLE_ALSO.get(var, set()),
                  f"{var}: fails for {rule} only ({rc}) {fails}")
    rc, rep, out = mesh_check(bl, tmp / "g_exempt.blend", "--building-id", "b01")
    ex = rep.get("logic", {}).get("exempted", [])
    check(len(ex) == 1 and ex[0]["rule"] == "eave" and "EXEMPT eave" in out,
          f"exempt: the eave exemption is reported with its reason, not silent ({ex})")
    rc, rep, out = mesh_check(bl, tmp / "g_eave0.blend", "--building-id", "b01", "--overhang-m", "1", "--no-logic")
    check(rc == 0, f"eave0 with --no-logic passes ({rc})")


# ----------------------------------------------------------------------------- 3c. roof kit
KIT = r'''
import bpy, os, sys
args = sys.argv[sys.argv.index("--") + 1:]
here, scripts = args[0], args[1]
sys.path.insert(0, scripts)
import roof_kit as K
CASES = {
    "gable": lambda: K.gable_house("B01", 3, -2, 30, 9.0, 6.0, 3.0, 35),
    "hip": lambda: K.hip_case(),
    "lean_to": lambda: K.lean_to_house("B01", 0, 0, 0, 6.0, 4.0, 2.6, 12),
    "outshot": lambda: (lambda h: (K.outshot("B01", h, side=1, depth=2.5, pitch_deg=14),
                                   K.gutters("B01", h, sides=(-1,))))(K.gable_house("B01", -5, 4, 75, 10.0, 6.5, 3.2, 40)),
    "outshot_s": lambda: K.outshot("B01", K.gable_house("B01", 0, 0, 0, 8.0, 5.0, 3.0, 30), side=-1, depth=2.0,
                                   pitch_deg=20, span=(-2.0, 3.0)),
    "flat": lambda: K.flat_house("B01", 1, 1, 10, 12.0, 8.0, 6.0),
    "planefit": lambda: K.from_planefit("B01", {"yaw": 12.0, "ox": 10.0, "oy": 5.0, "hu": 4.0, "hv": 2.5, "ze": 3.4,
                                                "zr": 5.0, "ov": 0.3, "og": 0.3, "rt": 0.15}, ground_z=0.4),
    # spec 010 (docs/research/roof-kit-primitives.md): apex and cap kits, rotated, through the same rules
    "pyramid": lambda: K.pyramid_house("B01", 2, 1, 20, 8.0, 6.0, 3.0, 3.5),
    "cone8": lambda: K.cone_house("B01", 0, 0, 10, 3.0, 4.0, 3.0, sides=8),
    "apse": lambda: K.cone_house("B01", 0, 0, 35, 2.5, 3.0, 2.0, sides=8, arc_deg=180),
    "spire": lambda: K.cone_house("B01", 0, 0, 0, 2.0, 12.0, 6.0, sides=0),
    "dome": lambda: K.dome_house("B01", 0, 0, 0, 3.0, 10.0, 3.0),
    "onion": lambda: K.dome_house("B01", 0, 0, 15, 2.0, 12.0, 3.5, sides=8, bulge=1.4, eave_over=0.2),
}
K.hip_case =lambda: K.gutters("B01", K.gable_house("B01", 0, 0, -20, 11.0, 7.0, 3.0, 30, hip=True))
for name, make in CASES.items():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make()
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(here, f"k_{name}.blend"))
print("KIT_OK " + ",".join(CASES))
'''


def test_roof_kit(bl, tmp):
    print("3c. roof_kit: every generated roof type passes mesh_check and the roof/volume rules, rotated")
    tmp.mkdir(parents=True)
    out = blender_run(bl, None, KIT, tmp, SK / "360-staged-modelling" / "scripts")
    names = out.split("KIT_OK ", 1)[1].split()[0].split(",") if "KIT_OK " in out else []
    check(len(names) == 13, f"thirteen kit cases built ({names})")
    for n in names:
        rc, rep, txt = mesh_check(bl, tmp / f"k_{n}.blend", "--building-id", "b01")
        ridges = rep.get("logic", {}).get("roof_info", {}).get("ridges", [])
        check(rc == 0 and not rep.get("failures"), f"{n}: passes ({rc}) {rep.get('failures')} {txt[-300:] if rc else ''}")
        if n == "planefit":
            check(ridges and abs(ridges[0]["pitch"][0] - 32.62) < 0.05 and ridges[0].get("overhang_m") == [0.3, 0.3],
                  f"planefit: the fitted numbers arrive unchanged (pitch atan(1.6/2.5) = 32.62, overhang 0.3) ({ridges})")
        if n in ("gable", "hip", "outshot"):
            check(ridges and all(r["ridge_mismatch_m"] < 0.005 and r["pitch"][0] == r["pitch"][1] for r in ridges),
                  f"{n}: ridge found, both planes meet on it, one pitch ({ridges})")


# ----------------------------------------------------------------------------- 4. gate
ADD_BLEED = r'''
import bpy
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10, 5, 0.5))
bpy.context.active_object.name = "S04_roof"
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath, compress=True)
print("BLEED_OK")
'''


def test_gate(bl, tmp):
    print("4. artifact_gate.py --mesh-check catches another building's mesh")
    scene = tmp / "scene"
    shutil.copytree(EX, scene, ignore=shutil.ignore_patterns("work"))
    q = scene / "wiki" / "index.md"
    q.write_text(q.read_text(encoding="utf-8").rstrip("\n") + "\n| 2 | s04 | shed | shed | synthetic | 3 | todo |\n",
                 encoding="utf-8")
    b01 = scene / "wiki" / "b01"
    r = subprocess.run([sys.executable, str(GATE), str(b01), "--mesh-check", "--blender", bl], capture_output=True, text=True)
    check(r.returncode == 0, f"example b01 passes the gate with --mesh-check ({r.returncode}) {r.stdout[-400:] if r.returncode else ''}")
    blender_run(bl, b01 / "b01_v3.blend", ADD_BLEED)
    t = (b01 / "b01_v3.blend").stat().st_mtime + 10
    for p in (b01 / "qa").glob("*"):
        os.utime(p, (t, t))
    r = subprocess.run([sys.executable, str(GATE), str(b01), "--mesh-check", "--blender", bl], capture_output=True, text=True)
    check(r.returncode == 1 and "scene bleed" in r.stdout and "S04_roof" in r.stdout,
          f"S04_roof inside b01's file -> gate FAIL ({r.returncode}) {r.stdout[-300:]}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--fake-agent":
        return fake_agent(*sys.argv[2:5])
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"))
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="hygiene_"))
    try:
        test_helpers(tmp / "helpers")
        test_factory_reset(a.blender, tmp / "factory")
        test_mesh_check(a.blender, tmp / "mesh")
        test_roof_logic(a.blender, tmp / "roof")
        test_roof_kit(a.blender, tmp / "kit")
        test_gate(a.blender, tmp / "gate")
    finally:
        if not FAILS:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"(kept {tmp} for inspection)")
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
