# Tasks: Sparse-cloud structure card

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/sparse-card-density.md](../../docs/research/sparse-card-density.md)

## Phase 1: Setup

- [x] T001 Research note `docs/research/sparse-card-density.md`: root cause, prior art, method, tests. Pushed before code (`305f277`).
- [x] T002 Spec Kit: `specs/006-sparse-card-density/` spec, plan, tasks

## Phase 2: Foundational

- [x] T003 [US1] [US4] `.claude/skills/360-outline-fit/scripts/structure_card.py`: sparse path (`median_cell_count`, `median_spacing`, `hull_area`, `support_floor`, `knn_normals`, `link_components`, the RANSAC and graph branches, `ridge_ok`, part area). Dense path unchanged when the median cell holds at least 6 points.
- [x] T004 [US3] `.claude/skills/360-outline-fit/scripts/structure_card.py`: `bind_numeric_values` before `parse_args`, so a leading minus is a value.

## Phase 3: Tests

- [x] T005 [US1] `tests/test_structure_card.py`: `test_sparse_flat_is_a_roof`, `test_sparse_gable_is_a_roof` at 0.35 pts/m², private generator.
- [x] T006 [US2] `tests/test_structure_card.py`: `test_sparse_wave_is_not_a_roof` (amplitude 1.5 m, no part, explained share 0).
- [x] T007 [US3] `tests/test_structure_card.py`: `test_negative_box_is_a_value` (`--box -2,-1,2,3` and `--box=-2,-1,2,3` are not exit 2; a positive list stays two tokens).
- [x] T008 [US4] Existing dense tests in `tests/test_structure_card.py` stay, and they still use the shared RNG alone.

## Phase 4: Polish

- [x] T009 `tests/known_bad/README.md` rows for the wave and the negative box. `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` row 117 and the current-settings line. `.claude/skills/360-outline-fit/references/structure-card.md` plane step. Research note status set to implemented.
- [x] T010 Push `sparse-card-density` and confirm GitHub CI is green. Fast-forward `main` only then.
- [x] T011 Owner reruns the eight boxes on Ubuntu (`HANDOFF.md`, "Run on Ubuntu"). A code of 2 is a fail. A box with no plane within 0.12 m stays at 0 planes.
