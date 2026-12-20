# Feature Specification: Stage budget hygiene

**Feature Branch**: `stage-budget-hygiene`

**Created**: 2026-12-20

**Status**: Draft

**Input**: A low-detail per-stage run hit the 90-minute building cap on three buildings after the earlier stages had passed, with 4.6–12.9 minutes still left on the stage in progress. The shared Blender process kept another scene's `parts_lib` in `sys.modules`. A stale `metrics.json` failed a roof attempt.

Research note: [docs/research/stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A new scene does not import the previous scene's parts (Priority: P1)

The Blender process is long-lived, one per worker. Each building writes its own `scripts/parts_lib.py` and imports it. The next building must get its own module.

**Why this priority**: a leaked module builds the wrong part into the open scene.

**Independent Test**: two generated `wiki/<id>/scripts/parts_lib.py` files, one process, no Blender.

**Acceptance Scenarios**:

1. **Given** `parts_lib` already imported from building A's scripts, **When** the bridge purge runs and building B's script imports `parts_lib`, **Then** the module's mark is B's.
2. **Given** the standard library and a module that is not under `wiki/<id>/scripts`, **When** the purge runs, **Then** those modules stay.

### User Story 2 - A stale metrics file is not this attempt (Priority: P1)

Roof and shell both check the outline fit. A file left by an earlier attempt, or a file whose mtime was refreshed by a copy, must not be scored as the attempt that just ran.

**Independent Test**: generated JSON files, no point cloud and no Blender.

**Acceptance Scenarios**:

1. **Given** a pre-existing `metrics.json` whose frames fail, and a new mtime, **When** the stage check runs with `since` at the attempt start, **Then** the result is not a pass and the old frame names are not in the message.
2. **Given** a file stamped during this attempt with a failing frame, **When** the check runs, **Then** the message names that frame.
3. **Given** an earlier all-PASS file and an outline (`model.py`, `params.json`) that is not newer than the stamp, **When** a later stage checks the fit, **Then** it passes without a new fit.
4. **Given** a PASS whose `model.py` is newer than the stamp, **When** the check runs, **Then** it does not pass.

### User Story 3 - The building clock matches the measured stages (Priority: P1)

Low-detail per-stage work has a building budget taken from the measured stage maxima, a start floor taken from the shortest stage that finished, and a resume path so a timeout does not throw away the stages that passed.

**Independent Test**: the budget helpers and `run_building` with fake sessions. No agent and no Blender.

**Acceptance Scenarios**:

1. **Given** the measured sum, **When** the low-detail budget is read, **Then** it is 10074 seconds. The final stage's share equals the longest measured stage. The start floor is 522 seconds.
2. **Given** 276 seconds left, **When** a stage would start, **Then** it does not. **Given** 774 seconds left, **When** a stage would start, **Then** the call is 774 seconds, still under the 2400 second call cap.
3. **Given** a timeout with attempts remaining, **When** the queue status is chosen, **Then** it is `IN PROGRESS`. A passed stage is not run again. At `max_attempts` the status is `NEEDS_REVIEW timeout stage-<name>` and no further session starts.
4. **Given** detail level high, **When** the budget is chosen, **Then** it is the run timeout already multiplied by that level's time factor, not 10074.

## Requirements *(mandatory)*

- **FR-001**: Before every bridge `execute_code`, and inside `RESET_CODE`, drop `parts_lib` and modules loaded from `wiki/<id>/scripts`, and drop those paths from `sys.path`.
- **FR-002**: `pf_fit.py` writes `metrics.json` by replacing a temp file and records `_written_at` in the document.
- **FR-003**: A stage fit check scores only a file stamped at or after the attempt start, or an earlier all-PASS whose outline files are not newer. A pre-existing failing file contributes no frame names.
- **FR-004**: The gate's fit reader prefers a stamp over mtime.
- **FR-005**: Low-detail per-stage building budget is 10074 s unless the run timeout is already longer. High detail is unchanged. The single-session path keeps `timeout_sec`.
- **FR-006**: Do not start a stage when less than 522 s of the building budget remains. The per-call cap stays `repair_timeout_sec` (2400 s) when `stage_timeout_sec` is 0.
- **FR-007**: A timeout with attempts still under `max_attempts` leaves the row `IN PROGRESS` and allows the same process to claim it again. Attempt counts for a timeout carry across runs. Passed stages stay passed.
- **FR-008**: The fit hint tells the agent to re-run `pf_fit.py` only after changing `model.py` or `params.json`. The single-session prompt is not rewritten.
- **FR-009**: No photo-projected textures, no judge, no dense step, no per-building exception.

## Success Criteria *(mandatory)*

- **SC-001**: `tests/test_stage_budget.py` and `tests/test_stage_sessions.py` pass in the GitHub `checks` job. No Blender process is started for these tests.
- **SC-002**: The three known-bad rules in the research note are indexed in `tests/known_bad/README.md` and fail when the old behaviour is present (the tests assert the fixed behaviour: the leak does not pass, the stale FAIL names do not appear, 276 s does not start a stage).
