# Implementation Plan: gate checks for the universal method

**Branch**: `018-gate-checks-universal-method` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/gate-checks-universal-method.md](../../docs/research/gate-checks-universal-method.md)

## Summary

A stdlib module checks PARTS.md against the model's objects, the review lines and the per-part fits. The gate runs
it whenever PARTS.md exists, when the config requires it, or when the object has no roofed volumes. There are no new
thresholds.

## Changes

| File | Change |
|---|---|
| `docs/research/gate-checks-universal-method.md` (new) | Root cause, prior art with licences, method, tests |
| `.claude/skills/360-build-factory/scripts/parts_gate.py` (new) | `read_parts`, `map_objects`, `registry`, `negative_lines`, `part_fits`, `check` |
| `.claude/skills/360-build-factory/scripts/artifact_gate.py` | `--parts-check`, mesh_check `--json`, card scope, report `checks["parts"]` |
| `.claude/skills/360-staged-modelling/scripts/mesh_check.py` | `instance_count`, `instances` per object in the JSON |
| `.claude/skills/360-build-factory/scripts/stage_sessions.py` | `fit_metrics_files` also reads `work/planefit/<id>/*/metrics.json` |
| `.claude/skills/360-build-factory/scripts/factory_runner.py` | `parts_check` in `GATE_KEYS` and `gate_cmd` |
| `.claude/skills/360-build-factory/templates/factory.config.json` | `parts_check: "require"` |
| `.claude/skills/360-visual-qa/SKILL.md` | Checks 5 and 6 name the files the gate reads |
| `tests/test_parts_gate.py` (new), `.github/workflows/ci.yml` | Known-good and known-bad tests |
| `tests/known_bad/README.md`, `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | Index rows, row 129 |

## Constitution Check

- **Research note first.** It is committed before the code.
- **Universal.** No place, building or object names. Part ids come from each object's own PARTS.md.
- **Drone data only.** No city, GIS or OSM data; no SAM; no photo-projected texture.
- **Thresholds.** 4 px and 10 samples (pf_fit, section 4b); 2 frames (the method); 5 s slack (the gate). None new.
- **Merge.** Only a fast-forward of `main` after every CI job on the branch head is green.

## Later steps (not in this change)

1. Held-out frame split, including the "two proof frames >= 30 deg apart" clause.
2. Planted defects and blind naming.
3. Thin-part width tool, unrolled grid for curved parents, curved-edge matching in `pf_fit.py`.
4. Edge-gate calibration, then block mode.
