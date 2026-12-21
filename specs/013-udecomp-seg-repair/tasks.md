# Tasks: udecomp segmentation, parent-plane locking and repair tree

## Phase 1: Research

- [x] T001 Research note revision 5, section 15: root causes, prior art with licences, method, tests

## Phase 2: Segmentation (US1)

- [ ] T002 [US1] `udecomp/segment.py` edge odds, patches, tube peeling, adjacency, convexity
- [ ] T003 [US1] `group.assemble` patches to parts
- [ ] T004 [US1] B11 cases and `tests/test_segment.py`

## Phase 3: Parent lock (US2)

- [ ] T005 [US2] `udecomp/coplanar.py`
- [ ] T006 [US2] Wall-with-frames cases and `tests/test_parent_lock.py`

## Phase 4: Repair and pipeline (US3)

- [ ] T007 [US3] `udecomp/repair.py`
- [ ] T008 [US3] `udecomp/pipeline.py`
- [ ] T009 [US3] `tests/test_repair_e2e.py`

## Phase 5: CI and release

- [ ] T010 Settings log row 124; CI steps in job `udecomp`
- [ ] T011 Push, all CI jobs green, fast-forward `main`, Ubuntu block
