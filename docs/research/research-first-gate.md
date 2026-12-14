# Research-first gate: no code change without a research note

Status: implemented on branch `research-first`
Fix attempts: 0

## 1. Root cause

Fixes were tried before the cause was understood, and nothing in CI asked for the reasoning.

- Step G (job pool) went through three CI attempts in one day. [docs/SETTINGS_AND_EXPERIMENTS_LOG.md](../SETTINGS_AND_EXPERIMENTS_LOG.md) row 80 removed the unlocked read of `pool.json` from `claim()`. Row 81 put it back after CI 49377207576 failed, and added a Win32 rename. That attempt (843dd0e) failed CI 49382378121 too. Each attempt changed the mechanism without a written root cause, so the next attempt could not tell what had been ruled out.
- `.github/workflows/ci.yml` (before this change, lines 12 to 77) compiles, lints and runs the tests, but has no step that looks at what else a change touched:

```yaml
# .github/workflows/ci.yml (origin/main 8300953), line 12
jobs:
  checks:
    name: compile, lint, gate (no Blender)
```

- [AGENTS.md](../../AGENTS.md) step 4 asks agents to search for prior art before building anything new, but nothing checks that they did.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Danger | https://github.com/danger/danger | MIT (`LICENSE`, "The MIT License (MIT) Copyright (c) 2015-present Orta, Felix Krause") | Runs rules in CI against a PR's changed files. Its best-known rule fails a PR that changes library code without touching `CHANGELOG.md`. | The rule shape: "these paths changed, so this other path must change too". No code copied. |
| dorny/paths-filter | https://github.com/dorny/paths-filter | MIT (`LICENSE`, "Copyright (c) 2020 Michal Dorner and contributors") | GitHub Action that classifies a PR's or push's changed files by glob, with a base taken from the PR or the push's `before`. | How to pick the base: the PR base for PRs and `before` for pushes. No code copied. |
| tj-actions/changed-files | https://github.com/tj-actions/changed-files | MIT (`LICENSE`, "Copyright (c) 2021, Tonye Jack") | Lists changed files, using the merge-base diff (`base...head`), and handles new branches that have no `before` commit. | Use the three-dot (merge-base) diff, and fall back to the merge base with the default branch for a new branch. No code copied; the 2025 supply-chain compromise of this action is one more reason to keep the check as 60 lines in the repo. |
| adr-tools (Architecture Decision Records, after Michael Nygard 2011) | https://github.com/npryce/adr-tools | GPL-3.0 (`LICENSE.txt`, "either version 3 of the License, or (at your option) any later version") | One numbered markdown file per decision: context, decision, consequences. | One markdown note per topic, kept next to the code and never deleted, only superseded. Nothing copied (GPL). |

## 3. Method

- [`.github/scripts/research_first.py`](../../.github/scripts/research_first.py) lists the paths changed between a base and HEAD (`git diff --name-only --no-renames BASE...HEAD`). If any `.py` under `.claude/skills/` or `tests/` was added, modified, deleted or renamed, at least one file under `docs/research/` must be added or modified in the same range. `TEMPLATE.md` does not count. A deleted note does not count.
- The CI job `research-first` runs it on every push and PR. Base: the PR's base commit. For a push to `main`, the pushed range (`before`). For a push to any other branch, the merge base with `origin/main`, so the whole branch is judged the way its merge to `main` will be.
- Why this: it is the smallest check that makes the rule mechanical. It needs no third-party action (a pinned action is one more thing to trust) and no token, and it runs in seconds.
- It will not judge whether the note is any good. A reviewer or the next agent does that. It also will not catch code outside `.claude/skills/` and `tests/` (for example `examples/` or `.github/`). A rename counts as a change, because `--no-renames` lists both paths.

## 4. Tests

`python .github/scripts/research_first.py --self-test` runs in CI before the check itself.

Known-good (must pass):
- a change with no `.py` under `.claude/skills/` or `tests/` (docs, `SKILL.md`, `examples/`);
- code changed together with a new note;
- code changed together with an edit to an existing note.

Known-bad (must fail):
- code changed and no note;
- code changed, and only `docs/research/TEMPLATE.md` touched;
- code changed, and a note only deleted;
- a code file only deleted (a deletion is a change too).
