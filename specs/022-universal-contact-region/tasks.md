# Tasks: universal contact check, universal object region, no cage

## Phase 1: Research

- [x] T001 Research note with root cause, sources, limits and tests; pushed before the code
- [x] T002 Deletion list at the top of `spec.md`

## Phase 2: Contact (US1)

- [ ] T003 Joints, loose pieces and ground in `mesh_check.py`
- [ ] T004 `held by` in `parts_gate.py`; the gate passes PARTS.md and the ground file

## Phase 3: Region (US2)

- [ ] T005 Region and coverage in `sil_ref.py`, used by `mesh_check.py`
- [ ] T006 `pf_fit.py` and `fit_diag.py` use the region; the gate asks for it

## Phase 4: Cage out (US3)

- [ ] T007 Nine scripts, their tests, notes, specs and references out; `support.py` shrunk
- [ ] T008 Stages, repair loop, runner, config template and CI without the card
- [ ] T009 Skill texts, AGENTS.md, SCHEMA.md, README, known-bad index, settings-log row 137

## Phase 5: Tests and release

- [ ] T010 `tests/test_contact_region.py`: known-good and known-bad cases, building and no building
- [ ] T011 Local checks: changed tests, real Blender, links, removed names, lint; counts below the baseline
- [ ] T012 Push branch `022-universal-contact-region` (no CI wait, no `main` change)
- [ ] T013 Full local suite once on Ubuntu, then `main`
