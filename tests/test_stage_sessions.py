#!/usr/bin/env python3
"""Per-stage sessions: fresh session per stage, the factory's checks between stages.

    python tests/test_stage_sessions.py

Fake sessions and fake checks: stages run in order; a failed stage gets a repair session with the failures and
never lets the next stage start; max_attempts counts per stage; the card stage holds until the card is approved;
a rerun resumes at the first stage without a pass; a timeout or a dead LLM stops at that stage. The prompt holds
only the stage's skill sections, the carried-over files, the sbs crop and the critic log. The fit check scores a
metrics.json stamped during this attempt. An earlier all-PASS still passes when model.py and params.json are not
newer than that file. A failing file does not pass just because it exists, and a stale FAIL does not name its
frames on a new attempt. The gate's --require-fit-pass uses the same reader.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"))
import stage_sessions as ss  # noqa: E402

STAGES = [{"name": "card", "checks": ["c"]}, {"name": "shell", "checks": ["c"]}, {"name": "roof", "checks": ["c"]},
          {"name": "final", "checks": ["c"]}]


def fake(fail_plan, outcome=None):
    """fail_plan: {stage: number of failing check runs}; outcome: {stage: 'timeout'|'llm_down'}."""
    calls, left = [], dict(fail_plan)

    def start(stage, i, failures):
        calls.append((stage["name"], tuple(failures or ())))
        return (outcome or {}).get(stage["name"], "ok")

    def check(kind, stage, since):
        n = left.get(stage["name"], 0)
        if n:
            left[stage["name"]] = n - 1
            return False, f"{stage['name']} wrong"
        return True, "ok"
    return calls, start, check


def test_stages_in_order_and_repair_gets_failures():
    with tempfile.TemporaryDirectory() as d:
        calls, start, check = fake({"shell": 1})
        res = ss.run_building(d, STAGES, start, check, 3, log=lambda m: None)
        assert res["status"] == "done", res
        assert [c[0] for c in calls] == ["card", "shell", "shell", "roof", "final"], calls
        assert calls[2][1] == ("shell wrong",), calls                   # the repair session sees the failure
        st = json.loads((Path(d) / ss.STATE_FILE).read_text())["stages"]
        assert st["shell"]["attempts"] == 2 and all(v["passed"] for v in st.values()), st


def test_failed_stage_blocks_the_next_and_attempts_are_per_stage():
    with tempfile.TemporaryDirectory() as d:
        calls, start, check = fake({"shell": 1, "roof": 5})
        res = ss.run_building(d, STAGES, start, check, 2, log=lambda m: None)
        assert res["status"] == "failed" and res["stage"] == "roof" and res["attempts"] == 2, res
        assert [c[0] for c in calls] == ["card", "shell", "shell", "roof", "roof"], calls   # final never starts


def test_card_hold_and_resume():
    with tempfile.TemporaryDirectory() as d:
        calls, start, check = fake({})
        approved = {"v": False}
        hold = lambda: None if approved["v"] else "awaiting review"   # noqa: E731
        res = ss.run_building(d, STAGES, start, check, 2, log=lambda m: None, hold=hold)
        assert res["status"] == "held" and [c[0] for c in calls] == ["card"], (res, calls)
        res = ss.run_building(d, STAGES, start, check, 2, log=lambda m: None, hold=hold)
        assert res["status"] == "held" and [c[0] for c in calls] == ["card"], calls   # passed card not re-run
        approved["v"] = True
        res = ss.run_building(d, STAGES, start, check, 2, log=lambda m: None, hold=hold)
        assert res["status"] == "done" and [c[0] for c in calls] == ["card", "shell", "roof", "final"], calls


def test_timeout_and_llm_down_stop_at_the_stage():
    for out in ("timeout", "llm_down"):
        with tempfile.TemporaryDirectory() as d:
            calls, start, check = fake({}, {"roof": out})
            res = ss.run_building(d, STAGES, start, check, 3, log=lambda m: None)
            assert res["status"] == out and res["stage"] == "roof", res
            assert [c[0] for c in calls] == ["card", "shell", "roof"], calls


def test_prompt_holds_only_its_sections_and_the_carry_over():
    with tempfile.TemporaryDirectory() as d:
        b = Path(d) / "wiki" / "b01"
        (b / "qa").mkdir(parents=True)
        (b / "HANDOFF.md").write_text("x")
        (b / "structure.json").write_text("{}")
        (b / "qa" / "sbs_front.jpg").write_bytes(b"x")
        w = Path(d) / "work" / "planefit" / "b01"
        w.mkdir(parents=True)
        (w / "metrics.json").write_text(json.dumps({"f1": {"pass": True}}))
        (w / "fit.log").write_text("log")
        shell = next(s for s in ss.DEFAULT_STAGES if s["name"] == "shell")
        p = ss.stage_prompt("HEADER", shell, 2, 7, b, ["run X"], failures=["fit: 1/3 frames FAIL"])
        assert "## 4. Parametric outline fit" in p and "## 1. Point-cloud cross-sections FIRST" not in p, p[:400]
        assert "## 0. Inputs" not in p and "## Scripts" not in p
        for want in ("HANDOFF.md", "structure.json", "sbs_front.jpg", "fit.log", "REPAIR", "fit: 1/3 frames FAIL",
                     "run X", "STAGE shell (2/7)"):
            assert want in p, want
        for st in ss.DEFAULT_STAGES:                                   # every built-in section exists
            for spec in st["skills"]:
                assert not ss.skill_section(spec).startswith("("), spec


def test_fit_result_needs_a_fresh_passing_result():
    with tempfile.TemporaryDirectory() as d:
        b = Path(d) / "wiki" / "b01"
        b.mkdir(parents=True)
        ok, line = ss.fit_result(b)
        assert not ok and "no outline-fit metrics" in line
        w = Path(d) / "work" / "planefit" / "b01"
        w.mkdir(parents=True)
        m = w / "metrics.json"
        m.write_text(json.dumps({"f1": {"pass": True}, "f2": {"pass": False}}))
        ok, line = ss.fit_result(b)
        assert not ok and "1/2 frames FAIL" in line and "f2" in line, line
        both = {"f1": {"pass": True}, "f2": {"pass": True}}
        m.write_text(json.dumps(both))                       # every frame passes, but nobody ran the displaced copies
        ok, line = ss.fit_result(b)
        assert not ok and "displaced-copy test not run" in line, line
        m.write_text(json.dumps(dict(both, _displaced={"all": {"score": 3.0, "copies": 3.1, "p": 0.4, "n": 50}})))
        ok, line = ss.fit_result(b)
        assert not ok and "p 0.4 > 0.05" in line, line
        m.write_text(json.dumps(dict(both, _displaced={"all": {"score": 1.0, "copies": 3.0, "p": 0.01, "n": 50}})))
        assert ss.fit_result(b)[0]
        old = time.time() - 3600
        os.utime(m, (old, old))
        ok, line = ss.fit_result(b, since=time.time() - 60)
        assert ok and "PASS" in line, line          # outline files unchanged: an earlier PASS still counts


def test_gate_require_fit_pass_and_config():
    import artifact_gate as ag
    import factory_runner as fr
    with tempfile.TemporaryDirectory() as d:
        b = Path(d) / "wiki" / "b01"
        b.mkdir(parents=True)
        rep = ag.check_building(b, require_fit_pass=True)
        assert rep["checks"]["fit_pass"] is False and any("metrics" in m for m in rep["missing"]), rep["missing"]
        rep = ag.check_building(b)
        assert rep["checks"]["fit_pass"] is None
    g = {"min_blends": 3, "min_qa_images": 12, "_queue": "q.md", "gate": {"require_fit_pass": True}}
    assert "--require-fit-pass" in fr.gate_cmd(g, "wiki/b01")
    assert not ss.enabled({}) and ss.enabled({"sessions": {"per_stage": True}})
    tpl = json.loads((ROOT / ".claude/skills/360-build-factory/templates/factory.config.json").read_text(encoding="utf-8"))
    assert tpl["sessions"]["per_stage"] is True and tpl["gate"]["require_fit_pass"] is True
    assert tpl["sessions"]["building_timeout_sec"] == ss.BUILDING_BUDGET_SEC
    assert ss.stages_of(tpl) == ss.DEFAULT_STAGES


def test_model_load_failure_stops_the_stage_without_repair():
    """Known-bad: a check that could not run because a model did not load came back False, so the stage opened a
    repair session and counted an attempt against the building. ok None is an infra_error: the stage stops at once,
    no repair session, no attempt counted (docs/research/model-load-infra-error.md)."""
    with tempfile.TemporaryDirectory() as d:
        calls = []

        def start(stage, i, failures):
            calls.append((stage["name"], tuple(failures or ())))
            return "ok"

        def check(kind, stage, since):
            if stage["name"] == "shell":
                return None, "infra_error: photo coverage not run: raw/frames.json is there but no point cloud"
            return True, "ok"
        res = ss.run_building(d, STAGES, start, check, 3, log=lambda m: None)
        assert res["status"] == "infra_error" and res["stage"] == "shell" and res["attempts"] == 0, res
        assert [c[0] for c in calls] == ["card", "shell"] and calls[1][1] == (), calls      # no repair session
        st = json.loads((Path(d) / ss.STATE_FILE).read_text())["stages"]
        assert st["shell"]["result"] == "infra_error" and not st["shell"]["passed"], st
    with tempfile.TemporaryDirectory() as d:                     # the gate kind reads the report's infra_errors
        rep = {"ok": False, "missing": ["infra_error: visual judge unreachable"], "infra_errors": ["judge model"]}
        run = ss.make_checker(d, None, {"gate": {}, "_gate_check": lambda b: rep})
        ok, line = run("gate", {}, 0)
        assert ok is None and line.startswith("infra_error:"), (ok, line)
        rep.pop("infra_errors")
        assert run("gate", {}, 0)[0] is False


def test_checker_kinds():
    import artifact_gate as ag
    with tempfile.TemporaryDirectory() as d:
        run = ss.make_checker(d, ag, {"gate": {}})
        ok, line = run("card", {}, 0)
        assert not ok and "no structure.json" in line
        Path(d, "structure.json").write_text(json.dumps({"schema": "structure-card/1", "parts": [{}]}))
        assert run("card", {}, 0)[0]
        assert not run("mesh", {}, 0)[0]                                # no .blend saved
        ok, line = run("nonsense", {}, 0)
        assert not ok and "unknown check kind" in line


# ----------------------------------------------------------------------------- spec 016 sections per stage role
# docs/research/stage-sessions-universal-method.md. The stage lists as they were on main c9cb388: not one of their
# prompts held the universal method, the per-part fit or the review checks (measured; real known-bad).
C9CB388_STAGES = [
    {"name": "card", "checks": ["card"], "skills": [
        "360-outline-fit#1. Point-cloud cross-sections FIRST", "360-outline-fit#2. Per-building local ground plane",
        "360-outline-fit#3. Compass & neighbor check (before building)", "360-outline-fit#1b. Structure card BEFORE model.py"]},
    {"name": "shell", "checks": ["fit", "mesh", "card:shell", "edges"], "skills": [
        "360-outline-fit#4. Parametric outline fit", "360-outline-fit#5. Critic pass (after the numbers pass)",
        "360-staged-modelling#The 6 stages (strict order)"]},
    {"name": "infill", "checks": ["mesh", "edges"],
     "skills": ["360-metric-grid", "360-staged-modelling#The 6 stages (strict order)"]},
    {"name": "roof", "checks": ["fit", "mesh", "card:roof", "edges"], "skills": [
        "360-staged-modelling#The 6 stages (strict order)", "360-staged-modelling#Symmetry and shared parts"]},
    {"name": "ends", "checks": ["mesh", "edges"], "skills": ["360-staged-modelling#The 6 stages (strict order)"]},
    {"name": "attachments", "checks": ["mesh", "edges"], "skills": [
        "360-staged-modelling#The 6 stages (strict order)", "360-staged-modelling#Materials: measured sRGB, stored linear"]},
    {"name": "final", "checks": ["gate"], "skills": ["360-visual-qa"]},
]
BUILD_KINDS = {"shell": "Main volumes", "infill": "Openings and recesses", "roof": "Covers and caps",
               "ends": "Secondary volumes", "attachments": "Attachments and thin parts"}
BUILDING_ONLY_WORDS = ("facade", "gutter", "downpipe", "lean-to", "porch", "railing", "wall grid")


def _bare_dir():
    d = Path(tempfile.mkdtemp()) / "wiki" / "x01"
    (d / "qa").mkdir(parents=True)
    return d


def test_every_stage_prompt_holds_the_sections_its_role_needs():
    """Known-good: each default stage prompt holds the full text of every required section, resolved."""
    b = _bare_dir()
    roles = {}
    for i, st in enumerate(ss.DEFAULT_STAGES, 1):
        p = ss.stage_prompt("H", st, i, len(ss.DEFAULT_STAGES), b, [])
        assert ss.missing_sections(st, p) == [], (st["name"], ss.missing_sections(st, p))
        for spec in ss.required_sections(st):
            assert ss.skill_section(spec) in p, (st["name"], spec)
        assert "no section '" not in p and "no SKILL.md" not in p, st["name"]
        assert ss.stage_role(dict(st, role=None)) == st["role"], st["name"]     # the checks agree with the role
        roles[st["name"]] = st["role"]
    assert roles == {"card": "inventory", "shell": "build", "infill": "build", "roof": "build", "ends": "build",
                     "attachments": "build", "final": "review"}, roles
    assert ss.PER_PART_FIT in ss.REQUIRED_SECTIONS["build"] and set(ss.REVIEW) <= set(ss.REQUIRED_SECTIONS["review"])
    final = next(s for s in ss.DEFAULT_STAGES if s["name"] == "final")
    assert "## Mandatory views" in ss.stage_prompt("H", final, 7, 7, b, [])


def test_goals_use_the_general_wording():
    """Known-good: stage 0 writes PARTS.md, the card only for roofed volumes; each build stage names its kind."""
    by = {s["name"]: s for s in ss.DEFAULT_STAGES}
    assert "PARTS.md" in by["card"]["goal"] and "roofed volumes" in by["card"]["goal"]
    for name, kind in BUILD_KINDS.items():
        g = by[name]["goal"]
        assert kind in g and "PARTS.md rows of this kind" in g, (name, g)
    assert "PARTS.md" in by["final"]["goal"] and "Walk-around" in by["final"]["goal"]
    for st in ss.DEFAULT_STAGES:
        low = st["goal"].lower()
        assert not [w for w in BUILDING_ONLY_WORDS if w in low], (st["name"], st["goal"])
    assert [s["name"] for s in ss.DEFAULT_STAGES] == [n for n, _t in ss.STAGE_MAX_TENTHS]   # resume keys unchanged


def test_config_stage_without_the_sections_still_gets_them_once():
    """Known-good: an older config stage with none of the sections gets every required one in its prompt, once."""
    b = _bare_dir()
    st = {"name": "custom", "checks": ["mesh"], "skills": ["360-metric-grid", ss.REVIEW[0]]}
    assert ss.stage_role(st) == "build"
    assert ss.missing_sections(st) == [s for s in ss.REQUIRED_SECTIONS["build"] if s != ss.REVIEW[0]]
    p = ss.stage_prompt("H", st, 1, 1, b, [])
    assert ss.missing_sections(dict(st, skills=ss.prompt_sections(st)), p) == []
    for spec in ss.required_sections(st):
        assert p.count(ss.skill_section(spec).splitlines()[0]) == 1, spec
    assert p.index("# 360-metric-grid") < p.index("## Universal method"), "own sections first"


def test_known_bad_c9cb388_stages_miss_the_new_sections():
    """Known-bad (real, main c9cb388): the stage lists before this change carried none of the new sections; the
    final stage's bare 360-visual-qa summary stops at the two-question rule, before the review checks."""
    for st in C9CB388_STAGES:
        old_prompt = "\n\n".join(ss.skill_section(s) for s in st["skills"])
        miss = ss.missing_sections(st, old_prompt)
        assert miss == list(ss.required_sections(st)), (st["name"], miss)
        assert ss.UNIVERSAL in miss
    final = C9CB388_STAGES[-1]
    assert set(ss.REVIEW) <= set(ss.missing_sections(final)), ss.missing_sections(final)


def test_known_bad_one_section_left_out_is_named():
    """Known-bad: drop one required section from a stage list, or cut its text from the prompt: it is named."""
    b = _bare_dir()
    for i, st in enumerate(ss.DEFAULT_STAGES, 1):
        p = ss.stage_prompt("H", st, i, 7, b, [])
        for spec in ss.required_sections(st):
            dropped = dict(st, skills=[s for s in st["skills"] if s != spec])
            assert ss.missing_sections(dropped) == [spec], (st["name"], spec)
            cut = p.replace(ss.skill_section(spec), "")
            assert spec in ss.missing_sections(st, cut), (st["name"], spec)


def test_known_bad_renamed_heading_is_missing():
    """Known-bad: a required heading renamed in a SKILL.md is reported missing, not passed as '(no section)'."""
    import shutil
    with tempfile.TemporaryDirectory() as d:
        for name in ("360-staged-modelling", "360-outline-fit", "360-visual-qa", "360-metric-grid"):
            (Path(d) / name).mkdir()
            shutil.copy(ss.SKILLS / name / "SKILL.md", Path(d) / name / "SKILL.md")
        final = next(s for s in ss.DEFAULT_STAGES if s["name"] == "final")
        assert ss.missing_sections(final, skills_dir=d) == []
        qa = Path(d) / "360-visual-qa" / "SKILL.md"
        qa.write_text(qa.read_text(encoding="utf-8").replace("## Close-up rule for every part", "## Close-ups"),
                      encoding="utf-8")
        assert ss.missing_sections(final, skills_dir=d) == ["360-visual-qa#Close-up rule for every part"]


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:600])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
