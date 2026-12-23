# Feature Specification: one row session, seven wrappers out

**Feature Branch**: `024-clean-session-loop`

**Created**: 2026-12-23

**Status**: Deletion list written; the code follows this list

**Input**: One session per queue row, for any object: model in `bpy`, render one photo-versus-render sheet, run the geometric checks, fix the mismatch, repeat. Shrink first: no new script file. Scripts, test lines and document lines each end below `c9c0643`.

Research note: [docs/research/024-clean-session-loop.md](../../docs/research/024-clean-session-loop.md).

## Deletion list (written before the code)

Baseline `c9c0643`: 61 scripts with 19,104 lines, 32 test files with 9,593 lines, 124 documents with 11,685 lines.

| Removed | Lines | Why |
|---|---|---|
| `repair_loop.py` | 530 | A second session: locks, blend backups, a Blender vertex hash, `--unlock` |
| `vlm_slot.py` | 246 | A ticket queue in front of one HTTP POST |
| `session_guard.py` | 286 | A second claim inside Blender (`bpy.ops` proxy, save handlers) |
| `scene_modules.py` | 65 | The purge is a string already pasted into the reset |
| `classify_scene.py` | 413 | Labels a frame so a router can pick a pipeline |
| `scene_route.py` | 164 | A different skill list per `scene_type` |
| `wiki_lint.py` | 215 | A second parser of the queue, and the scene-type rules again |
| `test_repair_loop.py` | the file | Its subject is the lock machine. The loop's cases move to `test_session_loop.py` |
| The classify, slot, install and lint cases in `test_scene_classify.py`, `test_visual_judge.py`, `test_gate_owned.py`, `test_queue_photos.py` | the cases | They call a removed file |
| `docs/research/session-guard-fix.md`, `docs/research/session-guard-blender53.md` | 240 | They describe the proxy. In git at `c9c0643` |
| `repair.lock_checks`, `--unlock`, `--vlm-slot-dir` | config and flags | No caller left. An old key is ignored |

No new script file. `save_new.py` keeps the save check. `blender_client.py` keeps the purge string. `merge_scene.py` reads the queue through `factory_runner.Queue`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One session for any object (Priority: P1)

1. **Given** a vehicle or a house, **Then** the prompt is the same: model in `bpy`, render one photo-versus-render sheet, then the factory runs the checks.
2. **Given** a `scene_type` cell, **Then** the prompt does not branch on it.
3. **Given** the template, **Then** `sessions.per_stage` is false.

### User Story 2 - A mismatch repeats or the budget ends (Priority: P1)

1. **Given** a failing gate, **Then** `FAILURE.md` has `EXPECTED`, `SAW` and `DEAD ENDS`.
2. **Given** the same `SAW` on the next attempt, **Then** the row stops `needs-human repeat`.
3. **Given** a different `SAW` through attempt 3, **Then** the row stops `needs-human budget`.
4. **Given** a passing gate, **Then** the note is removed.
5. **Given** a report that is not ok, or a line that says `not run`, **Then** that is not a pass.
6. **Given** `infra_error`, **Then** the row is not a repair.

### User Story 3 - Nothing calls a removed file (Priority: P1)

1. **Given** a script, a test, a skill doc or a CI step, **Then** it does not import or run a removed file.
2. **Given** a foreign object name at save time, **Then** `save_new.check_save` refuses it, for a vehicle prefix and for a house prefix.
3. **Given** a reset, **Then** `parts_lib` from another row is not the next import.

## Requirements *(mandatory)*

- **FR-001**: No new script file. At most 54 scripts. Test lines and document lines each end below the baseline.
- **FR-002**: The loop is `session_step` in `factory_runner.py`. Limits are the ones in the research note. None is tuned to pass a scene.
- **FR-003**: A missing input is not a pass.
- **FR-004**: Every new check has a known-good and a known-bad case on an object that is no building and on a building.

## Success Criteria

- **SC-001**: At most 54 scripts, fewer than 9,593 test lines, fewer than 11,685 document lines.
- **SC-002**: The known-good and known-bad cases in the research note, section 4, are tests.
- **SC-003**: The full suite passes once on Ubuntu before `main` moves.
