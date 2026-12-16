# Implementation Plan: Georeference the sparse model from drone GPS

**Branch**: `georef-sparse` | **Date**: 2026-12-16 | **Spec**: [spec.md](./spec.md)

## Summary

One thin script parses the SRT track (`srt`), gives each frame a video time, converts the fixes to local ENU (`pymap3d`), writes the reference file, runs `colmap model_aligner` (custom frame, robust, 3.0 m), reads the camera centres back through `colmap model_converter`, and gates the result. The method, sources and bounds are in [docs/research/georef-sparse.md](../../docs/research/georef-sparse.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: numpy, `srt` (MIT), `pymap3d` (BSD-2), COLMAP CLI (BSD-3, external program)

**Storage**: files: `refs_enu.txt`, `enu_origin.json`, `sparse/`, `georef_report.json`

**Testing**: `tests/test_georef_sparse.py`, plain-script style like the other tests; COLMAP cases with `--colmap`

**Target Platform**: Ubuntu (real runs); CI ubuntu-latest

**Project Type**: CLI script inside a skill

**Performance Goals**: seconds for ~2000 frames (model_aligner on camera centres only)

**Constraints**: no city/GIS data, no dense step; drone GPS only

**Scale/Scope**: one model, one telemetry track per run

## Constitution Check

- I. Prior art, free licences: COLMAP (BSD-3), OpenSfM (BSD-2, idea), ODM (AGPL-3, idea only), pymap3d (BSD-2), srt (MIT). Licences read from each project's LICENSE. PASS
- II. Research note before code: pushed in `3f6c8c5` before any code. PASS
- III. Justified thresholds: each bound cites COLMAP, OpenSfM, ODM, the DJI spec or AGENTS.md. PASS
- IV. Universal rules, drone data only: GPS from the drone's telemetry only; generic docs. PASS
- V. Where a run counts: only CI here; the real run goes to the owner on Ubuntu. PASS

## Project Structure

### Documentation (this feature)

```text
specs/001-georef-sparse/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

```text
.claude/skills/360-outline-fit/scripts/georef_sparse.py   # the script
.claude/skills/360-outline-fit/SKILL.md                   # one line pointing at it
tests/test_georef_sparse.py                               # synthetic known-good / known-bad
.github/workflows/ci.yml                                  # pure tests + a COLMAP job
requirements.txt                                          # srt, pymap3d
docs/SETTINGS_AND_EXPERIMENTS_LOG.md                      # row 109
```

**Structure Decision**: the script lives with the exterior outline-fit skill, which owns "scale and georeference from the drone's GPS".

## Complexity Tracking

None. The only fitting is COLMAP's own. The script computes residuals and the scale ratio, not a second fit.
