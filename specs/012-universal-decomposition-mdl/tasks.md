# Tasks: Universal decomposition, steps 4–5

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md)

## Phase 1: Research

- [x] T001 Research note section 14: prior art (MDL, mesh coding, transformation voting, mean-shift, GlobFit, manifold3d)

## Phase 2: MDL selector (US1, US2)

- [x] T002 [US1] `udecomp/models.py` family models with distance, samples, creases, area, counts
- [x] T003 [US1] `udecomp/fit.py` per-family fits
- [x] T004 [US2] `udecomp/views.py` cameras, splat rendering, observed evidence
- [x] T005 [US1] [US2] `udecomp/mdl.py` six terms, hard reject, tie rule, λ calibration
- [x] T006 [US1] [US2] `tests/test_mdl.py` (G3, G9, B1, B2, B9, B13, creases, λ)

## Phase 3: Grouping, arrays, card (US3, US4)

- [x] T007 [US3] `udecomp/group.py` coaxial, codirectional, N-gon, arrays
- [x] T008 [US4] `udecomp/card.py` emitter and validator
- [x] T009 [US3] [US4] `tests/test_arrays.py` (G6, B8, ring, merges, G2, G8 card, broken cards)

## Phase 4: CI and release

- [x] T010 Settings log row 123; CI steps in job `udecomp`
- [ ] T011 Push, all CI jobs green, fast-forward `main`, Ubuntu block
