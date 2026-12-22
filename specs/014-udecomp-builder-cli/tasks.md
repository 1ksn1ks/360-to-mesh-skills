# Tasks: udecomp watertight builder, Blender bridge and real-cloud CLI

## Phase 0: Housekeeping

- [x] T000 Bring the Spec 013 T011 tick (4551c82) onto this branch

## Phase 1: Research

- [x] T001 Research note revision 6, section 16: root causes, prior art with licences, method, tests

## Phase 2: Builder (US1)

- [x] T002 [US1] `udecomp/meshio.py` watertight check and writers
- [x] T003 [US1] `udecomp/build.py` models from the card, family solids, joins, wrap, exports
- [x] T004 [US1] G10 case and `tests/test_udecomp_build.py`

## Phase 3: CLI (US2)

- [x] T005 [US2] `udecomp/cloudio.py` PLY, normals, noise, frames, lines
- [x] T006 [US2] `udecomp/cli.py` and `tests/test_udecomp_cli.py`

## Phase 4: Blender (US3)

- [x] T007 [US3] `scripts/udecomp_to_blend.py` and `tests/test_udecomp_blender.py`

## Phase 5: CI and release

- [x] T008 Licence rule L1 for the optional import; CI jobs; settings log row 125; note section 16.5 measured
- [ ] T009 Push, all CI jobs green, fast-forward `main`, Ubuntu block
