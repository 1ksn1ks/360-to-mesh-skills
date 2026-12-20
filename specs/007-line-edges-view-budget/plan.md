# Implementation Plan: Line edges and the view budget

**Branch**: `line-edges-view-budget` | **Date**: 2026-12-20 | **Spec**: [spec.md](./spec.md)

## Summary

There is one deterministic view budget: 24 views, 12 azimuth sectors × 2. `pf_fit` and `line_edges` share it. `line_edges` stops reading every image of the scene and stops matching segment pairs in pure Python. A stage call that hits its own cap is a failed stage attempt, not the end of the building. The derivations are in [docs/research/line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: numpy and OpenCV (already required). `view_budget.py` uses only the standard library.

**Testing**: `tests/test_view_budget.py` (new CI step), `tests/test_line_edges.py`, `tests/test_stage_budget.py`. No Blender.

**Constraints**: no local test suite on this PC. Real-scene timing goes in the Ubuntu block of `HANDOFF.md`.

## Constitution Check

- I. Prior art: LIMAP (BSD-3), COLMAP (BSD-3), Open3D (MIT), OpenCV (Apache-2.0), Airflow (Apache-2.0). Licences read from their LICENSE files. No code copied. PASS
- II. The research note was pushed before the code (`ac3bac0`). PASS
- III. 30° = 2 × the module's own 15°. 2 per sector = the two-view minimum. 24 is checked against LIMAP `n_neighbors` 20 and `n_visible_views` 4. 1 mm separates the zero-baseline rig views. No number was tuned to pass a test. PASS
- IV. Generic names only. PASS
- V. CI only. PASS

## Design

- `360-outline-fit/scripts/view_budget.py`: `SECTOR_DEG`, `PER_SECTOR`, `VIEW_BUDGET`, `SAME_CENTRE_M`, `azimuth_deg`, `select`.
- `pf_fit.py`: `--max-frames` default `VIEW_BUDGET`. `select_frames` and the cached list go through `budget_frames`.
- `line_edges.py`: `_may_see` prefilter, `select`, metrics read once, `_epi_matrix`, vectorised `_supported` / `_pixel_gap` / `visible_segments`, triangle-box raster, zero-baseline skip, `views_total` / `views_budget` in the report and `qa/line_edges.json`.
- `stage_sessions.py`: `call_outcome`, and a `stage_cap` branch in `run_building`. `factory_runner.build_in_stages.start` returns `call_outcome(...)`.
- CI step for `tests/test_view_budget.py`. Known-bad index. Settings log row 118. SKILL text for `--max-frames`.

## Not in this change

- Stage cap 2400 s, building budget 10074 s, floor 522 s, `max_attempts`.
- The LSD detector and every metric tolerance in `line_edges`.
- `photo_index.py`, which renders nothing.
