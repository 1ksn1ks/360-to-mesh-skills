# Tasks: thin and curved geometry tools

## Phase 1: Research

- [x] T001 Research note `docs/research/thin-curved-tools.md`

## Phase 2: Code (US1-US3)

- [ ] T002 [US3] Polyline edges in `pflib.load_model`, `curves.py`, sampling and matching in `pf_fit.py`
- [ ] T003 [US1] `thin_width.py` and the `THIN_WIDTHS` pin
- [ ] T004 [US2] `curved_grid.py`
- [ ] T005 Skill text and `references/model-format.md`

## Phase 3: Tests and release

- [ ] T006 `tests/test_thin_width.py`, `tests/test_curved_grid.py`, `tests/test_curved_edges.py`; CI steps
- [ ] T007 Known-bad index rows; settings-log row 133; local checks
- [ ] T008 Push branch `021-thin-curved-tools` (no CI wait, no `main` change)
