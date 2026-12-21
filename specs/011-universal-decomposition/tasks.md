# Tasks: Universal decomposition, steps 1–3

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md)

## Phase 1: Research

- [x] T001 Research note in `docs/research/`; COLMAP, Open3D, gsplat, QuadriFlow and SuperDec licences read from their LICENSE files (section 9)

## Phase 2: Step 1, synthetic suite (US1)

- [x] T002 [US1] `udecomp/synth.py` samplers, degradation and slice rays
- [x] T003 [US1] `udecomp/cases.py` registry; `tests/test_udecomp_synth.py`

## Phase 3: Step 2, noise model (US2)

- [x] T004 [US2] `udecomp/noise.py`: κ, σ_n, σ_i, thinning, crease weights
- [x] T005 [US2] Inverse-depth bias, per-source confidence, fusion; B10 fixture with a ground plane
- [x] T006 [US2] `tests/test_noise_model.py`

## Phase 4: Step 3, classifier and faceted revolves (US3, US4)

- [x] T007 [US3] `udecomp/kinematic.py` with top-k families and the point-level check
- [x] T008 [US3] `udecomp/profile.py` r(z) segmentation; `tests/test_kinematic.py`
- [x] T009 [US4] `udecomp/ngon.py` merge, spectrum, IRLS; `tests/test_ngon_merge.py`

## Phase 5: Rules and CI

- [x] T010 L1 / L2 checks `tests/test_udecomp_licences.py`; research-first rule covers `udecomp/`
- [x] T011 CI job `udecomp`; settings log row 122
- [x] T012 Push, all CI jobs green, fast-forward `main`, Ubuntu block (CI run 50872756328, 8/8; main 5cc3ce0)
