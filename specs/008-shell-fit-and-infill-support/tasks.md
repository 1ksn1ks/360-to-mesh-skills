# Tasks: Shell fit diagnostics and infill support waivers

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md)

## Phase 1: Research

- [x] T001 Research note `docs/research/shell-fit-and-infill-support.md` pushed before the code

## Phase 2: Fit diagnostics (US1, US2)

- [x] T002 [US1] `fit_diag.py`: `sil_diag`, `frame_why`, `frame_cause`, `summary`
- [x] T003 [US1] `pf_fit.py`:
  - `evaluate` stores `sil`, `limits` and `why`
  - `summary` logs the diagnostics
  - warning on an empty silhouette
- [x] T004 [US2] `pf_fit.py`: `--eval-only` without a tag writes `metrics.json`
- [x] T005 [US1, US2] `stage_sessions.py`:
  - `_score_frames` uses the diagnostics
  - case-insensitive work dir
  - the no-verdict line names the places searched
  - the fit hint names `--out-dir`

## Phase 3: Support (US3, US4)

- [x] T006 [US4] `support.top_samples`, used for the roof meeting
- [x] T007 [US3] `support.waiver_problem`; `check_mesh` applies waivers to contact only
- [x] T008 [US3] `artifact_gate.mesh_line`, with FAIL lines first
- [x] T009 [US3, US4] `mesh_check.py`: `floating_parts(touch=)`, the EXEMPT support wording; `exempt.py` RULES `support`

## Phase 4: Tests and record

- [x] T010 [P] `tests/test_fit_diag.py`: direction, mask, edge/IoU split, legacy records, PASS; CI step
- [x] T011 [P] `tests/test_fit_diag.py` `test_stage_line_and_lookup` and example `eval_only_checks`: eval-only verdict, case-insensitive dir, searched places, diagnostic line
- [x] T012 [P] `tests/test_support.py`: pocket and through opening pass; real top gap fails; waiver scope; invalid detail waiver; gate line order; floating recessed versus offset
- [x] T013 Known-bad index, settings log row 119, SKILL text, HANDOFF.md
- [ ] T014 CI green on `fix/shell-fit-and-infill-support`; fast-forward `main` only then
