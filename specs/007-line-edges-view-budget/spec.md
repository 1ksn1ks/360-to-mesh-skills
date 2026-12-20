# Feature Specification: Line edges and the view budget

**Feature Branch**: `line-edges-view-budget`

**Created**: 2026-12-20

**Status**: Draft

**Input**: On a 12-view panorama-rig scene with 200–361 views per building:
- `line_edges.py` ran at 100 % CPU for 36+ minutes in the gate and in `stage shell`.
- `pf_fit` and QA wrote 199–260 images per building.
- A stage call that hit the 2400 s cap ended the building while most of the building clock was left.

Research note: [docs/research/line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The edge audit finishes on a dense scene (Priority: P1)

A building seen by hundreds of views gets its edge overlay in seconds to minutes, not hours, and the verdict does not depend on the machine.

**Independent Test**: synthetic building, 300 rendered views on a ring, no Blender.

**Acceptance Scenarios**:

1. **Given** 300 views that see one building, **When** `audit_building` runs, **Then** at most 24 views are audited, `views_total` is 300, and the run takes seconds.
2. **Given** two views with one camera centre, **When** lines are triangulated, **Then** that pair is skipped.
3. **Given** the existing three-view synthetic cases, **When** the audit runs, **Then** every verdict is unchanged.

### User Story 2 - The fit uses spread-out views (Priority: P1)

**Acceptance Scenarios**:

1. **Given** 24 or fewer candidate frames, **When** frames are selected, **Then** the list equals the old selection.
2. **Given** more than 24 candidates, **When** frames are selected, **Then** 24 are chosen across 30° azimuth sectors, deterministically, and a new camera position is preferred within a sector.
3. **Given** a cached `frames_used.json` with 90 frames, **When** `pf_fit` runs, **Then** 24 are used.

### User Story 3 - A stage cap is a stage attempt, not the end of the building (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a call that times out at the 2400 s stage cap with building time left, **When** the stage loop continues, **Then** the checks run, and a pass moves on to the next stage in the same claim.
2. **Given** a call that times out at the 2400 s stage cap and its checks fail, **When** attempts remain, **Then** a repair session starts with the failures and a `stage call cap` line.
3. **Given** a call whose limit was the building time left, **When** it times out, **Then** the result is `timeout` and the row resumes on the next claim, as before.

## Requirements *(mandatory)*

- **FR-001**: `view_budget.select(items, budget=24)` returns its input unchanged when there are `budget` items or fewer. Otherwise it returns `budget` items across 30° azimuth sectors, round-robin by score, preferring an unchosen camera centre (1 mm). The result is deterministic and keeps the input order.
- **FR-002**: `pf_fit.py --max-frames` defaults to 24 and uses `select` above it, also on a cached `frames_used.json`.
- **FR-003**: `line_edges` drops frames that cannot see the model before reading images, applies `select` with budget 24, and reads metrics once. It records `views_total` and `views_budget`.
- **FR-004**: `line_edges` matching, support, pixel gap and raster are vectorised. Tolerances and greedy order are unchanged. Zero-baseline pairs are skipped.
- **FR-005**: `stage_sessions.call_outcome` separates the stage cap (`stage_cap`) from the building clock (`timeout`). `run_building` checks and repairs after `stage_cap`.
- **FR-006**: No timer decides a verdict. No threshold is tuned to pass a test. Generic names only.

## Success Criteria *(mandatory)*

- **SC-001**: `tests/test_view_budget.py`, `tests/test_line_edges.py`, `tests/test_stage_budget.py` and `tests/test_stage_sessions.py` pass in GitHub CI.
- **SC-002**: The known-bad rules in the research note are indexed in `tests/known_bad/README.md`.
