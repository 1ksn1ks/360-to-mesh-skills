# Repository cleanup: remove code no pipeline step uses

Status: implemented in the commit that adds this note
Fix attempts: 0

## 1. Root cause

The repository holds code that no skill calls, next to the code that does. An agent that reads the folder cannot
tell the two apart, and CI pays for both. Measured on `4649966`:

- `udecomp/`, `scripts/` and 17 test files: 44 files, 12,439 lines. No file under `.claude/skills/` imports them.
  Spec 016 replaced this route, and spec 021 covers the curved and thin parts it was last kept for. Its two jobs took
  21m44s and 16m35s (library) and 12m59s (builder) in run 51165971756 ([ci-path-filters.md](ci-path-filters.md)).
- `360-terrain-materials`: colour zones were rejected on 2026-12-14. Only its own self-test ran it.
- `learn.py`, `learn_text.py`, `lessons.py`, `training_log.py`, `parts_library.py`: called only from the old
  one-prompt loop (`factory_runner.py`, `build_one`). In the template's per-stage mode they never ran.
- `site/street_measure.py`: no skill calls it. It was the only user of Open3D in CI.
- `.github/scripts/ci_changes.py` and the `changes` job: existed only to skip the udecomp jobs.
- Two `HANDOFF.md` files inside skill folders: notes of finished work, not templates.
- Spec Kit's `assess` and `bug` extensions: no report of either was ever committed on any branch. They were named in
  `docs/WORKFLOW.md` and the constitution, so they are removed in a commit of their own.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Vulture | [jendrikseipp/vulture](https://github.com/jendrikseipp/vulture) | MIT (LICENSE.txt) | Finds unused Python code. Its README warns that code called only implicitly can be reported as unused | the rule: a name search is not proof, so every removal is followed by the whole test suite; code copied: no |
| actionlint | [rhysd/actionlint](https://github.com/rhysd/actionlint) | MIT (LICENSE.txt) | Static checks of workflow files, including `needs:` | the idea of checking `needs:`; code copied: no |
| Ruff | [astral-sh/ruff](https://github.com/astral-sh/ruff) | MIT (LICENSE) | Linter; F401 and F821 report unused imports and undefined names | already run in CI (`--select F,E9`); catches a use left behind after a removal |

## 3. Method

- List each candidate, search every kept file for its name, and remove it with its tests, CI steps and doc lines.
- Nothing is lost: the annotated tag `archive/udecomp` holds the tree before this change, including everything
  listed above. Restore a folder with `git checkout archive/udecomp -- udecomp scripts`.
- The build path does not change. The one visible difference is in the old one-prompt loop: its prompt no longer
  ends with the lesson block. A leftover `"learn"` block in a scene's own config is ignored.
- `tests/test_ci_workflow.py` replaces the path-filter tests with three general checks: every script CI names exists,
  every test file is run, every `needs:` names a job.
- Known-bad rows of `street-measure.md` leave `tests/known_bad/README.md` because the code they guard is gone, not
  because a rule was relaxed.
- No threshold is added or changed.

Not removed here: `structure_card`, `card_model`, `card_outline`, `card_check`, `kit_checkers`, `roof_kit`, the old
loop, `repair_loop` and `reaudit`. Each has users today and leaves in the same change as its replacement.

## 4. Tests

Known-good (must pass):
- The committed workflow: valid YAML, only existing scripts, every test file run, `main` never cancelled.
- The rest of the suite, unchanged, without the removed code.

Known-bad (must fail; `tests/test_ci_workflow.py`):
- A workflow step that runs a script which is not in the repository.
- A test file that no workflow step runs.
- A job that needs a job which does not exist.

Heavy runs: the full suite on Ubuntu before the merge, including the `--blender` tests. Pass rule: every suite ends
with its own pass line, and no step names a removed file.
