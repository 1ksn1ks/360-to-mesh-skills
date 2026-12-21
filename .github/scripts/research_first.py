#!/usr/bin/env python3
"""research_first.py - fail a change to code under .claude/skills/, tests/ or udecomp/ that has no research note.

    python .github/scripts/research_first.py --base SHA [--head SHA]
    python .github/scripts/research_first.py --self-test

Rule (AGENTS.md, "Research first"): when any .py file under .claude/skills/, tests/ or udecomp/ is added, modified, deleted or
renamed between BASE and HEAD, the same range must add or modify a file under docs/research/. TEMPLATE.md does not
count. The diff is the merge-base diff (BASE...HEAD), so a PR is compared with the commit it branched from. A BASE
that is empty or all zeros (a new branch) falls back to the merge base with origin/main. Stdlib only.
"""
import argparse
import subprocess
import sys

CODE_DIRS = (".claude/skills/", "tests/", "udecomp/")
RESEARCH_DIR = "docs/research/"
NOT_A_NOTE = {"docs/research/TEMPLATE.md"}


def code_paths(paths):
    return sorted(p for p in paths if p.endswith(".py") and p.startswith(CODE_DIRS))


def note_paths(paths):
    return sorted(p for p in paths if p.startswith(RESEARCH_DIR) and p not in NOT_A_NOTE)


def verdict(changed, notes_changed):
    """changed: every path in the range (any change). notes_changed: paths added or modified (not deleted).
    -> (ok, message)."""
    code = code_paths(changed)
    if not code:
        return True, "no .py change under .claude/skills/, tests/ or udecomp/"
    notes = note_paths(notes_changed)
    if notes:
        return True, f"{len(code)} code file(s) changed with research note(s): {', '.join(notes)}"
    return False, ("code changed without a research note. Add or update docs/research/<topic>.md "
                   "(copy docs/research/TEMPLATE.md; AGENTS.md, 'Research first'). Code files:\n  "
                   + "\n  ".join(code))


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def diff_names(base, head, flt):
    out = git("diff", "--name-only", "--no-renames", f"--diff-filter={flt}", f"{base}...{head}")
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def resolve_base(base, head):
    if base and base.strip("0"):
        return base
    try:
        return git("merge-base", "origin/main", head).strip()
    except subprocess.CalledProcessError:
        return ""


def self_test():
    """known-good and known-bad ranges for the rule itself."""
    cases = [  # (changed, added or modified, expected ok)
        (["README.md"], ["README.md"], True),                                                   # docs only
        ([".claude/skills/a/scripts/x.py", "docs/research/x.md"],
         [".claude/skills/a/scripts/x.py", "docs/research/x.md"], True),                        # code + new note
        (["tests/test_x.py", "docs/research/old.md"], ["tests/test_x.py", "docs/research/old.md"], True),
        ([".claude/skills/a/SKILL.md"], [".claude/skills/a/SKILL.md"], True),                   # not .py
        (["examples/run.py"], ["examples/run.py"], True),                                       # outside the dirs
        ([".claude/skills/a/scripts/x.py"], [".claude/skills/a/scripts/x.py"], False),          # code, no note
        (["tests/test_x.py", "docs/research/TEMPLATE.md"],
         ["tests/test_x.py", "docs/research/TEMPLATE.md"], False),                              # template only
        (["tests/test_x.py", "docs/research/gone.md"], [], False),                              # note deleted
        (["tests/old_test.py"], [], False),                                                     # code deleted
        (["udecomp/kinematic.py"], ["udecomp/kinematic.py"], False),                            # library, no note
        (["udecomp/kinematic.py", "docs/research/x.md"], ["udecomp/kinematic.py", "docs/research/x.md"], True),
    ]
    bad = 0
    for changed, am, want in cases:
        ok, _ = verdict(changed, am)
        if ok != want:
            bad += 1
            print("FAIL", changed, "->", ok, "want", want)
    print("self-test:", "ALL PASSED" if not bad else f"{bad} FAILED")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    base = resolve_base(a.base, a.head)
    if not base:
        print("research-first: no base commit to compare with; nothing checked")
        return 0
    try:
        changed = diff_names(base, a.head, "ACDMRT")
    except subprocess.CalledProcessError:          # base not in this clone (a force push): check the last commit
        print(f"research-first: base {base[:12]} not found; checking {a.head}^ only")
        base = f"{a.head}^"
        changed = diff_names(base, a.head, "ACDMRT")
    notes = diff_names(base, a.head, "AM")
    ok, msg = verdict(changed, notes)
    print(f"research-first ({base[:12]}...{a.head}): {'ok' if ok else 'FAIL'}: {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
