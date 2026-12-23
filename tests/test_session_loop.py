#!/usr/bin/env python3
"""One row session: model, one photo-versus-render sheet, the geometric checks, fix. No Blender.

    python tests/test_session_loop.py

Known-good: a pass clears the note, for a vehicle and for a house, and both prompts are the same loop.
Known-bad: the same SAW again stops the row; a third different SAW spends the budget; "not run" is not a pass.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"))
import factory_runner as fr  # noqa: E402
import save_new  # noqa: E402

FAILS = []
BANNED = ("classify_scene", "scene_route", "repair_loop", "wiki_lint", "session_guard", "vlm_slot", "scene_modules")


def check(name, ok, detail=""):
    FAILS.append(name) if not ok else None
    print(("  ok   " if ok else "  FAIL ") + name + ((" — " + str(detail)) if detail and not ok else ""))


def _cfg(tmp):
    wiki = Path(tmp) / "wiki"
    wiki.mkdir()
    return {"_wiki": wiki, "_root": Path(tmp), "_queue": wiki / "index.md",
            "min_blends": 3, "min_qa_images": 12, "gate": {}}


def _row(bid, name, kind, scene_type):
    return {"id": bid, "name": name, "kind": kind, "photos": "4", "status": "todo", "scene_type": scene_type}


def test_a_pass_clears_the_note_for_a_vehicle_and_a_house():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        worker = {"id": "1", "blender_port": None, "tmp": td}
        rows = (("v01", "van", "vehicle", "exterior"), ("b01", "house", "building", "interior"))
        prompts = []
        for bid, name, kind, scene_type in rows:
            bdir = cfg["_wiki"] / bid
            bdir.mkdir()
            (bdir / fr.NOTE_FILE).write_text("EXPECTED old\nSAW old miss\nDEAD ENDS none\n", encoding="utf-8")
            step = fr.session_step(bdir, {"ok": True, "missing": []}, 2, 3)
            check(f"{kind} pass clears the note",
                  step["stop"] is None and not step["again"] and not (bdir / fr.NOTE_FILE).exists())
            prompt = fr.build_prompt(cfg, worker, _row(bid, name, kind, scene_type), False)
            prompts.append(prompt)
            check(f"{kind} prompt is the one loop",
                  "Model freely in bpy" in prompt and "sbs.py" in prompt and "not a pass" in prompt
                  and "scene_type" not in prompt and "scale.json" in prompt and "points.ply" in prompt)
            for word in BANNED:
                check(f"{kind} prompt does not name {word}", word not in prompt)
        check("vehicle and house share the loop", "Model freely in bpy" in prompts[0] and "Model freely in bpy" in prompts[1])


def test_the_same_saw_stops_a_gate_and_a_house():
    with tempfile.TemporaryDirectory() as td:
        for bid, kind in (("g01", "gate"), ("b01", "house")):
            bdir = Path(td) / bid
            bdir.mkdir()
            first = fr.session_step(bdir, {"ok": False, "missing": ["contact: 12 faces float, currently 4"]}, 1, 3)
            note = (bdir / fr.NOTE_FILE).read_text(encoding="utf-8")
            check(f"{kind} first miss continues", first["stop"] is None and first["again"]
                  and "EXPECTED" in note and "SAW" in note and "DEAD ENDS" in note)
            second = fr.session_step(bdir, {"ok": False, "missing": ["contact: 12 faces float, currently 9"]}, 2, 3)
            check(f"{kind} same mismatch stops repeat", second["stop"] == "repeat" and not second["again"])
            status = fr.queue_status("repeat", False, 1, 4.2)
            check(f"{kind} is not done", status.startswith("NEEDS_REVIEW ") and "needs-human repeat" in status
                  and "DONE" not in status)


def test_a_third_different_saw_stops_on_the_budget():
    with tempfile.TemporaryDirectory() as td:
        for bid, kind, misses in (
            ("v01", "vehicle", ("too short", "coverage gap on the west side", "sunk below the ground")),
            ("b01", "house", ("roof line short", "opening missing", "wall past the box")),
        ):
            bdir = Path(td) / bid
            bdir.mkdir()
            steps = [fr.session_step(bdir, {"ok": False, "missing": [miss]}, n, 3) for n, miss in enumerate(misses, 1)]
            check(f"{kind} changed saw continues then budgets",
                  steps[0]["stop"] is None and steps[1]["stop"] is None and steps[2]["stop"] == "budget")
        status = fr.queue_status("budget", False, 2, 9)
        check("budget status is not done", "needs-human budget" in status and "DONE" not in status)


def test_not_run_is_not_a_pass():
    with tempfile.TemporaryDirectory() as td:
        for bid, kind in (("v01", "vehicle"), ("b01", "house")):
            bdir = Path(td) / bid
            bdir.mkdir()
            step = fr.session_step(bdir, {"ok": False, "missing": ["coverage: not run"]}, 1, 3)
            text = (bdir / fr.NOTE_FILE).read_text(encoding="utf-8")
            check(f"{kind} not run is not a pass", step["stop"] is None and step["again"] and "not run" in text)


def test_save_allows_a_rows_own_objects_and_refuses_another():
    check("vehicle objects allowed",
          save_new.check_save("v01", "/scene/wiki/v01", "", ["v01_body", "Camera", "sun"]) is None)
    check("house objects allowed",
          save_new.check_save("b01", "/scene/wiki/b01", "/scene/wiki/b01/b01_v2.blend", ["b01_wall"]) is None)
    why_v = save_new.check_save("v01", "/scene/wiki/v01", "", ["b02_wall"])
    why_b = save_new.check_save("b01", "/scene/wiki/b01", "", ["v01_body"])
    check("vehicle refuses another row", why_v and "b02" in why_v)
    check("house refuses a vehicle object", why_b and "v01" in why_b)


def test_numbers_do_not_split_one_mismatch():
    check("file names and counts collapse",
          fr.mismatch_key("gap of 12 at photo_01.jpg") == fr.mismatch_key("gap of 3 at other.png"))


def test_the_template_uses_the_row_loop():
    tpl = json.loads((ROOT / ".claude/skills/360-build-factory/templates/factory.config.json").read_text(encoding="utf-8"))
    check("per_stage off", tpl["sessions"]["per_stage"] is False)
    check("no lock config", "repair" not in tpl)
    check("three attempts", tpl["max_attempts"] == 3)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
    print("ALL PASSED" if not FAILS else "FAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
