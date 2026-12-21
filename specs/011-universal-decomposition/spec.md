# Feature Specification: Universal decomposition, steps 1–3

**Feature Branch**: `feat/universal-decomp-step1`

**Created**: 2026-12-21

**Status**: Implemented

**Input**: The architecture proposal [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md) (revision 3) turns calibrated views into a metric procedural mesh with no object categories. This spec builds its first three steps as a standalone MIT library, `udecomp/`, that needs only numpy and scipy (no Blender, no GPU), so GitHub CI checks it in seconds. Nothing in the pipeline imports it yet.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), sections 2, 4, 5, 10 and 13.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Synthetic cases before any drone data (Priority: P1)

Every known-good (G1–G9) and known-bad (B1–B9) case of section 10 can be generated with a fixed seed, at σ = 0.5, 1 and 2 cm, with the same degradation: noise along the normal, 3° normal noise, 2 % outliers, no underside, one occlusion cap.

**Independent Test**: `python tests/test_udecomp_synth.py`.

**Acceptance Scenarios**:

1. **Given** any case id, **When** it is built twice, **Then** the arrays are identical, the measured noise is within 5 % of the request, 2 % ± 0.3 % of the points are outliers, and no unseen underside is kept.
2. **Given** a case whose assertions belong to a later stage (arrays, MDL, repair tree), **Then** the scaffold lists it as pending with its stage.

### User Story 2 - Noise is measured, per source, with bias (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a box whose noise grows with range and falls with the triangulation angle (κ = 0.6 px), **When** κ is calibrated from RANSAC planes, **Then** it is within 10 %.
2. **Given** a wall seen by clean MVS and by learned depth with a 3 % scale error and 1 % quadratic bowing (B10), **When** the inverse-depth bias model is fitted to anchors, **Then** it keeps the r² term, the wall's plane residual falls to ≤ 1.5× the source noise, the fused wall is one plane, and the raw bowed wall does not pass as a plane.
3. **Given** a depth bin with fewer than 50 anchors, or MapAnything beyond 20 m, **Then** its weight is 0.
4. **Given** a thinning spacing below 2 σ_xy, **Then** it is raised; kept points are ≥ h apart and every dropped point is within h of a kept one.

### User Story 3 - The classifier names candidate families, not one answer (Priority: P1)

**Acceptance Scenarios**:

1. **Given** box faces, gable faces, a cylinder, an onion dome, gate bars, a helix, composite parts, **When** each patch is classified, **Then** k and the class match section 4, the parameters are within the section 10 tolerances, and 2–3 candidates are returned.
2. **Given** a 10 % elliptic cylinder at 1 cm (B3), **Then** the first family is extrusion and the revolve fails the point check; at 8 cm (B4) the result is low confidence.
3. **Given** a noise cloud (B1) or an organic blob (G9), **Then** freeform is a candidate and no analytic candidate passes the point check.
4. **Given** 2DGS-smoothed normals near box edges (B12), **Then** the crease weights keep every face a plane.

### User Story 4 - Faceted revolves are found under occlusion (Priority: P1)

**Acceptance Scenarios**:

1. **Given** an octagonal dome, the same with 3 adjacent facets missing, and a hexagonal dome, **When** the facet patches are merged and the spectrum and IRLS run, **Then** N is exact, θ0 is within 1° (1.5° with facets missing), and R(z) is within 1.5 σ.
2. **Given** a smooth dome with 20 % or 50 % of it occluded, **Then** N = ∞.
3. **Given** a wire 2 cm outside the dome (B5), **Then** θ0 and R(z) do not move; **Given** clutter rays far outside the silhouette, **Then** the one-sided loss grows R less than a symmetric Huber loss.
4. **Given** a proposal 30 cm too large (B9), **Then** it violates free space on more than 5 % of the rays and the fit does not.

### Edge Cases

- Patches come from the generator's labels: stage 2 segmentation is a later spec.
- Silhouette rays are modelled in horizontal slices (cameras level with the slice).
- A helix tube thinner than about 10 σ cannot be checked at the point level; the normal test still separates helix from revolve.

## Requirements *(mandatory)*

- **FR-001**: `udecomp/` imports only the standard library, numpy and scipy (test L1). It has no place names, personal paths or per-building values.
- **FR-002**: Every threshold is one of the note's (τ = 3 median σ_n, 1.5 σ, 3/√n_eff, Huber 1.345, Cauchy 3σ, 50 anchors, 20 m, 2 σ_xy), a cited default (CGAL's 0.9 normal threshold, the median's 1.2533 efficiency), or a test fixture.
- **FR-003**: Stage 3 passes 2–3 candidate families; it never commits.
- **FR-004**: The research-first rule covers `udecomp/` (`.github/scripts/research_first.py`).
- **FR-005**: One CI job installs only numpy and scipy and runs the five test scripts.

## Success Criteria *(mandatory)*

- **SC-001**: All GitHub CI jobs pass; `main` is fast-forwarded only then.
- **SC-002**: The Ubuntu block runs the same five scripts in a clean venv and prints PASS for each.
