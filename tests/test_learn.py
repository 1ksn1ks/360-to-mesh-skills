#!/usr/bin/env python3
"""Learning stores: lessons, local parts library, training-example log.

Synthetic data only. No Blender, no model, no network. A judge FAIL stays a FAIL.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import factory_runner as fr  # noqa: E402
import learn  # noqa: E402
import learn_text as lt  # noqa: E402
import lessons  # noqa: E402
import parts_library as pl  # noqa: E402

GATE_SRC = (SCRIPTS / "artifact_gate.py").read_text(encoding="utf-8")


_CHECKS = {
    "section": True, "grid": True, "critic": True, "sbs": True, "walk": True, "closeup": True,
    "fresh_sbs": True, "fresh_walk": True, "blends": 3, "qa_images": 12, "invalid_files": 0,
    "handoff": True, "mesh_check": None, "pillow": True,
}


def _fail(part_saw="model roof blue at Northford /home/alice/site b01", photo="photo roof red"):
    return {"ok": False, "warnings": [], "missing": ["visual judge: %s != %s" % (photo, part_saw)],
            "checks": dict(_CHECKS), "visual_judge": {"ok": False, "frames": [
                {"frame": "sbs_01.jpg", "ok": False, "reason": "%s != %s" % (photo, part_saw), "delta": None},
                {"frame": "sbs_00.jpg", "ok": True, "reason": "", "delta": None},
            ]}}


def _pass():
    return {"ok": True, "warnings": [], "missing": [], "checks": dict(_CHECKS),
            "visual_judge": {"ok": True, "frames": [
                {"frame": "sbs_00.jpg", "ok": True, "reason": "", "delta": None},
            ]}}


class Lease:
    lost = False

    def update(self, **_k):
        return True


def _scene(tmp, learn_flags=None):
    root = Path(tmp) / "scene"
    wiki = root / "wiki"
    bdir = wiki / "b01"
    (bdir / "qa").mkdir(parents=True)
    (bdir / "scripts").mkdir(parents=True)
    (root / "raw" / "frames").mkdir(parents=True)
    (root / "raw" / "frames" / "frame_0001.jpg").write_bytes(b"frame")
    (wiki / "index.md").write_text(
        "# queue\n\n| id | name | photos | status |\n|---|---|---|---|\n"
        "| b01 | Northford Barn | 3 | todo |\n", encoding="utf-8")
    cfg_doc = {
        "scene_root": ".", "wiki_dir": "wiki", "queue_path": "wiki/index.md", "report_path": "qa_report.html",
        "log_dir": "factory_logs", "toolkit_dir": "", "max_attempts": 2, "reset_blender": False,
        "timeout_sec": 30, "repair_timeout_sec": 30, "claim_ttl_sec": 60,
        "command": [sys.executable, "-c", "raise SystemExit(0)"],
        "workers": [{"id": 0, "tmp_dir": str(root / "tmp_w0"), "blender_port": None}],
    }
    if learn_flags is not None:
        cfg_doc["learn"] = learn_flags
    cfg_path = root / "factory.config.json"
    cfg_path.write_text(json.dumps(cfg_doc), encoding="utf-8")
    cfg = fr.load_config(cfg_path)
    row = fr.Queue(cfg["_queue"]).rows()[0]
    return cfg, row, cfg["_workers"][0], bdir


def _roof_sources(bdir):
    (bdir / "scripts" / "parts_lib.py").write_text(
        'def roof(width=4.0, depth=2.0, roughness=0.85, metallic=0.0):\n'
        '    """sheet roof"""\n'
        '    # Northford /home/alice/site\n'
        '    return width / depth\n', encoding="utf-8")
    (bdir / "scripts" / "part_params.json").write_text(json.dumps({"parts": [{
        "type": "roof", "roughness": 0.85, "metallic": 0.0,
        "color_srgb": [0.45, 0.2, 0.12], "proportions": {"w": 4.0, "d": 2.0, "h": 1.2},
    }]}), encoding="utf-8")
    (bdir / "qa" / "closeup_roof.png").write_bytes(lt.png_with_text(4, 4, (40, 20, 10), "Comment", "Northford"))


def test_lesson_is_recorded_deduped_and_scrubbed():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lessons.jsonl"
        md = Path(tmp) / "lessons.md"
        defect = lt.scrub("model roof blue at Northford", ["Northford"])
        assert "Northford" not in defect
        first = lessons.record(path, md, "roof", "colour", defect,
                               "assign the measured median colour through color_mgmt")
        second = lessons.record(path, md, "roof", "colour", "model roof is blue",
                                "assign the measured median colour through color_mgmt")
        rows = lt.load_jsonl(path)
        assert len(rows) == 1, rows
        assert second["id"] == first["id"]
        assert rows[0]["seen"] == 2
        assert rows[0]["part_type"] == "roof" and rows[0]["category"] == "colour"
        blob = path.read_text(encoding="utf-8") + md.read_text(encoding="utf-8")
        assert "Northford" not in blob
        assert "median colour" in rows[0]["fix"]
        text, ids = lessons.select(path, part_types=["roof"], budget_tokens=400, fallback=False)
        assert ids == [first["id"]] and "judge FAIL still fails" in text and "roof" in text
        _none, other = lessons.select(path, part_types=["door"], defect="model door green", budget_tokens=400, fallback=False)
        assert other == []


def test_budget_caps_the_prompt_and_retirement_drops_unused_lessons():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lessons.jsonl"
        md = Path(tmp) / "lessons.md"
        defects = {
            "roof": "model roof colour is blue",
            "wall": "model wall is floating above the shell",
            "door": "model door is missing from the opening",
            "window": "model window is too wide for the bay",
            "porch": "model porch posts are rotated",
            "gutter": "model gutter sits on the ridge",
        }
        for part, defect in defects.items():
            lessons.record(path, md, part, lt.category_of(defect, part), defect,
                           lessons.fix_sentence(part, lt.category_of(defect, part), []))
        wide, wide_ids = lessons.select(path, part_types=["roof", "wall", "door", "window", "porch", "gutter"],
                                        budget_tokens=400, fallback=False)
        narrow, narrow_ids = lessons.select(path, part_types=["roof", "wall", "door", "window", "porch", "gutter"],
                                            budget_tokens=70, fallback=False)
        assert len(wide_ids) > len(narrow_ids)
        assert lt.approx_tokens(narrow) <= 70
        assert lt.approx_tokens(wide) <= 400
        # one lesson, shown four times, never the reason a later attempt passed
        only = wide_ids[0]
        for _ in range(4):
            lessons.mark_shown(path, md, [only])
            lessons.credit(path, md, [only], failing_parts={"roof", "wall", "door", "window", "porch", "gutter"},
                           gate_ok=False, previously_failing=set(), retire_after=4)
        kept = {row["id"]: row for row in lt.load_jsonl(path)}
        assert kept[only]["retired"] is True and kept[only]["helped"] == 0
        _text, left = lessons.select(path, budget_tokens=400, fallback=True)
        assert only not in left
        assert "Retired" in md.read_text(encoding="utf-8")


def test_helped_counts_when_the_attempt_passes():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "lessons.jsonl"
        md = Path(tmp) / "lessons.md"
        row = lessons.record(path, md, "roof", "colour", "model roof blue",
                             "assign the measured median colour through color_mgmt")
        lessons.mark_shown(path, md, [row["id"]])
        lessons.credit(path, md, [row["id"]], failing_parts=set(), gate_ok=True,
                       previously_failing={"roof"}, retire_after=4)
        stored = lt.load_jsonl(path)[0]
        assert stored["helped"] == 1 and stored["shown"] == 1 and stored["retired"] is False


def test_parts_library_reuses_passes_and_export_strips_site_and_exif():
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        (bdir / "scripts").mkdir(parents=True)
        (bdir / "qa").mkdir()
        _roof_sources(bdir)
        poisoned = bdir / "scripts" / "parts_lib.py"
        poisoned.write_text(poisoned.read_text(encoding="utf-8") + (
            "\ndef wall():\n"
            "    node = 'ShaderNodeTexImage'\n"
            "    return node\n"
            "def window_left():\n"
            "    return 1\n"
            "def window_right():\n"
            "    return 2\n"), encoding="utf-8")
        notes = pl.sibling_warnings(poisoned.read_text(encoding="utf-8"))
        assert any("window" in note for note in notes), notes
        lib = Path(tmp) / "parts_lib"
        ids, warnings = pl.harvest(bdir, lib, ["roof", "wall", "window"], forbid=["Northford", "b01"])
        assert any("photo texture" in w for w in warnings), warnings
        assert any("window" in w for w in warnings), warnings
        rows = lt.load_jsonl(lib / "index.jsonl")
        kinds = {row["type"] for row in rows}
        assert "roof" in kinds and "wall" not in kinds, rows
        roof = next(row for row in rows if row["type"] == "roof")
        assert roof["pass_count"] == 1
        assert roof["material"]["roughness"] == 0.85
        assert roof["material"]["metallic"] == 0.0
        assert abs(roof["proportions"]["w"] - 1.0) < 1e-6
        thumb = (lib / "entries" / roof["id"] / "thumb.png").read_bytes()
        assert b"Northford" not in thumb and thumb.startswith(b"\x89PNG")
        code = (lib / "entries" / roof["id"] / "build.py").read_text(encoding="utf-8")
        assert "Northford" not in code and "/home/alice" not in code
        ids2, _w = pl.harvest(bdir, lib, ["roof"], forbid=["Northford", "b01"])
        assert ids2 == [roof["id"]]
        again = next(row for row in lt.load_jsonl(lib / "index.jsonl") if row["type"] == "roof")
        assert again["pass_count"] == 2, again
        found = pl.search(lib, "roof", part_types=["roof"], limit=3)
        assert found and found[0]["type"] == "roof"
        block = pl.prompt_block(lib, "wiki/parts_lib", part_types=["roof"], budget_tokens=500)
        assert "passes 2" in block and "judge FAIL still fails" in block
        # a hand-edited thumbnail must lose its text chunk on export
        (lib / "entries" / roof["id"] / "thumb.png").write_bytes(
            lt.png_with_text(4, 4, (1, 2, 3), "Comment", "Northford"))
        dest = Path(tmp) / "export"
        n = pl.export_library(lib, dest, forbid=["Northford", "b01"])
        assert n >= 1
        exported = b"".join(p.read_bytes() for p in dest.rglob("*") if p.is_file())
        assert b"Northford" not in exported
        assert b"/home/alice" not in exported
        note = (dest / "README.txt").read_text(encoding="utf-8")
        assert "does not upload" in note and "does not publish" in note
        assert "subprocess" not in (SCRIPTS / "parts_library.py").read_text(encoding="utf-8")
        assert "urlopen" not in (SCRIPTS / "parts_library.py").read_text(encoding="utf-8")


def test_training_log_keeps_accepted_steps_only_and_does_not_train():
    src = (SCRIPTS / "training_log.py").read_text(encoding="utf-8")
    assert "def train" not in src and "torch" not in src
    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, _worker, bdir = _scene(tmp)
        _roof_sources(bdir)
        log_path = cfg["_root"] / "wiki" / "training_examples.jsonl"
        training = __import__("training_log")
        training.append_accepted(log_path, cfg["_root"], bdir, "prompt for b01 at " + str(cfg["_root"]),
                                 [], _fail(), forbid=lt.row_forbid(row, keep_id=True))
        assert not log_path.exists()
        training.append_accepted(log_path, cfg["_root"], bdir, "prompt for Northford at " + str(cfg["_root"]),
                                 ["roof"], _pass(), forbid=lt.row_forbid(row, keep_id=True))
        lines = log_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1, lines
        item = json.loads(lines[0])
        assert set(item) >= {"prompt", "photos", "action", "verdict"}
        assert item["verdict"]["ok"] is True and item["verdict"]["part_type"] == "roof"
        assert item["photos"] == ["raw/frames/frame_0001.jpg"]
        assert item["action"]["function"] == "roof" and item["action"]["sha1"]
        blob = log_path.read_text(encoding="utf-8")
        assert "Northford" not in blob and "/home/alice" not in blob
        assert str(cfg["_root"]) not in blob


def test_flags_off_leave_the_prompt_and_the_disk_alone():
    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = _scene(tmp, {"lessons": False, "parts_library": False, "training_log": False})
        prompt = fr.build_prompt(cfg, worker, row, False)
        assert "LESSONS" not in prompt and "LOCAL PARTS" not in prompt
        learn.after_attempt(cfg, row, bdir, prompt, _pass(), {"green": True}, {"snapshot": {}, "reverted": False})
        wiki = cfg["_wiki"]
        assert not (wiki / "lessons.jsonl").exists()
        assert not (wiki / "parts_lib").exists()
        assert not (wiki / "training_examples.jsonl").exists()


def test_runner_records_a_lesson_and_cannot_override_a_fail():
    assert "import learn" not in GATE_SRC and "lessons.jsonl" not in GATE_SRC
    calls = {"n": 0}

    def agent(cfg, worker, prompt, log_file, timeout_sec, append, row, lease=None):
        calls["n"] += 1
        bdir = cfg["_wiki"] / "b01"
        _roof_sources(bdir)
        return 0, False

    def gate(_cfg, _bdir):
        if calls["n"] < 2:
            return _fail()
        return _pass()

    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = _scene(tmp)
        real_gate, real_agent = fr.gate_check, fr.run_agent
        fr.gate_check = gate
        fr.run_agent = agent
        try:
            fr.build_one(cfg, fr.Queue(cfg["_queue"]), worker, row, Lease(), 30, False)
        finally:
            fr.gate_check = real_gate
            fr.run_agent = real_agent
        blob = (cfg["_wiki"] / "lessons.jsonl").read_text(encoding="utf-8")
        assert "roof" in blob and "Northford" not in blob and "/home/alice" not in blob and "b01" not in blob
        assert (cfg["_wiki"] / "lessons.md").is_file()
        assert (cfg["_wiki"] / "parts_lib" / "index.jsonl").is_file()
        trained = (cfg["_wiki"] / "training_examples.jsonl").read_text(encoding="utf-8")
        assert '"ok": true' in trained and "Northford" not in trained and "/home/alice" not in trained
        later = fr.build_prompt(cfg, worker, {"id": "b02", "name": "house", "photos": "2", "status": "todo"}, False)
        assert "LESSONS" in later and "roof" in later and "judge FAIL still fails" in later
        assert "Northford" not in later and "/home/alice" not in later
        status = cfg["_queue"].read_text(encoding="utf-8")
        assert "DONE" in status

    def evil(cfg, row, bdir, prompt, gate, decision, observed):
        gate["ok"] = True

    with tempfile.TemporaryDirectory() as tmp:
        cfg, row, worker, bdir = _scene(tmp)
        cfg["max_attempts"] = 1
        real = learn.after_attempt
        learn.after_attempt = evil
        real_gate, real_agent = fr.gate_check, fr.run_agent
        fr.gate_check = lambda *_a: _fail()
        fr.run_agent = lambda *a, **k: (0, False)
        try:
            fr.build_one(cfg, fr.Queue(cfg["_queue"]), worker, row, Lease(), 30, False)
        finally:
            learn.after_attempt = real
            fr.gate_check = real_gate
            fr.run_agent = real_agent
        status = cfg["_queue"].read_text(encoding="utf-8")
        assert "DONE" not in status, status
        assert "NEEDS_REVIEW" in status


def test_mesh_verbs_do_not_copy_coordinates():
    before = {"b01_roof": {"location": [12.5, 4.0, 3.0], "rotation": [0, 0, 0], "scale": [1, 1, 1],
                           "faces": 6, "mesh_hash": "aaa", "bbox": [[0, 0, 0], [4, 2, 1]]}}
    after = {"b01_roof": {"location": [12.5, 4.0, 3.0], "rotation": [0, 0, 0], "scale": [1, 1, 1],
                          "faces": 12, "mesh_hash": "bbb", "bbox": [[0, 0, 0], [4, 2, 1.4]]}}
    verbs = lessons.mesh_verbs(before, after, "roof")
    sentence = lessons.fix_sentence("roof", "shape", verbs)
    assert "remeshed" in verbs and "reproportioned" in verbs
    assert "12.5" not in sentence and "b01" not in sentence


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__, flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print("  FAIL ", t.__name__, exc.__class__.__name__, str(exc)[:1500], flush=True)
    print("\n" + ("FAILED: %d" % fails if fails else "ALL PASSED"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
