#!/usr/bin/env python3
"""CI workflow: YAML syntax, concurrency, and that CI and the files on disk agree (docs/research/repo-cleanup.md).

    python tests/test_ci_workflow.py            # REQUIRE_YAML=1 makes a missing PyYAML a failure (CI sets it)

Known-good: the committed workflow. Known-bad: a step that runs a script which is not in the repository, a test
file that no step runs, and a job that needs a job which does not exist. Stdlib + PyYAML.
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "ci.yml"
TEXT = WF.read_text(encoding="utf-8")
SCRIPT = re.compile(r"(?<![\w$/.-])((?:\.claude|\.github|tests|examples)/[\w./-]+\.py)\b")


def missing_scripts(text, root=ROOT):
    """Repository scripts the workflow names that are not on disk."""
    return sorted(p for p in set(SCRIPT.findall(text)) if not (Path(root) / p).is_file())


def tests_not_run(text, names):
    """Test files that no step names."""
    ran = set(SCRIPT.findall(text))
    return sorted(n for n in names if f"tests/{n}" not in ran)


def unknown_needs(jobs):
    out = []
    for name, job in jobs.items():
        needs = job.get("needs") or []
        out += [(name, n) for n in ([needs] if isinstance(needs, str) else needs) if n not in jobs]
    return out


def workflow():
    try:
        import yaml
    except ImportError:
        if os.environ.get("REQUIRE_YAML") == "1":
            raise AssertionError("PyYAML is required here (pip install pyyaml)")
        print("        (PyYAML not installed: syntax check skipped)")
        return None
    return yaml.safe_load(TEXT)


def test_yaml_syntax_and_structure():
    wf = workflow()
    if wf is None:
        return
    on = wf.get("on", wf.get(True))                       # PyYAML reads the key `on` as True
    assert set(on) == {"push", "pull_request", "workflow_dispatch"}, on
    conc = wf["concurrency"]                              # main: one group per run, never cancelled
    assert "github.run_id" in conc["group"] and "refs/heads/main" in conc["group"], conc
    assert conc["cancel-in-progress"].replace(" ", "") == "${{github.ref!='refs/heads/main'}}", conc
    jobs = wf["jobs"]
    assert set(jobs) >= {"research-first", "checks", "georef", "georef-colmap4", "claims-windows", "blender"}, set(jobs)
    assert not unknown_needs(jobs), unknown_needs(jobs)
    assert not [n for n, j in jobs.items() if "if" in j], "no job is skipped"
    uses = [s.get("uses", "") for j in jobs.values() for s in j.get("steps", [])]
    assert not [u for u in uses if u and not u.startswith("actions/")], "no third-party actions"


def test_every_script_ci_runs_exists():
    assert len(SCRIPT.findall(TEXT)) >= 30, "the pattern no longer reads the workflow"
    assert not missing_scripts(TEXT), missing_scripts(TEXT)


def test_ci_runs_every_test_file():
    names = [p.name for p in (ROOT / "tests").glob("test_*.py")]
    assert names and not tests_not_run(TEXT, names), tests_not_run(TEXT, names)


def test_known_bad_step_runs_a_removed_script():
    bad = TEXT + "\n      - run: python tests/test_no_such_file.py\n"
    assert missing_scripts(bad) == ["tests/test_no_such_file.py"], missing_scripts(bad)


def test_known_bad_test_file_nobody_runs():
    assert tests_not_run(TEXT, ["test_ci_workflow.py", "test_forgotten.py"]) == ["test_forgotten.py"]


def test_known_bad_job_needs_a_removed_job():
    jobs = {"a": {}, "b": {"needs": "changes"}, "c": {"needs": ["a", "gone"]}}
    assert unknown_needs(jobs) == [("b", "changes"), ("c", "gone")], unknown_needs(jobs)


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
