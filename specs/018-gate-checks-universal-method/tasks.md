# Tasks: gate checks for the universal method

## Phase 1: Research

- [x] T001 Research note `docs/research/gate-checks-universal-method.md`

## Phase 2: Code (US1–US4)

- [ ] T002 [US1–US3] `parts_gate.py`: PARTS.md reader, registry, negative words, per-part fit
- [ ] T003 [US1] `mesh_check.py` `instance_count`; gate passes `--json` and reads the objects
- [ ] T004 [US3] `stage_sessions.fit_metrics_files` reads the per-part folders
- [ ] T005 [US4] Card scope in `check_building`; `--parts-check`; factory keys and template

## Phase 3: Tests and release

- [ ] T006 `tests/test_parts_gate.py` known-good + known-bad, wired into CI; known-bad index rows
- [ ] T007 Local checks; settings-log row 129
- [ ] T008 Push, every CI job green, fast-forward `main`
