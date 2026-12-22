#!/usr/bin/env python3
"""CI workflow: YAML syntax, concurrency, and the udecomp path filter (docs/research/ci-path-filters.md).

    python tests/test_ci_workflow.py            # REQUIRE_YAML=1 makes a missing PyYAML a failure (CI sets it)

Known-good: a change under .claude/skills/, docs/ or a non-udecomp test skips the udecomp jobs, also on a new branch
whose `before` is all zeros. Known-bad / trigger: udecomp/, tests/test_udecomp_cli.py, the workflow, a test the
udecomp job runs, scripts/udecomp_*; dispatch, an unknown base and a git error run everything; a later docs-only
push on a branch that changed udecomp/ still runs udecomp. Real git repositories in a temp folder; stdlib + PyYAML.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "ci.yml"
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import ci_changes as cc  # noqa: E402

TEXT = WF.read_text(encoding="utf-8")
GROUPS = cc.groups(TEXT)
ALWAYS = ("research-first", "checks", "georef", "georef-colmap4", "claims-windows")


def run_for(files):
    return cc.decide(files, GROUPS)


# ----------------------------------------------------------------------------- workflow file
def test_yaml_syntax_and_structure():
    try:
        import yaml
    except ImportError:
        if os.environ.get("REQUIRE_YAML") == "1":
            raise AssertionError("PyYAML is required here (pip install pyyaml)")
        print("        (PyYAML not installed: syntax check skipped)")
        return
    wf = yaml.safe_load(TEXT)
    on = wf.get("on", wf.get(True))                       # PyYAML reads the key `on` as True
    assert set(on) == {"push", "pull_request", "workflow_dispatch"}, on
    conc = wf["concurrency"]
    assert "github.run_id" in conc["group"] and "refs/heads/main" in conc["group"], conc
    assert conc["cancel-in-progress"].replace(" ", "") == "${{github.ref!='refs/heads/main'}}", conc
    jobs = wf["jobs"]
    for name in ("udecomp", "udecomp-build"):
        j = jobs[name]
        assert j["needs"] == "changes", (name, j.get("needs"))
        cond = j["if"]
        for part in ("!cancelled()", "workflow_dispatch", "needs.changes.result != 'success'",
                     "needs.changes.outputs.udecomp != 'false'"):
            assert part in cond, (name, part, cond)
    for name in ALWAYS:                                   # never skipped, never wait for the changes job
        assert "if" not in jobs[name] and "needs" not in jobs[name], name
    bl = jobs["blender"]
    assert bl["needs"] == "changes" and bl["if"].replace(" ", "") == "${{!cancelled()}}", bl.get("if")
    gated = [s for s in bl["steps"] if "udecomp_blender" in str(s.get("if", ""))]
    assert len(gated) == 1 and "test_udecomp_blender.py" in gated[0]["run"], gated
    assert "needs.changes.result != 'success'" in gated[0]["if"]
    others = [s.get("name") for s in bl["steps"] if "needs.changes" in str(s.get("if", "")) and s not in gated]
    assert not others, others
    ch = jobs["changes"]
    assert ch["steps"][0]["with"]["fetch-depth"] == 0
    assert "ci_changes.py" in ch["steps"][1]["run"] and "GITHUB_OUTPUT" in ch["steps"][1]["run"]
    assert set(ch["outputs"]) == {"udecomp", "udecomp_blender"}
    uses = [s.get("uses", "") for j in jobs.values() for s in j.get("steps", [])]
    assert not [u for u in uses if u and not u.startswith("actions/")], "no third-party actions"


def test_groups_read_the_udecomp_jobs():
    tests = cc.job_tests(TEXT)
    assert "tests/test_mdl.py" in tests and "tests/test_udecomp_build.py" in tests, tests
    assert "tests/test_parts_gate.py" not in tests and "tests/test_udecomp_blender.py" not in tests, tests
    assert len(tests) >= 14, tests


# ----------------------------------------------------------------------------- path logic
def test_known_good_skips_udecomp():
    for files in ([".claude/skills/360-build-factory/scripts/parts_gate.py"],
                  [".claude/skills/360-visual-qa/SKILL.md", "docs/research/x.md"],
                  ["tests/test_parts_gate.py", "docs/SETTINGS_AND_EXPERIMENTS_LOG.md"], []):
        assert run_for(files) == {"udecomp": False, "udecomp_blender": False}, files


def test_trigger_cases_run_udecomp():
    for f in ("udecomp/fit.py", "tests/test_udecomp_cli.py", ".github/workflows/ci.yml", "tests/test_mdl.py",
              "tests/udecomp_testlib.py", "scripts/udecomp_to_blend.py", ".github/scripts/ci_changes.py"):
        assert run_for([".claude/skills/a.py", f]) == {"udecomp": True, "udecomp_blender": True}, f
    mc = ".claude/skills/360-staged-modelling/scripts/mesh_check.py"
    assert run_for([mc]) == {"udecomp": False, "udecomp_blender": True}
    assert run_for(None) == {"udecomp": True, "udecomp_blender": True}


# ----------------------------------------------------------------------------- real git ranges
def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def commit(cwd, path, text="x"):
    p = Path(cwd) / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + str(len(list(Path(cwd).rglob("*")))), encoding="utf-8")
    git(cwd, "add", "-A")
    git(cwd, "commit", "-q", "-m", path)
    return git(cwd, "rev-parse", "HEAD")


def repo():
    d = tempfile.mkdtemp()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "ci@example.invalid")
    git(d, "config", "user.name", "ci")
    git(d, "config", "commit.gpgsign", "false")
    base = commit(d, "README.md")
    git(d, "update-ref", "refs/remotes/origin/main", base)
    return d, base


def decide_push(d, ref, before, head):
    files, why = cc.changed_files("push", ref, before, "", head, d)
    return cc.decide(files, GROUPS)["udecomp"], why


def test_new_branch_with_zero_before():
    d, _base = repo()
    git(d, "checkout", "-q", "-b", "feat")
    head = commit(d, ".claude/skills/x/SKILL.md")
    ud, why = decide_push(d, "refs/heads/feat", cc.ZERO_SHA, head)
    assert ud is False and "merge-base" in why, why                    # known-good: skills only
    head2 = commit(d, "udecomp/core.py")
    assert decide_push(d, "refs/heads/feat", cc.ZERO_SHA, head2)[0] is True


def test_later_docs_push_keeps_an_earlier_udecomp_change():
    d, _base = repo()
    git(d, "checkout", "-q", "-b", "feat")
    first = commit(d, "udecomp/core.py")
    second = commit(d, "docs/notes.md")
    ud, why = decide_push(d, "refs/heads/feat", first, second)         # this push alone touched only docs
    assert ud is True, why


def test_main_push_ranges():
    d, base = repo()
    head = commit(d, "docs/a.md")
    assert decide_push(d, "refs/heads/main", base, head)[0] is False
    head2 = commit(d, "tests/test_udecomp_cli.py")
    assert decide_push(d, "refs/heads/main", head, head2)[0] is True
    for before in (cc.ZERO_SHA, "", "1234567890abcdef1234567890abcdef12345678"):
        ud, why = decide_push(d, "refs/heads/main", before, head)
        assert ud is True and "everything runs" in why, (before, why)


def test_pull_request_three_dot_and_dispatch():
    d, base = repo()
    git(d, "checkout", "-q", "-b", "feat")
    head = commit(d, ".claude/skills/y.py")
    git(d, "checkout", "-q", "main")
    commit(d, "udecomp/moved_on_main.py")                              # main moved on: three-dot ignores it
    files, why = cc.changed_files("pull_request", "refs/pull/1/merge", "", base, head, d)
    assert files == [".claude/skills/y.py"] and "..." in why, (files, why)
    git(d, "update-ref", "refs/remotes/origin/main", git(d, "rev-parse", "main"))
    files, _why = cc.changed_files("pull_request", "refs/pull/1/merge", "", git(d, "rev-parse", "main"), head, d)
    assert cc.decide(files, GROUPS)["udecomp"] is False, files
    assert cc.changed_files("workflow_dispatch", "refs/heads/feat", "", "", head, d)[0] is None
    assert cc.changed_files("pull_request", "refs/pull/1/merge", "", cc.ZERO_SHA, head, d)[0] is None


def test_git_error_runs_everything():
    d = tempfile.mkdtemp()                                             # not a repository
    files, why = cc.changed_files("push", "refs/heads/feat", "", "", "HEAD", d)
    assert files is None and "everything runs" in why, why


def test_cli_writes_outputs():
    d, _base = repo()
    git(d, "checkout", "-q", "-b", "feat")
    head = commit(d, "docs/x.md")
    wf = Path(d) / ".github" / "workflows" / "ci.yml"
    wf.parent.mkdir(parents=True)
    wf.write_text(TEXT, encoding="utf-8")                              # untracked here: not in the diff
    r = subprocess.run([sys.executable, str(ROOT / ".github/scripts/ci_changes.py"), "--event", "push", "--ref",
                        "refs/heads/feat", "--before", cc.ZERO_SHA, "--head", head, "--repo", d],
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.split() == ["udecomp=false", "udecomp_blender=false"], (r.stdout, r.stderr)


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
