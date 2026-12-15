#!/usr/bin/env python3
"""Repair loop: structured failure notes, stop-on-repeat, locked parts.

    python tests/test_repair_loop.py                       # no Blender
    python tests/test_repair_loop.py --blender /path/to/blender

A gate failure must leave FAILURE.md and repair_state.json next to HANDOFF.md with EXPECTED, SAW,
FENCE and DEAD ENDS, and the next repair prompt must carry that note. The same part + SAW twice in a
row stops the building as needs-human; a different failure keeps going until max_attempts, then stops
the same way. A locked part whose transform or mesh hash changes is rejected and the attempt's .blend
files are restored. With --blender, the fingerprint is read from a real .blend (Blender 4.2 in CI).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import factory_runner as fr  # noqa: E402
import repair_loop as rl  # noqa: E402

BLENDER = None
CHECKS = {
    "section": True, "grid": False, "critic": True, "sbs": True, "walk": True, "closeup": True,
    "fresh_sbs": True, "fresh_walk": True, "blends": 3, "qa_images": 12, "invalid_files": 0,
    "handoff": True, "mesh_check": None, "pillow": True,
}


def wall_spec(**kw):
    spec = {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1],
            "verts": 8, "edges": 12, "faces": 6, "bbox": [[0, 0, 0], [1, 1, 1]], "mesh_hash": "aaa"}
    spec.update(kw)
    return spec


def judge_fail(part_saw="model roof blue", photo="photo roof red", frame="sbs_01.jpg", part="roof"):
    """a gate report whose visual judge failed one view and passed another."""
    return {"ok": False, "warnings": [], "checks": dict(CHECKS, grid=True, mesh_check=True),
            "missing": [f"visual judge (qa-judge): 1/2 sbs frame(s) FAIL: {frame}: {photo} != {part_saw}"],
            "visual_judge": {"ok": False, "frames": [
                {"frame": frame, "ok": False, "reason": f"{photo} != {part_saw}", "delta": None},
                {"frame": "sbs_00.jpg", "ok": True, "reason": "", "delta": None},
            ]}}


class Lease:
    lost = False

    def update(self, **_k):
        return True


def scene(tmp):
    root = Path(tmp) / "scene"
    wiki = root / "wiki"
    bdir = wiki / "b01"
    (bdir / "qa").mkdir(parents=True)
    (wiki / "index.md").write_text("# queue\n\n| id | name | photos | status |\n|---|---|---|---|\n"
                                   "| b01 | house | 3 | todo |\n", encoding="utf-8")
    cfg_path = root / "factory.config.json"
    cfg_path.write_text(json.dumps({
        "scene_root": ".", "wiki_dir": "wiki", "queue_path": "wiki/index.md", "report_path": "qa_report.html",
        "log_dir": "factory_logs", "toolkit_dir": "", "max_attempts": 3, "reset_blender": False,
        "timeout_sec": 30, "repair_timeout_sec": 30, "claim_ttl_sec": 60,
        "command": [sys.executable, "-c", "raise SystemExit(0)"],
        "workers": [{"id": 0, "tmp_dir": str(root / "tmp_w0"), "blender_port": None}],
    }), encoding="utf-8")
    cfg = fr.load_config(cfg_path)
    row = fr.Queue(cfg["_queue"]).rows()[0]
    worker = cfg["_workers"][0]
    return cfg, row, worker, bdir


def run_build(cfg, row, worker, gate_fn, agent_fn):
    old_gate, old_agent = fr.gate_check, fr.run_agent
    fr.RECORDS.clear()
    fr.gate_check = gate_fn
    fr.run_agent = agent_fn
    try:
        return fr.build_one(cfg, fr.Queue(cfg["_queue"]), worker, row, Lease(), 30, False)
    finally:
        fr.gate_check = old_gate
        fr.run_agent = old_agent


# ----------------------------------------------------------------------------- unit
def test_note_has_four_fields_and_survives_on_disk():
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        rep = judge_fail()
        rep["missing"].append("metric 1 m wall grids (qa/grid_*.jpg via grid.py)")
        decision = rl.record(bdir, rep, max_attempts=3, snapshot={
            "b01_wall": wall_spec(), "b01_roof": wall_spec(location=[0, 4, 3], mesh_hash="roof"),
        })
        text = (bdir / "FAILURE.md").read_text(encoding="utf-8")
        for label in ("EXPECTED", "SAW", "FENCE", "DEAD ENDS"):
            assert label in text, text
        assert "photo roof red" in text and "model roof blue" in text and "qa/sbs_01.jpg" in text, text
        assert "1 m wall grid" in text and "roof" in text
        state = json.loads((bdir / "repair_state.json").read_text(encoding="utf-8"))
        note = state["note"]
        assert note["expected"] and note["saw"] and note["fence"] and note["dead_ends"], note
        assert "roof" in note["fence"] and "grid" in note["fence"]
        assert decision["stop"] is None and state["attempts"] == 1
        assert state["locked"] == {}, "no check named an object as passing: nothing may be frozen"
        assert "attempt 1" in note["dead_ends"][0]


SNAP = {"b01_wall": wall_spec(), "b01_roof": wall_spec(location=[0, 4, 3], mesh_hash="roof")}


def _locks(rep, **kw):
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        rl.record(bdir, rep, max_attempts=3, snapshot=dict(SNAP), **kw)
        return rl.load_state(bdir)["locked"]


def test_lock_only_what_a_check_names_as_passing():
    # the roof fails a named check, the card check names both as passing: only the wall locks
    rep = judge_fail()
    rep["passed_objects"] = {"b01_wall": ["card_check"], "b01_roof": ["card_check"]}
    locked = _locks(dict(rep, visual_judge={"ok": False, "frames": []},
                         missing=["mesh_check failed on b01_v3.blend: FAIL b01_roof: solid mesh nm=4"]))
    assert set(locked) == {"b01_wall"}, locked
    assert "card_check" in locked["b01_wall"]["why"]
    # hygiene-only passes (mesh_check) do not lock by default ...
    rep2 = dict(rep, passed_objects={"b01_wall": ["mesh_check"]}, visual_judge={"ok": True, "frames": []},
                missing=["metric 1 m wall grids (qa/grid_*.jpg via grid.py)"])
    assert _locks(rep2) == {}
    # ... unless the config lists mesh_check as a lock check
    assert set(_locks(rep2, lock_checks=("mesh_check",))) == {"b01_wall"}


def test_alignment_or_file_miss_does_not_freeze_unnamed_objects():
    # the old bug: one judge frame passed, one failed on alignment -> every unnamed object was frozen
    rep = {"ok": False, "warnings": [], "checks": dict(CHECKS, mesh_check=True),
           "missing": ["visual judge (qa-judge): 1/2 sbs frame(s) FAIL: sbs_01.jpg: misaligned roof line"],
           "visual_judge": {"ok": False, "frames": [
               {"frame": "sbs_01.jpg", "ok": False, "reason": "misaligned roof line"},
               {"frame": "sbs_00.jpg", "ok": True, "reason": ""}]}}
    assert _locks(rep) == {}
    # alignment is about the whole building: even an explicitly passed object stays editable
    assert _locks(dict(rep, passed_objects={"b01_wall": ["card_check"]})) == {}
    # a file-exists miss with nothing named as passing freezes nothing either
    rep3 = {"ok": False, "warnings": [], "checks": dict(CHECKS, mesh_check=True), "visual_judge": {},
            "missing": ["side-by-side renders (qa/sbs_*.jpg)"]}
    assert _locks(rep3) == {}
    # a file-exists miss does not undo an explicit pass of an object
    assert set(_locks(dict(rep3, passed_objects={"b01_wall": ["card_check"]}))) == {"b01_wall"}


def test_advisory_results_never_touch_locks():
    rep = {"ok": False, "warnings": [], "checks": dict(CHECKS), "visual_judge": {},
           "missing": ["side-by-side renders (qa/sbs_*.jpg)"],
           "passed_objects": {"b01_wall": ["card_check"]}, "advisory_checks": ["card_check"]}
    assert _locks(rep) == {}
    # an advisory whole-building failure does not block a real explicit pass
    state = {"locked": {}}
    fails = [{"part": "alignment", "source": "visual_judge", "advisory": True}]
    rl.update_locks(state, dict(SNAP), fails, {"ok": False, "passed_objects": {"b01_wall": ["card_check"]}})
    assert set(state["locked"]) == {"b01_wall"}


def test_mesh_check_names_passing_objects():
    sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"))
    import mesh_check
    names = ["b01_roof", "b01_wall", "b01_wall.001"]
    assert mesh_check.passed_objects(names, []) == names
    got = mesh_check.passed_objects(names, ["b01_wall: solid mesh nm=4", "eave: b01_roof overhang 0.3 vs 0.1"])
    assert got == ["b01_wall.001"], got
    # a failure that names no object (budget) could be any of them
    assert mesh_check.passed_objects(names, ["triangle budget exceeded: 20000 > 15000"]) == []


def test_green_gate_locks_only_named_objects():
    rep = {"ok": True, "warnings": [], "missing": [], "checks": dict(CHECKS), "visual_judge": {}}
    assert _locks(rep) == {}
    assert set(_locks(dict(rep, passed_objects={"b01_roof": ["splat_check"]}))) == {"b01_roof"}


def test_normalise_same_part_and_saw():
    red_a = [{"part": "Roof", "saw": "model roof blue (qa/sbs_01.jpg)"}]
    red_b = [{"part": "roof", "saw": "model roof blue (qa/sbs_09.jpg)"}]
    grey = [{"part": "roof", "saw": "model roof grey (qa/sbs_01.jpg)"}]
    assert rl.same_failure(red_a, red_b)
    assert not rl.same_failure(red_a, grey)
    assert rl.same_failure(
        [{"part": "blend", "saw": "at least 3 distinct versioned .blend files (currently 0)"}],
        [{"part": "blend", "saw": "at least 3 distinct versioned .blend files (currently 1)"}])
    assert not rl.same_failure([], red_a)


def test_repeat_stops_needs_human_and_budget_allows_a_new_saw():
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        first = rl.record(bdir, judge_fail(), max_attempts=3)
        assert first["stop"] is None
        second = rl.record(bdir, judge_fail(frame="sbs_02.jpg"), max_attempts=3)   # same SAW, other view
        assert second["stop"] == "repeat" and "roof" in second["repeated"], second
        status = rl.queue_status("repeat", False, 0, 1.2, rl.repeat_label(second["repeated"]))
        assert status.startswith("NEEDS_REVIEW ") and "needs-human" in status and "repeat" in status, status
        assert "pass2" not in status
        p2 = rl.queue_status("budget", True, 1, 3, "")
        assert p2.startswith("NEEDS_REVIEW pass2 ") and "needs-human" in p2 and "budget" in p2, p2

    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b02"
        bdir.mkdir()
        rl.record(bdir, judge_fail(), max_attempts=3)
        other = rl.record(bdir, judge_fail(part_saw="model wall grey", photo="photo wall beige", part="wall"),
                          max_attempts=3)
        assert other["stop"] is None, other                      # a new SAW is not a repeat
        third = rl.record(bdir, judge_fail(part_saw="model door green", photo="photo door brown", part="door"),
                          max_attempts=3)
        assert third["stop"] == "budget" and third["attempt"] == 3


def test_locked_part_change_is_rejected_and_restored():
    spec = wall_spec()
    locked = {"b01_wall": {"fingerprint": rl.object_fingerprint(spec)}}
    assert rl.changed_locked(locked, {"b01_wall": spec}) == []
    assert rl.changed_locked(locked, {"b01_wall": wall_spec(location=[0.00004, 0, 0])}) == []   # 1/10 mm
    moved = rl.changed_locked(locked, {"b01_wall": wall_spec(location=[2, 0, 0])})
    assert moved == [{"name": "b01_wall", "why": "hash/transform/mesh changed"}], moved
    hashed = rl.changed_locked(locked, {"b01_wall": wall_spec(mesh_hash="ccc")})
    assert hashed and hashed[0]["name"] == "b01_wall"
    assert rl.changed_locked(locked, {}) == [{"name": "b01_wall", "why": "missing"}]
    assert rl.changed_locked(locked, {"b01_wall": spec, "b01_roof": wall_spec(location=[9, 0, 0])}) == []

    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        (bdir / "b01_v1.blend").write_bytes(b"ORIGINAL")
        state = rl.load_state(bdir)
        state["locked"] = locked
        rl.save_state(bdir, state)
        backup = rl.backup_blends(bdir, Path(tmp) / "bak")
        (bdir / "b01_v1.blend").write_bytes(b"CHANGED")
        (bdir / "b01_v2.blend").write_bytes(b"NEW")
        seen = {"n": 0}

        def fake_snap(_bdir, _blender):
            seen["n"] += 1
            if seen["n"] == 1:
                return {"b01_wall": wall_spec(location=[2, 0, 0])}, True
            return {"b01_wall": spec}, True

        rl.snapshot_building = fake_snap
        try:
            observed = rl.after_attempt(bdir, None, backup)
        finally:
            rl.snapshot_building = real_snapshot
        assert observed["reverted"] and observed["changed"][0]["name"] == "b01_wall", observed
        assert (bdir / "b01_v1.blend").read_bytes() == b"ORIGINAL"
        assert not (bdir / "b01_v2.blend").exists()
        fails = rl.lock_failures(observed)
        assert fails and fails[0]["source"] == "lock" and "reverted" in fails[0]["saw"]

        # an attempt that leaves the locked fingerprint alone is kept
        (bdir / "b01_v1.blend").write_bytes(b"ORIGINAL")
        backup = rl.backup_blends(bdir, Path(tmp) / "bak2")
        (bdir / "b01_v1.blend").write_bytes(b"KEPT")
        (bdir / "b01_v2.blend").write_bytes(b"ALSO")
        rl.snapshot_building = lambda *_a: ({"b01_wall": spec}, True)
        try:
            kept = rl.after_attempt(bdir, None, backup)
        finally:
            rl.snapshot_building = real_snapshot
        assert kept["changed"] == [] and not kept["reverted"]
        assert (bdir / "b01_v1.blend").read_bytes() == b"KEPT"
        assert (bdir / "b01_v2.blend").read_bytes() == b"ALSO"


def test_unlock_is_explicit():
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        state = rl.load_state(bdir)
        state["locked"] = {"b01_wall": {"fingerprint": "x"}, "b01_roof": {"fingerprint": "y"}}
        rl.save_state(bdir, state)
        left = rl.unlock(bdir, ["b01_wall"])
        assert left == ["b01_roof"], left
        assert fr.main(["--unlock", str(bdir)]) == 0
        assert rl.load_state(bdir)["locked"] == {}
        assert "unlocked_at" in rl.load_state(bdir)


real_snapshot = rl.snapshot_building


# ----------------------------------------------------------------------------- runner wiring
def test_runner_writes_the_note_and_stops_on_repeat():
    prompts = []

    def agent(cfg, worker, prompt, log_file, timeout_sec, append, row, lease=None):
        prompts.append(prompt)
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        return 0, False

    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = scene(tmp)
        run_build(cfg, row, worker, lambda *_a: judge_fail(), agent)
        assert len(prompts) == 2, len(prompts)                 # first fail + one repeat, then stop
        repair = prompts[1]
        for label in ("EXPECTED", "SAW", "FENCE", "DEAD ENDS"):
            assert label in repair, repair
        assert "photo roof red" in repair and "model roof blue" in repair and "qa/sbs_01.jpg" in repair
        note = (bdir / "FAILURE.md").read_text(encoding="utf-8")
        assert all(label in note for label in ("EXPECTED", "SAW", "FENCE", "DEAD ENDS"))
        q = (cfg["_queue"]).read_text(encoding="utf-8")
        assert "needs-human" in q and "repeat" in q, q
        report = cfg["_report"].read_text(encoding="utf-8")
        assert "NEEDS_HUMAN" in report and "EXPECTED" in report


def _infra_gate(*_a):
    why = "line_edges: outline-fit model did not load (ModelError: the model must define NAMES)"
    return {"ok": False, "missing": ["infra_error: " + why], "infra_errors": [why], "warnings": [],
            "checks": dict(CHECKS)}


def test_model_load_failure_is_not_a_build_failure():
    """Known-bad: a gate that could not run because a model did not load (the outline-fit model or the judge's)
    wrote FAILURE.md, opened repair attempts and set the row to NEEDS_REVIEW. An infra_error is logged with the
    reason; no failure note, no repair attempt, the row keeps its status, and the worker leaves it until the next
    run (docs/research/model-load-infra-error.md)."""
    prompts = []

    def agent(cfg, worker, prompt, log_file, timeout_sec, append, row, lease=None):
        prompts.append(prompt)
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        return 0, False

    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = scene(tmp)
        result = run_build(cfg, row, worker, _infra_gate, agent)
        assert result == "infra_error", result
        assert len(prompts) == 1, f"{len(prompts)} agent calls: an infra_error must not open a repair attempt"
        assert not (bdir / rl.NOTE_FILE).exists(), "an infra_error must not write a failure note"
        q = cfg["_queue"].read_text(encoding="utf-8")
        assert "| b01 | house | 3 | todo |" in q and "NEEDS_REVIEW" not in q, q
        assert fr.RECORDS["b01"]["state"] == "INFRA_ERROR", fr.RECORDS["b01"]
        logged = [json.loads(x) for x in (cfg["_logs"] / "infra_errors.jsonl").read_text(encoding="utf-8").splitlines()]
        assert logged[-1]["id"] == "b01" and logged[-1]["status"] == "infra_error", logged
        assert "did not load" in logged[-1]["reasons"][0], logged
    with tempfile.TemporaryDirectory() as tmp:                   # pass 2 never resends a building for it
        cfg, row, worker, bdir = scene(tmp)
        cfg["_queue"].write_text(cfg["_queue"].read_text(encoding="utf-8").replace("| todo |", "| DONE |"),
                                 encoding="utf-8")
        old = fr.gate_check
        try:
            fr.gate_check = lambda *_a: judge_fail()
            picked, _lease = fr.Queue(cfg["_queue"]).claim(worker, cfg, None, set(), True, dry=True)
            assert picked and picked["id"] == "b01", "fixture: a real gate failure is a pass-2 candidate"
            fr.gate_check = _infra_gate
            picked, _lease = fr.Queue(cfg["_queue"]).claim(worker, cfg, None, set(), True, dry=True)
            assert picked is None, picked
        finally:
            fr.gate_check = old
        assert "| b01 | house | 3 | DONE |" in cfg["_queue"].read_text(encoding="utf-8")


def test_runner_stops_at_the_attempt_budget_when_the_saw_changes():
    prompts = []
    kinds = ("roof", "wall", "door")

    def agent(*_a, **_k):
        prompts.append(_a[2])
        return 0, False

    def gate(_cfg, _bdir):
        kind = kinds[min(len(prompts), 3) - 1] if prompts else "roof"
        photo = {"roof": "photo roof red", "wall": "photo wall beige", "door": "photo door brown"}[kind]
        saw = {"roof": "model roof blue", "wall": "model wall grey", "door": "model door green"}[kind]
        return judge_fail(part_saw=saw, photo=photo, part=kind)

    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = scene(tmp)
        cfg["max_attempts"] = 3
        run_build(cfg, row, worker, gate, agent)
        assert len(prompts) == 3, len(prompts)                 # old loop stopped after one repair
        q = cfg["_queue"].read_text(encoding="utf-8")
        assert "needs-human" in q and "budget" in q, q
        dead = (bdir / "FAILURE.md").read_text(encoding="utf-8")
        state = json.loads((bdir / "repair_state.json").read_text(encoding="utf-8"))
        assert "DEAD ENDS" in dead and "attempt 3" in dead and state["attempts"] == 3
        assert any("roof" in f.get("approach", "") for entry in state["history"] for f in entry["failures"])


def test_runner_reverts_an_attempt_that_moves_a_locked_part():
    spec = wall_spec()
    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = scene(tmp)
        cfg["max_attempts"] = 1
        blend = bdir / "b01_v1.blend"
        blend.write_bytes(b"ORIGINAL")
        state = rl.load_state(bdir)
        state["locked"] = {"b01_wall": {"fingerprint": rl.object_fingerprint(spec), "why": "passed"}}
        rl.save_state(bdir, state)
        calls = {"n": 0}

        def agent(*_a, **_k):
            blend.write_bytes(b"CHANGED")
            (bdir / "b01_v2.blend").write_bytes(b"NEW")
            return 0, False

        def fake_snap(_bdir, _blender):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"b01_wall": wall_spec(location=[3, 0, 0], mesh_hash="nope")}, True
            return {"b01_wall": spec}, True

        rl.snapshot_building = fake_snap
        try:
            run_build(cfg, row, worker, lambda *_a: judge_fail(), agent)
        finally:
            rl.snapshot_building = real_snapshot
        assert blend.read_bytes() == b"ORIGINAL", "locked edit must be reverted"
        assert not (bdir / "b01_v2.blend").exists()
        text = (bdir / "FAILURE.md").read_text(encoding="utf-8")
        assert "b01_wall" in text and "reverted" in text, text
        assert "needs-human" in cfg["_queue"].read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- blender
def _blender(code, blend, *args):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
    cmd = [BLENDER, "-b"] + ([str(blend)] if blend else []) + ["--factory-startup", "--python-exit-code", "1",
                                                               "--python", fh.name, "--", *map(str, args)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        os.unlink(fh.name)
    if r.returncode != 0:
        raise AssertionError((r.stdout + r.stderr)[-2000:])
    return r.stdout


def test_blender_locked_part_is_detected_and_reverted():
    if not BLENDER:
        print("  skip  blender fingerprint (pass --blender)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        blend = bdir / "b01_v1.blend"
        _blender("""
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(location=(1, 2, 3))
bpy.context.active_object.name = "b01_wall"
bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0))
bpy.context.active_object.name = "b01_roof"
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--") + 1])
""", None, blend)
        snap, ok = rl.snapshot_building(bdir, BLENDER)
        assert ok and set(snap) == {"b01_wall", "b01_roof"}, snap
        assert abs(snap["b01_wall"]["location"][0] - 1) < 1e-3 and abs(snap["b01_roof"]["location"][0] - 4) < 1e-3
        state = rl.load_state(bdir)
        state["locked"] = {"b01_wall": {"fingerprint": rl.object_fingerprint(snap["b01_wall"]), "why": "passed"}}
        rl.save_state(bdir, state)
        pre = rl.backup_blends(bdir, Path(tmp) / "bak")
        quiet = rl.after_attempt(bdir, BLENDER, pre)
        assert quiet["changed"] == [] and not quiet["reverted"], quiet
        _blender("""
import bpy
bpy.data.objects["b01_wall"].location = (9, 9, 9)
bpy.ops.wm.save_mainfile()
""", blend)
        observed = rl.after_attempt(bdir, BLENDER, pre)
        assert observed["reverted"] and [c["name"] for c in observed["changed"]] == ["b01_wall"], observed
        back, ok = rl.snapshot_building(bdir, BLENDER)
        assert ok and abs(back["b01_wall"]["location"][0] - 1) < 1e-3, back
        assert abs(back["b01_roof"]["location"][0] - 4) < 1e-3


def main():
    global BLENDER
    argv = sys.argv[1:]
    if "--blender" in argv:
        BLENDER = argv[argv.index("--blender") + 1]
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print(f"  ok    {t.__name__}", flush=True)
        except Exception as exc:          # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {str(exc)[:1500]}", flush=True)
    print(f"\n{'FAILED: ' + str(fails) if fails else 'ALL PASSED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
