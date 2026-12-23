# Tasks: one row session, seven wrappers out

## Phase 1: Research

- [x] T001 Research note with root cause, sources, limits and tests; pushed before the code
- [x] T002 Deletion list at the top of `spec.md`

## Phase 2: The loop (US1, US2)

- [ ] T003 `session_step` in `factory_runner.py`; one prompt for every row; template `per_stage` false
- [ ] T004 `FAILURE.md` on a miss, removed on a pass; repeat and budget stop the row

## Phase 3: Out (US3)

- [ ] T005 The seven scripts, their flags, the lock config, and the tests that only call them
- [ ] T006 `save_new.check_save` and the purge string in `blender_client.py`; `merge_scene` reads `Queue`

## Phase 4: Tests, texts and release

- [ ] T007 `tests/test_session_loop.py`: known-good and known-bad, a non-building and a building
- [ ] T008 Skill texts, AGENTS.md, SCHEMA.md, known-bad index, settings-log row
- [ ] T009 Syntax check only, dead references and links, counts below the baseline; no test suite before the push
- [ ] T010 Push branch `024-clean-session-loop` (no CI wait, no `main` change)
- [ ] T011 On Ubuntu, once: the whole suite (Python, COLMAP, Blender) and the example; then `main`
