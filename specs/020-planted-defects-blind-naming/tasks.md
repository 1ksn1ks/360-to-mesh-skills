# Tasks: planted defects and blind naming

## Phase 1: Research

- [ ] T001 Research note `docs/research/planted-defects-blind-naming.md`

## Phase 2: Code (US1–US3)

- [ ] T002 [US1] `plant_defects.py` (Blender): inventory and one defect per copy
- [ ] T003 [US1] `review_common.py` + `planted_defects.py`: plan, renders, sheets, blinding, reviewer, score, record
- [ ] T004 [US3] `blind_naming.py`: opaque close-up, prompt, match rule, record
- [ ] T005 [US2–US3] `parts_gate.py` `planted_check`, `naming_check`; `artifact_gate.py` `--review-audit` and the run
- [ ] T006 Factory key `review_audit`, template; skill text (visual-qa checks 3–4, staged-modelling figure rule)

## Phase 3: Tests and release

- [ ] T007 `tests/test_review_audit.py` known-good + known-bad; `tests/test_plant_defects_blender.py`; CI steps
- [ ] T008 Known-bad index rows; settings-log row 132; local checks
- [ ] T009 Push branch `020-planted-defects-blind-naming` (no CI wait, no `main` change)
