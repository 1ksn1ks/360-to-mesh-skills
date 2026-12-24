# Feature Specification: finish the script cleanup

**Feature Branch**: `025-finish-cleanup`

**Created**: 2026-12-24

**Status**: Folded on `025-finish-cleanup`. The Ubuntu suite (T012) is still open

**Input**: Cut the skill scripts from 54 to 41 by folding the thirteen scripts below into the scripts that stay. No new script file. The live factory path stays the one on `27d398b`: one row, one session, `sessions.per_stage` false, the same geometric checks, the same thresholds. The next end-to-end run has to be comparable with that overnight run.

Research note: the third cut in [docs/research/repo-cleanup.md](../../docs/research/repo-cleanup.md).

## Deletion list (written before the code)

Baseline `27d398b`: 54 scripts with 16,917 lines, 31 test files with 8,577 lines, 141 tracked Markdown documents.

| Removed as its own file | Lines | Where the live behaviour goes |
|---|---|---|
| `photo_index.py` | 160 | `split_frames.py` (same flags; `--wall` is the side ranker) |
| `view_budget.py` | 71 | `split_frames.py` (24 views, 30° sectors, 1 mm; unchanged) |
| `pick_sides.py` | 78 | `split_frames.py` (`--wall`; facing 0.15, aim 0.5, 3–25 m; unchanged) |
| `curved_grid.py` | 465 | `grid.py` (`--surface`; still numpy and Pillow only) |
| `fit_diag.py` | 204 | `pf_fit.py` (edge 4 px, IoU 0.9, the same scope note) |
| `blind_naming.py` | 330 | `review_common.py` (`blind-naming`) |
| `planted_defects.py` | 463 | `review_common.py` (`planted`). `plant_defects.py` stays the Blender planter |
| `visual_judge.py` | 482 | `review_common.py` (`judge`). Mode stays off unless a URL is set |
| `judge_evidence.py` | 540 | `review_common.py` (sheets, alignment, newest blend) |
| `pf_critic.py` | 178 | `sbs.py` (`--worst` / `--frame`; red edges where a face does not hide them) |
| `contact_sheet.py` | 56 | `sbs.py` (a leading image path tiles the sheet) |
| `stage_sessions.py` | 622 | `factory_runner.py`. The stage machine runs only when `per_stage` is true. `fit_result`, the metrics choice and the outline-fit path stay on the live gate |
| `terrain_attach.py` | 72 | `terrain_mesh.py` (`--village` appends the Terrain collection) |
| `tests/test_visual_judge.py` | the file | Cases move into `tests/test_judge_mode.py` |
| `tests/test_curved_grid.py` | the file | Cases move into `tests/test_curved_edges.py` |
| `tests/test_fit_diag.py` | the file | Cases move into `tests/test_honest_checks.py` |
| `tests/test_view_budget.py` | the file | Cases move into `tests/test_held_out_frames.py` |
| `tests/test_photo_index_gsd.py` | the file | Cases move into `tests/test_sparse_to_frames.py` |
| `.claude/skills/360-scene-classify/SKILL.md` | 12 | The classify scripts are already gone. Nothing live imports them |
| `docs/research/street-measure.md` | 120 | `site/street_measure.py` is already gone |
| `docs/research/outline-model-lookup.md` | 90 | It describes `line_edges.py`, which is already gone |
| `docs/research/tree-source.md`, `tree-calibration.md`, `tree-lod-decimate.md` | 668 | They describe the structure-card tree path, which spec 022 removed |

No new script file. None of the thirteen stays as its own file: each live call is reachable from the kept script, and a path that only served the old file name is not copied forward. Thresholds, `per_stage` false, and the geometric checks are not retuned.

`pick_sides.py` leaves the copied toolkit list. Ranking a wall is `split_frames.py --wall`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One factory path (Priority: P1)

1. **Given** the template, **Then** `sessions.per_stage` is false and the row is still one session: model in `bpy`, one photo-versus-render sheet, the same geometric checks.
2. **Given** a vehicle or a house, **Then** the checks and the numbers they use are the ones on `27d398b`.
3. **Given** `per_stage` true, **Then** the stage machine still runs, including a known-bad stage.

### User Story 2 - The folded tools still answer (Priority: P1)

1. **Given** `split_frames.py` with the photo-count flags, **Then** the queue photo count is still GSD 0.10 m/px and 24 px.
2. **Given** `--wall`, **Then** the side ranker uses the same band and the same facing and aim cuts.
3. **Given** `grid.py --surface`, **Then** a curved parent is gridded without OpenCV.
4. **Given** `sbs.py` with critic flags, or a leading image path, **Then** the critic sheet or the contact sheet is the one the old script wrote.
5. **Given** `terrain_mesh.py --village`, **Then** the terrain collection is appended into a new versioned file.

### User Story 3 - Nothing calls a removed file (Priority: P1)

1. **Given** a script, a test, a skill doc, the factory config or a CI step, **Then** it does not import or run a removed file.
2. **Given** the workflow, **Then** every test file it names exists, and every test file is named.

## Requirements *(mandatory)*

- **FR-001**: 41 scripts. Fewer test files than 31. Fewer tracked Markdown documents than 141. No new script file.
- **FR-002**: Live check behaviour and every threshold stay as they are on `27d398b`. This change does not try to fix an overnight modelling miss.
- **FR-003**: Known-good cases of the moved behaviour still pass. Known-bad cases still fail, including an object that is not a building.
- **FR-004**: The pipeline stays for every kind of object. No per-object exception, place name, or personal path.

## Success Criteria

- **SC-001**: 41 scripts, fewer than 31 test files, fewer than 141 tracked documents.
- **SC-002**: The branch `025-finish-cleanup` is pushed. `main` is not moved.
- **SC-003**: The full suite passes once on Ubuntu before `main` moves. That run is not part of this push.
