# Implementation Plan: thin and curved geometry tools

**Branch**: `021-thin-curved-tools` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/thin-curved-tools.md](../../docs/research/thin-curved-tools.md)

## Changes

| File | Change |
|---|---|
| `docs/research/thin-curved-tools.md` (new) | Root cause (measured), prior art with licences, method, tests |
| `.claude/skills/360-outline-fit/scripts/thin_width.py` (new) | Width of a thin part from photo profiles |
| `.claude/skills/360-outline-fit/scripts/curves.py` (new) | Circle, arch and revolve-outline polylines for models |
| `.claude/skills/360-outline-fit/scripts/pflib.py` | Polyline edges split into pieces in `load_model`; `THIN_WIDTHS` pins |
| `.claude/skills/360-outline-fit/scripts/pf_fit.py` | Sampling along curves, affine agreement test for curves |
| `.claude/skills/360-metric-grid/scripts/curved_grid.py` (new) | Unrolled metric grid and the map back to 3D |
| `references/model-format.md`, three `SKILL.md` files | Exact commands and formats |
| `tests/curved_testlib.py`, `tests/test_thin_width.py`, `tests/test_curved_grid.py`, `tests/test_curved_edges.py` (new) | Synthetic known-good and known-bad |
| `.github/workflows/ci.yml`, `tests/known_bad/README.md`, `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | CI steps, index rows, log row 133 |

## Constitution Check

- **Research note first.** Committed before the code.
- **Universal.** Surfaces, axes and curves only; no object names or exceptions.
- **Drone data only.** Photos and solved cameras; no city, GIS or OSM data; no SAM; no photo textures (the unrolled
  picture is for reading, never a texture).
- **Thresholds.** Listed with sources in the note; none tuned.
- **Merge.** Branch pushed; testing and merging run on Ubuntu.

## Later step (not in this change)

Edge-gate calibration, then block mode.
