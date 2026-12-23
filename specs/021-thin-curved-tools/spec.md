# Feature Specification: thin and curved geometry tools

**Feature Branch**: `021-thin-curved-tools`

**Created**: 2026-12-23

**Status**: Done (branch pushed; testing and merge on Ubuntu)

**Input**: Later step 1 of spec 020: a thin-part width tool, an unrolled metric grid for curved parents, and curved-edge
matching in `pf_fit.py`. `edge_gate_mode` stays `warn`.

Research note: [docs/research/thin-curved-tools.md](../../docs/research/thin-curved-tools.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A thin part gets a measured width (Priority: P1)

**Independent Test**: `tests/test_thin_width.py`.

1. **Given** a thin bar in solved photos and its 3D axis, **Then** the metric width is recovered within 5 %.
2. **Given** a pixel radius under 2.5, **Then** `pin_width` is true and pf_fit cannot move that width.
3. **Given** a blank picture or a wrong axis, **Then** no width is reported and the exit code is 1.

### User Story 2 - Features on a curved parent are read in metres (Priority: P1)

**Independent Test**: `tests/test_curved_grid.py`.

1. **Given** a cylinder or a dome with known markers, **Then** their grid readings map back to 3D within 3 cm.
2. **Given** a zero radius or an off-surface point, **Then** the tool refuses.

### User Story 3 - Curved edges are fitted and scored (Priority: P1)

**Independent Test**: `tests/test_curved_edges.py`.

1. **Given** a perturbed arch, domed cylinder or wheel, **Then** pf_fit reaches <= 4 px in proof and held-out frames.
2. **Given** a wrong radius or shape, **Then** the score stays > 4 px.
3. **Given** a model with straight edges only, **Then** nothing changes.

## Requirements *(mandatory)*

- **FR-001** `360-outline-fit/scripts/thin_width.py` writes `thin-width/1` JSON: metric width, pixel radius per frame,
  `pin_width`.
- **FR-002** pf_fit enforces `pin_width` through the model's `THIN_WIDTHS`.
- **FR-003** `360-metric-grid/scripts/curved_grid.py`: cylinder, dome, any surface of revolution; numpy and Pillow only.
- **FR-004** pf_fit accepts polyline edges from `build` and `view_edges`; CLI flags and the metrics schema are unchanged.
- **FR-005** Universal: no place, building or object names; drone data only; no SAM; no photo textures.

## Success Criteria

- The three test files pass locally; every known-bad case fails for its stated reason.
- `test_roof_kit_primitives`, `test_shell_fit_rootcause`, `test_line_edges`, `test_held_out_frames`,
  `test_view_budget` and the synthetic example stay green.
