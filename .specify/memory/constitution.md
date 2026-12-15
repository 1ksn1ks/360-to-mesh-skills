# 360-to-mesh-skills Constitution

## Core Principles

### I. Prior art, free licences

Before new code, search for a tool, a library, a paper, or a standard that already does the job. The research note names at least three sources. Read each licence from that project's own LICENSE file. Prefer a free open-source licence: MIT, BSD, Apache-2.0, ISC, CC0, or a public-domain dedication. Take an idea, a rule, or a number. Copy code only when that licence allows the copy. Call a copyleft tool as a separate program. A gated model or tool, one that needs an account, a key, or a non-free licence, stays out.

Rationale: this harness is glue around work that already exists, and a closed weight or an unread licence cannot be checked.

### II. Research note before code

Every code change starts with `docs/research/<topic>.md`, copied from `docs/research/TEMPLATE.md`. Push that note before the code. It has four parts: the root cause with file and line, prior art, the method and its limits, and known-good and known-bad tests written as general rules. The note the CI job `research-first` checks is that file. A change to any `.py` under `.claude/skills/` or `tests/` fails unless the same range adds or edits a file in `docs/research/`. `TEMPLATE.md` does not count. Spec Kit's `research.md` inside a feature directory is its own plan artifact.

### III. Justified thresholds (NON-NEGOTIABLE)

A threshold comes from a cited source or from the test set. Never tune a number until a test passes. After two failed fix attempts, stop, and rewrite the root cause in the note before a third attempt. Every real failure becomes a known-bad test under `tests/known_bad/`.

### IV. Universal rules, drone data only

One rule for every building. A fix is a universal rule, with no exception for one building, one place, or one machine. Exterior scale and position come only from the drone's own GPS. There is no city or GIS data, no photo-projected or baked texture, and no model fine-tuning. Materials are clean procedural PBR. Docs stay generic: no site or place names, hostnames, user names, or personal paths.

### V. Where a run counts

A real run of Blender, the pipeline, or a measurement on drone data happens on Ubuntu. On a Windows authoring machine, GitHub CI is the only check. CI runs the full check on Ubuntu and the lease tests on Windows. A Windows CI result is not Ubuntu evidence.

A bug verdict needs Ubuntu evidence. In `/speckit-bug-assess`, the verdict `valid` requires an Ubuntu run that shows the symptom. A reading of the code, or a Windows CI result, stays `likely valid, needs reproduction`. In `/speckit-bug-test`, the result `verified` requires an Ubuntu run that shows the original symptom is gone. Short of that, the result stays `partial` or `failed`.

## Evidence

The research note for a code change stays at `docs/research/<topic>.md`. Spec Kit keeps its process files where it writes them: `specs/<feature>/` for a feature, `.specify/bugs/<slug>/` for a bug, and `.specify/assessments/<slug>/` for an idea. Heavy runs are written up under "Run on Ubuntu", with the pass rule.

## Merge

Land on `main` only when that branch's GitHub CI is green, and only by a fast-forward. A red branch stays off `main`.

Every settings change or experiment appends a row to `docs/SETTINGS_AND_EXPERIMENTS_LOG.md`, and updates the current-settings table when a setting changes.

## Governance

This constitution is the law Spec Kit commands read. [AGENTS.md](../../AGENTS.md) states the same rules for day-to-day work, and [docs/WORKFLOW.md](../../docs/WORKFLOW.md) names which step to run. An amendment that changes a rule updates this file, AGENTS.md when that file states the rule, and the settings log.

Versioning follows Spec Kit. MAJOR removes or redefines a principle. MINOR adds a principle or a section. PATCH clarifies wording.

A review before a fast-forward checks the research note, the licence column, the source of each new threshold, the Ubuntu evidence for a bug verdict, and a green CI run.

**Version**: 1.0.0 | **Ratified**: 2026-12-15 | **Last Amended**: 2026-12-15
