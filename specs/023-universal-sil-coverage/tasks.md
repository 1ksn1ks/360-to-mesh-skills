# Tasks: one check of size and coverage, `support.py` out

## Phase 1: Research

- [x] T001 Research note with root cause, sources, limits and tests; pushed before the code
- [x] T002 Deletion list at the top of `spec.md`

## Phase 2: Size, coverage and `not` boxes (US1, US2)

- [x] T003 `Region.size` and `Region.against` in `sil_ref.py`; the group that a `not` box takes out is named
- [x] T004 `mesh_check.py` fails on both lines, `pf_fit.py` and `fit_diag.py` print them

## Phase 3: Out (US3, US4)

- [x] T005 `support.py` with its flags, config key, tests and CI step
- [x] T006 The outline made from points; the fit compares outlines only with true masks
- [x] T007 Two old notes, two old specs and the links to them

## Phase 4: Tests, texts and release

- [x] T008 `tests/test_contact_region.py` and `tests/test_fit_diag.py`: known-good and known-bad cases, building and no building
- [x] T009 Skill texts, AGENTS.md, known-bad index, settings-log row 138
- [x] T010 Syntax check only, dead references and links, counts below the baseline; no test was run before the push
- [x] T011 Push branch `023-universal-sil-coverage` (no CI wait, no `main` change)
- [ ] T012 On Ubuntu, once: the whole suite (Python, COLMAP, Blender), the example with its strict gate, and the size line on the finished
      real models; then `main`
