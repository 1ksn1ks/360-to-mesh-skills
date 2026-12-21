# Tasks: Roof kit primitives

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/roof-kit-primitives.md](../../docs/research/roof-kit-primitives.md)

## Phase 1: Research

- [x] T001 Research note `docs/research/roof-kit-primitives.md` pushed before the code (R1–R4)

## Phase 2: Kits (US1, US2, US5)

- [x] T002 [US2] `kit_shapes.py`: pyramid, whole and partial cone, dome / onion; edges; outlines
- [x] T003 [US2] `roof_kit` builders and `from_card`; `kit_checkers` registry; `card_check` checks
- [x] T004 [US5] Flat kit from the card's `slab` and `parapet_h`
- [x] T005 [US1] `structure_card`: apex test before the hip test, apex parts, revolution fit, cap parts, null-part regions

## Phase 3: Outline fit (US3, US4)

- [x] T006 [US2] `card_outline` / `card_model`: new kinds, view edges
- [x] T007 [US3] `sil_ref.card_prisms` regions + skipped; pf_fit `card+hull`
- [x] T008 [US4] pf_fit `volumes_bad`; `fit_diag` volume and skipped lines

## Phase 4: Tests

- [x] T009 `tests/test_roof_kit_primitives.py` and its CI step; hygiene kit builds; card and shell-fit test updates

## Phase 5: CI round 1 (run #249)

- [x] T010 R5 flush verge: two-sided rake probe; hygiene `flush` / `short`
- [x] T011 R6 eave band under kit roofs claimed (`under_roof`); radius-quarter ring test
- [x] T012 R7 shaft in the cap's meridian profile
- [x] T013 R8 outward apex roof winding; signed-volume test
- [x] T014 R9 fixtures: up-facing faces only, sector tie, visible creases, derived audit share

## Phase 6: Close

- [x] T015 Known-bad index rows and settings log row 121
- [x] T016 Push, CI green 6/6, fast-forward `main`, Ubuntu block
