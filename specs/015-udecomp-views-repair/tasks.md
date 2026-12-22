# Tasks: udecomp per-part views, recess repair, missing volumes and wrap completion

## Phase 1: Research

- [x] T001 Research note revision 7, section 17: root causes, prior art with licences, method, tests

## Phase 2: Views (US1)

- [x] T002 [US1] `udecomp/imgio.py`, `udecomp/render.py` (cameras, subset, render, evidence, attribution)
- [x] T003 [US1] `mdl.view_bits` occluder depth and contour edges; pipeline pass 2; `tests/test_udecomp_render.py`

## Phase 3: Recess (US2)

- [x] T004 [US2] Signed distances, `Difference`, recess action, cutters in the card; `tests/test_udecomp_recess.py`

## Phase 4: Volumes (US3)

- [x] T005 [US3] `udecomp/volumes.py`; `tests/test_udecomp_volumes.py`

## Phase 5: Wrap (US4)

- [x] T006 [US4] `build.wrap_part`, `scripts/udecomp_quadriflow.py`; build and Blender test rows

## Phase 6: CLI (US5)

- [x] T007 [US5] `--images`, summary fields; CLI test rows

## Phase 7: CI and release

- [x] T008 Licence rule L1 for Pillow; CI wiring; settings log row 126; note §17.5 / §17.6
- [x] T009 Push, all CI jobs green, fast-forward `main`, Ubuntu block (CI run 51069648525 9/9 green, main fast-forwarded to bea519b)
