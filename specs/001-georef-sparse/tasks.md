# Tasks: Georeference the sparse model from drone GPS

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/georef-sparse.md](../../docs/research/georef-sparse.md)

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Research note `docs/research/georef-sparse.md`, pushed before code
- [ ] T002 Add `srt` and `pymap3d` to `requirements.txt`

## Phase 2: Foundational

- [ ] T003 [US1] SRT telemetry reader (`srt` + field regex, `longtitude` spelling) in `georef_sparse.py`
- [ ] T004 [US1] Frame-name to time: time map CSV, `--fps F`, `--fps span`; out-of-track refused
- [ ] T005 [US1] ENU conversion via `pymap3d.geodetic2enu`, origin JSON, interpolation at frame times
- [ ] T006 [US1] COLMAP text `images.txt` reader (camera centres)

## Phase 3: User Story 1 - Metric, georeferenced model (P1)

- [ ] T007 [US1] Write `refs_enu.txt`, run `colmap model_aligner` (custom, robust, 3.0 m), convert both models to TXT
- [ ] T008 [US1] Report: scale, inliers, median/max error (3D, horizontal, vertical), JSON + console
- [ ] T009 [P] [US1] Test: known-good orbit with known similarity recovers the scale within 1 %

## Phase 4: User Story 2 - Loud failure (P1)

- [ ] T010 [US2] Gate checks from the research note; exit 1 naming each failed check
- [ ] T011 [P] [US2] Tests: shuffled GPS, wrong rate, 2 images, collinear track all exit 1
- [ ] T012 [P] [US2] Pure tests: SRT parse, time map, ENU, collinearity, gate on hand-made residuals

## Phase 5: Polish

- [ ] T013 CI: pure tests in `checks`; a `georef` job installs COLMAP from apt and runs the COLMAP cases
- [ ] T014 Skill line in `360-outline-fit/SKILL.md`; settings-log row 109
- [ ] T015 Owner runs it on the real model on Ubuntu; result recorded in the settings log against row 58
