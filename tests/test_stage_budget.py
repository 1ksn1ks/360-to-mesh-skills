#!/usr/bin/env python3
"""Stage budget hygiene: scene-module purge, attempt-scoped metrics, measured clock.

    python tests/test_stage_budget.py

No Blender process. Known-bad cases are the three log failures plus a PASS whose
outline changed (docs/research/stage-budget-hygiene.md, section 4).
"""
import importlib
import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
STAGED = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
OUTLINE = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(OUTLINE))
sys.path.insert(0, str(STAGED))
import metrics_file  # noqa: E402
import scene_modules  # noqa: E402
import stage_sessions as ss  # noqa: E402


def _building(root, bid="b01"):
    b = Path(root) / "wiki" / bid
    w = Path(root) / "work" / "planefit" / bid
    b.mkdir(parents=True)
    w.mkdir(parents=True)
    return b, w


def _dump(path, frames, stamp=None, mtime=None):
    doc = dict(frames)
    doc[metrics_file.DISPLACED] = {"all": {"score": 1.0, "copies": 3.0, "p": 0.01, "n": 50}}
    if stamp is not None:
        doc[metrics_file.STAMP] = stamp
    Path(path).write_text(json.dumps(doc), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def test_budget_is_the_measured_sum():
    """Known-good: 10074 s and 522 s are the sums in the research note. Known-bad: 276 s must not start."""
    tenths = dict(ss.STAGE_MAX_TENTHS)
    measured = {k: v for k, v in tenths.items() if k != "final"}
    assert tenths["final"] == max(measured.values())
    six = sum(measured.values())
    assert six == 210 + 433 + 170 + 153 + 123 + 157
    assert six * 6 == 7476
    assert ss.BUILDING_BUDGET_SEC == (six + tenths["final"]) * 6 == 10074
    assert ss.STAGE_START_FLOOR_SEC == 87 * 6 == 522
    assert ss.building_budget(5400, 0) == 10074
    assert ss.building_budget(20000, 0) == 20000
    assert ss.building_budget(21600, 10074) == 21600
    assert ss.stage_call_seconds(276, 2400) is None          # 4.6 min left, the short remainder
    assert ss.stage_call_seconds(521, 2400) is None
    assert ss.stage_call_seconds(522, 2400) == 522
    assert ss.stage_call_seconds(774, 2400) == 774           # 12.9 min left still starts
    assert ss.stage_call_seconds(10074, 2400) == 2400        # the per-call cap stays 2400 s
    assert ss.timeout_queue_status("final", 1, 3, 1, 90) == ss.RESUME_STATUS
    held = ss.timeout_queue_status("final", 3, 3, 1, 90.4)
    assert held.startswith("NEEDS_REVIEW timeout stage-final"), held
    assert "Re-run it only if you changed model.py" in ss.CHECK_HINTS["fit"]


def test_timeout_resumes_without_redoing_a_passed_stage():
    """A timeout with attempts left is claimable again. Passed stages are not redone.
    At max_attempts the next run does not start another session."""
    stages = [{"name": "inventory", "checks": ["c"]}, {"name": "shell", "checks": ["c"]}]
    calls = []

    def start(stage, i, failures):
        calls.append(stage["name"])
        return "timeout" if stage["name"] == "shell" else "ok"

    def check(kind, stage, since):
        return True, "ok"

    with tempfile.TemporaryDirectory() as d:
        first = ss.run_building(d, stages, start, check, 2, log=lambda m: None)
        assert first["status"] == "timeout" and first["attempts"] == 1, first
        second = ss.run_building(d, stages, start, check, 2, log=lambda m: None)
        assert second["status"] == "timeout" and second["attempts"] == 2, second
        assert calls == ["inventory", "shell", "shell"], calls
        third = ss.run_building(d, stages, start, check, 2, log=lambda m: None)
        assert third["status"] == "timeout" and third["attempts"] == 2, third
        assert calls == ["inventory", "shell", "shell"], calls          # budget spent: no third session
        saved = json.loads((Path(d) / ss.STATE_FILE).read_text(encoding="utf-8"))["stages"]
        assert saved["inventory"]["passed"] and saved["shell"]["result"] == "timeout"


def test_call_outcome_tells_the_stage_cap_from_the_building_clock():
    assert ss.call_outcome(False, 2400, 2400) == "ok"
    assert ss.call_outcome(True, 2400, 2400) == ss.STAGE_CAP          # stopped at its own 2400 s cap
    assert ss.call_outcome(True, 774, 2400) == "timeout"              # stopped at the building time left
    assert ss.call_outcome(False, 774, 2400) == "ok"


def test_stage_cap_with_building_time_left_is_checked_not_ended():
    """Known-bad (line-edges-view-budget.md): a call cut at the 2400 s cap ~49 min into a 10074 s building
    ended the building as a timeout. It must be checked, and a pass moves on in the same claim."""
    stages = [{"name": "inventory", "checks": ["c"]}, {"name": "shell", "checks": ["c"]},
              {"name": "infill", "checks": ["c"]}]
    calls = []

    def start(stage, i, failures):
        calls.append(stage["name"])
        return ss.STAGE_CAP if stage["name"] == "shell" else "ok"

    with tempfile.TemporaryDirectory() as d:
        res = ss.run_building(d, stages, start, lambda k, s, t: (True, "ok"), 3, log=lambda m: None)
        assert res["status"] == "done", res
        assert calls == ["inventory", "shell", "infill"], calls
        saved = json.loads((Path(d) / ss.STATE_FILE).read_text(encoding="utf-8"))["stages"]["shell"]
        assert saved["passed"] and saved["result"] == ss.STAGE_CAP, saved


def test_stage_cap_with_failing_checks_is_repaired_then_reviewed():
    stages = [{"name": "shell", "checks": ["c"]}]
    seen = []

    def start(stage, i, failures):
        seen.append(failures)
        return ss.STAGE_CAP

    def check(kind, stage, since):
        return False, "fit: 2/7 frames FAIL"

    with tempfile.TemporaryDirectory() as d:
        res = ss.run_building(d, stages, start, check, 3, log=lambda m: None)
        assert res["status"] == "failed" and res["attempts"] == 3, res          # not "timeout": review, not resume
        assert seen[0] is None and len(seen) == 3, seen
        assert seen[1] == ["fit: 2/7 frames FAIL", ss.STAGE_CAP_LINE], seen[1]
        saved = json.loads((Path(d) / ss.STATE_FILE).read_text(encoding="utf-8"))["stages"]["shell"]
        assert saved["result"] == ss.STAGE_CAP and not saved["passed"], saved

    with tempfile.TemporaryDirectory() as d:                                     # the building clock still ends it
        outs = iter([ss.STAGE_CAP, "timeout"])
        res = ss.run_building(d, stages, lambda s, i, f: next(outs), check, 3, log=lambda m: None)
        assert res["status"] == "timeout" and res["attempts"] == 2, res


def test_build_in_stages_uses_call_outcome():
    src = (FACTORY / "factory_runner.py").read_text(encoding="utf-8")
    assert 'return "timeout" if timed_out else "ok"' not in src
    assert "stage_sessions.call_outcome(timed_out, limit, stage_limit)" in src


def test_check_fail_does_not_carry_the_timeout_count():
    stages = [{"name": "shell", "checks": ["c"]}]
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / ss.STATE_FILE).write_text(json.dumps(
            {"stages": {"shell": {"passed": False, "attempts": 2}}}), encoding="utf-8")
        calls = []

        def start(stage, i, failures):
            calls.append(failures)
            return "ok"

        def check(kind, stage, since):
            return True, "ok"

        res = ss.run_building(d, stages, start, check, 3, log=lambda m: None)
        assert res["status"] == "done", res
        assert calls == [None], calls
        saved = json.loads((Path(d) / ss.STATE_FILE).read_text(encoding="utf-8"))["stages"]["shell"]
        assert saved["passed"] and saved["attempts"] == 1, saved


def test_stamp_is_not_a_frame():
    """A reader that ranks frames must not subscript `_written_at` (the example's pf_critic.pick)."""
    doc = {"f1": {"pass": True, "edge_med": 1.2, "iou": 0.95},
           "f2": {"pass": False, "edge_med": 9.0, "iou": 0.1},
           metrics_file.STAMP: 123.0}
    frames = metrics_file.frames_of(doc)
    assert set(frames) == {"f1", "f2"}
    ranked = sorted(frames, key=lambda k: -(frames[k]["edge_med"] if frames[k]["edge_med"] is not None else 99))
    assert ranked[0] == "f2"


def test_write_metrics_stamps_and_leaves_the_caller_dict():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "metrics.json"
        frames = {"f1": {"pass": True}}
        stamp = metrics_file.write_metrics(path, frames)
        assert metrics_file.STAMP not in frames
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["f1"]["pass"] is True and doc[metrics_file.STAMP] == stamp
        assert not Path(str(path) + ".tmp").exists()


def test_this_attempt_stamp_is_the_verdict():
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        m = w / "metrics.json"
        _dump(m, {"f1": {"pass": True}, "f2": {"pass": True}}, stamp=now)
        ok, line = ss.fit_result(b, since=now - 1)
        assert ok and "PASS" in line, line
        _dump(m, {"f1": {"pass": True}, "f2": {"pass": False}}, stamp=now)
        ok, line = ss.fit_result(b, since=now - 1)
        assert not ok and "f2" in line, line


def test_earlier_pass_counts_when_the_outline_is_unchanged():
    now = time.time()
    stamp = now - 500
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        _dump(w / "metrics.json", {"f1": {"pass": True}}, stamp=stamp, mtime=stamp)
        for name in ("model.py", "params.json"):
            p = b / "scripts" / "planefit" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x", encoding="utf-8")
            os.utime(p, (stamp - 10, stamp - 10))
        ok, line = ss.fit_result(b, since=now)
        assert ok and "PASS" in line, line


def test_stale_metrics_must_not_fail_by_old_names():
    """Known-bad: a pre-existing FAIL, mtime touched, is not this attempt (docs/research/stage-budget-hygiene.md)."""
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        m = w / "metrics.json"
        _dump(m, {"badframe": {"pass": False}}, mtime=now)
        ok, line = ss.fit_result(b, since=now)
        # the line now also names where the factory looked (shell-fit-and-infill-support.md); still no old frames
        assert not ok and line.startswith("fit: no metrics written this attempt (looked in "), line
        assert "badframe" not in line
        _dump(m, {"badframe": {"pass": False}}, stamp=now - 1000, mtime=now)
        ok, line = ss.fit_result(b, since=now)
        assert not ok and "badframe" not in line and "no metrics written this attempt" in line, line


def test_newer_outline_must_not_pass():
    """Known-bad: a PASS whose model.py is newer than the stamp is not a pass."""
    now = time.time()
    stamp = now - 100
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        _dump(w / "metrics.json", {"f1": {"pass": True}}, stamp=stamp, mtime=stamp)
        model = b / "scripts" / "planefit" / "model.py"
        model.parent.mkdir(parents=True)
        model.write_text("x", encoding="utf-8")
        os.utime(model, (now, now))
        ok, line = ss.fit_result(b, since=now)
        assert not ok and "no metrics written this attempt" in line, line
        ok, line = ss.fit_result(b)                          # the gate, no since
        assert not ok and "older than model.py or params.json" in line, line


def test_stamp_beats_a_touched_mtime_at_the_gate():
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        _dump(w / "metrics.json", {"f1": {"pass": True}}, stamp=now - 50, mtime=now - 50)
        touched = b / "metrics.json"
        _dump(touched, {"oldfail": {"pass": False}}, mtime=now)
        ok, line = ss.fit_result(b)
        assert ok and "oldfail" not in line, line


def test_empty_stamp_this_attempt_does_not_reuse_an_older_pass():
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        b, w = _building(d)
        _dump(w / "metrics.json", {"f1": {"pass": True}}, stamp=now - 500, mtime=now - 500)
        fresh = b / "metrics.json"
        _dump(fresh, {}, stamp=now)
        ok, line = ss.fit_result(b, since=now - 1)
        assert not ok and "no scored frames" in line, line


def test_missing_metrics_still_fails():
    with tempfile.TemporaryDirectory() as d:
        b, _w = _building(d)
        ok, line = ss.fit_result(b, since=time.time())
        assert not ok and "no outline-fit metrics" in line, line


def _plant(directory, mark):
    scripts = Path(directory)
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "parts_lib.py").write_text(f"MARK = {mark!r}\n", encoding="utf-8")
    return scripts


def test_stale_parts_lib_must_not_leak():
    """Known-bad: a parts_lib already in sys.modules from another wiki/<id>/scripts must not be the next import.
    docs/research/stage-budget-hygiene.md."""
    saved_path = list(sys.path)
    planted = ("parts_lib", "scene_part", "parts_lib_other", "mesh_check")
    try:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a1 = _plant(root / "wiki" / "a01" / "scripts", "a01")
            (a1 / "scene_part.py").write_text("X = 1\n", encoding="utf-8")
            a2 = _plant(root / "wiki" / "a02" / "scripts", "a02")
            sys.path.insert(0, str(a1))
            importlib.invalidate_caches()
            first = importlib.import_module("parts_lib")
            importlib.import_module("scene_part")
            assert first.MARK == "a01"
            ns = {}
            exec(scene_modules.reset_prefix(), ns)          # pasted source must run with no surrounding imports
            assert "parts_lib" not in sys.modules
            assert "scene_part" not in sys.modules
            assert str(a1) not in sys.path
            assert sys.modules["json"].__name__ == "json"
            lib = types.ModuleType("parts_lib_other")
            lib.__file__ = str(root / "wiki" / "parts_lib_other.py")
            skill = types.ModuleType("mesh_check")
            skill.__file__ = str(root / ".claude" / "skills" / "mesh_check.py")
            sys.modules["parts_lib_other"] = lib
            sys.modules["mesh_check"] = skill
            scene_modules.purge_scene_modules()
            assert sys.modules.get("parts_lib_other") is lib
            assert sys.modules.get("mesh_check") is skill
            sys.path.insert(0, str(a2))
            importlib.invalidate_caches()
            second = importlib.import_module("parts_lib")
            assert second.MARK == "a02" and second is not first
    finally:
        sys.path[:] = saved_path
        for name in planted:
            sys.modules.pop(name, None)


def test_bridge_execute_purges_before_the_script():
    """execute_code drops the previous scene's parts_lib. bpy is stubbed; Blender is not started."""
    saved_path = list(sys.path)
    token = os.environ.pop("BLENDER_BRIDGE_TOKEN", None)
    planted = ("parts_lib",)
    had_bpy = "bpy" in sys.modules
    old_bpy = sys.modules.get("bpy")
    try:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a1 = _plant(root / "wiki" / "a01" / "scripts", "a01")
            a2 = _plant(root / "wiki" / "a02" / "scripts", "a02")
            sys.path.insert(0, str(a1))
            importlib.invalidate_caches()
            importlib.import_module("parts_lib")
            assert sys.modules["parts_lib"].MARK == "a01"

            class _App:
                background = True
                version_string = "stub"
                driver_namespace = {}

            class _Bpy:
                class context:
                    window = object()
                    window_manager = None
                app = _App()
                data = type("D", (), {"filepath": ""})()

            sys.modules["bpy"] = _Bpy()
            if str(STAGED) not in sys.path:
                sys.path.insert(0, str(STAGED))
            bridge = importlib.import_module("blender_bridge_startup")
            # Blender does not guarantee the script directory stays on sys.path after startup.
            staged = os.path.normcase(os.path.abspath(str(STAGED)))
            sys.path[:] = [p for p in sys.path
                           if os.path.normcase(os.path.abspath(p or ".")) != staged]
            sys.modules.pop("scene_modules", None)
            code = (
                "import json, sys\n"
                f"sys.path.insert(0, {str(a2)!r})\n"
                "import parts_lib\n"
                "print('MARK', parts_lib.MARK)\n"
                "print(json.dumps({'ok': True}))\n"
            )
            res = bridge._execute({"type": "execute_code", "params": {"code": code}})
            assert res["status"] == "success", res
            text = res["result"]["result"]
            assert "MARK a02" in text and "MARK a01" not in text, text
            assert '"ok": true' in text, text
            import blender_client
            assert "def purge_scene_modules" in blender_client.RESET_CODE
            assert "purge_scene_modules()" in blender_client.RESET_CODE
            assert "import os" in blender_client.RESET_CODE
            assert "invalidate_caches" in blender_client.RESET_CODE
    finally:
        sys.path[:] = saved_path
        for name in planted:
            sys.modules.pop(name, None)
        sys.modules.pop("blender_bridge_startup", None)
        sys.modules.pop("blender_client", None)
        sys.modules.pop("scene_modules", None)
        if had_bpy:
            sys.modules["bpy"] = old_bpy
        else:
            sys.modules.pop("bpy", None)
        if token is not None:
            os.environ["BLENDER_BRIDGE_TOKEN"] = token


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:800])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
