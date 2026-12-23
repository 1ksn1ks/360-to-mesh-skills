# Tasks: universal contact check, universal object region, no cage

## Phase 1: Research

- [x] T001 Research note with root cause, sources, limits and tests; pushed before the code
- [x] T002 Deletion list at the top of `spec.md`

## Phase 2: Contact (US1)

- [x] T003 Joints, loose pieces and ground in `mesh_check.py`
- [x] T004 `held by` in `parts_gate.py`; the gate passes PARTS.md and the ground file

## Phase 3: Region (US2)

- [x] T005 Region and coverage in `sil_ref.py`, used by `mesh_check.py`
- [x] T006 `pf_fit.py` and `fit_diag.py` use the region; the gate asks for it

## Phase 4: Cage out (US3)

- [x] T007 Nine scripts, their tests, notes, specs and references out; `support.py` shrunk
- [x] T008 Stages, repair loop, runner, config template and CI without the card
- [x] T009 Skill texts, AGENTS.md, SCHEMA.md, README, known-bad index, settings-log row 137

## Phase 5: Tests and release

- [x] T010 `tests/test_contact_region.py`: known-good and known-bad cases, building and no building
- [x] T011 Light local checks: changed tests, real Blender, links, dead references, lint; counts below the baseline
- [x] T012 Push branch `022-universal-contact-region` (no CI wait, no `main` change)
- [ ] T013 On Ubuntu, once: the whole suite (Python, COLMAP, Blender), plus the example, its strict gate and the factory dry run (these three did not run before the push); then `main`
