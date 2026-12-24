# Tasks: fold thirteen scripts into the forty-one that stay

## Phase 1: Research

- [x] T001 Third-cut section in `docs/research/repo-cleanup.md` (root cause, sources, limits, tests)
- [x] T002 Deletion list at the top of `spec.md`

## Phase 2: Fold (US1, US2)

- [x] T003 `photo_index.py`, `view_budget.py`, `pick_sides.py` into `split_frames.py`
- [x] T004 `curved_grid.py` into `grid.py`; `fit_diag.py` into `pf_fit.py`
- [x] T005 Review scripts into `review_common.py`; `pf_critic.py` and `contact_sheet.py` into `sbs.py`
- [x] T006 `stage_sessions.py` into `factory_runner.py`; `terrain_attach.py` into `terrain_mesh.py`
- [x] T007 Toolkit list drops `pick_sides.py`. `sessions.per_stage` stays false. Thresholds unchanged

## Phase 3: Tests, texts and release

- [x] T008 Moved cases live in existing test files; the five files that only named the old entry points are gone
- [x] T009 Skill texts, config, CI, known-bad index, settings-log row; stale docs in the deletion list are gone
- [x] T010 Syntax and ruff F,E9 only. Counts below the baseline. No suite on this machine
- [x] T011 Push branch `025-finish-cleanup` (no CI wait, no `main` change)
- [ ] T012 On Ubuntu, once: the whole suite (Python, COLMAP, Blender) and the example; then `main`
