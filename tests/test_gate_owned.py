#!/usr/bin/env python3
"""The judged set is the gate's, and a wrong scene cannot be saved.

    python tests/test_gate_owned.py
    python tests/test_gate_owned.py --blender /path/to/blender     # also refuses a live save

Fails on the old behaviour:
  * sheets moved to qa_dropped/, history/, archive/ or hist_* do not change the judged frames
  * a flat-colour model panel is a FAIL
  * fewer than 3 aligned frames is a FAIL
  * saving while the open scene holds another building's objects is refused (empty filepath included)
  * install() raises when it cannot intercept the save operators, and a guarded ops save does not call through
  * an sRGB 0.5 grey is not stored as linear 0.5
  * 3 failing frames out of 7 fail the default ratio (0.34); the old 0.5 let them pass
  * a small building far away (3 % of the frame, 70 px wide) is judged; the old 4 % cover rule failed it
  * a render with no building at all is an evidence error, not a judged FAIL
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
STAGED = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
QA = ROOT / ".claude" / "skills" / "360-visual-qa" / "scripts"
GATE = SCRIPTS / "artifact_gate.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(STAGED))
sys.path.insert(0, str(QA))
sys.path.insert(0, str(ROOT / "tests"))
import color_mgmt  # noqa: E402
import judge_evidence as je  # noqa: E402
import sample_materials as sm  # noqa: E402
import session_guard  # noqa: E402
import test_visual_judge as tv  # noqa: E402
import visual_judge as vj  # noqa: E402

import numpy as np  # noqa: E402

W, H = 400, 300


def photo(path):
    im = Image.new("RGB", (W, H), (170, 200, 230))
    d = ImageDraw.Draw(im)
    d.rectangle([120, 90, 280, 150], fill=(178, 60, 40))
    d.rectangle([120, 150, 280, 210], fill=(215, 200, 170))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=92)


def render_building(dest, flat=False, speck=False, black=False, small=False, blank=False):
    if flat:
        Image.new("RGBA", (W, H), (178, 60, 40, 255)).save(dest)
        return
    if black:
        Image.new("RGBA", (W, H), (0, 0, 0, 255)).save(dest)
        return
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if blank:
        im.save(dest)
        return
    if small:                                   # 70 x 50 px of 400 x 300: ~2.9 % cover, under the old 4 %
        d.rectangle([165, 120, 234, 144], fill=(178, 60, 40, 255))
        d.rectangle([165, 145, 234, 169], fill=(215, 200, 170, 255))
    elif speck:
        d.rectangle([198, 148, 202, 152], fill=(178, 60, 40, 255))
    else:
        d.rectangle([120, 90, 280, 150], fill=(178, 60, 40, 255))
        d.rectangle([120, 150, 280, 210], fill=(215, 200, 170, 255))
    im.save(dest)


def plant(tmp, names, badness=None):
    tmp = Path(tmp)
    b = tmp / "b01"
    qa = b / "qa"
    qa.mkdir(parents=True)
    records = {}
    for i, name in enumerate(names):
        edge, iou = (badness or {}).get(name, (1.0 + 0.1 * i, 0.96))
        records[name] = {"edge_med": edge, "iou": iou, "pass": True}
    fit = tmp / "work" / "planefit" / "b01"
    fit.mkdir(parents=True)
    (fit / "metrics.json").write_text(json.dumps(records), encoding="utf-8")
    frames = tmp / "raw" / "frames"
    listing = []
    for name in names:
        photo(frames / f"{name}.jpg")
        listing.append({"name": name, "file": f"frames/{name}.jpg", "width": W, "height": H,
                        "fx": 400.0, "fy": 400.0, "cx": 200.0, "cy": 150.0,
                        "c2w": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 5], [0, 0, 0, 1]]})
    (tmp / "raw" / "frames.json").write_text(json.dumps({"frames": listing}), encoding="utf-8")
    # the files an agent used to hide. None of these names are in the metrics.
    for rel, rgb in (("sbs_builder.jpg", (20, 40, 20)),
                     ("qa_dropped/sbs_hidden.jpg", (200, 20, 20)),
                     ("history/sbs_old.jpg", (20, 20, 200)),
                     ("archive/sbs_arch.jpg", (200, 200, 20)),
                     ("hist_sbs_moved.jpg", (20, 200, 200))):
        im = Image.new("RGB", (W, H), rgb)
        dest = qa / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        im.save(dest, quality=92)
    return b


def render_fn(name, dest, _photo):
    render_building(dest, flat="flat" in name, speck="speck" in name, black="black" in name,
                    small="small" in name, blank="blank" in name)


def judged_names(ev):
    return [s["frame"] for s in ev["manifest"]["selected"]] if ev.get("manifest") else []


# ----------------------------------------------------------------------------- selection
def test_hidden_sheets_do_not_change_the_judged_set():
    with tempfile.TemporaryDirectory() as tmp:
        names = ["f_north", "f_east", "f_south"]
        b = plant(tmp, names)
        ev = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn)
        assert ev["ok"], ev["error"]
        assert ev["manifest"]["selected"] == names, ev["manifest"]["selected"]
        assert all(s["frame"].startswith("gate_judge/sbs_") for s in ev["sheets"])
        assert not any("qa_dropped" in s["frame"] or "hist_" in s["frame"] or "history" in s["frame"]
                       or "archive" in s["frame"] or "sbs_builder" in s["frame"] for s in ev["sheets"])
        # moving / renaming the agent's sheets leaves the next judged set unchanged
        qa = b / "qa"
        shutil.move(str(qa / "qa_dropped" / "sbs_hidden.jpg"), str(qa / "sbs_hidden_renamed.jpg"))
        shutil.rmtree(qa / "history")
        shutil.rmtree(qa / "archive")
        (qa / "hist_sbs_moved.jpg").unlink()
        ev2 = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn)
        assert ev2["manifest"]["selected"] == names
        assert len(ev2["sheets"]) == 3


def test_exclusion_cannot_drop_below_three():
    records = {f"f{i}": {"edge_med": 1.0, "iou": 0.95} for i in range(4)}
    ok = {"frame": "f3", "reason": "occluded", "detail": "a tree covers the whole facade in this frame"}
    choice = je.choose_frames(records, n=4, min_frames=3, exclusions=[ok])
    assert choice["error"] is None and "f3" not in [s["frame"] for s in choice["selected"]]
    assert choice["excluded"] and choice["excluded"][0]["accepted"] is True
    # one exclusion from a 3-frame pool would leave 2: it is refused and the frame stays
    small = {k: records[k] for k in ("f0", "f1", "f2")}
    blocked = je.choose_frames(small, n=4, min_frames=3, exclusions=[
        {"frame": "f2", "reason": "blur", "detail": "the frame is motion blurred end to end"}])
    assert blocked["error"] is None
    assert "f2" in [s["frame"] for s in blocked["selected"]]
    assert blocked["rejected"] and "fewer than 3" in blocked["rejected"][0]["why"]
    vague = je.choose_frames(records, exclusions=[{"frame": "f1", "reason": "hide", "detail": "bad"}])
    assert vague["rejected"] and "f1" in [s["frame"] for s in vague["selected"]]
    two = je.choose_frames({k: records[k] for k in ("f0", "f1")}, min_frames=3)
    assert two["error"] and "need >= 3" in two["error"]


def test_flat_black_and_speck_sheets_fail():
    with tempfile.TemporaryDirectory() as tmp:
        names = ["f_ok", "f_flat", "f_speck", "f_black"]
        b = plant(tmp, names)
        ev = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn)
        assert ev["ok"], ev["error"]
        by = {Path(s["frame"]).name: s for s in ev["sheets"]}
        assert by["sbs_f_ok.jpg"]["sanity_ok"] is True, by["sbs_f_ok.jpg"]
        assert by["sbs_f_flat.jpg"]["sanity_ok"] is False and (
            "flat" in by["sbs_f_flat.jpg"]["sanity"] or "uniform" in by["sbs_f_flat.jpg"]["sanity"]
            or "covers" in by["sbs_f_flat.jpg"]["sanity"]), by["sbs_f_flat.jpg"]
        assert by["sbs_f_speck.jpg"]["sanity_ok"] is False and "speck" in by["sbs_f_speck.jpg"]["sanity"]
        assert by["sbs_f_black.jpg"]["sanity_ok"] is False and "black" in by["sbs_f_black.jpg"]["sanity"]
        # sanity FAILs are counted and not sent. A dead endpoint would throw if one were.
        bad = [s for s in ev["sheets"] if not s["sanity_ok"]]
        res = vj.judge_sheets("http://127.0.0.1:9/v1/chat/completions", bad, min_frames=3)
        assert res.get("error") is None and res["fails"] == 3 and res["ok"] is False, res
        assert any(not f["ok"] and "flat" in f["frame"] for f in res["frames"])


def test_small_far_building_is_judged_by_pixels():
    with tempfile.TemporaryDirectory() as tmp:
        b = plant(tmp, ["f_small1", "f_small2", "f_small3"])
        ev = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn)
        assert ev["ok"], ev["error"]
        rows = ev["manifest"]["sheets"]
        assert all(r["cover"] < 0.04 and r["side_px"] >= 64 for r in rows), rows
        assert all(s["sanity_ok"] for s in ev["sheets"]), [s["sanity"] for s in ev["sheets"]]
        old = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn, min_cover=0.04)
        assert not any(s["sanity_ok"] for s in old["sheets"]), "the old share rule fails a correctly framed hut"


def test_empty_render_is_an_evidence_error():
    with tempfile.TemporaryDirectory() as tmp:
        b = plant(tmp, ["f_ok", "f_blank", "f_ok2"])
        ev = je.build_evidence(b, n=4, min_frames=3, render_fn=render_fn)
        assert not ev["ok"] and ev["error"].startswith("evidence error") and "f_blank" in ev["error"], ev
        import reaudit
        judged = {"ok": False, "error": ev["error"], "frames": []}
        assert reaudit.set_verdict(judged, 0.34) == "infra", "an evidence error never demotes in the re-audit"


def test_fewer_than_three_frames_fails_the_gate():
    with tempfile.TemporaryDirectory() as tmp:
        b = plant(tmp, ["f0", "f1"])
        ev = je.build_evidence(b, render_fn=render_fn)
        assert ev["ok"] is False and "need >= 3" in ev["error"]
        rc, out = tv.gate(b, "--visual-judge-url", "http://127.0.0.1:9/v1/chat/completions",
                          "--visual-judge-timeout", "5")
        # tv.gate points --blender at a fake only when that file exists; this scene has no fake.
        # selection fails before a render, so a missing Blender must not be the error.
        assert rc == 1 and "need >= 3" in out and "Traceback" not in out, out


def test_three_of_seven_fails_the_default_ratio():
    """3/7 = 0.429. Default 0.34 fails the gate; the old default 0.5 would pass."""
    assert vj.DEFAULT_FAIL_RATIO == 0.34
    srv, url = tv.start_server()
    tv.Mock.requests.clear()
    tv.Mock.mode = "judge"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            b = tv.building(tmp, bad={0, 1, 2}, n=7)
            rc, out = tv.gate(b, "--visual-judge-url", url, "--visual-judge-model", "mock-vlm",
                              "--visual-judge-timeout", "20")
            assert rc == 1 and "3/7" in out and ">= 0.34" in out, out
            assert len(tv.Mock.requests) == 7
    finally:
        srv.shutdown()


# ----------------------------------------------------------------------------- colour
class _Input:
    def __init__(self):
        self.default_value = None


class _Node:
    type = "BSDF_PRINCIPLED"
    inputs = {"Base Color": _Input(), "Metallic": _Input(), "Roughness": _Input()}


class _Mat:
    def __init__(self):
        self.node_tree = type("T", (), {"nodes": [_Node()]})()
        self.use_nodes = True
        self.diffuse_color = None
        self.metallic = None
        self.roughness = None


class _View:
    def __init__(self):
        self.view_transform = "AgX"
        self.look = "AgX - Medium High Contrast"
        self.exposure = 0.5
        self.gamma = 1.3


class _Scene:
    def __init__(self):
        self.view_settings = _View()


def test_srgb_is_not_stored_as_linear():
    # IEC 61966-2-1: sRGB 0.5 -> linear ~0.214. Assigning 0.5 unchanged is the wash-out bug.
    lin = color_mgmt.srgb_to_linear((0.5, 0.5, 0.5))
    assert abs(lin[0] - 0.21404114048223255) < 1e-6, lin
    assert abs(lin[0] - 0.5) > 0.2
    eight = color_mgmt.srgb_to_linear((186, 55, 40))
    unit = color_mgmt.srgb_to_linear((186 / 255.0, 55 / 255.0, 40 / 255.0))
    assert max(abs(a - b) for a, b in zip(eight, unit)) < 1e-9
    back = color_mgmt.linear_to_srgb(lin)
    assert max(abs(v - 0.5) for v in back) < 1e-6
    lut = sm.srgb_to_lin(np.arange(256))
    for i in (0, 1, 18, 128, 186, 255):
        assert abs(float(lut[i]) - color_mgmt.srgb_channel_to_linear(i / 255.0)) < 1e-9
    mat = _Mat()
    got = color_mgmt.apply_measured_color(mat, (0.5, 0.2, 0.1), metallic=0.0, roughness=0.8)
    stored = mat.node_tree.nodes[0].inputs["Base Color"].default_value
    assert stored[:3] == got and abs(stored[0] - 0.5) > 0.2
    assert mat.diffuse_color[:3] == got
    scene = _Scene()
    color_mgmt.apply_qa_view(scene)
    assert scene.view_settings.view_transform == "Standard"
    assert scene.view_settings.look in ("None", "")
    assert scene.view_settings.exposure == 0.0 and scene.view_settings.gamma == 1.0


# ----------------------------------------------------------------------------- session
def test_wrong_scene_save_is_refused():
    # empty filepath + another building's objects: the old prefix check allowed this
    why = session_guard.check_save("b01", "/scene/wiki/b01", "", ["b02_wall", "Camera"])
    assert why and "b02" in why, why
    why = session_guard.check_save("b01", "/scene/wiki/b01", "/scene/wiki/b02/b02_v3.blend", ["b02_wall"])
    assert why and "b02" in why, why
    why = session_guard.check_save("b01", "/scene/wiki/b01", "/tmp/other/b01_v3.blend", ["b01_wall"])
    assert why and "outside" in why, why
    why = session_guard.check_save("b02", "/scene/wiki/b02", "", ["b01_wall"], env_id="b01", env_dir="/scene/wiki/b01")
    assert why and "assigned b01" in why, why
    # b10 is not b1; a matching unsaved scene is allowed
    assert session_guard.leading_id("b10_wall") == "b10"
    assert session_guard.leading_id("B02.roof") == "B02"
    assert session_guard.leading_id("wall_b02") is None
    assert session_guard.leading_id("Cube") is None
    why = session_guard.check_save("b1", "/scene/wiki/b1", "", ["b10_wall"])
    assert why and "b10" in why, why
    assert session_guard.check_save("b01", "/scene/wiki/b01", "", ["b01_wall", "Camera", "sun"]) is None
    # a kept scene of an earlier building would be saved into this file
    why = session_guard.check_save("b01", "/scene/wiki/b01", "", ["b01_wall"], other_scenes={"E13": ["wall", "roof"]})
    assert why and "E13 (2 meshes)" in why, why
    assert session_guard.check_save("B01", "/scene/wiki/b01", "/scene/wiki/b01/b01_v2.blend",
                                    ["B01_wall"]) is None


class _Obj:
    def __init__(self, name):
        self.name = name
        self.type = "MESH"
        self.users_scene = []


class _Call:
    def __init__(self, owner, name):
        self.owner = owner
        self.name = name

    def __call__(self, *args, **kwargs):
        self.owner.calls.append(self.name)
        return {"FINISHED"}

    def poll(self, *_args):
        return True


class _Wm:
    def __init__(self):
        self.calls = []
        self.save_as_mainfile = _Call(self, "save_as_mainfile")
        self.save_mainfile = _Call(self, "save_mainfile")
        self.read_factory_settings = _Call(self, "read_factory_settings")


class _FakeBpy:
    """Enough of bpy for install() and refusal_now() without a Blender process."""

    def __init__(self, names):
        objects = [_Obj(name) for name in names]
        self.ops = type("_Ops", (), {"wm": _Wm()})()
        self.app = type("_App", (), {})()
        self.app.driver_namespace = {}
        self.app.handlers = type("_Handlers", (), {"save_pre": [], "save_post": []})()
        scene = type("_Scene", (), {})()
        scene.collection = type("_Col", (), {"all_objects": objects})()
        self.data = type("_Data", (), {})()
        self.data.objects = objects
        self.data.filepath = ""
        self.data.scenes = [scene]
        self.context = type("_Ctx", (), {"scene": scene})()


class _FrozenBpy:
    """bpy.ops cannot be replaced, the way a read-only attribute fails the install."""

    def __init__(self):
        object.__setattr__(self, "ops", object())
        app = type("_App", (), {})()
        app.driver_namespace = {}
        app.handlers = type("_Handlers", (), {"save_pre": [], "save_post": []})()
        object.__setattr__(self, "app", app)

    def __setattr__(self, name, value):
        if name == "ops":
            raise TypeError("cannot set 'ops'")
        object.__setattr__(self, name, value)


class _GuardEnv:
    def __init__(self, bpy):
        self.bpy = bpy
        self.had = "bpy" in sys.modules
        self.old_bpy = sys.modules.get("bpy")
        self.old_id = os.environ.get("FACTORY_BUILDING_ID")
        self.old_dir = os.environ.get("FACTORY_BUILDING_DIR")

    def __enter__(self):
        sys.modules["bpy"] = self.bpy
        return self.bpy

    def __exit__(self, *_exc):
        if self.had:
            sys.modules["bpy"] = self.old_bpy
        else:
            sys.modules.pop("bpy", None)
        if self.old_id is None:
            os.environ.pop("FACTORY_BUILDING_ID", None)
        else:
            os.environ["FACTORY_BUILDING_ID"] = self.old_id
        if self.old_dir is None:
            os.environ.pop("FACTORY_BUILDING_DIR", None)
        else:
            os.environ["FACTORY_BUILDING_DIR"] = self.old_dir
        session_guard._ATTEMPT["started"] = 0.0
        session_guard._ATTEMPT["before"] = set()


def test_install_fails_loudly_when_save_ops_stay_unwrapped():
    # docs/research/session-guard-fix.md: a swallowed TypeError used to make install() return True
    frozen = _FrozenBpy()
    original = frozen.ops
    with tempfile.TemporaryDirectory() as tmp:
        with _GuardEnv(frozen):
            try:
                session_guard.install("b01", tmp)
            except RuntimeError as exc:
                assert "could not install" in str(exc), exc
            else:
                raise AssertionError("install reported success with no save interception")
    assert frozen.ops is original


def test_guarded_ops_save_is_refused():
    # docs/research/session-guard-fix.md: a foreign ops save must not reach the operator
    bpy = _FakeBpy(["b02_wall"])
    wm = bpy.ops.wm
    with tempfile.TemporaryDirectory() as tmp:
        with _GuardEnv(bpy):
            assert session_guard.install("b01", tmp) is True
            assert session_guard.install("b01", tmp) is True
            assert bpy.app.handlers.save_pre.count(session_guard._on_save_pre) == 1
            assert bpy.app.handlers.save_post.count(session_guard._on_save_post) == 1
            assert bpy.ops.wm.save_as_mainfile.poll() is True
            try:
                bpy.ops.wm.save_as_mainfile(filepath="stolen.blend")
            except RuntimeError as exc:
                assert "refusing to save" in str(exc), exc
            else:
                raise AssertionError("foreign save was not refused")
            assert wm.calls == [], wm.calls
            assert bpy.ops.wm.read_factory_settings(use_empty=True) == {"FINISHED"}
            assert wm.calls == ["read_factory_settings"]
            bpy.data.objects[0].name = "b01_wall"
            assert bpy.ops.wm.save_as_mainfile(filepath="b01_v1.blend") == {"FINISHED"}
            assert wm.calls == ["read_factory_settings", "save_as_mainfile"]
            bpy.data.objects[0].name = "b02_wall"
            try:
                bpy.ops.wm.save_mainfile()
            except RuntimeError as exc:
                assert "refusing to save" in str(exc), exc
            else:
                raise AssertionError("save_mainfile was not refused")
            assert "save_mainfile" not in wm.calls


def test_save_post_drops_a_foreign_blend_and_keeps_the_claimed_one():
    # docs/research/session-guard-fix.md: save_pre does not cancel; save_post removes only the new blend
    bpy = _FakeBpy(["b02_wall"])
    with tempfile.TemporaryDirectory() as tmp:
        with _GuardEnv(bpy):
            session_guard.install("b01", tmp)
            directory = Path(bpy.app.driver_namespace[session_guard.CLAIM_KEY]["dir"])
            kept = directory / "b01_v1.blend"
            kept.write_bytes(b"BLENDER")
            pre = bpy.app.handlers.save_pre[-1]
            post = bpy.app.handlers.save_post[-1]
            try:
                pre(str(kept))
            except RuntimeError as exc:
                assert "refusing to save" in str(exc), exc
            else:
                raise AssertionError("save_pre stayed quiet on a foreign scene")
            stolen = directory / "stolen_ops.blend"
            stolen.write_bytes(b"BLENDER")
            post(str(stolen))
            assert kept.is_file()
            assert not stolen.exists()
            later = directory / "later.blend"
            later.write_bytes(b"BLENDER")
            post(str(later))
            assert later.is_file(), "a save_post with no snapshot must not delete blends"
            bpy.data.objects[0].name = "b01_wall"
            pre(str(kept))
            fresh = directory / "b01_v2.blend"
            fresh.write_bytes(b"BLENDER")
            post(str(fresh))
            assert fresh.is_file()
            assert kept.is_file()


BLENDER_SAVE = r'''
import os, sys
scripts, outdir = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, scripts)
import bpy
import save_new
import session_guard
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1))
bpy.context.object.name = "b02_wall"
os.environ["FACTORY_BUILDING_ID"] = "b01"
os.environ["FACTORY_BUILDING_DIR"] = outdir
try:
    save_new.save(outdir, "b01")
    print("SAVE_NOT_REFUSED")
except RuntimeError as exc:
    print("SAVE_REFUSED", exc)
stolen = os.path.join(outdir, "b01_v1.blend")
print("EXISTS_AFTER_REFUSAL", os.path.exists(stolen))
bpy.context.object.name = "b01_wall"
path = save_new.save(outdir, "b01")
print("SAVE_OK", os.path.basename(path), os.path.isfile(path))
session_guard.install("b01", outdir)
bpy.context.object.name = "b02_wall"
ops_dest = os.path.join(outdir, "stolen_ops.blend")
try:
    bpy.ops.wm.save_as_mainfile(filepath=ops_dest)
    print("OPS", "WROTE" if os.path.exists(ops_dest) else "NOFILE")
except RuntimeError as exc:
    print("OPS_REFUSED", "EXISTS" if os.path.exists(ops_dest) else "NOFILE")
'''


def test_live_save_refused(blender):
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "save_check.py"
        script.write_text(BLENDER_SAVE, encoding="utf-8")
        proc = subprocess.run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(script),
                               "--", str(STAGED), tmp], capture_output=True, text=True, timeout=180)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out[-2000:]
        assert "SAVE_REFUSED" in out and "EXISTS_AFTER_REFUSAL False" in out, out[-2000:]
        assert "SAVE_OK b01_v1.blend True" in out, out[-2000:]
        assert "OPS_REFUSED NOFILE" in out or "OPS NOFILE" in out, out[-2000:]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    blender = None
    if "--blender" in argv:
        blender = argv[argv.index("--blender") + 1]
    tests = [(k, v) for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v) and k != "test_live_save_refused"]
    if blender:
        tests.append(("test_live_save_refused", lambda: test_live_save_refused(blender)))
    fails = 0
    for name, t in tests:
        try:
            t()
            print(f"  ok    {name}", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(f"  FAIL  {name}: {exc.__class__.__name__}: {str(exc)[:1500]}", flush=True)
    print(f"\n{'FAILED: ' + str(fails) if fails else 'ALL PASSED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
