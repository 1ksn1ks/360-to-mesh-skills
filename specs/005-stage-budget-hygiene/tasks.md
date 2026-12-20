# Tasks: Stage budget hygiene

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md)

## Phase 1: Research

- [x] T001 Research note `docs/research/stage-budget-hygiene.md` pushed before the code

## Phase 2: Isolation and metrics

- [x] T002 [US1] `scene_modules.purge_scene_modules`, called from the bridge and embedded in `RESET_CODE`
- [x] T003 [US2] `metrics_file.write_metrics`; `pf_fit.py` writes `metrics.json` through it
- [x] T004 [US2] `fit_result` / `critic_log` use the stamp and the unchanged-outline PASS

## Phase 3: Budget and resume

- [x] T005 [US3] `building_budget`, `stage_call_seconds`, timeout attempt carry, `IN PROGRESS` while attempts remain
- [x] T006 [US3] `build_in_stages` and `worker_loop` use those helpers
- [x] T007 [US2] Fit hint: re-run `pf_fit.py` only after an outline change

## Phase 4: Tests and record

- [x] T008 [P] `tests/test_stage_budget.py` known-good and known-bad; CI step; `tests/known_bad/README.md`
- [x] T009 Update `tests/test_stage_sessions.py` for the new fit rule
- [x] T010 Settings log row 113, timeouts row, README clock paragraph, template key
- [ ] T011 CI green on `stage-budget-hygiene`; fast-forward `main` only then
