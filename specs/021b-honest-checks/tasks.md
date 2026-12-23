# Tasks: honest checks

## Phase 1: Research

- [x] T001 Research note `docs/research/honest-checks.md`

## Phase 2: Code (US1-US4)

- [x] T002 [US3] Line check rebuilt and measured on a real scene; removed again in T013
- [x] T003 [US2] Displaced-copy test in `pf_fit.py`; the gates require it
- [x] T004 [US1] `.ply` clouds, "not run" results, coverage region and stage rule
- [x] T005 [US1] .blend against fitted edges
- [x] T006 [US4] One newest-.blend helper
- [x] T007 Skill text

## Phase 3: Tests and release

- [x] T008 `tests/test_honest_checks.py`, changed tests, CI steps
- [x] T009 Known-bad index rows; settings-log row 135; local checks
- [x] T010 Push branch `021b-honest-checks` (no CI wait, no `main` change)

## Phase 4: Second cut, before the merge

- [x] T011 Research note `docs/research/repo-cleanup.md`, section 5, pushed before the code
- [x] T012 [US3] Contact rules out of `support.py`, `mesh_check.py` and `exempt.py`; photo coverage unchanged
- [x] T013 14 scripts out, with their tests, prompt lines, config keys, CI steps and skill lines
- [x] T014 Specs 011-015, their note and the three depth models out
- [x] T015 Guards of the code that stays moved to other tests; new held and floating cases; known-bad index; settings-log row 136
- [ ] T016 Full local suite once on Ubuntu, then the merge
