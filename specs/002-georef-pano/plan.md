# Implementation Plan: Georeference a 360 panorama rig model from drone GPS

**Branch**: `georef-pano` | **Date**: 2026-12-16 | **Spec**: [spec.md](./spec.md)

## Summary

Extend `georef_sparse.py`:
- read COLMAP 4 `rigs.txt`/`frames.txt`
- reference one image per frame
- add `--fps count` (frame count from a folder or `database.db`, duration from `ffprobe`)
- check that the video and the telemetry match, and choose among several SRTs
- pick the largest model
- transform the equirectangular export and write a PLY

The fit is still COLMAP's (`model_aligner` writes the similarity, `model_transformer` applies it). The method is in [docs/research/georef-pano.md](../../docs/research/georef-pano.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: numpy, srt (MIT), pymap3d (BSD-2), sqlite3 (stdlib), COLMAP CLI (BSD-3), ffprobe (FFmpeg, LGPL; optional)

**Storage**: files under `--out`

**Testing**: `tests/test_georef_sparse.py`; CI COLMAP 3.9.1 (apt) and 4.2.1 (conda-forge CPU)

**Target Platform**: Ubuntu

**Project Type**: CLI script in the outline-fit skill

**Constraints**: drone GPS only; no dense step; no generated views

## Constitution Check

- I. Prior art: COLMAP panorama/rig code (BSD-3), OpenSfM (BSD-2), ODM (AGPL-3, idea only), ExifTool (Perl terms, noted only), telemetry-parser (MIT/Apache, noted), FFmpeg (LGPL, called). PASS
- II. Research note pushed first (`1767ef8`). PASS
- III. New bounds (n ≥ 100, duration within 1/R, largest model) are cited in the note. PASS
- IV. Drone GPS only, generic names. PASS
- V. CI only; the real run goes to the owner on Ubuntu. PASS

## Project Structure

```text
specs/002-georef-pano/{spec,plan,tasks}.md
.claude/skills/360-outline-fit/scripts/georef_sparse.py   # extended
.claude/skills/360-outline-fit/SKILL.md                   # rig path first
tests/test_georef_sparse.py                               # rig + single
.github/workflows/ci.yml                                  # COLMAP 4.2.1 job
README.md, docs/WORKFLOW.md, SCHEMA.md                    # 360 rig path is the default
docs/SETTINGS_AND_EXPERIMENTS_LOG.md                      # row 110
```

**Structure Decision**: one script, two modes, so the bounds and the report stay in one place.

## Complexity Tracking

The text readers for `rigs.txt`/`frames.txt` are about 30 lines of glue. pycolmap would read them too, but it would add a second COLMAP build to every run. The CLI is already required.
