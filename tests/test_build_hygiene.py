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
