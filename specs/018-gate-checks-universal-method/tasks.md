# Tasks: gate checks for the universal method

## Phase 1: Research

- [x] T001 Research note `docs/research/gate-checks-universal-method.md`

## Phase 2: Code (US1–US4)

- [x] T002 [US1–US3] `parts_gate.py`: PARTS.md reader, registry, negative words, per-part fit
- [x] T003 [US1] `mesh_check.py` `instance_count`; gate passes `--json` and reads the objects
- [x] T004 [US3] `stage_sessions.fit_metrics_files` reads the per-part folders
- [x] T005 [US4] Card scope in `check_building`; `--parts-check`; factory keys and template

## Phase 3: Tests and release

- [x] T006 `tests/test_parts_gate.py` known-good + known-bad, wired into CI; known-bad index rows
- [x] T007 Local checks; settings-log row 129
- [x] T008 Push, every CI job green, fast-forward `main` (CI run 51160079522 failed the detail-levels fixture, fixed in c30e102; CI run 51165971756 9/9 green, main fast-forwarded to c30e102)
