# Tasks: Downstream support for the panorama rig georeference

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/pano-downstream.md](../../docs/research/pano-downstream.md)

## Phase 1: Setup

- [x] T001 Research note `docs/research/pano-downstream.md`: audit, prior art, method. Pushed before code (`70d65a7`).
- [x] T002 Spec Kit: `specs/004-pano-downstream/` spec, plan, tasks

## Phase 2: Foundational

- [ ] T003 [US1] [US2] `360-outline-fit/scripts/sparse_to_frames.py`: readers, rig pose composition and check, camera rule, flat names, links, size check, outputs, report
- [ ] T004 [US3] `360-metric-grid/scripts/frame.py`: raise on a repeated frame name; warn once on repeated file basenames

## Phase 3: Tests

- [ ] T005 [P] [US1] Rig known-good, text model: unique names and basenames, projections, shared centres, `pflib`, `photo_index.py`, cloud
- [ ] T006 [P] [US2] Single known-good: `PINHOLE`; `SIMPLE_RADIAL` with k = 0
- [ ] T007 [P] [US3] Known-bad:
  - no report, report fail;
  - `EQUIRECTANGULAR`, distortion > 1 px;
  - rig pose disagreement, missing view, size mismatch;
  - `--link none` collisions, existing `frames.json`;
  - repeated name in the loader.
- [ ] T008 [US1] COLMAP 4.2.1 chain: `georef_sparse.py` on the synthetic rig, then the converter on the binary output. Centres at the truth.

## Phase 4: Polish

- [ ] T009 CI steps in the main job and in `georef-colmap4`. Known-bad index row. Settings-log row 112. `360-outline-fit/SKILL.md`, README.
- [ ] T010 CI green; fast-forward main
- [ ] T011 Owner converts the real rig run on Ubuntu (HANDOFF "Run on Ubuntu"); result recorded against row 112
