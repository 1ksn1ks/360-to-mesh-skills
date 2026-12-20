# Tasks: Shell fit root cause

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md)

## Phase 1: Research

- [x] T001 Research note `docs/research/shell-fit-rootcause.md` pushed before the code

## Phase 2: Photo-side silhouette (US1, US2, US3)

- [x] T002 [US1] `sil_ref.splat_silhouette`: closing with the old reach, then half-spacing growth, plus a legacy path
- [x] T003 [US2] `sil_ref.cut_mask` and `clip_plane`: slope cut. pf_fit warns on a flat cut over sloped ground
- [x] T004 [US3] `sil_ref.card_prisms`, `in_card` and `find_card`. pf_fit `--card`, with a fallback reason
- [x] T005 [US3] `sil_ref.cloud_audit`. pf_fit stores `cloud` in each record
- [x] T006 [US1, US3] `fit_diag`: `grow_px`/`bridge_px`, 3D line, ground line
- [x] T007 pf_fit `--sil-legacy` (requires `--tag`)

## Phase 3: Model from the card (US4)

- [x] T008 [US4] `card_outline.py`: gable, hip, shed/outshot and flat faces and edges, mirroring `roof_kit`; params and bounds
- [x] T009 [US4] `card_model.py` CLI; `kit: null` refused
- [x] T010 [US4] Stage-shell goal, fit hint, SKILL.md, model-format.md

## Phase 4: Tests and log

- [x] T011 `tests/test_shell_fit_rootcause.py` and the CI step
- [x] T012 `run_example.py` card round trip
- [x] T013 Known-bad index rows and settings log row 120
- [x] T014 Push, CI green, fast-forward `main`, Ubuntu block
