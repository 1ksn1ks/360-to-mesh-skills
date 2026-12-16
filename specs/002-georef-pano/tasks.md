# Tasks: Georeference a 360 panorama rig model from drone GPS

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/georef-pano.md](../../docs/research/georef-pano.md)

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Research note `docs/research/georef-pano.md`, pushed before code

## Phase 2: Foundational

- [ ] T002 [US1] Read COLMAP text models with `rigs.txt`/`frames.txt` (images with id, camera, centre; frames with images; rig reference sensor)
- [ ] T003 [US1] Mode detection `--mode auto|rig|single`; references: one per frame (reference sensor) or one per image
- [ ] T004 [US1] Frame list from a folder (recursive) or `database.db`; `--fps count` with `--video` (ffprobe) or `--video-duration`; n ≥ 100
- [ ] T005 [US1] Video and telemetry span check; several `--srt` candidates, matched by span
- [ ] T006 [US1] Sibling models: parent `sparse/` picks the largest; check "model is the largest"

## Phase 3: User Story 1 (P1)

- [ ] T007 [US1] Transform `sparse_equirectangular/<n>` and write `sparse_points.ply`; report in panoramas
- [ ] T008 [P] [US1] Test: synthetic rig model known-good on COLMAP 4.2.1

## Phase 4: User Stories 2 and 3

- [ ] T009 [US2] Single-frame cases unchanged on 3.9.1 and 4.2.1
- [ ] T010 [P] [US3] Known-bad rig cases: shuffled, 2 panoramas, line, wrong rate, video length mismatch, count < 100, smaller than a sibling
- [ ] T011 [P] [US3] Pure tests: readers, mode, one reference per frame, rate from count, SRT choice, sibling choice

## Phase 5: Polish

- [ ] T012 CI job with conda-forge COLMAP 4.2.1 CPU
- [ ] T013 Docs: README pipeline, WORKFLOW, SKILL.md, SCHEMA: the 360 rig path is the default, cut frames the alternative
- [ ] T014 Settings-log row 110
- [ ] T015 Owner runs it on Ubuntu; result recorded against row 58
