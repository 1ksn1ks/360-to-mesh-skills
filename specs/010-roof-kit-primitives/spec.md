# Feature Specification: Roof kit primitives

**Feature Branch**: `roof-kit-primitives`

**Created**: 2026-12-20

**Status**: Implemented

**Input**: Spec 009 passed its unit tests on Ubuntu. A probe of the one building that still failed `stage shell` gave 0/7 frames, IoU 0.097–0.38, and `top -75 / -86 px` in two views. It also showed:
- `card_model.py` refused the building, because three card volumes had `kit: null`: a four-facet roof meeting at an apex, an N-sided apse roof, and a round tower with a cap.
- `pf_fit.py` therefore reported `ref: "hull"` and no 3D audit for the whole building.
- A flat volume built from the card stood 0.76 m above the card's roof top.

Research note: [docs/research/roof-kit-primitives.md](../../docs/research/roof-kit-primitives.md) (R1–R4; CI round 1: R5–R9).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The card names apex roofs and caps on shafts (Priority: P1)

A four-facet roof meeting at one point is a pyramid, an N-gon roof (whole or partial) is a cone, and a round cap on a shaft is a cone or a dome, all with numbers.

**Independent Test**: synthetic clouds sampled from the kit solids, no images.

**Acceptance Scenarios**:

1. **Given** a pyramid on 9 × 6 m, **When** `structure_card` runs, **Then** the card holds one `building.pyramid` with footprint ±0.5 m, yaw ±3°, rise ±0.35 m.
2. **Given** an octagon, a half-octagon apse on a gable end, a round cone tower and a dome tower, **Then** they are `building.cone` (8 sides), a partial `building.cone` (arc 180), `building.cone` (sides 0) and `building.dome`, with radius ±0.3 m.
3. **Given** a hip roof with a 5 m ridge, **Then** it stays `building.hip`.
4. **Given** a clean gable or hip cloud, **Then** no cap is found in its eave band (CI round 1, R6).

### User Story 2 - One solid in Blender and in the outline fit (Priority: P1)

**Acceptance Scenarios**:

1. **Given** the new kits, **When** `roof_kit` builds them (rotated), **Then** each passes `mesh_check` and the roof rules, a flush back verge included (R5).
2. **Given** the same numbers, **Then** `card_outline` builds the same vertices from `kit_shapes`, closed and wound outward (R8).

### User Story 3 - One kit-null part does not drop the card (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a card with one null part, **When** pf_fit selects the photo-side points, **Then** the other parts keep their card regions, the null part uses its recorded outline (or the model's hull, named in `cloud.skipped`), and the 3D audit runs.

### User Story 4 - Each card volume is scored on its own (Priority: P1)

**Acceptance Scenarios**:

1. **Given** the true 5-volume card (gable, half-octagon apse, pyramid tower, dome tower, round cone tower; sloped ground), **When** pf_fit runs on its renders, **Then** every frame passes with `ref: card` and the audit < 5 % outside.
2. **Given** the pyramid tower 1.5 m low or the dome tower 1.5 m sideways, **Then** pf_fit fails with that volume named in `volumes_bad`.
3. **Given** a card off by less than its resolution, **Then** pf_fit converges and every frame passes.

### User Story 5 - The flat kit is the card's flat roof (Priority: P2)

**Acceptance Scenarios**:

1. **Given** a flat part from the card, **Then** its roof top is ground + `wall_h` + `slab` (0.15) and there is no parapet unless the card says `parapet_h`.

### Edge Cases

- Irregular polygons, L/T plans with valleys and caps on a tilted axis stay `null`.
- A cap in a leftover cluster with no wall under it is not a volume (tree crown or clutter).
- A dome's base is set by the shaft plus the cap's curvature, not by the cap alone (R7).

## Requirements *(mandatory)*

- **FR-001**: Kits `building.pyramid`, `building.cone`, `building.dome` in the card, `roof_kit`, `kit_checkers`, `card_check` and `card_outline`, from one module (`kit_shapes.py`).
- **FR-002**: The apex test runs before the hip test: the common point of the planes must be an inlier of each (`ransac_thr`).
- **FR-003**: Revolution fit (cone, dome, onion) on kit-null volumes and on unexplained roof clusters. Its rules:
  - points under a kit roof belong to that roof;
  - the meridian profile includes the shaft;
  - 3 of 4 quarters of the cap's height and of its radius;
  - ≥ 270° of cover (or a partial cone on the hull edge).
- **FR-004**: `sil_ref.card_prisms` returns (regions, why, skipped); the audit runs with any region.
- **FR-005**: A model from the card passes a frame only when every card volume with ≥ 10 visible samples meets 4 px on its own (`volumes_bad`).
- **FR-006**: The flat card writes `slab` and `parapet_h`; `from_card` and `card_outline` use them.
- **FR-007**: The roof rules accept a flush verge and still fail a roof that stops short of its gable.
- **FR-008**: No new tuned threshold; the 4 px / 0.9 limits are unchanged.

## Success Criteria *(mandatory)*

- **SC-001**: All 6 GitHub CI jobs pass.
- **SC-002**: Every real failure (the probe and CI run #249) has a known-bad test and an index row.
- **SC-003**: On the real building, the Ubuntu block shows no `kit: null` for the three volume types, `ref: card` and the 3D audit.
