# Implementation Plan: stage sessions carry the universal method and the review checks

**Branch**: `017-stage-sessions-universal-method` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/stage-sessions-universal-method.md](../../docs/research/stage-sessions-universal-method.md)

## Summary

Each stage gets a role (inventory, build or review). Each role needs its own spec-016 sections. The default stages
list them, `stage_prompt` adds any that a stage leaves out, and `missing_sections` names any that are absent. The
goals use the general stage names. There are no new checks and no new thresholds.

## Technical Context

Python 3 standard library. `stage_sessions.skill_section` cuts a section from a heading to the next heading of the
same or a higher level. The tests are plain functions run by `tests/test_stage_sessions.py`, which CI runs in the
`checks` job.

## Changes

| File | Change |
|---|---|
| `docs/research/stage-sessions-universal-method.md` (new) | Root cause (measured), prior art with licences, method, tests |
| `.claude/skills/360-build-factory/scripts/stage_sessions.py` | Roles, `REQUIRED_SECTIONS`, `stage_role`, `required_sections`, `missing_sections`; general goals; the new sections in `DEFAULT_STAGES`; `stage_prompt` adds missing required sections; fit hint for parts outside the card |
| `tests/test_stage_sessions.py` | Known-good and known-bad tests |
| `tests/known_bad/README.md` | Index row |
| `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | Row 128 |
| `specs/017-stage-sessions-universal-method/` | This spec, plan and tasks |

## Constitution Check

- **Research note first.** It is committed before the code.
- **Universal.** No place, person, building or object-instance names. The goals name kinds of parts, not objects.
- **Drone data only.** No city, GIS or OSM data; no SAM; no photo-projected texture.
- **Thresholds.** None new.
- **Merge.** Only a fast-forward of `main` after every CI job on the branch head is green.

## Later steps (not in this change)

1. Gate checks in `artifact_gate.py`:
   - the `PARTS.md` registry and counts;
   - the negative-word scan;
   - the per-part fit pass;
   - the card checks applying only where the object has roofed volumes.
2. Held-out frame split.
3. Planted defects and blind naming.
4. Thin-part width tool, unrolled grid for curved parents, curved-edge matching in `pf_fit.py`.
5. Edge-gate calibration, then block mode.
