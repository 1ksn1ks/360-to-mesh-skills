# Implementation Plan: planted defects and blind naming

**Branch**: `020-planted-defects-blind-naming` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/planted-defects-blind-naming.md](../../docs/research/planted-defects-blind-naming.md)

## Summary

A Blender script plants one defect per copy; a stdlib runner renders every copy with render_cams, sends the
blinded sheets to the judge (or a review session) and records the audit. A second runner sends only an opaque
close-up and matches the answer to the PARTS.md noun. The parts gate reads both records.

## Changes

| File | Change |
|---|---|
| `docs/research/planted-defects-blind-naming.md` (new) | Root cause, prior art with licences, method, tests |
| `.claude/skills/360-visual-qa/scripts/plant_defects.py` (new) | Blender: `--inventory`, `--apply` (copy per defect) |
| `.claude/skills/360-build-factory/scripts/review_common.py` (new) | Metadata stripping, tokens, judge call, records |
| `.claude/skills/360-build-factory/scripts/planted_defects.py` (new) | Plan, renders, sheets, reviewer, score, `qa/planted_audit.json` |
| `.claude/skills/360-build-factory/scripts/blind_naming.py` (new) | Opaque close-up, prompt, match rule, `qa/blind_naming.json` |
| `.claude/skills/360-build-factory/scripts/parts_gate.py` | `planted_check`, `naming_check`, `review` mode in `check` |
| `.claude/skills/360-build-factory/scripts/artifact_gate.py` | `--review-audit`; runs the reviewer with a judge URL |
| `.claude/skills/360-build-factory/scripts/factory_runner.py`, template | `review_audit` gate key (`auto`) |
| `.claude/skills/360-visual-qa/SKILL.md`, `360-staged-modelling/SKILL.md` | Checks 3 and 4 name the tools and records |
| `tests/test_review_audit.py` (new), `tests/test_plant_defects_blender.py` (new), `.github/workflows/ci.yml` | Tests |
| `tests/known_bad/README.md`, `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | Index rows, row 132 |

## Constitution Check

- **Research note first.** Committed before the code.
- **Universal.** No place, building or object names; the figure rule is by family (`organic`).
- **Drone data only.** Photos and solved cameras of the capture; no city, GIS or OSM data; no SAM; no photo textures.
- **Thresholds.** 1.2, 5 parts, 2 fails (the method); one part width; 3 alternatives. None tuned.
- **Merge.** Branch pushed; testing and merging run on Ubuntu. No CI wait, no `main` change here.

## Later steps (not in this change)

1. Thin-part width tool, unrolled grid for curved parents, curved-edge matching in `pf_fit.py`.
2. Edge-gate calibration, then block mode.
