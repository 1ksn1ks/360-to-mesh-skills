# CI path filters: run the udecomp jobs only when udecomp changes

Status: method chosen
Fix attempts: 0

## 1. Root cause

**What is slow (measured).** Run 51165971756 (spec 018, a change under `.claude/skills/` and `tests/` only), job
times from the Actions jobs API (`completed_at - started_at`):

| job | time | touched by that change? |
|---|---|---|
| universal decomposition library (Python 3.12) | 21m44s | no |
| universal decomposition library (Python 3.10) | 16m35s | no |
| udecomp watertight builder and CLI | 12m59s | no |
| Blender 4.2 LTS | 4m48s, of which the "udecomp build -> .blend" step is 81 s | no (that step) |
| compile, lint, gate (checks) | 4m18s | yes |
| georeference, rig (COLMAP 4.2.1) | 1m30s | no |
| georeference (COLMAP 3.9) | 1m06s | no |
| swarm safety on Windows | 0m49s | no |
| research note gate | 0m07s | yes |

The run takes as long as its slowest job: 21m44s. Without the udecomp jobs it would be about 4m48s.

**Cause.** Every job runs on every event:

```yaml
# .github/workflows/ci.yml:3-7
on:
  push:
    branches: ["**"]
  pull_request:
  workflow_dispatch:
```

`udecomp` (ci.yml:127) and `udecomp-build` (ci.yml:176) have no `needs` and no `if`. They test only `udecomp/`,
`scripts/udecomp_*.py` and their own test scripts. Nothing under `.claude/skills/` imports `udecomp`
(`udecomp/__init__.py:16`: "nothing under .claude/skills imports it"). So a skills-only push waits about 22 minutes
for tests whose inputs did not change.

The workflow also has no `concurrency` block. Two quick pushes to one branch run both full workflows side by side,
and the older run is wasted.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file or official docs) | What it does | What we take |
|---|---|---|---|---|
| dorny/paths-filter | github.com/dorny/paths-filter | "MIT License", Copyright (c) 2020 Michal Dorner and contributors | Per-job path filters. A feature-branch push is diffed "against the merge-base with the configured base branch or the default branch". `pull_request` uses the PR's file list | The base rule for a branch push: the merge-base with the default branch, not `github.event.before` (all zeros on a new branch). Code copied: no; action not used |
| tj-actions/changed-files | github.com/tj-actions/changed-files; advisory GHSA-mrrh-fwg8-r2c3 (CVE-2025-30066) | "MIT License", Copyright (c) 2021, Tonye Jack | Changed-file lists for jobs. In March 2025, existing version tags were repointed to a malicious commit that printed runner secrets into public logs | The reason for a native `git diff` over a third-party filter action: no new code from outside runs in CI. Code copied: no |
| GitHub Actions docs: concurrency | docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/control-the-concurrency-of-workflows-and-jobs | official documentation | "By default, any existing `pending` job or workflow in the same concurrency group will be canceled". `cancel-in-progress` may be an expression | Branch and PR runs share a group and cancel the older run. Main gets a group per run (`run_id`), because even without `cancel-in-progress`, a pending main run in a shared group would be cancelled |
| GitHub Actions docs: workflow syntax (`on.push.paths`, `needs`, `if`) | docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions | official documentation | Workflow-level `paths` uses two-dot diffs for pushes and three-dot for PRs. A workflow skipped by `paths` leaves required checks "Pending". A job that `needs` a failed or skipped job is skipped unless its `if` says otherwise | Why not `on.push.paths`: it skips whole workflows, not single jobs, and leaves required checks pending. PRs use three-dot (`base...head`). `!cancelled()` keeps a needing job alive when the changes job fails |

## 3. Method

- **Native `git diff`.** A stdlib script, `.github/scripts/ci_changes.py`, runs in a small `changes` job
  (checkout with `fetch-depth: 0`, the runner's own `python3`). It writes `udecomp=true|false` and
  `udecomp_blender=true|false` to `$GITHUB_OUTPUT`. There is no third-party action.
- **Which commits are compared:**
  - `workflow_dispatch`: everything runs.
  - `pull_request`: `git diff --name-only <base>...<head>` (three-dot, as GitHub's own PR diff).
  - push to `main`: `<before>..<head>`. If `before` is all zeros, empty or not a commit in the clone (a first push or
    a force push), everything runs.
  - push to any other branch: `merge-base(origin/main, head)..head`, the whole branch. A new branch, whose `before`
    is all zeros, is then handled the same as any other.
    - The whole branch is used, not the last push: a later docs-only push must not hide an earlier udecomp change on
      the head that will be merged.
    - Without `origin/main`, a valid `before` is used. Without that too, everything runs.
  - Any git error, or an unknown event: everything runs.
- **Trigger groups.** A path matches a group by prefix:
  - `udecomp` (jobs `udecomp`, `udecomp-build`):
    - `udecomp/`, `tests/test_udecomp`, `tests/udecomp_testlib.py`, `scripts/udecomp_`;
    - `.github/workflows/ci.yml` and `.github/scripts/ci_changes.py`;
    - every `tests/*.py` that a step of those two jobs runs. These are read from `ci.yml` itself, so a new step's
      test triggers its job without editing the filter. Eight of them, such as `tests/test_mdl.py`, do not start
      with `test_udecomp`.
  - `udecomp_blender` (only the "udecomp build -> .blend" step of `blender`): the `udecomp` group plus
    `.claude/skills/360-staged-modelling/scripts/mesh_check.py`, which that test runs on the saved file.
- **Fail safe.**
  - `udecomp` and `udecomp-build` run unless the changes job succeeded and said exactly `false`:
    `!cancelled() && (github.event_name == 'workflow_dispatch' || needs.changes.result != 'success' || needs.changes.outputs.udecomp != 'false')`.
  - `blender` needs `changes`, with `if: ${{ !cancelled() }}`, so a failed changes job never skips it. Only its
    udecomp step uses the same rule with `udecomp_blender`.
  - `research-first`, `checks`, `georef`, `georef-colmap4` and `claims-windows` do not depend on `changes`.
- **Concurrency:**

```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.ref == 'refs/heads/main' && github.run_id || github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}
```

  - Branch pushes share a group per ref, and PR runs a group per PR number. The newer run cancels the older one.
  - Main runs, including `workflow_dispatch` on main, each get a unique group. They are never cancelled, and never
    replaced while pending.
- **Thresholds:** none. The only number is GitHub's all-zeros `before` (40 zeros).
- **Expected time** for a push outside the trigger groups is the slowest remaining job, plus about 10-20 s for the
  changes job before `blender` starts. From the run above: blender 4m48s minus 81 s, plus about 15 s, is about
  3.7 min. checks 4m18s. So the run should take about 4.5 min instead of about 22 min.
- **Limits:**
  - A skipped job shows as "skipped", not "success". A branch-protection rule that requires the udecomp jobs by name
    would have to accept skipped. This repository merges by fast-forward after checking the jobs.
  - Renames: the diff uses `--no-renames`, so a moved file is listed under its old and its new path. A file moved
    out of `udecomp/` still triggers the udecomp jobs.

## 4. Tests

`tests/test_ci_workflow.py`, stdlib, plus PyYAML for the syntax check. The CI step installs `pyyaml`. Locally,
without PyYAML, only the syntax test is skipped, unless `REQUIRE_YAML=1`.

Known-good (udecomp skipped):
- A change under `.claude/skills/` (any file), under `docs/`, or in `tests/test_parts_gate.py`: `udecomp=false`.
- A new branch (push with `before` all zeros) whose commits touch only `.claude/skills/`: `udecomp=false`.
- `ci.yml` parses as YAML.
  - It has the concurrency block with a per-run group for main and a cancel expression that is false on main.
  - `udecomp` and `udecomp-build` need `changes` and carry the fail-safe `if`.
  - `blender` uses `!cancelled()`.
  - The five always-run jobs have no `if` and no `needs: changes`.

Known-bad / trigger (udecomp must run):
- A change in `udecomp/...`, `tests/test_udecomp_cli.py`, `.github/workflows/ci.yml`, `tests/test_mdl.py` (a test
  the udecomp job runs) or `scripts/udecomp_to_blend.py`.
- A change in `mesh_check.py` runs the Blender udecomp step but not the udecomp jobs.
- `workflow_dispatch`, a push to main with `before` all zeros or an unknown commit, a git error (not a repository):
  everything runs.
- A branch whose first push touched `udecomp/` and whose second push touched only docs: `udecomp=true` on the
  second push (the whole branch is compared).
- `pull_request` with a base: the three-dot diff is used.
