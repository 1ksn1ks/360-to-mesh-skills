#!/usr/bin/env python3
"""Visual judge modes: off (default, no call) | advisory (note only) | block (fails the gate).

Advisory must write JUDGE_NOTE.md next to HANDOFF.md and never touch the gate result, FAILURE.md, the queue
or the locks. The runner's default config never calls the judge, a config that still has the keys of removed features
works, and a prompt file replaces the built-in prompt. No Blender, no network: judge_building is replaced by a stub.
    python tests/test_judge_mode.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import factory_runner as fr  # noqa: E402
import repair_loop as rl  # noqa: E402
import visual_judge as vj  # noqa: E402

CALLS = []


def fake_building(bdir, url, model="qa-judge", max_fail_ratio=0.34, timeout=120, **kw):
    CALLS.append(url)
    frames = [{"frame": "gate_judge/sbs_01.jpg", "ok": False, "reason": "misaligned roof line", "delta": None},
              {"frame": "gate_judge/sbs_02.jpg", "ok": True, "reason": "", "delta": None}]
    return {"url": url, "model": model, "max_fail_ratio": max_fail_ratio, "seed": 0, "frames": frames,
            "fails": 1, "total": 2, "ratio": 0.5, "error": None, "ok": False,
            "summary": "visual judge (qa-judge): 1/2 sbs frame(s) FAIL: sbs_01.jpg: misaligned roof line"}


def base_rep():
    return {"ok": True, "missing": [], "warnings": [], "checks": {}}


def test_advisory_never_fails_or_touches_failure_note_or_locks():
    vj.judge_building = fake_building
    with tempfile.TemporaryDirectory() as tmp:
        bdir = Path(tmp) / "b01"
        bdir.mkdir()
        rep = vj.apply_to_report(base_rep(), bdir, "http://judge/v1/chat/completions", mode="advisory")
        assert rep["ok"] is True and rep["missing"] == [], rep
        assert rep["advisory_checks"] == ["visual_judge"] and rep["visual_judge"]["mode"] == "advisory"
        assert any("advisory" in w for w in rep["warnings"])
        note = (bdir / vj.NOTE_FILE).read_text(encoding="utf-8")
        assert "advisory" in note and "misaligned roof line" in note
        assert not [f for f in rl.failures_from_report(rep) if f["source"] == "visual_judge"]
        snap = {"b01_wall": {"location": [0, 0, 0], "mesh_hash": "a"}}
        rl.record(bdir, dict(rep, passed_objects={"b01_wall": ["visual_judge"]}), snapshot=snap,
                  lock_checks=("visual_judge",))
        assert not (bdir / rl.NOTE_FILE).exists(), "advisory must not write FAILURE.md"
        assert rl.load_state(bdir)["locked"] == {}, "advisory checks never lock"


def test_block_fails_and_off_does_not_call():
    vj.judge_building = fake_building
    with tempfile.TemporaryDirectory() as tmp:
        CALLS.clear()
        rep = vj.apply_to_report(base_rep(), tmp, "http://judge", mode="off")
        assert rep == base_rep() and CALLS == []
        rep = vj.apply_to_report(base_rep(), tmp, "http://judge", mode="block")
        assert rep["ok"] is False and rep["missing"] and CALLS == ["http://judge"]
        assert [f for f in rl.failures_from_report(rep) if f["source"] == "visual_judge"]


def test_runner_default_is_off_and_flags_follow_the_mode():
    cfg = {"min_blends": 3, "min_qa_images": 12, "gate": {"visual_judge_url": "http://judge/v1/chat/completions"},
           "_queue": "q.md"}
    assert fr.judge_mode(cfg) == "off", "a URL alone must not switch the judge on"
    assert "--visual-judge-url" not in fr.gate_cmd(cfg, "wiki/b01")
    cfg["gate"]["visual_judge_mode"] = "advisory"
    cmd = fr.gate_cmd(cfg, "wiki/b01")
    assert "--visual-judge-mode advisory" in cmd and "--visual-judge-url" in cmd, cmd
    assert "--visual-judge-max-fail-ratio" not in cmd, "an unset ratio stays the gate's own default"
    assert fr.judge_mode({"gate": {"visual_judge_mode": "block"}}) == "off", "no URL = off"
    tpl = json.loads((ROOT / ".claude/skills/360-build-factory/templates/factory.config.json").read_text("utf-8"))
    assert tpl["gate"]["visual_judge_mode"] == "off"


def test_a_config_with_the_keys_of_removed_features_still_works():
    """A scene keeps its own factory.config.json: a key that nothing reads any more changes nothing."""
    tpl = json.loads((ROOT / ".claude/skills/360-build-factory/templates/factory.config.json").read_text("utf-8"))
    old = json.loads(json.dumps(tpl))
    old["gate"].update(edge_gate_mode="block", card_check="require", card_stage="roof", support_evidence=True)
    old.update(judge_gpu={"enabled": True, "scout": True, "url": "http://judge"}, detail_level="low",
               detail_levels={"low": {"max_tris": 1}}, structure={"review_pause": True})
    with tempfile.TemporaryDirectory() as tmp:
        cmds = []
        for name, doc in (("new", tpl), ("old", old)):
            path = Path(tmp) / f"{name}.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            cfg = fr.load_config(path)
            cmds.append(fr.gate_cmd(cfg, "wiki/b01"))
            seen = {}
            keep, fr.check_building = fr.check_building, lambda *a, **kw: seen.update(kw) or {}
            try:
                fr.gate_check(cfg, Path(tmp))
            finally:
                fr.check_building = keep
            gone = {"edge_gate_mode", "detail_level", "card_check", "card_stage", "support_evidence"}
            assert seen and not gone & set(seen), seen
        flags = ("--edge-gate-mode", "--detail-level", "--card", "--evidence")
        assert cmds[0] == cmds[1] and not any(x in cmds[1] for x in flags), cmds


def test_prompt_file_replaces_the_built_in_prompt():
    old = (vj.SYSTEM, vj.PROMPT)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "prompt.json"
        p.write_text(json.dumps({"system": "SYS X", "prompt": "PROMPT Y"}), encoding="utf-8")
        vj.load_prompt(str(p))
        assert (vj.SYSTEM, vj.PROMPT) == ("SYS X", "PROMPT Y")
        t = Path(tmp) / "prompt.txt"
        t.write_text("PLAIN Z", encoding="utf-8")
        vj.load_prompt(str(t))
        assert vj.PROMPT == "PLAIN Z" and vj.SYSTEM == "SYS X"
    vj.SYSTEM, vj.PROMPT = old


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, exc)
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
