#!/usr/bin/env python3
"""ci_changes.py - which optional CI jobs a push or pull request needs (docs/research/ci-path-filters.md).

    ci_changes.py --event push|pull_request|workflow_dispatch --ref REF [--before SHA] [--base SHA] --head SHA
                  [--main-ref origin/main] [--workflow .github/workflows/ci.yml]

Prints `udecomp=true|false` and `udecomp_blender=true|false` (for $GITHUB_OUTPUT) and the reason on stderr.
Native git diff, stdlib only, no third-party action:
  workflow_dispatch               everything runs
  pull_request                    git diff base...head (three-dot, as GitHub's PR diff)
  push to main                    git diff before..head; before all zeros, empty or unknown -> everything runs
  push to another branch          git diff merge-base(main-ref, head)..head: the whole branch, so a new branch
                                  (before = zeros) works and a later docs-only push cannot hide an earlier change
  any git error or unknown event  everything runs
Groups (path prefixes):
  udecomp          udecomp/, tests/test_udecomp, tests/udecomp_testlib.py, scripts/udecomp_, the workflow, this
                   script, and every tests/*.py that a step of the `udecomp` or `udecomp-build` job runs (read from
                   the workflow, so a new step's test triggers its job without editing this file)
  udecomp_blender  udecomp + the mesh_check.py that the Blender udecomp step runs on the saved file
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ZERO_SHA = "0" * 40
WORKFLOW = ".github/workflows/ci.yml"
SELF = ".github/scripts/ci_changes.py"
UDECOMP_JOBS = ("udecomp", "udecomp-build")
UDECOMP_STATIC = ("udecomp/", "tests/test_udecomp", "tests/udecomp_testlib.py", "scripts/udecomp_", WORKFLOW, SELF)
BLENDER_EXTRA = (".claude/skills/360-staged-modelling/scripts/mesh_check.py",)


def job_block(text, job):
    """the lines of one top-level job (2-space indent) of a workflow, without a YAML parser."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.rstrip() == f"  {job}:"), None)
    if start is None:
        return ""
    end = next((j for j in range(start + 1, len(lines)) if re.match(r"^  [A-Za-z0-9_-]+:\s*$", lines[j])), len(lines))
    return "\n".join(lines[start:end])


def job_tests(text, jobs=UDECOMP_JOBS):
    """tests/*.py that the steps of these jobs run."""
    found = set()
    for job in jobs:
        found |= set(re.findall(r"python3?\s+(tests/[\w./-]+\.py)", job_block(text, job)))
    return sorted(found)


def groups(workflow_text):
    ud = tuple(UDECOMP_STATIC) + tuple(job_tests(workflow_text))
    return {"udecomp": ud, "udecomp_blender": ud + BLENDER_EXTRA}


def decide(files, grp):
    """{group: bool}; files None = unknown -> every group runs."""
    if files is None:
        return {g: True for g in grp}
    return {g: any(f.startswith(p) for f in files for p in pats) for g, pats in grp.items()}


def _git(args, cwd):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:200]}")
    return r.stdout


def _is_commit(sha, cwd):
    if not sha or sha == ZERO_SHA:
        return False
    try:
        _git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd)
        return True
    except RuntimeError:
        return False


def _diff(a, b, cwd, three_dot=False):
    spec = f"{a}...{b}" if three_dot else f"{a}..{b}"
    return [ln for ln in _git(["diff", "--name-only", "--no-renames", spec], cwd).splitlines() if ln.strip()]


def changed_files(event, ref, before, base, head, cwd=".", main_ref="origin/main"):
    """-> (files or None, reason). None = run everything."""
    try:
        if event == "workflow_dispatch":
            return None, "workflow_dispatch: everything runs"
        if event == "pull_request":
            if not _is_commit(base, cwd):
                return None, f"pull_request without a known base ({base or 'empty'}): everything runs"
            return _diff(base, head, cwd, three_dot=True), f"pull_request: {base[:12]}...{head[:12]}"
        if event != "push":
            return None, f"event {event or 'empty'}: everything runs"
        if ref == "refs/heads/main":
            if not _is_commit(before, cwd):
                return None, f"push to main, before {before or 'empty'} is not a known commit: everything runs"
            return _diff(before, head, cwd), f"push to main: {before[:12]}..{head[:12]}"
        if _is_commit(main_ref, cwd):
            mb = _git(["merge-base", main_ref, head], cwd).strip()
            return _diff(mb, head, cwd), f"push to {ref}: whole branch since merge-base {mb[:12]} with {main_ref}"
        if _is_commit(before, cwd):
            return _diff(before, head, cwd), f"push to {ref}: no {main_ref}, {before[:12]}..{head[:12]}"
        return None, f"push to {ref}: no {main_ref} and no known before: everything runs"
    except RuntimeError as exc:
        return None, f"git error ({exc}): everything runs"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--event", default="")
    ap.add_argument("--ref", default="")
    ap.add_argument("--before", default="")
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--main-ref", default="origin/main")
    ap.add_argument("--workflow", default=WORKFLOW)
    ap.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    try:
        text = Path(a.repo, a.workflow).read_text(encoding="utf-8")
    except OSError:
        text = ""
    files, why = changed_files(a.event, a.ref, a.before, a.base, a.head, a.repo, a.main_ref)
    out = decide(files, groups(text))
    print(f"ci_changes: {why}; {len(files) if files is not None else 'all'} file(s)", file=sys.stderr)
    for g, v in out.items():
        print(f"{g}={'true' if v else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
