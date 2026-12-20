# Tasks: Line edges and the view budget

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md)

## Phase 1: Research

- [x] T001 Research note `docs/research/line-edges-view-budget.md` pushed before the code

## Phase 2: View budget

- [x] T002 [US2] `view_budget.py` (`select`, constants)
- [x] T003 [US2] `pf_fit.py` default 24, selection and cached list
- [x] T004 [US1] `line_edges.py` prefilter, budget, metrics read once, report fields

## Phase 3: Bounded matching

- [x] T005 [US1] Vectorised epipolar matrix, `_supported`, `_pixel_gap`, `visible_segments`; triangle-box raster; zero-baseline skip

## Phase 4: Stage clock

- [x] T006 [US3] `call_outcome`; `run_building` `stage_cap` branch; `build_in_stages` uses it

## Phase 5: Tests and record

- [x] T007 [P] `tests/test_view_budget.py` (budget, pf_fit cache, 300-view line_edges timing, zero baseline); CI step
- [x] T008 [P] `tests/test_stage_budget.py` stage-cap regression
- [x] T009 Known-bad index, settings log row 118, SKILL text, HANDOFF.md Ubuntu block
- [ ] T010 CI green on `line-edges-view-budget`; fast-forward `main` only then
