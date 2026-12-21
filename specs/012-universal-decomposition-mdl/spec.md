# Feature Specification: Universal decomposition, steps 4–5 (MDL selector, grouping and arrays, card.json)

**Feature Branch**: `feat/universal-decomp-step2`

**Created**: 2026-12-21

**Status**: Implemented

**Input**: Steps 4–5 of section 11 of the architecture proposal [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), on top of the Spec 011 library `udecomp/`. Every candidate family is priced by minimum description length (MDL) with the silhouette, free-space and crease terms inside it, plus a hard free-space reject. Repeated parts become arrays with missing-member masks. The result is written as `card.json` with locked welded seams for a watertight stage 6 build. MIT, numpy and scipy only, no Blender, no GPU.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), sections 1, 5, 6, 10 and 14.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every family is priced on the same terms (Priority: P1)

prism, extrusion, sweep, ngon_revolve, loft and array, plus the mesh fallback at λ · V · 17 bits, are scored on the same thinned points (h ≥ 2 σ_xy) at the same quantisation σ̄, with per-point σ_i.

**Independent Test**: `python tests/test_mdl.py`.

**Acceptance Scenarios**:

1. **Given** a cylinder (G3), **When** all families are scored, **Then** extrusion and revolve are both finalists within 1 % of each other. **Given** the same cylinder written in both families, **Then** they are within 30 bits and the one with fewer parameters wins (G3 tie rule).
2. **Given** an organic blob (G9), **Then** the mesh fallback wins by a large margin.
3. **Given** a uniform noise cloud (B1), **Then** no primitive is selected ("no part" or a low-confidence mesh).
4. **Given** a box with one face unseen (B2), **Then** a prism is selected, the face is listed as unobserved, and the box does not shrink.
5. **Given** the G1 box against a 6-vertex-per-face mesh of the same box (B13), **Then** the prism wins by ≥ 30 bits for every λ in the grid. Against an 8-vertex mesh the crossover λ lies inside the grid.
6. **Given** hand labels for a few parts, **When** λ is calibrated over 0.25 … 4, **Then** the selector agrees with every label and the tie goes to λ = 1.

### User Story 2 - Multi-view evidence decides inside the score (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a dome and a proposal 30 cm too large (B9), **Then** the proposal violates free space on > 5 % of its samples in ≥ 3 views, is hard-rejected and is never selected, while the fitted dome passes.
2. **Given** a smooth dome scored as a 12-gon, **Then** the creases with no observed edge are charged. **Given** an octagonal dome, **Then** N = 8 explains the observed edges and wins the description length.

### User Story 3 - Grouping and arrays (Priority: P1)

**Independent Test**: `python tests/test_arrays.py`.

**Acceptance Scenarios**:

1. **Given** the gate (G6), **Then** the 14 bars form one translational array, spacing within 5 mm, and the posts and the rail stay separate.
2. **Given** the gate with 3 bars missing (B8), **Then** there is one array of 14 with mask [5, 6, 7], never 11 separate bars.
3. **Given** a ring of 12 pillars with empty and occluded slots, **Then** there is one rotational full ring of 12 whose mask is exactly the empty and occluded slots.
4. **Given** two halves of a dome and an offset cylinder, **Then** the halves merge coaxially and the cylinder does not. **Given** the gable faces (G2), **Then** they merge into one extrusion with a 5-vertex outline within 2σ and the unseen floor edge flagged.
5. **Given** two similar parts, or dissimilar parts, **Then** no array is formed.

### User Story 4 - card.json for a watertight build (Priority: P1)

**Acceptance Scenarios**:

1. **Given** the composite G8 (box tower, octagonal helm, gabled dormers), **When** its parts are fitted and the card is emitted, **Then** the families are prism, ngon_revolve (N = 8) and extrusion, every touching pair has a `union` + `weld` + `locked` join, the build order starts with the tower, the build block names manifold3d with a manifold check, and the card round-trips as strict JSON.
2. **Given** a broken card (duplicate id, unknown family, dangling join, welded subtract, locked seam without weld, child before parent, part missing from the order, no manifold check, NaN, bad status, array mask out of range), **Then** the validator rejects it.

### Edge Cases

- Parts still come from the generator's labels (stage 2 segmentation is a later spec).
- Evidence is splatted from the true surface; the real renderer comes with stage 6.
- `superquadric` has no model yet; organic parts are decided between the analytic families, the mesh proxy and "no part".
- Extrusion outlines from codirectional planes must be convex.

## Requirements *(mandatory)*

- **FR-001**: `udecomp/` imports only the standard library, numpy and scipy (test L1). No place names, personal paths, usernames or per-building values.
- **FR-002**: Thresholds are the note's (30-bit tie, 5 % in ≥ 3 views, 3σ inliers, 3σ_px, 17 bits/vertex, λ ∈ [0.25, 4], ≥ 15° view separation, 20° crease angle, h ≥ 2σ_xy) or rules argued in section 14.3 from failing tests.
- **FR-003**: No family is dropped before pricing. The classifier orders the fits; it does not choose.
- **FR-004**: Arrays are kept only when they code their members in fewer bits than separate copies.
- **FR-005**: Every join records op, seam, seam curve, tolerance and lock. Welded seams are unions; locked seams are welds.
- **FR-006**: CI job `udecomp` runs `tests/test_mdl.py` and `tests/test_arrays.py` on both matrix rows (Python 3.12 with current numpy, Python 3.10 with numpy 1.x).

## Success Criteria *(mandatory)*

- **SC-001**: All GitHub CI jobs pass; `main` is fast-forwarded only then.
- **SC-002**: The Ubuntu block runs all seven `udecomp` scripts in a clean venv and prints PASS for each.
