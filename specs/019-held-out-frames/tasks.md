# Tasks: held-out frames and the proof-frame spread

## Phase 1: Research

- [x] T001 Research note `docs/research/held-out-frames.md`

## Phase 2: Code (US1–US3)

- [x] T002 [US1] `split_frames.py`: candidates, same-centre groups, ray angles, split, `split.json`
- [x] T003 [US2] `parts_gate.py`: proof spread from `raw/frames.json`
- [x] T004 [US3] `parts_gate.part_fit`: held-out disjoint, present, <= 4 px, >= 10 samples, fresh; `fit_check` uses it
- [x] T005 Skill text: outline-fit section 4b, staged-modelling A, visual-qa check 2

## Phase 3: Tests and release

- [x] T006 `tests/test_held_out_frames.py` known-good + known-bad, wired into CI; known-bad index rows
- [x] T007 Existing fixtures: `test_parts_gate` carries a split and a held-out score; `test_detail_levels` checked, no change needed
- [x] T008 Local checks; settings-log row 131
- [x] T009 Push branch `019-held-out-frames` (no CI wait, no `main` change)
