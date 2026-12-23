# Feature Specification: Shell fit root cause

**Feature Branch**: `shell-fit-rootcause`

**Created**: 2026-12-20

**Status**: Implemented (ab12a07). Stories 3.1, 3.3 and 4 left with the card in spec 022

**Input**: After spec 008, a multi-building factory rerun on `main` at `678bdb8` finished 3 of 4 buildings. One building failed `stage shell` 3/3 on `fit`:
- IoU < 0.9 in 7/7 frames (0.577–0.774) and edge > 4 px in 5/7 frames.
- The photo-side silhouette was 20–42 % larger than the model in every frame.
- In one camera group the model read `top +72 / bottom -33`; in another it read `top -13 / right -26`.

Research note: [docs/research/shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A correct model is not failed by the photo-side silhouette (Priority: P1)

The cloud silhouette no longer grows by a full splat radius on every side, so the IoU gate can be reached by a correct shell on a sparse cloud.

**Independent Test**: points sampled on a box, a pinhole camera, no images.

**Acceptance Scenarios**:

1. **Given** a correct model and points on its surface at spacing s, **When** the photo-side silhouette is built, **Then** each side lies within s_px/2 + 1 px of the true silhouette and IoU ≥ 0.9.
2. **Given** the same points through the pre-009 splat (`--sil-legacy`), **Then** every side is negative by about the splat radius and IoU < 0.9 (known-bad).

### User Story 2 - The cut-off follows the local ground (Priority: P1)

**Acceptance Scenarios**:

1. **Given** `ground.json` with a slope and no explicit `SIL_Z0`, **When** silhouettes are built, **Then** cloud points and model faces are both cut 0.3 m above the sloped plane, and no ground point enters.
2. **Given** an explicit flat `SIL_Z0` and a ground rise of more than 0.3 m across the footprint, **Then** pf_fit warns and the summary names the rise.

### User Story 3 - The reference and the direction do not depend on the model (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a `structure.json` for the building, **When** pf_fit builds the photo-side silhouette, **Then** it uses the card's volumes, so a wing missing from the model is still in the reference.
2. **Given** a model that misses part of the building, **Then** the 3D audit reports the share of building points outside the model and their world offset. `fit_diag.summary` prints that 3D line before the pixel directions.
3. **Given** a card part without kit numbers, **Then** pf_fit falls back to the model hull and says why.

### User Story 4 - model.py comes from the card, not from typed numbers (Priority: P1)

**Acceptance Scenarios**:

1. **Given** an approved card with gable, hip, shed/outshot and flat parts, **When** `card_model.py` runs, **Then** it writes a `model.py` with these properties:
   - it loads;
   - it passes `model_lint`;
   - its X0 equals the card numbers, with bounds equal to the card's resolution;
   - its geometry matches `roof_kit.from_card`.
2. **Given** a card part with `kit: null`, **Then** `card_model.py` exits 2 with the reason.
3. **Given** the example's true numbers as a card, **Then** `pf_fit --init` on the generated model passes every frame.

### Edge Cases

- No `ground.json`: the cut stays flat at the model base + 0.3 m, as before.
- No card: the old model-hull reference stays, and the audit is skipped with the reason (circular without a card).
- `--sil-legacy` without `--tag`: refused (exit 2), so it never writes `metrics.json`.

## Requirements *(mandatory)*

- **FR-001**: `cloud_sil`:
  - It closes the projected points with radius 3r (the old reach), then grows by half the sample spacing in px.
  - It records `grow_px` and `bridge_px` in the frame's `sil`.
- **FR-002**: Slope cut:
  - With `ground.json` and no explicit `SIL_Z0`/`--sil-z0`, cloud points are cut at height ≥ 0.3 m above the plane, and model faces are clipped by the same plane.
  - With an explicit flat cut, there is a warning when the rise across the footprint exceeds 0.3 m.
- **FR-003**: Card-selected reference via `--card`, `CARD` in the model, or the building folder's `structure.json`, with a fallback and its reason.
- **FR-004**: 3D audit (`cloud` in each frame record):
  - outside share, outside distance and world offset;
  - above share and above height;
  - point count, cut type and ground rise.
- **FR-005**: `fit_diag.summary` prints the 3D line and the ground line ahead of the pixel directions.
- **FR-006**: `card_model.py` and `card_outline.py`:
  - mirror the roof_kit geometry;
  - take bounds from `structure_card.DEFAULTS`;
  - share the pitch within a symmetry group;
  - refuse `kit: null`.
- **FR-007**: The stage-shell goal and the fit hint name `card_model.py`. pf_fit logs a hint when a card exists but the model does not come from it.
- **FR-008**: `--sil-legacy` is a diagnostic re-score only; it requires `--tag`.
- **FR-009**: No change to the 4 px / 0.9 limits, the edge score, the frame selection or the edge least squares.

## Success Criteria *(mandatory)*

- **SC-001**: All GitHub CI jobs pass, including the new test file and the example's card round trip.
- **SC-002**: Every real failure in the input has a known-bad test and an index row.
- **SC-003**: On the real building, the Ubuntu block prints legacy vs new IoU, `grow_px`, the ground rise and the 3D audit.
